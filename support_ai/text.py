"""Small, deterministic text utilities (tokenisation, stemming, sentences)."""

from __future__ import annotations

import re
import unicodedata


_APOSTROPHES = str.maketrans({"'": "", "\u2019": "", "\u02bc": ""})
_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+")
_WS = re.compile(r"\s+")

# Retrieval-only canonicalisation. These rewrites keep the BM25 query derived
# from the ticket text while aligning common support synonyms with the KB
# vocabulary (sign-in/login, top-up/deposit, cash-out/withdraw, ...).
_DOMAIN_REWRITES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bsign[ -]?in\b|\blog[ -]?in\b"), "login"),
    (re.compile(r"\btop[ -]?up\b"), "topup"),
    (re.compile(r"\bcash[ -]?out\b"), "cashout"),
)
_DOMAIN_SYNONYMS = {
    "suspend": "lock",
    "suspension": "lock",
    "block": "lock",
    "frozen": "lock",
    "login": "login",
    "payout": "withdraw",
    "cashout": "withdraw",
    "topup": "deposit",
    "reject": "declin",
}

STOPWORDS: frozenset[str] = frozenset(
    """
    a an and are as at be been being but by can could did do does doing for from
    had has have having he her here hers him his how i if in into is it its just
    me more most my no nor not now of on once only or other our out over own same
    she should so some such than that the their them then there these they this
    those through to too under until up very was we were what when where which
    while who why will with would you your yours
    after before also am get got i'm ive im id ill dont dont cant cannot couldnt didnt doesnt
    isnt wasnt werent wont wouldnt shouldnt wouldnt youre youve youll theyre
    ive thanks thank please hello hi dear regards
    during nothing something anything everything someone anyone everyone
    """.split()
)


def normalize_text(text: str) -> str:
    """Casefold, drop apostrophes, and collapse punctuation to single spaces."""
    folded = unicodedata.normalize("NFKC", text).casefold().translate(_APOSTROPHES)
    return _WS.sub(" ", _NON_ALNUM.sub(" ", folded)).strip()


def tokenize(text: str, *, remove_stopwords: bool = True) -> list[str]:
    """Return *stemmed* tokens; useful for both indexing and matching."""
    normalized = normalize_text(text)
    for pattern, replacement in _DOMAIN_REWRITES:
        normalized = pattern.sub(replacement, normalized)
    tokens = normalized.split()
    if remove_stopwords:
        tokens = [token for token in tokens if token not in STOPWORDS]
    return [_DOMAIN_SYNONYMS.get(stem(token), stem(token)) for token in tokens]


def term_sequence(text: str) -> list[str]:
    """Stemmed tokens *including* stopwords, for phrase-aware matching."""
    return [stem(token) for token in normalize_text(text).split()]


def stem(token: str) -> str:
    """Conservative suffix normaliser (not a full Porter stemmer).

    It keeps the vocabulary small enough for BM25 on a tiny KB while treating
    forms such as deposit/deposits/deposited consistently.
    """
    if len(token) <= 3:
        return token
    if token in {"withdraw", "withdraws", "withdrawing", "withdrawn", "withdrawal", "withdrawals"}:
        return "withdraw"
    if token.startswith("verif"):
        return "verif"
    if token.startswith("reject"):
        return "reject"
    if token.endswith("ies") and len(token) > 4:
        token = token[:-3] + "y"
    elif token.endswith("sses"):
        token = token[:-2]
    elif token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]

    if token.endswith("ing") and len(token) > 5:
        token = token[:-3]
    elif token.endswith("ed") and len(token) > 4:
        token = token[:-2]

    if token.endswith("e") and len(token) > 4:
        token = token[:-1]
    return token


def split_sentences(text: str) -> list[str]:
    """Split prose into trimmed sentences without changing wording."""
    normalized = _WS.sub(" ", text.replace("\n", " ")).strip()
    if not normalized:
        return []
    parts = [part.strip() for part in _SENTENCE_BOUNDARY.split(normalized) if part.strip()]
    return parts


def contains_phrase(sequence: list[str], phrase: str) -> bool:
    """Return True when the stemmed phrase occurs as contiguous tokens."""
    wanted = [stem(token) for token in normalize_text(phrase).split()]
    if not wanted:
        return False
    width = len(wanted)
    return any(sequence[index : index + width] == wanted for index in range(len(sequence) - width + 1))


def safe_len(text: str) -> int:
    return len(text.encode("utf-8"))

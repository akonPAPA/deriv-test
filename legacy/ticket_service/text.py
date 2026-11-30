"""Small deterministic NLP primitives shared by classification, retrieval and grounding.

No third-party dependencies (no nltk/spacy), so the pipeline behaves identically on every
machine and Python version: a Porter-lite stemmer, a stop list, a sentence splitter and a small
vocabulary index that prunes stems which collide in the KB corpus.
"""

from __future__ import annotations

import re

STOPWORDS: frozenset[str] = frozenset(
    """
    a about above after again against all also am an and any are as at be because been before being
    below between both but by can could did do does doing down during each few for from further had
    has have having he her here hers herself him himself his how i if in into is it its itself just
    me more most my myself no nor not now of off on once only or other our ours ourselves out over
    own same she should so some such than that the their theirs them themselves then there these they
    this those through to too under until up very was we were what when where which while who whom
    why will with would you your yours yourself yourselves
    """.split()
)

_WORD_RE = re.compile(r"[a-z0-9]+(?:['’-][a-z0-9]+)?")
_NEGATIONS = frozenset({"not", "no", "never", "without", "cannot", "can't", "cannot"})


def tokenize(text: str, *, keep_stopwords: bool = False) -> list[str]:
    """Lowercase word tokens; stopwords removed unless requested."""
    words = _WORD_RE.findall(text.lower())
    if keep_stopwords:
        return words
    return [word for word in words if word not in STOPWORDS]


def stem(token: str) -> str:
    """Normalise a term or phrase, e.g. ``password reset`` -> ``password_reset``."""
    return "_".join(_stem(word) for word in token.strip().lower().split() if word)


_IRREGULAR: dict[str, str] = {
    "tell": "told",
    "buy": "bought",
    "sell": "sold",
    "lose": "lost",
    "send": "sent",
    "get": "got",
    "know": "knew",
    "take": "took",
    "make": "made",
    "find": "found",
    "leave": "left",
    "keep": "kept",
    "bring": "brought",
    "begin": "began",
    "pay": "paid",
    "say": "said",
    "see": "saw",
}


def _stem(word: str) -> str:
    """Conservative Porter-style suffix stripper, with irregular verb forms folded together.

    Normalising both ``tell`` and ``told``/``telling`` to one stem is what lets a ticket phrase
    like "tell me which asset..." match an advice cue like "told which asset".
    """
    word = _IRREGULAR.get(word, word)
    for possessive in ("'s", "’s"):
        if word.endswith(possessive):
            word = word[: -len(possessive)]
    if len(word) <= 3:
        return word
    for suffix in ("ingly", "ations", "ation", "ings", "ing", "edly", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[: -len(suffix)]
            break
    if len(word) > 4 and word.endswith("e"):
        word = word[:-1]
    if len(word) > 3 and word[-1] == word[-2] and word[-1] in "lsz":
        word = word[:-1]
    return word


def split_sentences(text: str) -> list[str]:
    """Deterministic sentence splitter for KB bodies and generated replies."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])", text.strip())
    return [part.strip() for part in parts if part.strip()]


class LexicalIndex:
    """Stemmed vocabulary with collision pruning, shared by the classifier and the retriever.

    A stem that several different words collapse onto (``sign`` from *sign-in* and *sign-up*,
    ``lock`` from *locked* and *unlock*) carries no reliable meaning. Every colliding stem is
    therefore excluded from matching and scoring instead of producing a false hit.
    """

    def __init__(self, corpus_texts: list[str]) -> None:
        vocabulary: set[str] = set()
        for text in corpus_texts:
            vocabulary.update(tokenize(text))
        self._ambiguous: set[str] = set()
        self._resolved: dict[str, str | None] = {}
        for token in sorted(vocabulary):
            stemmed = {_stem(word) for word in token.split() if len(_stem(word)) >= 3}
            if len(stemmed) == 1:
                resolved = stemmed.pop()
                if resolved not in self._ambiguous:
                    self._resolved[token] = resolved
                    continue
            self._ambiguous.update(stemmed)
            for existing, value in list(self._resolved.items()):
                if value in self._ambiguous:
                    self._resolved[existing] = None
            self._resolved[token] = None

    @property
    def ambiguous_stems(self) -> frozenset[str]:
        return frozenset(self._ambiguous)

    def resolve(self, token: str) -> str | None:
        """Map one token to its un-collided stem, or ``None`` when it carries no reliable meaning."""
        token = token.strip().lower()
        if token in self._resolved:
            return self._resolved[token]
        stemmed = _stem(token)
        return None if stemmed in self._ambiguous else stemmed

    def terms(self, text: str, *, keep_stopwords: bool = False) -> list[str]:
        """Resolved stems of ``text`` in order (may repeat; callers dedupe when needed)."""
        resolved: list[str] = []
        for token in tokenize(text, keep_stopwords=keep_stopwords):
            value = self.resolve(token)
            if value:
                resolved.append(value)
        return resolved


# ---------------------------------------------------------------------------
# Grounding vocabulary
# ---------------------------------------------------------------------------

# Words describing *what the client did*, not *where the issue is*: "deposited then withdrew"
# mentions a deposit without making the ticket a deposit issue.
EVENT_VERBS: frozenset[str] = frozenset(
    {"deposit", "deposited", "withdraw", "withdrew", "withdrawn", "withdrawing", "withdrawal"}
)

# Quantity and time words: they describe *how much* or *when*, not *what* the issue is.
SCAFFOLD_WORDS: frozenset[str] = frozenset(
    """
    one two three four five six seven eight nine ten minutes minute hours hour days day weeks week
    yesterday today tomorrow ago still zero thousand million first second last next many
    """.split()
)

# What a help-centre article *is* (instructions), not what it is *about*. Editorial words carry
# no topical signal: stripping them keeps "Ask the client to check transaction history" from
# matching a ticket that merely says "what should I check".
EDITORIAL_WORDS: frozenset[str] = frozenset(
    """
    ask advise tell client clients support agent agents team staff customer user users please kindly
    should must may might will would can could never always avoid keep make made sure ensure
    confirm check verify review reviewed informative documented document usual usually
    important directly otherwise rather instead normally typically generally specific details
    detail alongside together eventually
    """.split()
)

# Convenience alias for call sites that reason about "words with no topical value".
GENERIC_WORDS: frozenset[str] = EVENT_VERBS | SCAFFOLD_WORDS | EDITORIAL_WORDS


def content_terms(index: LexicalIndex, text: str, *, news_only: bool = False) -> list[str]:
    """Topical terms of ``text``: resolved stems, minus event and scaffold words.

    ``news_only`` keeps only terms the KB vocabulary knows, so a ticket's out-of-domain words
    (``hi``, ``billing``) never leak into a grounding check.
    """
    terms: list[str] = []
    for token in tokenize(text):
        if token in EVENT_VERBS or token in SCAFFOLD_WORDS:
            continue
        if news_only and index.resolve(token) is None:
            continue
        resolved = index.resolve(token)
        if resolved and resolved not in terms:
            terms.append(resolved)
    return terms


def _is_negated(text: str, match_start: int) -> bool:
    """True when the word immediately before the match is a negation."""
    before = text[:match_start].split()
    return bool(before) and before[-1] in _NEGATIONS


def find_negated_phrase(text: str, phrase: str) -> bool:
    """True when every occurrence of ``phrase`` is negated (``no trading advice``)."""
    lowered = text.lower()
    positions = [match.start() for match in re.finditer(re.escape(phrase.lower()), lowered)]
    if not positions:
        return False
    return all(_is_negated(lowered, position) for position in positions)

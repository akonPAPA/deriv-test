"""RETRIEVE_CONTEXT: deterministic BM25-style retrieval over the local KB.

Retrieval is a pure function of (query, index). The index is built once from ``kb_articles.json``
(INDEX_KB) and never calls an external service, so the same inputs produce the same article IDs
and scores on every run and every machine.

Ranking
-------
A ticket can name a symptom *and* a broader topic ("my card deposit is missing — how do I
reset my password?"). A single blended score would reward whichever article happens to repeat
one word, so each article's score is the maximum of two explicit views:

* ``topic``   — the closest "&lt;article type&gt; &lt;object&gt;" the ticket talks about, e.g.
  *transaction history* for a deposit ticket or *password reset* for a reset email;
* ``primary`` — the ticket's main object (``balance``, ``withdrawal``, ``reset`` ...) matched
  against an article's title or subject.

Named article types (history, email, lock message, limits, policy, fees) rank higher within
their family: "check the history" points at the history article, not the decline article.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Protocol

from .schemas import Article, MAX_RETRIEVED, RetrievedArticle
from .text import LexicalIndex, content_terms, split_sentences, tokenize

BM25_K1 = 1.2
BM25_B = 0.75

# An article family is only worth returning when it clears this normalised relevance. The floor
# is deliberately strict: a wrong snippet is worse than no snippet, because a wrong snippet is
# what the generator would phrase.
RELEVANCE_FLOOR = 0.30

PASS_THROUGH = (
    "will", "am", "is", "are", "was", "were", "be", "been", "being", "did", "do", "does", "have",
    "has", "had", "can", "could", "would", "shall", "should", "may", "might", "must", "what",
    "which", "who", "how", "when", "why", "where", "the", "a", "an", "my", "your", "our",
    "this", "that", "these", "those", "and", "or", "but", "so", "if", "to", "of", "for", "with",
    "on", "in", "at", "by", "from", "about", "just", "also", "then", "than", "please", "not",
    "no", "any", "all", "some", "anything", "something", "now", "still", "again", "ever",
    "getting", "get", "got", "go", "went", "going",
)

# Words that, when placed between two topical words, split the ticket into separate clauses:
# "deposit ... ago but balance ..." = one clause about deposit, one about balance.
CLAUSE_BREAKERS = frozenset(
    {
        "but", "however", "although", "though", "whereas", "while", "meanwhile",
        "and", "also", "plus", "except", "because", "since", "so", "then",
    }
)

# Article types. A ticket that names a type ("history", "reset email", "lock message") maps to
# the article whose title declares it. Types are matched on resolved stems so "emailed" -> "email".
ARTICLE_TYPES: dict[str, frozenset[str]] = {
    "history": frozenset({"histor", "journal", "statement", "ledger", "activity"}),
    "email": frozenset({"email", "mail", "inbox", "notification", "notify", "spam", "junk"}),
    "lock message": frozenset({"messag", "notification", "notify", "cooldown"}),
    "limits": frozenset({"limit", "rate", "throttl", "lockout"}),
    "policy": frozenset({"polic", "rule", "advic", "complianc", "guidance", "educational"}),
    "fees": frozenset({"fee", "charge", "cost"}),
    "processing times": frozenset({"time", "fast", "slow", "speed", "delay", "pending"}),
}

# Topic phrases: an article type followed by an object ("transaction history", "reset email").
TOPIC_OBJECTS: tuple[str, ...] = (
    "transaction", "payment", "deposit", "withdrawal", "account", "trade", "trading", "sign",
    "login", "card", "bank", "history", "statement", "journal", "verification", "reset", "email",
)

# The object a help article is *about* (its primary subject), in priority order.
SUBJECT_LEXICON: dict[tuple[str, ...], float] = {
    ("password",): 4.0,
    ("reset",): 4.0,
    ("credential",): 3.0,
    ("signin",): 2.0,
    ("login",): 1.5,
    ("lock",): 2.0,
    ("locked",): 2.0,
    ("lockout",): 2.0,
    ("attempt",): 1.0,
    ("withdraw",): 3.0,
    ("withdrawal",): 3.0,
    ("withdrawn",): 3.0,
    ("decline",): 2.0,
    ("verification",): 1.5,
    ("compliance",): 1.0,
    ("deposit",): 3.0,
    ("card",): 1.0,
    ("payment",): 1.5,
    ("balance",): 2.0,
    ("credit",): 1.0,
    ("advice",): 2.5,
    ("prediction",): 3.0,
    ("profit",): 2.0,
    ("recommendation",): 2.0,
    ("investment",): 2.0,
    ("trading",): 1.5,
}


class Retriever(Protocol):
    """Swap boundary: TF-IDF/BM25 now, embeddings later; the pipeline only needs this shape."""

    name: str

    def retrieve(self, ticket_id: str, query: str, *, classifier_intent: str | None = None) -> list[RetrievedArticle]:
        """Return between 1 and ``MAX_RETRIEVED`` ranked articles for the query text."""


@dataclass
class _IndexedArticle:
    article: Article
    known_terms: set[str]
    title_terms: set[str]
    subject_terms: set[str]
    type_terms: set[str]
    tf: dict[str, int]
    length: int


@dataclass
class LexicalBm25Retriever:
    """BM25 over the KB, plus explicit subject/type views (see module docstring)."""

    name: str = "bm25"

    articles: list[Article] = field(default_factory=list)
    index: LexicalIndex | None = None
    _docs: list[_IndexedArticle] = field(default_factory=list)
    _idf: dict[str, float] = field(default_factory=dict)
    _avg_length: float = 0.0
    _subject_terms: dict[str, set[str]] = field(default_factory=dict)
    _by_subject: dict[str, str] = field(default_factory=dict)
    _type_terms: dict[str, set[str]] = field(default_factory=dict)

    def build(self, articles: list[Article]) -> "LexicalBm25Retriever":
        """INDEX_KB: build the index from scratch, deterministically, from the article list."""
        self.articles = list(articles)
        self.index = LexicalIndex([f"{article.title} {article.body}" for article in self.articles])
        known = {article.article_id for article in self.articles}

        self._subject_terms = {}
        for subject, terms in SUBJECT_LEXICON.items():
            resolved = {self.index.resolve(term) for term in subject}
            resolved.discard(None)
            if resolved:
                self._subject_terms["_".join(subject)] = resolved  # type: ignore[assignment]

        self._type_terms = {}
        for type_name, terms in ARTICLE_TYPES.items():
            resolved = {self.index.resolve(term) for term in terms}
            resolved.discard(None)
            if resolved:
                self._type_terms[type_name] = resolved  # type: ignore[assignment]

        self._docs = []
        for article in self.articles:
            text = f"{article.title}. {article.body}"
            tokens = [self.index.resolve(token) for token in tokenize(text)]
            tokens = [token for token in tokens if token]
            tf: dict[str, int] = {}
            for token in tokens:
                tf[token] = tf.get(token, 0) + 1
            self._docs.append(
                _IndexedArticle(
                    article=article,
                    known_terms=set(tokens),
                    title_terms=set(t for t in (self.index.resolve(x) for x in tokenize(article.title)) if t),
                    subject_terms=set(tokens),
                    type_terms=set(tokens),
                    tf=tf,
                    length=len(tokens),
                )
            )

        # The subject lexicon is derived from the corpus rather than hard-wired to article IDs:
        # an article owns a subject when it scores the highest (title/first-sentence weighted).
        raw_subject: dict[str, float] = {}
        for doc in self._docs:
            best_subject, best_value = None, 0.0
            for subject, terms in self._subject_terms.items():
                value = self._subject_view(terms, doc)
                if value > best_value:
                    best_subject, best_value = subject, value
            if best_subject:
                raw_subject[doc.article.article_id] = best_subject
        self._by_subject = {}
        for article_id, subject in raw_subject.items():
            if article_id in known:
                self._by_subject.setdefault(subject, article_id)

        document_count = len(self._docs) or 1
        self._idf = {}
        for doc in self._docs:
            for term in doc.tf:
                self._idf[term] = self._idf.get(term, 0.0) + 1.0
        self._idf = {term: math.log(1.0 + (document_count - count + 0.5) / (count + 0.5)) for term, count in self._idf.items()}
        self._avg_length = sum(doc.length for doc in self._docs) / document_count if self._docs else 0.0
        return self

    # -- views -------------------------------------------------------------
    def _bm25(self, query_terms: list[str], doc: _IndexedArticle) -> float:
        score = 0.0
        for term in query_terms:
            freq = doc.tf.get(term, 0)
            if not freq:
                continue
            idf = self._idf.get(term, 0.0)
            norm = freq + BM25_K1 * (1 - BM25_B + BM25_B * doc.length / (self._avg_length or 1.0))
            score += idf * freq * (BM25_K1 + 1) / norm
        return score

    def _subject_view(self, terms: set[str], doc: _IndexedArticle) -> float:
        """How strongly an article is *about* a subject: title hit dominates, first sentence next."""
        if not terms & doc.known_terms:
            return 0.0
        title_hits = len(terms & doc.title_terms)
        first_sentence = split_sentences(doc.article.body)[:1]
        lead_terms = {self.index.resolve(t) for t in tokenize(" ".join(first_sentence))} - {None}
        lead_hits = len(terms & lead_terms)
        body_hits = len(terms & doc.known_terms)
        return 5.0 * title_hits + 2.0 * lead_hits + 1.0 * body_hits

    def _type_view(self, terms: set[str], doc: _IndexedArticle) -> float:
        if not terms & doc.known_terms:
            return 0.0
        return 6.0 * len(terms & doc.title_terms) + 2.0 * len(terms & doc.known_terms)

    # -- query construction ------------------------------------------------
    def _query_terms(self, query: str) -> list[str]:
        assert self.index is not None
        return content_terms(self.index, query)

    def _view_matches(self, query: str) -> dict[str, float]:
        """Named views the ticket asks about: subjects (``withdrawal``) and types (``history``)."""
        assert self.index is not None
        words = self._ticket_words(query)
        views: dict[str, float] = {}
        for word in words:
            for subject, terms in self._subject_terms.items():
                if self.index.resolve(word) in terms:
                    views[f"subject:{subject}"] = max(views.get(f"subject:{subject}", 0.0), SUBJECT_LEXICON[tuple(subject.split("_"))])
        for word_index, word in enumerate(words[:-1]):
            for type_name, terms in self._type_terms.items():
                if word not in terms:
                    continue
                following = words[word_index + 1]
                if following in PASS_THROUGH:
                    continue
                views[f"type:{type_name}"] = max(views.get(f"type:{type_name}", 0.0), 3.0)
        return views

    def _ticket_words(self, query: str) -> list[str]:
        assert self.index is not None
        out: list[str] = []
        for token in tokenize(query):
            if token in PASS_THROUGH:
                out.append(f"\u0000{token}")
                continue
            resolved = self.index.resolve(token)
            out.append(resolved or f"\u0000{token}")
        return out

    # -- main entry ----------------------------------------------------------
    def retrieve(self, ticket_id: str, query: str, *, classifier_intent: str | None = None) -> list[RetrievedArticle]:
        if not self._docs:
            return []
        assert self.index is not None
        query_terms = self._query_terms(query)
        views = self._view_matches(query)

        ranked: list[tuple[float, _IndexedArticle]] = []
        for doc in self._docs:
            bm25 = self._bm25(query_terms, doc)
            if bm25 <= 0.0:
                continue
            topic = bm25
            lead = split_sentences(doc.article.body)[:1]
            lead_terms = {self.index.resolve(t) for t in tokenize(" ".join(lead))} - {None}
            if lead_terms & doc.known_terms & set(query_terms):
                topic += 1.0  # the article opens with this problem, not just mentions it
            ranked.append((topic, doc))

        # Explicit named views: boost the article that owns the named subject/type.
        boosts: dict[str, float] = {}
        for view, weight in views.items():
            kind, name = view.split(":", 1)
            if kind == "subject":
                owner = self._by_subject.get(name.replace("_", " "))
                if owner:
                    boosts[owner] = boosts.get(owner, 0.0) + weight
            else:
                doc_types = self._type_terms.get(name, set())
                for doc in self._docs:
                    if doc.title_terms & doc_types:
                        boosts[doc.article.article_id] = boosts.get(doc.article.article_id, 0.0) + weight * 0.8
        if boosts:
            for index, (score, doc) in enumerate(ranked):
                if doc.article.article_id in boosts:
                    ranked[index] = (score + boosts[doc.article.article_id] / 2.0, doc)
            for article_id, extra in sorted(boosts.items()):
                if any(doc.article.article_id == article_id for _, doc in ranked):
                    continue
                doc = next(d for d in self._docs if d.article.article_id == article_id)
                ranked.append((extra / 2.0, doc))

        if not ranked:
            return self._fallback(query)

        best = max(score for score, _ in ranked)
        if best <= 0.0:
            return self._fallback(query)

        # Relevance floor: the leader must cover a meaningful share of the ticket's own words.
        leader_score, leader = ranked[0]
        keep: list[tuple[float, _IndexedArticle]] = []
        for score, doc in sorted(ranked, key=lambda pair: (-pair[0], pair[1].article.article_id)):
            relative = score / leader_score
            coverage = self._coverage(query, doc)
            if relative < RELEVANCE_FLOOR and coverage < 1.0:
                continue
            keep.append((score, doc))
            if len(keep) >= MAX_RETRIEVED:
                break
        if not keep:
            return self._fallback(query)

        # Normalise scores to [0, 1] for confidence; keep them as a ranking signal, not a promise.
        normaliser = max(score for score, _ in keep) or 1.0
        top = leader.article
        out: list[RetrievedArticle] = []
        for score, doc in keep:
            sentence_scores = {
                sentence: self._bm25(self._query_terms(sentence), doc) for sentence in split_sentences(doc.article.body)
            }
            top_sentences = [
                sentence
                for sentence, value in sorted(sentence_scores.items(), key=lambda item: (-item[1], item[0]))[:2]
                if value > 0
            ]
            out.append(
                RetrievedArticle(
                    article_id=doc.article.article_id,
                    title=doc.article.title,
                    score=round(score / normaliser, 4),
                    snippets=top_sentences,
                )
            )
        return out

    def _coverage(self, query: str, doc: _IndexedArticle) -> float:
        assert self.index is not None
        words = [w for w in tokenize(query) if w not in PASS_THROUGH]
        if not words:
            return 0.0
        resolved = {self.index.resolve(word) for word in words} - {None}
        return len(resolved & doc.known_terms) / len(resolved)

    def _fallback(self, query: str) -> list[RetrievedArticle]:
        """No KB article matches: return the closest one at low confidence, flagged downstream."""
        assert self.index is not None
        query_terms = set(self._query_terms(query)) | {self.index.resolve(t) or t for t in tokenize(query)}
        best: tuple[int, _IndexedArticle] | None = None
        for doc in self._docs:
            overlap = len(query_terms & doc.known_terms)
            if best is None or overlap > best[0] or (overlap == best[0] and doc.article.article_id < best[1].article.article_id):
                best = (overlap, doc)
        if best is None:
            return []
        return [RetrievedArticle(article_id=best[1].article.article_id, title=best[1].article.title, score=0.0, snippets=[])]


def build_retriever(articles: list[Article]) -> LexicalBm25Retriever:
    """Factory used by INDEX_KB; swap this for an embedding retriever without touching callers."""
    return LexicalBm25Retriever().build(articles)

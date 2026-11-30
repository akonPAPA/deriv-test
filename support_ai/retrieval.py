"""Deterministic BM25 retrieval, kept deliberately independent of generation."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Protocol, Sequence

from .config import PipelineConfig
from .models import Article, RetrievalHit, RetrievalResult
from .text import tokenize


@dataclass(frozen=True)
class _Document:
    article: Article
    term_frequencies: Counter[str]
    length: int


class Retriever(Protocol):
    def index(self, articles: Sequence[Article]) -> None: ...

    def retrieve(self, query: str) -> RetrievalResult: ...


class BM25Retriever:
    """Okapi BM25 over article titles (weighted 2x) and bodies.

    Determinism: ties are broken by article_id, query terms are de-duplicated,
    and no randomness or external services are involved.
    """

    name = "bm25-v1"
    _NORM_SCALE = 1.5  # raw / (raw + scale) -> 0..1

    def __init__(self, config: PipelineConfig | None = None, *, k1: float = 1.5, b: float = 0.75) -> None:
        self._config = config or PipelineConfig()
        self._k1 = k1
        self._b = b
        self._documents: tuple[_Document, ...] = ()
        self._idf: dict[str, float] = {}
        self._avgdl = 0.0

    def index(self, articles: Sequence[Article]) -> None:
        documents: list[_Document] = []
        for article in articles:
            title_tokens = tokenize(article.title)
            body_tokens = tokenize(article.body)
            tokens = title_tokens * 2 + body_tokens
            documents.append(
                _Document(
                    article=article,
                    term_frequencies=Counter(tokens),
                    length=len(tokens),
                )
            )
        self._documents = tuple(documents)
        self._avgdl = (
            sum(document.length for document in documents) / len(documents) if documents else 0.0
        )

        document_frequency: Counter[str] = Counter()
        for document in documents:
            document_frequency.update(document.term_frequencies.keys())
        total = len(documents)
        self._idf = {
            term: math.log(1.0 + (total - df + 0.5) / (df + 0.5))
            for term, df in sorted(document_frequency.items())
        }

    def retrieve(self, query: str) -> RetrievalResult:
        if not self._documents:
            return RetrievalResult(
                query_terms=(),
                hits=(),
                top_score=0.0,
                grounded=False,
                grounding_threshold=self._config.min_grounding_score,
            )

        query_terms = tuple(dict.fromkeys(tokenize(query)))
        scored: list[tuple[float, tuple[str, ...], _Document]] = []
        for document in self._documents:
            score = 0.0
            matched: list[str] = []
            for term in query_terms:
                tf = document.term_frequencies.get(term, 0)
                if not tf:
                    continue
                matched.append(term)
                idf = self._idf.get(term, 0.0)
                denominator = tf + self._k1 * (
                    1.0 - self._b + self._b * (document.length / (self._avgdl or 1.0))
                )
                score += idf * (tf * (self._k1 + 1.0)) / denominator
            scored.append((score, tuple(sorted(matched)), document))

        # Sort by score desc, then article id for byte-stable output.
        scored.sort(key=lambda item: (-item[0], item[2].article.article_id))
        normalized: list[RetrievalHit] = []
        for raw_score, matched_terms, document in scored:
            score = raw_score / (raw_score + self._NORM_SCALE) if raw_score > 0 else 0.0
            normalized.append(
                RetrievalHit(
                    article=document.article,
                    raw_score=raw_score,
                    score=round(score, 6),
                    matched_terms=matched_terms,
                )
            )

        selected: list[RetrievalHit] = [normalized[0]]
        for hit in normalized[1:]:
            if len(selected) >= self._config.top_k:
                break
            # A secondary article needs at least two shared content terms, or
            # one very strong one; single generic overlaps ("after", "account")
            # are noise for a support reply.
            strong_single = hit.score >= 0.60
            if (
                hit.raw_score > 0
                and (len(hit.matched_terms) >= 2 or strong_single)
                and hit.score >= self._config.relative_score_cutoff * normalized[0].score
            ):
                selected.append(hit)

        top_hit = selected[0]
        # A single rare term can be strong evidence, but generic boilerplate
        # ("support", "account") must not count as grounding.
        enough_evidence = len(top_hit.matched_terms) >= 2 or top_hit.score >= 0.55
        grounded = (
            top_hit.raw_score > 0
            and top_hit.score >= self._config.min_grounding_score
            and enough_evidence
        )

        return RetrievalResult(
            query_terms=query_terms,
            hits=tuple(selected),
            top_score=top_hit.score,
            grounded=grounded,
            grounding_threshold=self._config.min_grounding_score,
        )


def build_retriever(kind: str = "bm25", *, config: PipelineConfig | None = None) -> Retriever:
    """Factory for swap-friendly retrieval (BM25 today, embeddings later)."""
    normalized = kind.strip().lower()
    if normalized in {"bm25", "lexical", "tfidf"}:
        return BM25Retriever(config=config)
    raise ValueError(
        f"unknown retriever {kind!r}; available: bm25 "
        "(implement Retriever to plug in embedding search)"
    )

# ADR-0002: Deterministic local BM25 retrieval

- Status: Accepted
- Date: 2026-11-30
- Deciders: AI engineer, system designer
- Requirements: top 1–3 article IDs; query = ticket text; deterministic; local; separate retrieval
- Related: [ARCHITECTURE](../ARCHITECTURE.md), [Test report](../TEST_REPORT.md)

## Context

Retrieval must return the most relevant help-centre snippets using only local files. The corpus is
five articles; the task is lexical by nature (deposit, withdrawal, password, lock, advice). The
evaluation may replace the sample tickets with similar ones, so retrieval must generalise beyond
exact ticket IDs and remain byte-reproducible.

The brief allows TF-IDF, BM25-style, or embeddings. A vector model would add a model download,
embedding runtime, similarity storage, and nondeterministic version concerns for a tiny corpus.

## Decision

Implement Okapi BM25 locally with:

- title tokens weighted 2× over body tokens;
- `k1 = 1.5`, `b = 0.75`;
- stopword removal and conservative stemming;
- domain canonicalisation (`sign-in`/`login`, `top-up`/`deposit`, `cash-out`/`withdraw`,
  `payout`/`withdraw`, `suspend`/`lock`), applied to both index and query;
- query terms de-duplicated; ties broken by `article_id`;
- normalized score `raw / (raw + 1.5)`;
- 1–3 hits, with secondary hits requiring at least two matched content terms or a very strong single
  match, reducing generic-word noise;
- explicit grounding threshold plus evidence rule.

## Consequences

Positive:

- Deterministic and fully inspectable.
- No model/data download; works offline.
- Fast for small/medium local corpora.
- `Retriever` protocol permits an embedding retriever later.

Negative:

- Lexical matching misses synonyms outside the canonicalisation map.
- The score is heuristic, not a calibrated relevance probability.
- Multi-topic tickets can retrieve only one dominant article.

Mitigations:

- Low grounding triggers safe handoff and escalation.
- `debug_report.json` shows matched terms and scores for every ticket.
- The classifier and policy layer independently detect advice requests even if retrieval is weak.

## Alternatives considered

1. **scikit-learn TF-IDF/cosine** — no clear quality win here, adds dependency.
2. **Embeddings/vector DB** — better semantic recall, but operational and determinism cost for five
   documents.
3. **LLM reranking** — non-local, costly, nondeterministic, and another failure point.
4. **Exact keyword lookup** — too brittle for paraphrases.

## Verification

- `tests/test_classifier_retrieval.py` covers expected articles, determinism, no-overlap behaviour,
  title metadata and empty index.
- `validate.py` checks top-1–3 known IDs and T1→deposit article.
- `debug_report.json` records retrieval scores and matched terms.

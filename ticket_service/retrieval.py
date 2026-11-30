"""INDEX_KB and RETRIEVE_CONTEXT: local BM25 with stable ID tie-breaking."""
import math
from collections import Counter
from typing import Protocol
from .schemas import RetrievedArticle
from .text import digest, sentences, tokens

class Retriever(Protocol):
    def retrieve(self, query: str) -> list[RetrievedArticle]: ...

class LexicalBm25Retriever:
    name = 'bm25-v2'
    def __init__(self, articles):
        self.articles = sorted(articles, key=lambda a: a.article_id)
        self.docs = [Counter(tokens(a.title + ' ' + a.title + ' ' + a.body)) for a in self.articles]
        self.lengths = [sum(d.values()) for d in self.docs]
        self.avg = sum(self.lengths) / max(1, len(self.docs))
        df = Counter(t for doc in self.docs for t in doc)
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - count + .5) / (count + .5)) for t, count in df.items()}

    def retrieve(self, query):
        q = set(tokens(query))
        hits = []
        for a, tf, length in zip(self.articles, self.docs, self.lengths):
            score = sum(self.idf.get(t, 0) * tf[t] * 2.2 / (tf[t] + 1.2 * (.25 + .75 * length / (self.avg or 1))) for t in sorted(q) if tf[t])
            coverage = len(q & set(tf)) / max(1, len(q))
            hits.append(RetrievedArticle(article_id=a.article_id, title=a.title, score=round(score, 8),
                coverage=round(coverage, 6), snippets=sentences(a.body) if score > 0 else [], content_hash=digest(a.body)))
        hits.sort(key=lambda h: (-h.score, h.article_id))
        if not hits:
            return []
        if hits[0].score == 0:
            return hits[:1]
        return [h for h in hits if h.score > 0 and h.score >= hits[0].score * .5][:3]

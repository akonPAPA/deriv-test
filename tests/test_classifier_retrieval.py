"""Unit tests for intent rules and lexical retrieval."""

from __future__ import annotations

import unittest

from support_ai.classify import RuleBasedIntentClassifier
from support_ai.io_utils import load_articles
from support_ai.models import Article
from support_ai.retrieval import BM25Retriever

from tests.helpers import ROOT


class ClassifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.classifier = RuleBasedIntentClassifier()

    def test_paraphrases_classify_correctly(self) -> None:
        cases = {
            "My card top-up has not arrived and my balance is still zero.": "deposit_issue",
            "I cannot get into my account, the sign-in page says it is temporarily blocked.": "account_lock",
            "My account got suspended without an explanation.": "account_lock",
            "How do I reset my password when the email never arrives?": "password_reset",
            "My payout was rejected even though I completed verification.": "withdrawal_issue",
            "Should I buy bitcoin today to make money?": "trading_advice_request",
            "What are your office opening hours?": "other",
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                classification = self.classifier.classify(message)
                self.assertEqual(classification.intent, expected)
                self.assertGreaterEqual(classification.confidence, 0.0)
                self.assertLessEqual(classification.confidence, 1.0)

    def test_conflicting_signals_are_marked_ambiguous(self) -> None:
        classification = self.classifier.classify(
            "My withdrawal was declined and my account is locked after too many login attempts."
        )
        self.assertTrue(classification.ambiguous)
        self.assertIn(classification.intent, {"withdrawal_issue", "account_lock"})
        self.assertTrue(classification.matched_signals)

    def test_unknown_text_falls_back_to_other(self) -> None:
        classification = self.classifier.classify("Hello, is this thing on?")
        self.assertEqual(classification.intent, "other")
        self.assertLess(classification.confidence, 0.5)
        self.assertTrue(classification.scores or classification.reason == "no_intent_signals")


class RetrievalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.articles = load_articles(ROOT / "kb_articles.json")
        self.retriever = BM25Retriever()
        self.retriever.index(self.articles)

    def test_expected_articles_are_retrieved(self) -> None:
        cases = {
            "I deposited by bank card two hours ago but my balance still shows zero.": "A1",
            "I forgot my password and the reset email is not arriving.": "A2",
            "Why was my withdrawal declined after verification?": "A3",
            "Which asset will go up so I can profit?": "A5",
            "My account was locked after too many login attempts.": "A4",
            "My account got suspended after failed sign-ins.": "A4",
            "My payout was rejected after verification.": "A3",
            "My top up did not arrive.": "A1",
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                retrieved = self.retriever.retrieve(query)
                self.assertIn(expected, retrieved.article_ids)
                self.assertTrue(1 <= len(retrieved.hits) <= 3)
                self.assertTrue(retrieved.grounded)

    def test_retrieval_is_deterministic(self) -> None:
        query = "withdrawal declined after verification"
        first = self.retriever.retrieve(query)
        second = self.retriever.retrieve(query)
        self.assertEqual(first, second)
        self.assertEqual(first.article_ids, second.article_ids)

    def test_no_overlap_is_not_grounded(self) -> None:
        retrieved = self.retriever.retrieve("office hours in Dubai")
        self.assertFalse(retrieved.grounded)
        self.assertEqual(retrieved.top_score, 0.0)
        self.assertEqual(len(retrieved.hits), 1)

    def test_retrieval_uses_only_known_articles_and_returns_titles(self) -> None:
        retrieved = self.retriever.retrieve("card deposit pending review")
        known = {article.article_id for article in self.articles}
        self.assertTrue(set(retrieved.article_ids) <= known)
        for hit in retrieved.hits:
            self.assertIsInstance(hit.article, Article)
            self.assertTrue(hit.article.title)

    def test_empty_index_is_handled(self) -> None:
        retriever = BM25Retriever()
        retriever.index([])
        retrieved = retriever.retrieve("anything")
        self.assertEqual(retrieved.hits, ())
        self.assertFalse(retrieved.grounded)


if __name__ == "__main__":
    unittest.main()

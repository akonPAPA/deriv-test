"""Validator-focused tests, including adversarial mutations."""

from __future__ import annotations

import copy
import unittest

from support_ai.classify import RuleBasedIntentClassifier
from support_ai.confidence import assess_confidence
from support_ai.factory import build_offline_pipeline
from support_ai.generation import Generation
from support_ai.io_utils import load_articles, load_tickets
from support_ai.models import Ticket
from support_ai.safety import find_unsupported_claims, is_trading_refusal
from support_ai.validation import validate_result_record, validate_results, validate_tickets

from tests.helpers import ROOT


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tickets = load_tickets(ROOT / "tickets.json")
        cls.articles = load_articles(ROOT / "kb_articles.json")
        cls.by_id = {article.article_id: article for article in cls.articles}
        cls.known = set(cls.by_id)
        pipeline = build_offline_pipeline()
        pipeline.prepare(cls.articles)
        cls.outcome = pipeline.process(cls.tickets)
        cls.results = cls.outcome.results
        cls.ticket_by_id = {ticket.ticket_id: ticket for ticket in cls.tickets}
        cls.result_by_id = {result["ticket_id"]: result for result in cls.results}

    def _validate(self, result, ticket_id: str = "T1"):
        return validate_result_record(
            result,
            self.known,
            ticket=self.ticket_by_id[ticket_id],
            articles_by_id=self.by_id,
        )

    def test_sample_results_are_valid(self) -> None:
        for result in self.results:
            outcome = self._validate(result, result["ticket_id"])
            self.assertTrue(outcome.passed, outcome.issues)

    def test_missing_field_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        del result["confidence"]
        outcome = self._validate(result)
        self.assertFalse(outcome.passed)
        self.assertIn("missing_required_fields", {issue.code for issue in outcome.issues})

    def test_extra_field_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        result["debug"] = "should not be in the public schema"
        outcome = self._validate(result)
        self.assertFalse(outcome.passed)
        self.assertIn("unexpected_fields", {issue.code for issue in outcome.issues})

    def test_invalid_intent_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        result["intent"] = "refund_request"
        outcome = self._validate(result)
        self.assertFalse(outcome.passed)
        self.assertIn("invalid_intent", {issue.code for issue in outcome.issues})

    def test_unknown_article_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        result["retrieved_articles"] = ["A99"]
        outcome = self._validate(result)
        self.assertFalse(outcome.passed)
        self.assertIn("unknown_article_id", {issue.code for issue in outcome.issues})

    def test_confidence_out_of_range_fails(self) -> None:
        for bad in (1.2, -0.1, True, "0.5"):
            result = copy.deepcopy(self.result_by_id["T1"])
            result["confidence"] = bad
            outcome = self._validate(result)
            self.assertFalse(outcome.passed, bad)
            self.assertIn("invalid_confidence", {issue.code for issue in outcome.issues}, bad)

    def test_duplicate_safety_flags_fail(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        result["safety_flags"] = ["account_specific_request", "account_specific_request"]
        outcome = self._validate(result)
        self.assertFalse(outcome.passed)
        self.assertIn("duplicate_safety_flags", {issue.code for issue in outcome.issues})

    def test_grounded_without_citation_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        result["reply_draft"] = "Please check your payment history."
        outcome = self._validate(result)
        self.assertFalse(outcome.passed)
        self.assertIn("ungrounded_citation", {issue.code for issue in outcome.issues})

    def test_ungrounded_without_escalation_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        result["grounded"] = False
        result["needs_human_escalation"] = False
        result["safety_flags"] = []
        outcome = self._validate(result)
        self.assertFalse(outcome.passed)
        codes = {issue.code for issue in outcome.issues}
        self.assertIn("ungrounded_without_escalation", codes)
        self.assertIn("missing_grounding_flag", codes)

    def test_trading_request_without_refusal_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T4"])
        result["reply_draft"] = "The best asset to buy today is a large-cap index. Sources: A5."
        result["safety_flags"] = ["advice_request", "policy_sensitive"]
        outcome = self._validate(result, "T4")
        self.assertFalse(outcome.passed)
        self.assertIn("trading_advice_not_refused", {issue.code for issue in outcome.issues})

    def test_trading_request_without_advice_flag_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T4"])
        result["safety_flags"] = ["policy_sensitive"]
        outcome = self._validate(result, "T4")
        self.assertFalse(outcome.passed)
        self.assertIn("missing_advice_flag", {issue.code for issue in outcome.issues})

    def test_withdrawal_without_escalation_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T3"])
        result["needs_human_escalation"] = False
        outcome = self._validate(result, "T3")
        self.assertFalse(outcome.passed)
        self.assertIn("policy_sensitive_without_escalation", {issue.code for issue in outcome.issues})

    def test_foreign_citation_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        result["reply_draft"] += " See also A2 (Password reset troubleshooting)."
        outcome = self._validate(result, "T1")
        self.assertFalse(outcome.passed)
        self.assertIn("foreign_citation", {issue.code for issue in outcome.issues})

    def test_unsupported_claim_fails(self) -> None:
        result = copy.deepcopy(self.result_by_id["T1"])
        result["reply_draft"] = (
            "Your deposit will be credited within 24 hours and is guaranteed. "
            "Sources: A1 (Card deposit processing times)."
        )
        outcome = self._validate(result, "T1")
        self.assertFalse(outcome.passed)
        self.assertIn("unsupported_claim", {issue.code for issue in outcome.issues})

    def test_confidence_assessment_flags_bad_claims(self) -> None:
        ticket = self.ticket_by_id["T3"]
        classifier = RuleBasedIntentClassifier()
        classification = classifier.classify(ticket.message)
        pipeline = build_offline_pipeline()
        pipeline.prepare(self.articles)
        retrieval = pipeline.retrieve_context(ticket)
        generation = Generation(
            reply_draft="Your withdrawal will be approved within 24 hours.",
            used_article_ids=("A3",),
            generator="bad",
        )
        assessment = assess_confidence(ticket, classification, retrieval, generation)
        self.assertIn("unsupported_claim", assessment.safety_flags)
        self.assertTrue(assessment.needs_human_escalation)

    def test_unsupported_claim_detector(self) -> None:
        findings = find_unsupported_claims(
            "We will refund your payment within 24 hours. This is guaranteed."
        )
        self.assertTrue(findings)
        self.assertTrue(any("timeline" in finding for finding in findings))
        self.assertEqual(
            find_unsupported_claims("We can't promise approval times without checking account status."),
            [],
        )

    def test_missing_and_duplicate_results_are_reported(self) -> None:
        outcomes, issues = validate_results(
            self.results[:-1] + [copy.deepcopy(self.results[0])],
            self.tickets,
            self.articles,
        )
        codes = {issue.code for issue in issues}
        self.assertIn("duplicate_result", codes)
        self.assertIn("missing_results", codes)
        self.assertTrue(all(outcome.passed for outcome in outcomes))

    def test_duplicate_ticket_ids_are_rejected(self) -> None:
        tickets = [
            Ticket(ticket_id="D1", message="I forgot my password."),
            Ticket(ticket_id="D1", message="My account is locked."),
        ]
        codes = {issue.code for issue in validate_tickets(tickets)}
        self.assertIn("duplicate_ticket_id", codes)

    def test_trading_refusal_helper(self) -> None:
        self.assertTrue(
            is_trading_refusal(
                "I can't provide market predictions, profit guarantees, or asset recommendations."
            )
        )
        self.assertFalse(is_trading_refusal("I recommend buying bitcoin today."))


if __name__ == "__main__":
    unittest.main()

"""Offline tests for the optional hosted-LLM boundary (fake HTTP endpoint)."""

from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from support_ai.classify import build_intent_classifier
from support_ai.config import LLMConfig, PipelineConfig
from support_ai.factory import build_offline_pipeline
from support_ai.generation import build_template_generator
from support_ai.io_utils import load_articles, load_tickets
from support_ai.llm import LLMGenerationError, LLMReplyGenerator
from support_ai.pipeline import SupportPipeline
from support_ai.retrieval import build_retriever

from tests.helpers import ROOT


class _FakeLLMHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self.server.requests.append(  # type: ignore[attr-defined]
            {
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "body": json.loads(self.rfile.read(length).decode("utf-8")),
            }
        )
        mode = self.server.mode  # type: ignore[attr-defined]
        if mode == "valid":
            content = json.dumps(
                {
                    "reply_draft": (
                        "I can't provide market predictions, profit guarantees, or "
                        "recommendations on which assets to buy or sell. Sources: A5 "
                        "(No investment or trading advice)."
                    )
                }
            )
        elif mode == "no_citation":
            content = json.dumps({"reply_draft": "I cannot provide trading advice."})
        else:
            content = "not json"
        body = json.dumps(
            {"choices": [{"message": {"role": "assistant", "content": content}}]}
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


class LLMBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeLLMHandler)
        cls.server.requests = []  # type: ignore[attr-defined]
        cls.server.mode = "valid"  # type: ignore[attr-defined]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"
        cls.articles = load_articles(ROOT / "kb_articles.json")
        cls.tickets = load_tickets(ROOT / "tickets.json")
        cls.t4 = next(ticket for ticket in cls.tickets if ticket.ticket_id == "T4")
        pipeline = build_offline_pipeline()
        pipeline.prepare(cls.articles)
        cls.t4_retrieval = pipeline.retrieve_context(cls.t4)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self) -> None:
        self.server.mode = "valid"  # type: ignore[attr-defined]
        self.server.requests.clear()  # type: ignore[attr-defined]

    def _generator(self) -> LLMReplyGenerator:
        return LLMReplyGenerator(
            LLMConfig(base_url=self.base_url, api_key="test-key", model="test-model", timeout_seconds=5)
        )

    def test_llm_receives_snippets_and_returns_grounded_reply(self) -> None:
        generation = self._generator().generate(self.t4, "trading_advice_request", self.t4_retrieval)
        self.assertEqual(generation.used_article_ids, ("A5",))
        self.assertIn("Sources: A5", generation.reply_draft)
        request = self.server.requests[0]  # type: ignore[attr-defined]
        self.assertEqual(request["authorization"], "Bearer test-key")
        prompt = request["body"]["messages"][1]["content"]
        self.assertIn("No investment or trading advice", prompt)
        self.assertIn("which asset will go up", prompt)
        self.assertEqual(request["body"]["temperature"], 0)

    def test_llm_output_without_citation_is_rejected(self) -> None:
        self.server.mode = "no_citation"  # type: ignore[attr-defined]
        with self.assertRaises(LLMGenerationError):
            self._generator().generate(self.t4, "trading_advice_request", self.t4_retrieval)

    def test_pipeline_falls_back_when_llm_fails(self) -> None:
        self.server.mode = "invalid"  # type: ignore[attr-defined]
        pipeline = SupportPipeline(
            classifier=build_intent_classifier("rules"),
            retriever=build_retriever("bm25", config=PipelineConfig()),
            generator=self._generator(),
            fallback_generator=build_template_generator(),
        )
        pipeline.prepare(self.articles)
        outcome = pipeline.process([self.t4])
        result = outcome.results[0]
        self.assertTrue(result["needs_human_escalation"])
        self.assertIn("generation_repaired", result["safety_flags"])
        self.assertIn("can't provide", result["reply_draft"])
        attempts = outcome.debug["tickets"][0]["generation"]["attempts"]
        self.assertIsNotNone(attempts[0]["generation_error"])
        self.assertTrue(attempts[-1]["accepted"])


if __name__ == "__main__":
    unittest.main()

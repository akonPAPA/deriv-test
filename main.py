#!/usr/bin/env python3
"""Run the support-ticket pipeline end to end.

    python main.py

Reads tickets.json + kb_articles.json, writes results.json +
debug_report.json. The default generator is fully offline; set LLM_* variables
and pass --generator llm to use a hosted model, with automatic fallback.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from support_ai.config import (
    DEFAULT_DEBUG_PATH,
    DEFAULT_KB_PATH,
    DEFAULT_RESULTS_PATH,
    DEFAULT_TICKETS_PATH,
    PIPELINE_STAGES,
)
from support_ai.factory import build_pipeline
from support_ai.models import InputDataError
from support_ai.pipeline import PipelineError


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the support-ticket triage pipeline.")
    parser.add_argument("--tickets", type=Path, default=DEFAULT_TICKETS_PATH, help="input tickets JSON")
    parser.add_argument("--kb", type=Path, default=DEFAULT_KB_PATH, help="knowledge-base JSON")
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS_PATH, help="output results JSON")
    parser.add_argument("--debug", type=Path, default=DEFAULT_DEBUG_PATH, help="output debug report JSON")
    parser.add_argument(
        "--generator",
        choices=("auto", "template", "llm"),
        default="auto",
        help="auto uses the LLM only when LLM_* env vars are set; template is fully offline",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    print("Support AI pipeline")
    print("Stages: " + " -> ".join(PIPELINE_STAGES))
    try:
        pipeline, note = build_pipeline(args.generator)
        if note:
            print(f"Note: {note}")
        print(f"Generator: {getattr(pipeline.generator, 'name', type(pipeline.generator).__name__)}")
        print(f"Reading {args.tickets} and {args.kb}")
        outcome = pipeline.run(args.tickets, args.kb, args.results, args.debug)
    except (InputDataError, PipelineError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print()
    print(f"{'ID':<8} {'INTENT':<24} {'CONF':<6} {'ESC':<4} ARTICLES")
    for result in outcome.results:
        articles = ",".join(result["retrieved_articles"])
        escalate = "yes" if result["needs_human_escalation"] else "no"
        print(
            f"{result['ticket_id']:<8} {result['intent']:<24} "
            f"{result['confidence']:<6.3f} {escalate:<4} {articles}"
        )

    summary = outcome.debug["summary"]
    print()
    print(
        f"Processed {summary['tickets_processed']} ticket(s); "
        f"{summary['grounded']} grounded; {summary['needs_human_escalation']} escalated."
    )
    flags = ", ".join(f"{flag}={count}" for flag, count in summary["safety_flags"].items())
    if flags:
        print(f"Safety flags: {flags}")
    print(f"Wrote {args.results} and {args.debug}")
    print("Validate with: python validate.py")
    return 0


def _run() -> int:
    return main()


if __name__ == "__main__":
    sys.exit(_run())

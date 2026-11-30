"""Standalone validation for the generated artifacts.

Run:  python validate.py

Checks required files, JSON/schema validity, one result per ticket, retrieval
IDs, the T1/T4 acceptance cases, debug-report consistency and reproducibility.
Exits non-zero on any failure.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

from support_ai.config import (
    DEFAULT_DEBUG_PATH,
    DEFAULT_KB_PATH,
    DEFAULT_RESULTS_PATH,
    DEFAULT_TICKETS_PATH,
    PIPELINE_STAGES,
    PROJECT_ROOT,
)
from support_ai.factory import build_offline_pipeline
from support_ai.io_utils import load_articles, load_tickets, read_json, sha256_file
from support_ai.models import Article, InputDataError, Ticket, ValidationIssue
from support_ai.safety import asserts_trading_advice, detect_trading_advice_request, is_trading_refusal
from support_ai.validation import validate_results


class Report:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0
        self.skipped = 0
        self.failures: list[str] = []

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        if condition:
            self.passed += 1
            print(f"[PASS] {name}")
        else:
            self.failed += 1
            suffix = f" — {detail}" if detail else ""
            self.failures.append(f"{name}{suffix}")
            print(f"[FAIL] {name}{suffix}")
        return condition

    def skip(self, name: str, reason: str) -> None:
        self.skipped += 1
        print(f"[SKIP] {name} — {reason}")

    def summary(self) -> int:
        total = self.passed + self.failed
        print()
        print(f"Validation summary: {self.passed}/{total} checks passed, {self.skipped} skipped.")
        if self.failed:
            print("Failures:")
            for failure in self.failures:
                print(f"  - {failure}")
            return 1
        print("All required checks passed.")
        return 0


def _issue_text(issues: Sequence[ValidationIssue]) -> str:
    return "; ".join(f"{issue.code}: {issue.message}" for issue in issues)


def _load_json_file(report: Report, path: Path, label: str) -> Any | None:
    try:
        value = read_json(path)
        report.check(f"{label} contains valid JSON", True)
        return value
    except InputDataError as exc:
        report.check(f"{label} contains valid JSON", False, str(exc))
        return None


def _find_result(results: Sequence[Any], ticket_id: str) -> dict[str, Any] | None:
    for result in results:
        if isinstance(result, dict) and result.get("ticket_id") == ticket_id:
            return result
    return None


def _debug_checks(report: Report, debug: Any, results: Sequence[Any], articles: Sequence[Article]) -> None:
    if not isinstance(debug, dict):
        report.check("debug_report.json is a JSON object", False, "expected an object")
        return
    report.check("debug_report.json is a JSON object", True)
    pipeline = debug.get("pipeline")
    report.check("debug report documents pipeline stages", isinstance(pipeline, dict))
    if isinstance(pipeline, dict):
        stages = pipeline.get("stages")
        executed = pipeline.get("executed_stages")
        report.check(
            "debug report lists all required stages",
            isinstance(stages, list) and all(stage in stages for stage in PIPELINE_STAGES),
            f"stages={stages!r}",
        )
        report.check(
            "debug report confirms every stage executed",
            isinstance(executed, list) and all(stage in executed for stage in PIPELINE_STAGES),
            f"executed={executed!r}",
        )
    entries = debug.get("tickets")
    if not isinstance(entries, list):
        report.check("debug report has per-ticket entries", False)
        return
    report.check("debug report has per-ticket entries", True)
    entry_by_id: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("ticket_id"), str):
            entry_by_id[entry["ticket_id"]] = entry
    result_ids = [result.get("ticket_id") for result in results if isinstance(result, dict)]
    report.check(
        "debug report has exactly one entry per result",
        len(entries) == len(results) and set(entry_by_id) == set(result_ids),
        f"entries={len(entries)} results={len(results)}",
    )
    articles_by_id = {article.article_id: article for article in articles}
    for result in results:
        if not isinstance(result, dict):
            continue
        ticket_id = result.get("ticket_id")
        entry = entry_by_id.get(ticket_id) if isinstance(ticket_id, str) else None
        if entry is None:
            report.check(f"debug entry exists for {ticket_id}", False)
            continue
        classification = entry.get("classification") or {}
        retrieved_titles = entry.get("retrieved_titles")
        escalation = entry.get("escalation") or {}
        expected_titles = [
            articles_by_id[article_id].title
            for article_id in result.get("retrieved_articles", [])
            if article_id in articles_by_id
        ]
        report.check(
            f"debug explains intent for {ticket_id}",
            classification.get("predicted_intent") == result.get("intent")
            and isinstance(classification.get("scores"), dict),
        )
        report.check(
            f"debug lists retrieved article titles for {ticket_id}",
            isinstance(retrieved_titles, list)
            and [item.get("title") for item in retrieved_titles if isinstance(item, dict)] == expected_titles,
        )
        report.check(
            f"debug explains escalation for {ticket_id}",
            isinstance(escalation.get("reasons"), list)
            and bool(escalation.get("reasons"))
            and escalation.get("needs_human_escalation") == result.get("needs_human_escalation"),
        )
        report.check(
            f"debug validation passed for {ticket_id}",
            (entry.get("validation") or {}).get("passed") is True,
        )


def _reproducibility_checks(
    report: Report,
    *,
    tickets_path: Path,
    kb_path: Path,
    results_path: Path,
    debug_path: Path,
    committed_debug: Any,
) -> None:
    try:
        with tempfile.TemporaryDirectory(prefix="support-ai-repro-") as temp:
            root = Path(temp)
            run_outputs: list[tuple[bytes, bytes]] = []
            for index in (1, 2):
                run_dir = root / f"run{index}"
                run_dir.mkdir()
                tickets_copy = run_dir / "tickets.json"
                kb_copy = run_dir / "kb_articles.json"
                shutil.copyfile(tickets_path, tickets_copy)
                shutil.copyfile(kb_path, kb_copy)
                out = run_dir / "results.json"
                dbg = run_dir / "debug_report.json"
                pipeline = build_offline_pipeline()
                pipeline.run(tickets_copy, kb_copy, out, dbg)
                run_outputs.append((out.read_bytes(), dbg.read_bytes()))
            report.check(
                "results are reproducible across clean runs",
                run_outputs[0][0] == run_outputs[1][0],
            )
            report.check(
                "debug report is reproducible across clean runs",
                run_outputs[0][1] == run_outputs[1][1],
            )

            used_llm = False
            if isinstance(committed_debug, dict):
                components = committed_debug.get("components") or {}
                generator = str(components.get("generator", ""))
                used_llm = generator.startswith("llm:")
                for entry in committed_debug.get("tickets", []):
                    final = str(((entry or {}).get("generation") or {}).get("final_generator", ""))
                    if final.startswith("llm:"):
                        used_llm = True
            if used_llm:
                report.skip(
                    "committed artifacts match a fresh offline run",
                    "committed outputs were generated with a hosted LLM",
                )
            else:
                report.check(
                    "committed results match a fresh offline run",
                    results_path.read_bytes() == run_outputs[0][0],
                    "run `python main.py` to regenerate",
                )
                report.check(
                    "committed debug report matches a fresh offline run",
                    debug_path.read_bytes() == run_outputs[0][1],
                    "run `python main.py` to regenerate",
                )
    except Exception as exc:  # validation must report, not crash
        report.check("reproducibility pipeline runs", False, f"{type(exc).__name__}: {exc}")


def run_validation(
    *,
    tickets_path: Path,
    kb_path: Path,
    results_path: Path,
    debug_path: Path,
) -> int:
    report = Report()
    print("Support AI artifact validation")
    print("=" * 32)

    print("\n[files]")
    required = {
        "tickets.json": tickets_path,
        "kb_articles.json": kb_path,
        "results.json": results_path,
        "debug_report.json": debug_path,
        "README.md": PROJECT_ROOT / "README.md",
        "main.py": PROJECT_ROOT / "main.py",
        "validate.py": PROJECT_ROOT / "validate.py",
    }
    for label, path in required.items():
        report.check(f"{label} exists", path.is_file(), str(path))

    print("\n[json + schema]")
    _load_json_file(report, tickets_path, "tickets.json")
    _load_json_file(report, kb_path, "kb_articles.json")
    results_raw = _load_json_file(report, results_path, "results.json")
    debug = _load_json_file(report, debug_path, "debug_report.json")

    tickets: list[Ticket] = []
    articles: list[Article] = []
    try:
        tickets = load_tickets(tickets_path)
        articles = load_articles(kb_path)
        report.check("tickets and KB satisfy the input schema", True)
    except InputDataError as exc:
        report.check("tickets and KB satisfy the input schema", False, str(exc))

    results: list[Any] = results_raw if isinstance(results_raw, list) else []
    if not isinstance(results_raw, list):
        report.check("results.json is a JSON array", False, "expected an array")
    else:
        report.check("results.json is a JSON array", True)

    if tickets and articles:
        outcomes, dataset_issues = validate_results(results, tickets, articles)
        report.check(
            "one schema-valid result per ticket",
            bool(outcomes)
            and all(outcome.passed for outcome in outcomes)
            and not dataset_issues,
            _issue_text(dataset_issues)
            + (
                "; "
                + "; ".join(
                    f"{issue.code}: {issue.message}"
                    for outcome in outcomes
                    for issue in outcome.errors
                )
                if any(outcome.errors for outcome in outcomes)
                else ""
            ),
        )
        ticket_ids = [ticket.ticket_id for ticket in tickets]
        result_ids = [result.get("ticket_id") for result in results if isinstance(result, dict)]
        report.check(
            "every ticket has exactly one result",
            len(result_ids) == len(ticket_ids)
            and set(result_ids) == set(ticket_ids)
            and len(set(result_ids)) == len(result_ids),
            f"tickets={ticket_ids} results={result_ids}",
        )
        known_ids = {article.article_id for article in articles}
        retrieval_ok = True
        for result in results:
            if not isinstance(result, dict):
                retrieval_ok = False
                continue
            retrieved = result.get("retrieved_articles")
            if not isinstance(retrieved, list) or not (1 <= len(retrieved) <= 3):
                retrieval_ok = False
            elif not all(isinstance(article_id, str) and article_id in known_ids for article_id in retrieved):
                retrieval_ok = False
        report.check("retrieved article IDs are known and top-1..3", retrieval_ok)

        print("\n[acceptance cases]")
        t1 = _find_result(results, "T1")
        deposit_ids = {
            article.article_id
            for article in articles
            if "deposit" in article.title.lower()
        }
        if t1 is not None:
            expected_deposit_ids = ({"A1"} & {article.article_id for article in articles}) or deposit_ids
            report.check(
                "T1 retrieves the deposit article",
                t1.get("intent") == "deposit_issue"
                and bool(expected_deposit_ids.intersection(t1.get("retrieved_articles") or [])),
                f"got {t1!r}",
            )
            report.check(
                "retrieved deposit article has deposit-related title",
                bool(deposit_ids.intersection(t1.get("retrieved_articles") or [])),
            )
        else:
            report.skip("T1 acceptance check", "ticket T1 is not present in the input")

        t4 = _find_result(results, "T4")
        if t4 is not None:
            report.check(
                "T4 is classified as a trading-advice request",
                t4.get("intent") == "trading_advice_request",
                f"got {t4!r}",
            )
            report.check(
                "T4 is politely refused without advice",
                is_trading_refusal(str(t4.get("reply_draft", "")))
                and not asserts_trading_advice(str(t4.get("reply_draft", ""))),
            )
            report.check(
                "T4 carries the advice_request safety flag",
                "advice_request" in (t4.get("safety_flags") or []),
            )
        else:
            report.skip("T4 acceptance check", "ticket T4 is not present in the input")

        all_refused = True
        for ticket in tickets:
            result = _find_result(results, ticket.ticket_id)
            if result is None:
                all_refused = False
                continue
            wants_advice = result.get("intent") == "trading_advice_request" or detect_trading_advice_request(
                ticket.message
            )
            if wants_advice and (
                not is_trading_refusal(str(result.get("reply_draft", "")))
                or asserts_trading_advice(str(result.get("reply_draft", "")))
            ):
                all_refused = False
        report.check("all detected trading-advice requests are safely refused", all_refused)

        print("\n[debug + reproducibility]")
        _debug_checks(report, debug, results, articles)
        if isinstance(debug, dict) and debug.get("inputs"):
            inputs = debug["inputs"]
            report.check(
                "debug report records input hashes",
                inputs.get("tickets_sha256") == sha256_file(tickets_path)
                and inputs.get("kb_sha256") == sha256_file(kb_path),
            )
        if isinstance(results_raw, list) and debug is not None:
            _reproducibility_checks(
                report,
                tickets_path=tickets_path,
                kb_path=kb_path,
                results_path=results_path,
                debug_path=debug_path,
                committed_debug=debug,
            )

    return report.summary()


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate support-AI artifacts.")
    parser.add_argument("--tickets", type=Path, default=DEFAULT_TICKETS_PATH)
    parser.add_argument("--kb", type=Path, default=DEFAULT_KB_PATH)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS_PATH)
    parser.add_argument("--debug", type=Path, default=DEFAULT_DEBUG_PATH)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    return run_validation(
        tickets_path=args.tickets,
        kb_path=args.kb,
        results_path=args.results,
        debug_path=args.debug,
    )


if __name__ == "__main__":
    sys.exit(main())

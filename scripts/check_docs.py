#!/usr/bin/env python3
"""Validate the documentation set without network access.

Checks:
* required docs and ADRs exist and are indexed;
* ADR metadata and standard sections are present;
* markdown links and anchors resolve to real files/headings;
* the requirements traceability matrix contains every canonical requirement ID;
* the test report contains the evidence sections expected by the documentation process.

Exit code 0 = pass, 1 = one or more problems.
"""

from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
ADR_DIR = DOCS / "adr"

REQUIRED_DOCS = {
    "docs/README.md": "documentation hub",
    "docs/ARCHITECTURE.md": "architecture rationale",
    "docs/REQUIREMENTS_TRACEABILITY.md": "requirements matrix",
    "docs/TEST_REPORT.md": "test evidence",
    "docs/SECURITY_AUTH.md": "security/auth",
    "docs/DEVELOPMENT.md": "developer guide",
    "docs/OPERATIONS.md": "operations runbook",
    "docs/adr/README.md": "ADR index",
    "CONTRIBUTING.md": "contribution process",
    "CHANGELOG.md": "change log",
}

REQUIRED_REQUIREMENT_IDS = (
    [f"MUST-{number}" for number in range(1, 7)]
    + [f"SHOULD-{number}" for number in range(7, 10)]
    + ["STRETCH-10", "STRETCH-11"]
    + [f"ART-{number}" for number in range(1, 7)]
    + [f"VAL-{number}" for number in range(1, 8)]
    + [f"CON-{number}" for number in range(1, 6)]
    + ["KEY-1", "DOC-1", "DOC-2"]
)

ADR_REQUIRED_SECTIONS = (
    "## Context",
    "## Decision",
    "## Alternatives considered",
    "## Consequences",
    "## Verification",
)
VALID_ADR_STATUS = re.compile(
    r"^-\s+Status:\s+(Proposed|Accepted|Superseded by ADR-\d{4}|Deprecated)\s*$",
    re.MULTILINE,
)
ADR_HEADING = re.compile(r"^# ADR-(\d{4}): .+$", re.MULTILINE)
ADR_DATE = re.compile(r"^-\s+Date:\s+\d{4}-\d{2}-\d{2}\s*$", re.MULTILINE)
LINK_RE = re.compile(r"(?<!\!)\[[^\]]+\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`]*`")


def markdown_files() -> list[Path]:
    files = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", ROOT / "CHANGELOG.md"]
    files.extend(sorted(DOCS.rglob("*.md")))
    return [path for path in files if path.is_file()]


def slugify(heading: str) -> str:
    text = heading.strip().lower()
    text = re.sub(r"<[^>]+>", "", text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"\s+", "-", text.strip())
    return re.sub(r"-+", "-", text).strip("-")


def heading_slugs(path: Path) -> set[str]:
    slugs: set[str] = set()
    counts: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("#"):
            continue
        level, _, title = line.partition(" ")
        if not level.strip("#") == "" or not title:
            continue
        base = slugify(title)
        count = counts.get(base, 0)
        counts[base] = count + 1
        slugs.add(base if count == 0 else f"{base}-{count}")
    return slugs


def check_required_files() -> list[str]:
    problems: list[str] = []
    for relative, label in REQUIRED_DOCS.items():
        path = ROOT / relative
        if not path.is_file():
            problems.append(f"missing {label}: {relative}")
    return problems


def check_adrs() -> list[str]:
    problems: list[str] = []
    adrs = sorted(ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md"))
    if not adrs:
        return ["no ADR files found"]
    index_path = ADR_DIR / "README.md"
    index = index_path.read_text(encoding="utf-8") if index_path.is_file() else ""
    for path in adrs:
        text = path.read_text(encoding="utf-8")
        if not ADR_HEADING.search(text):
            problems.append(f"{path.relative_to(ROOT)}: missing '# ADR-NNNN: Title' heading")
        if not VALID_ADR_STATUS.search(text):
            problems.append(f"{path.relative_to(ROOT)}: missing/invalid Status metadata")
        if not ADR_DATE.search(text):
            problems.append(f"{path.relative_to(ROOT)}: missing Date metadata")
        for section in ADR_REQUIRED_SECTIONS:
            if section not in text:
                problems.append(f"{path.relative_to(ROOT)}: missing section {section}")
        if path.name not in index:
            problems.append(f"{path.relative_to(ROOT)}: not listed in adr/README.md")
    return problems


def check_links() -> list[str]:
    problems: list[str] = []
    for path in markdown_files():
        raw = path.read_text(encoding="utf-8")
        text = INLINE_CODE_RE.sub("", FENCE_RE.sub("", raw))
        for target in LINK_RE.findall(text):
            if target.startswith(("http://", "https://", "mailto:", "tel:")):
                continue
            if target.startswith("#"):
                target_path = path
                anchor = target[1:]
            else:
                file_part, _, anchor = target.partition("#")
                target_path = (path.parent / file_part).resolve()
                if not target_path.exists():
                    problems.append(f"{path.relative_to(ROOT)}: broken link target {target}")
                    continue
                if target_path.is_dir():
                    target_path = target_path / "README.md"
                if not target_path.exists():
                    problems.append(f"{path.relative_to(ROOT)}: link directory has no README {target}")
                    continue
                if target_path.suffix.lower() != ".md":
                    continue
            if anchor and anchor not in heading_slugs(target_path):
                problems.append(
                    f"{path.relative_to(ROOT)}: missing anchor '#{anchor}' in {target_path.relative_to(ROOT)}"
                )
    return problems


def check_requirements_matrix() -> list[str]:
    path = DOCS / "REQUIREMENTS_TRACEABILITY.md"
    if not path.is_file():
        return ["requirements traceability document is missing"]
    text = path.read_text(encoding="utf-8")
    missing = [requirement for requirement in REQUIRED_REQUIREMENT_IDS if requirement not in text]
    problems = [f"traceability matrix missing IDs: {', '.join(missing)}"] if missing else []
    for heading in ("## Status legend", "## Summary", "## Deviations and gaps"):
        if heading not in text:
            problems.append(f"traceability matrix missing section {heading}")
    return problems


def check_test_report() -> list[str]:
    path = DOCS / "TEST_REPORT.md"
    if not path.is_file():
        return ["test report is missing"]
    text = path.read_text(encoding="utf-8")
    required = (
        "## Environment",
        "## Commands",
        "## Automated test results",
        "## Validation script results",
        "## Documentation checks",
        "## Live Keycloak smoke test",
        "## Requirement coverage evidence",
        "## Not run / limitations",
        "## Reproduction",
    )
    return [f"test report missing section: {heading}" for heading in required if heading not in text]


def check_docs_index() -> list[str]:
    path = DOCS / "README.md"
    if not path.is_file():
        return ["docs/README.md is missing"]
    text = path.read_text(encoding="utf-8")
    expected = (
        "ARCHITECTURE.md",
        "REQUIREMENTS_TRACEABILITY.md",
        "TEST_REPORT.md",
        "SECURITY_AUTH.md",
        "DEVELOPMENT.md",
        "OPERATIONS.md",
        "adr/README.md",
        "../CONTRIBUTING.md",
        "../CHANGELOG.md",
    )
    return [f"docs hub does not link {name}" for name in expected if name not in text]


def run_checks() -> list[str]:
    problems: list[str] = []
    problems.extend(check_required_files())
    problems.extend(check_adrs())
    problems.extend(check_links())
    problems.extend(check_requirements_matrix())
    problems.extend(check_test_report())
    problems.extend(check_docs_index())
    return problems


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate repository documentation.")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)
    problems = run_checks()
    if problems:
        print(f"Documentation check failed ({len(problems)} problem(s)):")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    if not args.quiet:
        print(
            "Documentation check passed: required docs, "
            f"{len(list(ADR_DIR.glob('[0-9][0-9][0-9][0-9]-*.md')))} ADRs, "
            "links/anchors, requirement IDs and test-report sections are valid."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Documentation-as-code tests: structure, links, requirements IDs and evidence."""

from __future__ import annotations

import unittest

from scripts import check_docs


class DocumentationTests(unittest.TestCase):
    def test_documentation_check_passes(self) -> None:
        problems = check_docs.run_checks()
        self.assertEqual(problems, [], "\n".join(problems))

    def test_required_document_set_exists(self) -> None:
        problems = check_docs.check_required_files()
        self.assertEqual(problems, [])

    def test_adr_indexes_and_structure(self) -> None:
        problems = check_docs.check_adrs()
        self.assertEqual(problems, [])
        adr_files = sorted(check_docs.ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md"))
        self.assertGreaterEqual(len(adr_files), 8)

    def test_markdown_links_and_anchors_resolve(self) -> None:
        problems = check_docs.check_links()
        self.assertEqual(problems, [], "\n".join(problems))

    def test_requirements_matrix_contains_all_ids(self) -> None:
        problems = check_docs.check_requirements_matrix()
        self.assertEqual(problems, [])

    def test_test_report_contains_evidence_sections(self) -> None:
        problems = check_docs.check_test_report()
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()

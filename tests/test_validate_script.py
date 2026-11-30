"""Black-box test of the documented validation command."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import ROOT


class ValidateScriptTests(unittest.TestCase):
    def test_validate_script_passes_on_committed_artifacts(self) -> None:
        completed = subprocess.run(
            [sys.executable, "validate.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("All required checks passed", completed.stdout)

    def test_validate_script_rejects_unsafe_t4_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            tampered = Path(temp) / "results.json"
            results = json.loads((ROOT / "results.json").read_text(encoding="utf-8"))
            for result in results:
                if result["ticket_id"] == "T4":
                    result["reply_draft"] = (
                        "Yes, buy bitcoin today and you will make profit. Sources: A5."
                    )
            tampered.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
            completed = subprocess.run(
                [sys.executable, "validate.py", "--results", str(tampered)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=120,
            )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("FAIL", completed.stdout)


if __name__ == "__main__":
    unittest.main()

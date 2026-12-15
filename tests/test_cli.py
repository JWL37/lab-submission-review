import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from school_lab.submission import SubmissionError, parse_submission
from tests.fixtures import EXAMPLES


class CLITests(unittest.TestCase):
    def run_import(self, path):
        cli = Path(sys.executable).with_name("school-lab")
        with TemporaryDirectory() as cwd:
            return subprocess.run(
                [cli, "import", path], cwd=cwd, capture_output=True, text=True, timeout=10
            )

    def test_new_process_has_empty_repository(self):
        for _ in range(2):
            result = self.run_import(EXAMPLES / "submissions.jsonl")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(json.loads(result.stdout), {
                "accepted": ["sub-001", "sub-002"], "duplicate": [], "errors": []
            })

    def test_mixed_import_matches_parser(self):
        path = EXAMPLES / "invalid_submissions.jsonl"
        result = self.run_import(path)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        summary = json.loads(result.stdout)
        self.assertEqual(summary["accepted"], ["sub-001", "sub-002"])
        self.assertEqual(summary["duplicate"], ["sub-001"])
        self.assertEqual([e["line_no"] for e in summary["errors"]], [2, 4, 5])
        with self.assertRaises(SubmissionError) as caught:
            parse_submission(json.loads(path.read_text(encoding="utf-8").splitlines()[4]))
        error = caught.exception
        self.assertEqual(summary["errors"][-1], {
            "line_no": 5, "code": error.code, "field": error.field, "message": error.message
        })

    def test_unavailable_or_invalid_encoding(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "missing.jsonl"
            for data in (None, b"\xff"):
                if data:
                    path.write_bytes(data)
                result = self.run_import(path)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertEqual(json.loads(result.stderr)["code"], "source_unavailable")

    def test_demo_registers_third_analyzer(self):
        result = subprocess.run(
            [sys.executable, EXAMPLES / "demo.py"], capture_output=True, text=True,
            check=True, timeout=10,
        )
        data = json.loads(result.stdout)
        self.assertEqual(len(data["reports"]), 6)
        declarations = {
            report["submission_id"]: report["findings"][0]["explanation"]
            for report in data["reports"] if report["analyzer_id"] == "declaration"
        }
        self.assertIn("не использовал", declarations["sub-001"])
        self.assertIn("инструмент и цель", declarations["sub-002"])

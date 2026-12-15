import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from tests.fixtures import EXAMPLES


class JobCLITests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cwd = Path(folder.name)

    def cli(self, *args, code=0):
        binary = Path(sys.executable).with_name("school-lab")
        result = subprocess.run([binary, *args], cwd=self.cwd, capture_output=True,
                                text=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def test_batch(self):
        args = ["analyze", "--submissions", EXAMPLES / "submissions.jsonl",
                "--assignments", EXAMPLES / "assignments.json", "--batch"]
        path = EXAMPLES / "lab3/jobs.jsonl"
        result = self.cli(*args, path)
        self.assertEqual([j["line_no"] for j in result["jobs"]], [1, 2, 3, 4])
        self.assertTrue(all(j["status"] == "succeeded" for j in result["jobs"]))
        mixed = self.cwd / "mixed.jsonl"
        mixed.write_text('{\n{}\n{"submission_id":"missing","analyzer_id":"length"}\n'
                         + path.read_text(), encoding="utf-8")
        result = self.cli(*args, mixed, code=1)
        self.assertEqual([j["line_no"] for j in result["jobs"]], [4, 5, 6, 7])
        self.assertEqual([e["code"] for e in result["errors"]],
                         ["invalid_json", "invalid_request", "submission_not_found"])

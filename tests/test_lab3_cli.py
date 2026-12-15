from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from school_lab.reports import AnalysisContext, load_assignments
from school_lab.sqlite_store import SQLiteJobs
from tests.fixtures import EXAMPLES


class JobCLITests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cwd = Path(folder.name)
        self.db = self.cwd / "история #1.sqlite3"
        self.config = EXAMPLES / "assignments.json"
        self.submit = ["submit", EXAMPLES / "submissions.jsonl", "--db", self.db]
        self.analyze = ["analyze", "sub-001", "--analyzer", "length", "--db", self.db,
                        "--key", "single", "--assignments"]

    def cli(self, *args, code=0, diagnostic=False):
        binary = Path(sys.executable).with_name("school-lab")
        result = subprocess.run([binary, *args], cwd=self.cwd, capture_output=True,
                                text=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        if diagnostic:
            self.assertFalse(result.stdout)
            return json.loads(result.stderr)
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

    def test_persistent_session(self):
        accepted = self.cli(*self.submit)["accepted"]
        self.assertEqual(self.cli(*self.submit)["duplicate"], accepted)
        self.assertEqual(self.cli("import", EXAMPLES / "submissions.jsonl")["accepted"], accepted)
        attempt = self.cli(*self.analyze, self.config)
        self.assertEqual(attempt["status"], "succeeded")
        key = attempt["job_id"]
        self.assertEqual(self.cli(*self.analyze, self.config), attempt)
        self.assertEqual(self.cli("status", key, "--db", self.db), attempt)
        report = self.cli("report", key, "--db", self.db)
        self.assertEqual(report["submission_hash"], attempt["submission_hash"])
        changed = self.cwd / "changed.json"
        rows = json.loads(self.config.read_text())
        rows[0]["allowed_template"] = "print(42)"
        changed.write_text(json.dumps(rows))
        self.assertEqual(self.cli(*self.analyze, changed, code=1)["code"], "conflict")
        self.assertEqual(self.cli("report", key, "--db", self.db), report)
        args = ["analyze", "--batch", EXAMPLES / "lab3/requests.jsonl",
                "--assignments", self.config, "--db", self.db]
        batch = self.cli(*args)
        self.assertEqual([j["attempt_no"] for j in batch["jobs"]], [2, 1])
        self.assertEqual(self.cli(*args), batch)

    def test_existing_owner_and_interrupted(self):
        self.cli(*self.submit)
        config = AnalysisContext(load_assignments(self.config)["sum"])
        with closing(SQLiteJobs(self.db)) as store, store.executor_lock() as owner:
            self.assertTrue(owner)
            job = store.create(store.get("sub-001"), "length", config.config_hash, "single")
            store.update(job.job_id, "running")
            running = store.job(job.job_id)
            self.assertEqual(self.cli(*self.analyze, self.config)["status"], "running")
            other = ["analyze", "sub-002", "--db", self.db, "--analyzer", "length",
                     "--assignments", self.config, "--key"]
            self.assertEqual(self.cli(*other, "single", code=1)["code"], "conflict")
            self.assertEqual(self.cli(*other, "new", code=1)["code"], "executor_busy")
            self.assertIsNone(store.find("new"))
            self.assertEqual(self.cli("status", job.job_id, "--db", self.db)["status"], "running")
            for key, error in ((job.job_id, "report_unavailable"), ("absent", "job_not_found")):
                reason = self.cli("report", key, "--db", self.db, code=1, diagnostic=True)
                self.assertEqual(reason["code"], error)
            self.assertEqual(store.job(job.job_id), running)
        old = self.cli(*self.analyze, self.config, code=1)
        self.assertEqual((old["status"], old["error_code"]), ("failed", "interrupted"))
        self.assertEqual(old["job_id"], job.job_id)

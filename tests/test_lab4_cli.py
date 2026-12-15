from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from school_lab.reports import AnalysisContext, load_assignments
from school_lab.sqlite_store import SQLiteJobs
from tests.fixtures import EXAMPLES, FIRST, SECOND


class Lab4CLI(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cwd = Path(temp.name)
        self.db = self.cwd / "runs.db"
        self.log = self.cwd / "events.jsonl"
        self.marker = self.cwd / "calls"
        self.batch = self.cwd / "batch.jsonl"
        self.config = EXAMPLES / "assignments.json"
        self.input = self.cwd / "input.jsonl"
        self.input.write_text(json.dumps(FIRST | {"code": "CODE_SECRET", "text": "TEXT_SECRET"}) +
                              "\n" + json.dumps(SECOND | {"ai_declaration": SECOND["ai_declaration"] |
                                                          {"tool": "TOOL_SECRET"}}))
        self.run_cli("submit", self.input)
        self.args = ["analyze", "--batch", self.batch, "--assignments", self.config, "--log-file", self.log]
        self.write_rows(("length", "k"))

    def write_rows(self, *rows):
        self.batch.write_text("".join(json.dumps(dict(submission_id=FIRST["submission_id"],
                                                     analyzer_id=a, idempotency_key=k)) + "\n"
                                      for a, k in rows))

    def run_cli(self, *args, code=0, crash=None, plugins=False):
        cmd = [Path(sys.executable).with_name("school-lab")]
        if crash:
            cmd = [sys.executable, EXAMPLES / "lab4/crash.py", crash, self.marker]
        elif plugins:
            cmd = [sys.executable, EXAMPLES / "lab4/analyze.py"]
        result = subprocess.run([*cmd, *map(str, args), "--db", self.db], cwd=self.cwd, capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        if code in (71, 72):
            self.assertFalse(result.stdout)
            return
        if code == 2:
            self.assertFalse(result.stdout)
            return result.stderr
        return json.loads(result.stdout or result.stderr)

    def test_limits_and_log(self):
        self.assertEqual(self.run_cli("diagnostics")["attempts"], 0)
        self.write_rows(("flaky", "KEY_SECRET"), ("length", "next"))
        for bad in ("0", "-2", "1.5"):
            self.run_cli(*self.args, "--max-attempts", bad, code=2)
        self.assertEqual(self.run_cli("diagnostics")["attempts"], 0)
        result = self.run_cli(*self.args, "--max-attempts", 3, plugins=True)
        first = result["jobs"][0]
        self.assertEqual([j["status"] for j in first["attempts"]], ["failed", "failed", "succeeded"])
        self.assertEqual(self.run_cli("report", first["job_id"])["report_id"], first["report_id"])
        old = self.run_cli(*self.args, code=1)["jobs"][0]
        self.assertEqual((old["job_id"], old["status"]), (first["root_job_id"], "failed"))
        self.write_rows(("offline", "other"))
        self.batch.write_text(self.batch.read_text().replace("sub-001", "sub-002"))
        self.run_cli(*self.args, plugins=True, code=1)
        contents = self.log.read_text()
        self.assertNotIn("_SECRET", contents)
        fields = {"timestamp", "event", "job_id", "correlation_id", "attempt_no", "status",
                  "analyzer_version", "duration_ms", "error_code"}
        events = [json.loads(line) for line in contents.splitlines()]
        self.assertTrue(all(fields <= row.keys() and row["analyzer_version"] for row in events))
        self.assertEqual(sum(row["event"] == "retry_scheduled" for row in events), 2)
        self.log.unlink()
        summary = self.run_cli("diagnostics")
        self.assertEqual(summary["statuses"], {"succeeded": 2, "failed": 1})
        self.assertEqual(summary["errors"], {"dependency_unavailable": 3})
        self.assertEqual((summary["attempts"], summary["retries"], summary["logical_jobs"]), (5, 2, 3))
        self.assertEqual(summary["unknown_durations"], 0)
        self.assertGreater(summary["duration_ms"], 0)

    def test_before(self):
        self.run_cli(*self.args, "--max-attempts", 3, crash="before", code=71)
        with closing(SQLiteJobs(self.db, readonly=True)) as store:
            self.assertEqual(store.find("k").status, "running")
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM analysis_reports").fetchone()[0], 0)
        args = [*self.args, "--resume"]
        result = self.run_cli(*args, crash="normal")
        self.assertEqual(self.run_cli(*args, crash="normal"), result)
        chain = result["jobs"][0]
        self.assertEqual(chain["attempts"][0]["error_code"], "interrupted")
        self.assertEqual(len(chain["attempts"]), 2)
        self.assertEqual(len(self.marker.read_text().splitlines()), 2)
        self.assertIn('"event": "interrupted"', self.log.read_text())
        self.assertEqual(self.run_cli("diagnostics")["unknown_durations"], 1)

    def test_after(self):
        self.run_cli(*self.args, "--max-attempts", 3, crash="after", code=72)
        job = self.run_cli(*self.args, crash="normal")["jobs"][0]
        saved = self.run_cli("report", job["job_id"])
        resumed = self.run_cli(*self.args, "--resume", crash="normal")["jobs"][0]
        self.assertEqual(self.marker.read_text().splitlines(), [saved["report_id"]])
        self.assertEqual(saved, self.run_cli("report", resumed["job_id"]))
        self.assertEqual(len(resumed["attempts"]), 1)
        self.assertEqual(self.run_cli("decisions", saved["report_id"]), [])

    def test_exhausted(self):
        self.run_cli(*self.args, "--max-attempts", 2, crash="before", code=71)
        self.run_cli(*self.args, "--resume", crash="before", code=71)
        result = self.run_cli(*self.args, "--resume", "--max-attempts", 10, code=1)
        self.assertEqual([a["error_code"] for a in result["jobs"][0]["attempts"]], ["interrupted"] * 2)
        self.write_rows(("length", "single"))
        self.run_cli(*self.args, crash="before", code=71)
        row = self.run_cli(*self.args, "--resume", code=1)["jobs"][0]
        self.assertEqual((row["max_attempts"], len(row["attempts"])), (1, 1))

    def test_mixed_resume(self):
        context = AnalysisContext(load_assignments(self.config)["sum"])
        with closing(SQLiteJobs(self.db)) as store, store.executor_lock():
            item = store.get(FIRST["submission_id"])
            keys = ["queued", "cancelled", "timeout", "analysis_error", "dependency_unavailable", "changed"]
            for key in keys:
                job = store.create(item, "length", context.config_hash, key, limit=2,
                                   version="old" if key == "changed" else "1.0")
                if key != "queued":
                    store.update(job.job_id, "running")
                    status = {"cancelled": "cancelled", "timeout": "timed_out"}.get(key, "failed")
                    store.update(job.job_id, status, "dependency_unavailable" if key == "changed" else key)
            self.assertEqual(self.run_cli("diagnostics")["statuses"]["queued"], 1)
            self.assertEqual(self.run_cli(*self.args, "--resume", code=1)["code"], "executor_busy")
        rows = [("length", key) for key in (*keys, "unread", "queued")]
        self.write_rows(*rows, ("template", "queued"))
        result = self.run_cli(*self.args, "--resume", code=1)
        self.assertEqual([e["code"] for e in result["errors"]], ["conflict", "conflict"])
        self.assertEqual([len(j["attempts"]) for j in result["jobs"]], [2, 1, 1, 1, 2, 1, 2])
        self.assertEqual(result["jobs"][0]["job_id"], result["jobs"][-1]["job_id"])
        before = self.run_cli("diagnostics")
        self.write_rows(*reversed(rows))
        self.run_cli(*self.args, "--resume", code=1)
        self.assertEqual(self.run_cli("diagnostics"), before)

    def test_bad_arguments(self):
        self.run_cli("analyze", "sub-001", "--analyzer", "length", "--key", "single",
                     "--assignments", self.config, "--resume", code=2)
        self.run_cli(*self.args, "--log-file", self.db, code=2)
        self.assertEqual(self.run_cli("diagnostics")["attempts"], 0)
        self.db = self.cwd / "missing.db"
        self.assertIn("storage_error", self.run_cli(*self.args, code=2))

    def test_legacy_read(self):
        with closing(SQLiteJobs(self.db)) as store:
            store.db.executescript("DROP TABLE chain_attempts; DROP TABLE analysis_chains;")
        self.assertEqual(self.run_cli("diagnostics")["attempts"], 0)
        with closing(SQLiteJobs(self.db, readonly=True)) as store:
            self.assertFalse(store.has_chains)

    def test_review(self):
        job = self.run_cli(*self.args)["jobs"][0]
        report = self.run_cli("report", job["job_id"])
        rid = report["report_id"]
        self.assertEqual(self.run_cli("decisions", rid), [])
        args = ["decide", rid, "--teacher-id", "teacher-private", "--outcome"]
        self.assertEqual(self.run_cli(*args, "policy_violation", code=1)["code"], "missing_rationale")
        first = self.run_cli(*args, "needs_clarification", "--public-comment", "Поясните.")
        second = self.run_cli(*args, "no_issue", "--rationale", "private", "--public-comment", "Спасибо.")
        self.assertEqual(self.run_cli("decisions", rid), [first, second])
        result = self.run_cli("feedback", rid, "--student-id", FIRST["student_id"])
        self.assertEqual(result, {"report": report, "outcome": "no_issue", "public_comment": "Спасибо."})
        denial = self.run_cli("feedback", rid, "--student-id", SECOND["student_id"], code=1)
        self.assertEqual(set(denial), {"code", "message"})
        self.assertEqual(denial["code"], "not_owner")

    def test_similarity_empty_and_missing(self):
        item = FIRST | {"submission_id": "alone", "assignment_id": "extra"}
        self.input.write_text(json.dumps(item))
        self.run_cli("submit", self.input)
        config = self.cwd / "extra.json"
        config.write_text(json.dumps([{"assignment_id": "extra", "allowed_template": "", "requirements": []}]))
        job = self.run_cli("analyze", "alone", "--analyzer", "length", "--key", "empty",
                           "--assignments", config)
        rid = self.run_cli("report", job["job_id"])["report_id"]
        args = ["similarity", rid]
        before = self.db.read_bytes()
        for bad in ("0", "-1", "1.5"):
            self.run_cli(*args, "--assignments", config, "-k", bad, code=2)
        self.assertEqual(self.run_cli(*args, code=1)["code"], "similarity_not_found")
        self.assertEqual(self.db.read_bytes(), before)
        result = self.run_cli(*args, "--assignments", config)
        self.assertEqual(result["token"]["top_k"], [])
        self.assertTrue(result["explanation"])
        config.unlink()
        self.input.unlink()
        self.assertEqual(self.run_cli(*args), result)

    def test_similarity_private(self):
        peer = FIRST | {"submission_id": "private-copy", "code": SECOND["code"], "text": "PRIVATE"}
        self.input.write_text(json.dumps(peer))
        self.run_cli("submit", self.input)
        job = self.run_cli("analyze", "sub-002", "--assignments", self.config, "--key", "demo",
                           "--analyzer", "length", "--log-file", self.log)
        report = self.run_cli("report", job["job_id"])
        rid = report["report_id"]
        before = self.run_cli("diagnostics")
        log = self.log.read_bytes()
        result = self.run_cli("similarity", rid, "--assignments", self.config, "-k", 1)
        self.assertEqual(result["report"], report)
        self.assertEqual(result["ai_declaration"]["tool"], "TOOL_SECRET")
        for method in ("token", "ast"):
            row, = result[method]["top_k"]
            self.assertEqual(row["score"], 1)
            self.assertEqual(row["right"]["submission_id"], "private-copy")
        self.assertEqual(self.run_cli("similarity", rid, "-k", 1), result)
        self.assertEqual(self.run_cli("decisions", rid), [])
        owner = ["feedback", rid, "--student-id", SECOND["student_id"]]
        self.assertEqual(self.run_cli(*owner), {"report": report, "outcome": None, "public_comment": None})
        args = ["decide", rid, "--teacher-id", "t", "--outcome"]
        first = self.run_cli(*args, "needs_clarification", "--rationale", "private-copy")
        last = self.run_cli(*args, "no_issue", "--public-comment", "Принято")
        self.assertEqual(self.run_cli("decisions", rid), [first, last])
        self.assertEqual(self.run_cli(*owner), {"report": report, "outcome": "no_issue",
                                                "public_comment": "Принято"})
        denial = self.run_cli("feedback", rid, "--student-id", FIRST["student_id"], code=1)
        self.assertEqual(denial["code"], "not_owner")
        self.assertEqual(self.run_cli("report", job["job_id"]), report)
        self.assertEqual(self.run_cli("diagnostics"), before)
        self.assertEqual(self.log.read_bytes(), log)
        self.assertNotIn("private-copy", str(before) + str(log))

from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from school_lab.analysis import LengthAnalyzer
from school_lab.jobs import JobError, MemoryJobs, existing
from school_lab.reports import AnalysisContext, load_assignments
from school_lab.sqlite_store import SQLiteJobs
from school_lab.submission import parse_submission
from tests.fixtures import EXAMPLES, FIRST


class ChainTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "db"
        self.item = parse_submission(FIRST)
        self.context = AnalysisContext(load_assignments(EXAMPLES / "assignments.json")["sum"])
        self.args = self.item, "length", self.context.config_hash
        self.db = SQLiteJobs(self.path, initialize=True)
        self.addCleanup(self.db.close)
        self.db.add(self.item)
        self.memory = MemoryJobs()
        self.memory.add(self.item)
        self.report = LengthAnalyzer().analyze(self.item, self.context)

    def test_chain_contract(self):
        for store in (self.memory, self.db):
            for i in range(5):
                store.create(*self.args, str(i))
            first = store.create(*self.args, "root", limit=3, version="1")
            job = first
            for key in ("retry1", "retry2"):
                store.update(job.job_id, "running")
                store.update(job.job_id, "failed", "dependency_unavailable")
                with self.assertRaises(JobError):
                    store.create(*self.args, "wrong", previous=job.job_id, version="2")
                self.assertIsNone(store.find("wrong"))
                job = store.create(*self.args, key, previous=job.job_id, version="1")
            store.update(job.job_id, "running")
            store.update(job.job_id, "succeeded", report=self.report)
            before = store.chain(first.job_id)
            self.assertEqual(store.update(job.job_id, "succeeded", report=self.report), self.report)
            self.assertEqual(store.chain(job.job_id), before)
            self.assertEqual([x.attempt_no for x in before.jobs], [6, 7, 8])
            self.assertEqual(before.report_id, self.report.report_id)
            self.assertFalse(before.retryable)
            self.assertEqual(existing(store, "root", *self.args), before.jobs[0])
            self.assertEqual(before.jobs[0].status, "failed")
            for jid, report in [(first.job_id, self.report), (job.job_id, replace(self.report, findings=())),
                                (job.job_id, replace(self.report, report_id="other"))]:
                with self.assertRaises(JobError) as error:
                    store.update(jid, "succeeded", report=report)
                self.assertEqual(error.exception.code, "conflict")
            manual = store.create(*self.args, "manual")
            self.assertNotEqual(store.chain(manual.job_id).correlation_id, before.correlation_id)
        other = SQLiteJobs(self.path, readonly=True)
        self.addCleanup(other.close)
        self.assertEqual(other.chain(job.job_id), before)
        self.assertEqual(other.db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_atomic_registration_and_publication(self):
        self.db.db.executescript("""
            CREATE TEMP TRIGGER reject_link BEFORE INSERT ON chain_attempts
            BEGIN SELECT RAISE(ABORT,'откат'); END;
        """)
        with self.assertRaises(JobError):
            self.db.create(*self.args, "key")
        self.assertIsNone(self.db.find("key"))
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM analysis_chains").fetchone()[0], 0)
        self.db.db.executescript("""
            DROP TRIGGER reject_link;
            CREATE TEMP TRIGGER reject_report BEFORE UPDATE OF status ON analysis_jobs
            WHEN NEW.status='succeeded' BEGIN SELECT RAISE(ABORT,'откат'); END;
        """)
        job = self.db.create(*self.args, "key")
        self.db.update(job.job_id, "running")
        with self.assertRaises(JobError):
            self.db.update(job.job_id, "succeeded", report=self.report)
        self.assertIsNone(self.db.chain(job.job_id).report_id)
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM analysis_reports").fetchone()[0], 0)
        with patch("school_lab.sqlite_store.sqlite3.connect", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.db.update(job.job_id, "succeeded", report=self.report)
        self.assertEqual(self.db.job(job.job_id).status, "running")

    def test_lost_confirmation(self):
        class LostAck(sqlite3.Connection):
            def __exit__(conn, *args):
                super().__exit__(*args)
                raise sqlite3.OperationalError("Подтверждение потеряно")

        job = self.db.create(*self.args, "key")
        self.db.update(job.job_id, "running")
        self.db.close()
        self.db.db = sqlite3.connect(self.path, factory=LostAck)
        self.db.db.row_factory = sqlite3.Row
        saved = self.db.update(job.job_id, "succeeded", report=self.report)
        self.assertEqual(saved, self.report)
        self.assertEqual(self.db.chain(job.job_id).report_id, saved.report_id)

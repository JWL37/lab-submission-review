import asyncio
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from examples.lab3.demo import ControlledAnalyzer
from school_lab.analysis import AnalysisService, default_registry
from school_lab.intake import SubmissionService
from school_lab.jobs import JobError, MemoryJobs
from school_lab.reports import AnalysisContext, load_assignments
from school_lab.runner import JobRunner
from school_lab.sqlite_store import SQLiteJobs
from school_lab.submission import SubmissionError
from tests.fixtures import EXAMPLES, FIRST, SECOND


class StoreContract:
    def setUp(self):
        self.store = self.open_store()
        self.intake = SubmissionService(self.store)
        self.item = self.intake.accept(FIRST).submission
        self.context = AnalysisContext(load_assignments(EXAMPLES / "assignments.json")["sum"])

    def test_versions(self):
        self.assertEqual(self.intake.accept(dict(reversed(FIRST.items()))).status, "duplicate")
        with self.assertRaises(SubmissionError) as caught:
            self.intake.accept(FIRST | {"code": "changed"})
        self.assertEqual(caught.exception.code, "conflict")
        self.assertEqual(self.store.get(self.item.submission_id), self.item)

    def test_atomic_contract(self):
        store = self.store
        job = store.create(self.item, "length", self.context.config_hash, "one")
        store.update(job.job_id, "running")
        report = AnalysisService(store, default_registry()).run(self.item.submission_id, "length", self.context)
        for bad in (None, replace(report, submission_hash="wrong")):
            with self.assertRaises(JobError):
                store.update(job.job_id, "succeeded", report=bad)
            self.assertEqual(store.job(job.job_id).status, "running")
        store.update(job.job_id, "succeeded", report=report)
        with self.assertRaises(JobError):
            store.update(job.job_id, "failed", "error")
        self.assertEqual(store.report(job.job_id), report)
        self.assertEqual(store.get(self.item.submission_id), self.item)

    async def test_replay_conflict_and_capacity(self):
        sid = self.item.submission_id
        self.intake.accept(SECOND)
        async with JobRunner(self.store, concurrency_limit=1, queue_limit=1) as runner:
            for invalid in ("", " "):
                with self.assertRaises(JobError):
                    runner.submit(sid, "length", self.context, invalid)
            job = runner.submit(sid, "length", self.context, "k")
            runner.submit(sid, "length", self.context, "k2")
            self.assertEqual(runner.submit(sid, "length", self.context, "k"), job)
            other = replace(self.context.assignment, allowed_template="new")
            for params in ((SECOND["submission_id"], "length", self.context),
                           (sid, "template", self.context), (sid, "length", AnalysisContext(other))):
                with self.assertRaises(JobError) as conflict:
                    runner.submit(*params, "k")
                self.assertEqual(conflict.exception.code, "conflict")
            with self.assertRaises(JobError) as full:
                runner.submit(sid, "length", self.context, "k3")
            self.assertEqual(full.exception.code, "queue_full")
            self.assertIsNone(self.store.find("k3"))
            await runner.wait()
            third = runner.submit(sid, "length", self.context, "k3")
            self.assertEqual(third.attempt_no, 3)
            self.assertEqual(runner.submit(sid, "length", AnalysisContext(other), "k4").attempt_no, 1)
            replay = runner.submit(sid, "length", self.context, "k")
            self.assertEqual(replay.job_id, job.job_id)
            self.assertEqual(replay.status, "succeeded")

    async def test_running_replay(self):
        entered, exited = Event(), Event()
        adapters = {"controlled": lambda stop: ControlledAnalyzer(stop, entered, exited)}
        args = (self.item.submission_id, "controlled", self.context, "running")
        async with JobRunner(self.store, adapters=adapters) as runner:
            first = runner.submit(*args)
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            replay = runner.submit(*args)
            self.assertEqual((replay.status, replay.job_id), ("running", first.job_id))
            runner.cancel(first.job_id)
        self.assertTrue(exited.is_set())

    async def test_manual_retry(self):
        first = self.store.create(self.item, "length", self.context.config_hash, "one")
        self.store.update(first.job_id, "running")
        self.store.update(first.job_id, "failed", "analysis_error")
        async with JobRunner(self.store) as runner:
            replay = runner.submit(self.item.submission_id, "length", self.context, "one")
            self.assertEqual((replay.job_id, replay.status, replay.attempt_no), (first.job_id, "failed", 1))
            second = runner.submit(self.item.submission_id, "length", self.context, "two")
        self.assertEqual(second.attempt_no, 2)
        self.assertNotEqual(second.job_id, first.job_id)
        self.assertEqual(self.store.job(first.job_id), replay)
        self.assertEqual(self.store.job(second.job_id).status, "succeeded")
        with self.assertRaises(JobError):
            self.store.report(first.job_id)


class MemoryTests(StoreContract, unittest.IsolatedAsyncioTestCase):
    def open_store(self):
        return MemoryJobs()


class SQLiteTests(StoreContract, unittest.IsolatedAsyncioTestCase):
    def open_store(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "jobs.sqlite3"
        return self.connect(True)

    def connect(self, initialize=False):
        store = SQLiteJobs(self.path, initialize=initialize)
        self.addCleanup(store.close)
        return store

    async def test_reopen(self):
        async with JobRunner(self.store) as runner:
            with self.assertRaises(JobError):
                runner.submit(self.item.submission_id, "length", self.context)
            key = runner.submit(self.item.submission_id, "length", self.context, "k").job_id
        expected = self.store.report(key)
        attempt = self.store.job(key)
        self.store.close()
        other = self.connect()
        self.assertEqual(other.get(self.item.submission_id), self.item)
        self.assertEqual(other.job(key), attempt)
        self.assertEqual(other.report(key), expected)
        self.assertEqual(other.db.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    async def test_rollback(self):
        sid = self.item.submission_id
        async with JobRunner(self.store) as runner:
            saved = runner.submit(sid, "length", self.context, "old")
            await runner.wait()
            original = self.store.report(saved.job_id)
            self.store.db.executescript("""
                CREATE TEMP TRIGGER fail_after_insert BEFORE UPDATE OF status ON analysis_jobs
                WHEN NEW.status='succeeded' AND EXISTS (
                    SELECT 1 FROM analysis_reports WHERE job_id=NEW.job_id
                )
                BEGIN
                    SELECT RAISE(ABORT, 'Ошибка после записи отчёта');
                END;
            """)
            failed = runner.submit(sid, "length", self.context, "fail")
            await runner.wait()
            other = self.connect()
            job = other.job(failed.job_id)
            self.assertEqual((job.status, job.error_code), ("failed", "storage_error"))
            self.assertEqual(other.db.execute("SELECT count(*) FROM analysis_reports").fetchone()[0], 1)
            self.assertEqual(other.report(saved.job_id), original)
            self.assertEqual(other.get(sid), self.item)
            self.store.db.execute("DROP TRIGGER fail_after_insert")
            retry = runner.submit(sid, "length", self.context, "new")
        self.assertEqual(other.job(retry.job_id).status, "succeeded")

    async def test_interrupted(self):
        sid = self.item.submission_id
        async with JobRunner(self.store) as runner:
            ok = runner.submit(sid, "length", self.context, "ok")
        original = self.store.report(ok.job_id)
        keys = [self.store.create(self.item, "length", self.context.config_hash, k).job_id
                for k in ("queued", "running")]
        self.store.update(keys[1], "running")
        self.store.close()
        other = self.connect()
        with other.executor_lock() as owner:
            self.assertTrue(owner)
            jobs = [other.job(i) for i in keys]
            self.assertIsNone(jobs[0].started_at)
            self.assertIsNotNone(jobs[1].started_at)
            for job in jobs:
                self.assertEqual((job.status, job.error_code), ("failed", "interrupted"))
                self.assertIsNotNone(job.finished_at)
        with other.executor_lock():
            self.assertEqual([other.job(i) for i in keys], jobs)
            self.assertEqual(other.report(ok.job_id), original)

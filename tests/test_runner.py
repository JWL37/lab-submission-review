import asyncio
from dataclasses import replace
import threading
import unittest

from examples.lab3.demo import ControlledAnalyzer, demonstrate
from school_lab.analysis import LengthAnalyzer
from school_lab.jobs import JobError, MemoryJobs
from school_lab.reports import AnalysisContext, load_assignments
from school_lab.runner import JobRunner
from school_lab.submission import parse_submission
from tests.fixtures import EXAMPLES, FIRST


class RunnerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = MemoryJobs()
        self.item = parse_submission(FIRST | {"code": "raise AssertionError()"})
        self.store.add(self.item)
        self.context = AnalysisContext(load_assignments(EXAMPLES / "assignments.json")["sum"])
        self.entered = threading.Event()
        self.exited = threading.Event()

    def runner(self, **params):
        def factory(stop):
            return ControlledAnalyzer(stop, self.entered, self.exited)

        return JobRunner(self.store, adapters={"controlled": factory}, **params)

    def submit(self, runner, name="controlled"):
        return runner.submit(self.item.submission_id, name, self.context).job_id

    async def started(self):
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))

    async def test_lifecycle_and_cancel(self):
        async with self.runner(concurrency_limit=1, queue_limit=1) as runner:
            first = self.submit(runner)
            self.assertEqual(self.store.job(first).status, "queued")
            await self.started()
            self.assertEqual(self.store.job(first).status, "running")
            queued = self.submit(runner)
            self.assertTrue(runner.cancel(queued))
            self.assertIsNone(self.store.job(queued).started_at)
            last = self.submit(runner, "length")
            self.assertTrue(runner.cancel(first))
            self.assertFalse(runner.cancel(first))
        self.assertTrue(self.exited.is_set())
        for key in (first, queued):
            self.assertEqual(self.store.job(key).status, "cancelled")
            with self.assertRaises(JobError):
                self.store.report(key)
        self.assertEqual(self.store.job(last).status, "succeeded")
        self.assertEqual(self.store.report(last).config_hash, self.context.config_hash)

    async def test_collect_errors(self):
        class Wrong(LengthAnalyzer):
            analyzer_id = "wrong"

            def analyze(self, submission, context):
                return replace(super().analyze(submission, context), submission_hash="wrong")

        adapters = {"controlled": lambda stop: ControlledAnalyzer(stop, self.entered, self.exited, True),
                    "wrong": lambda stop: Wrong()}
        async with JobRunner(self.store, adapters=adapters) as runner:
            ids = [self.submit(runner, name) for name in ("length", "controlled", "wrong", "template")]
        self.assertEqual([self.store.job(i).status for i in ids],
                         ["succeeded", "failed", "failed", "succeeded"])
        self.assertTrue(self.exited.is_set())
        for i in (0, 3):
            self.assertEqual(self.store.report(ids[i]).submission_hash, self.item.content_hash)
        for i in (1, 2):
            with self.assertRaises(JobError):
                self.store.report(ids[i])
        self.assertIs(self.store.get(self.item.submission_id), self.item)

    async def test_limits(self):
        for key in ("queue_limit", "concurrency_limit", "timeout"):
            for value in (0, -1, True, float("inf"), float("nan")):
                with self.assertRaises(ValueError):
                    self.runner(**{key: value})

    async def test_twenty_with_three_slots(self):
        lock = threading.Lock()
        release = threading.Event()
        barrier = threading.Barrier(4, timeout=5)
        active = peak = calls = 0

        class Counted(LengthAnalyzer):
            analyzer_id = "counted"

            def analyze(self, submission, context):
                nonlocal active, peak, calls
                with lock:
                    active += 1
                    peak = max(active, peak)
                    calls += 1
                    initial = calls <= 3
                try:
                    if initial:
                        barrier.wait()
                        release.wait(5)
                    return super().analyze(submission, context)
                finally:
                    with lock:
                        active -= 1

        async with JobRunner(self.store, adapters={"counted": lambda stop: Counted()}) as runner:
            ids = [self.submit(runner, "counted") for _ in range(20)]
            await asyncio.to_thread(barrier.wait)
            try:
                self.assertEqual((active, calls), (3, 3))
            finally:
                release.set()
        self.assertEqual((active, peak, calls), (0, 3, 20))
        self.assertEqual(len({self.store.report(i).report_id for i in ids}), 20)

    async def test_overflow(self):
        async with self.runner(queue_limit=2) as runner:
            ids = [self.submit(runner) for _ in range(3)]
            await self.started()
            pending = [self.submit(runner, "length") for _ in range(2)]
            with self.assertRaises(JobError) as caught:
                self.submit(runner)
            self.assertEqual(caught.exception.code, "queue_full")
            self.assertIs(self.store.get(self.item.submission_id), self.item)
            for i in ids:
                runner.cancel(i)
            await runner.wait()
            pending.append(self.submit(runner, "length"))
        self.assertTrue(all(self.store.job(i).status == "succeeded" for i in pending))

    async def test_timeout_keeps_slot(self):
        exited = self.exited
        stopping, release = threading.Event(), threading.Event()

        class SlowExit(ControlledAnalyzer):
            def analyze(self, submission, context):
                self.entered.set()
                if not self.stop.wait(3):
                    raise TimeoutError("Не получен сигнал тайм-аута")
                stopping.set()
                release.wait(3)
                return super().analyze(submission, context)

        class Next(LengthAnalyzer):
            analyzer_id = "next"

            def analyze(self, submission, context):
                if not exited.is_set():
                    raise RuntimeError("Слот занят")
                return super().analyze(submission, context)

        adapters = {"next": lambda stop: Next(),
                    "controlled": lambda stop: SlowExit(stop, self.entered, exited)}
        async with JobRunner(self.store, adapters=adapters, timeout=0.15, concurrency_limit=1) as runner:
            first = self.submit(runner)
            other = self.submit(runner, "next")
            try:
                self.assertTrue(await asyncio.to_thread(stopping.wait, 3))
                self.assertEqual(self.store.job(first).status, "timed_out")
                self.assertEqual(self.store.job(other).status, "queued")
                self.assertFalse(exited.is_set())
                self.assertFalse(runner.cancel(first))
            finally:
                release.set()
        self.assertTrue(self.entered.is_set())
        self.assertEqual(self.store.job(first).status, "timed_out")
        with self.assertRaises(JobError):
            self.store.report(first)
        self.assertEqual(self.store.job(other).status, "succeeded")

    async def test_external_cancel(self):
        ids = []

        async def batch():
            async with self.runner(concurrency_limit=1) as runner:
                ids.extend([self.submit(runner), self.submit(runner, "length")])
                await runner.wait()

        task = asyncio.create_task(batch())
        await self.started()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.exited.is_set())
        self.assertEqual([self.store.job(i).status for i in ids], ["cancelled", "cancelled"])
        self.assertFalse(any(t.name.startswith("school-lab") for t in threading.enumerate()))

    async def test_shutdown_preserves_success(self):
        async with self.runner(concurrency_limit=1) as runner:
            success = self.submit(runner, "length")
            active = self.submit(runner)
            waiting = self.submit(runner, "length")
            await self.started()
            await runner.close()
            with self.assertRaises(JobError):
                self.submit(runner)
        self.assertTrue(self.exited.is_set())
        self.assertEqual(self.store.job(success).status, "succeeded")
        self.assertEqual(self.store.job(active).status, "cancelled")
        self.assertIsNone(self.store.job(waiting).started_at)
        self.assertEqual(self.store.job(waiting).status, "cancelled")

    async def test_demo(self):
        self.assertEqual(await demonstrate(), {
            "before": "running", "after": "cancelled", "report": "report_unavailable",
            "exited": True, "other": "succeeded",
        })

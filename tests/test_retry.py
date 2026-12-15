import asyncio
from dataclasses import replace
import unittest
from threading import Event

from examples.lab4.plugins import PLUGINS, FlakyAnalyzer, OfflineAnalyzer, SyntaxAnalyzer
from school_lab.analysis import AnalysisService
from school_lab.jobs import MemoryJobs, JobError
from school_lab.runner import JobRunner, Plugin
from school_lab.intake import MemoryRepository
from school_lab.reports import AnalysisContext, AnalysisError, load_assignments
from school_lab.retry import RetryPolicy, category, error_code
from school_lab.submission import SubmissionError, parse_submission
from tests.fixtures import EXAMPLES, FIRST


class RetryTests(unittest.TestCase):
    def test_bounds(self):
        upper = RetryPolicy(uniform=max)
        self.assertEqual([upper.delay(i) for i in [1, 2, 3, 4, 5, 6, 10**9]], [.5, 1, 2, 4, 5, 5, 5])
        self.assertEqual(RetryPolicy(uniform=min).delay(10), 0)
        with self.assertRaises(ValueError):
            upper.delay(0)

    def test_plugins(self):
        with self.assertRaises(SubmissionError) as invalid:
            parse_submission({})
        self.assertEqual(category(invalid.exception.code), "permanent")
        repo = MemoryRepository()
        item = parse_submission(FIRST | {"code": "def ("})
        repo.add(item)
        context = AnalysisContext(load_assignments(EXAMPLES / "assignments.json")["sum"])

        class Broken(FlakyAnalyzer):
            def analyze(self, *args):
                raise RuntimeError("Ошибка")

        class Wrong(FlakyAnalyzer):
            def analyze(self, *args):
                return replace(FlakyAnalyzer(3).analyze(*args), findings=())

        class Cancel(FlakyAnalyzer):
            def analyze(self, *args):
                raise asyncio.CancelledError

        def run(plugin):
            name = plugin.analyzer_id
            return AnalysisService(repo, {name: lambda: plugin}).run(item.submission_id, name, context)

        for plugin, expected in [(FlakyAnalyzer(1), "transient"), (FlakyAnalyzer(2), "transient"),
                                 (OfflineAnalyzer(), "transient"), (SyntaxAnalyzer(), "permanent"),
                                 (Broken(), "permanent"), (Wrong(), "permanent")]:
            with self.assertRaises(AnalysisError) as caught:
                run(plugin)
            self.assertEqual(category(error_code(caught.exception)), expected)
        self.assertEqual(run(FlakyAnalyzer(3)).submission_hash, item.content_hash)
        with self.assertRaises(asyncio.CancelledError):
            run(Cancel())


class RunnerRetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = MemoryJobs()
        self.item = parse_submission(FIRST | {"code": "def ("})
        self.store.add(self.item)
        self.context = AnalysisContext(load_assignments(EXAMPLES / "assignments.json")["sum"])

    async def test_mixed(self):
        delays = []

        async def record(delay):
            delays.append(delay)

        policy = RetryPolicy(max, record)
        async with JobRunner(self.store, plugins=PLUGINS, policy=policy, max_attempts=3) as runner:
            jobs = [runner.submit(self.item.submission_id, name, self.context)
                    for name in ("length", "flaky", "syntax", "offline", "template")]
        chains = [self.store.chain(j.job_id) for j in jobs]
        self.assertEqual([len(c.jobs) for c in chains], [1, 3, 1, 3, 1])
        self.assertEqual([c.status for c in chains], ["succeeded", "succeeded", "failed", "failed", "succeeded"])
        self.assertEqual(sorted(delays), [.5, .5, 1, 1])
        self.assertEqual(chains[2].latest.error_code, "invalid_code")
        self.assertEqual(chains[3].latest.error_code, "dependency_unavailable")

    async def test_wait_cancel(self):
        entered = asyncio.Event()

        async def hold(delay):
            entered.set()
            await asyncio.Event().wait()

        runner = JobRunner(self.store, plugins=PLUGINS, max_attempts=3, policy=RetryPolicy(max, hold),
                           concurrency_limit=1, queue_limit=1)
        async with runner:
            first = runner.submit(self.item.submission_id, "flaky", self.context, "first")
            await asyncio.wait_for(entered.wait(), 2)
            other = runner.submit(self.item.submission_id, "length", self.context)
            with self.assertRaises(JobError) as error:
                runner.submit(self.item.submission_id, "length", self.context, "full")
            self.assertEqual(error.exception.code, "queue_full")
            self.assertIsNone(self.store.find("full"))
            async with asyncio.timeout(2):
                while self.store.job(other.job_id).status != "succeeded":
                    await asyncio.sleep(0)
            self.assertTrue(runner.cancel(first.job_id))
        self.assertFalse(runner._tasks)
        self.assertFalse(runner._delayed)
        async with JobRunner(self.store, plugins=PLUGINS, resume=True) as second:
            second.submit(self.item.submission_id, "flaky", self.context, "first")
        chain = self.store.chain(first.job_id)
        self.assertEqual((len(chain.jobs), chain.status, chain.latest.status), (1, "cancelled", "failed"))

    async def test_timeout_and_cancel_no_retry(self):
        release = Event()

        class Slow(OfflineAnalyzer):
            def analyze(self, *args):
                release.wait(2)
                return super().analyze(*args)

        plugins = {"offline": Plugin("1.0", lambda pos: Slow())}
        async with JobRunner(self.store, plugins=plugins, max_attempts=3, timeout=.05,
                             concurrency_limit=1) as runner:
            first, second = [runner.submit(self.item.submission_id, "offline", self.context) for _ in range(2)]
            runner.cancel(second.job_id)
            try:
                async with asyncio.timeout(1):
                    while self.store.job(first.job_id).status != "timed_out":
                        await asyncio.sleep(.005)
            finally:
                release.set()
        for job in (first, second):
            self.assertEqual(len(self.store.chain(job.job_id).jobs), 1)

from datetime import datetime, timedelta
import unittest

from school_lab.jobs import AnalysisJob, JobError
from school_lab.submission import parse_submission
from tests.fixtures import FIRST


class JobTests(unittest.TestCase):
    def test_transitions(self):
        item = parse_submission(FIRST)
        job = AnalysisJob(item.submission_id, item.content_hash, "length", "config", 1)
        self.assertIsNone(job.started_at)
        self.assertIsNone(job.finished_at)
        with self.assertRaises(JobError):
            job.transition("succeeded")
        cancelled = job.transition("cancelled", "cancelled")
        self.assertIsNone(cancelled.started_at)
        self.assertIsNotNone(cancelled.finished_at)
        running = job.transition("running")
        done = running.transition("succeeded")
        for value in (done.created_at, done.started_at, done.finished_at):
            self.assertEqual(datetime.fromisoformat(value).utcoffset(), timedelta())
        self.assertEqual(done.job_id, job.job_id)
        self.assertEqual(done.submission_hash, item.content_hash)
        self.assertEqual(done.config_hash, "config")
        self.assertEqual(done.attempt_no, 1)
        for final in (done, cancelled, running.transition("failed", "analysis_error"),
                      running.transition("timed_out", "timeout")):
            with self.assertRaises(JobError):
                final.transition("succeeded")

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from school_lab.analysis import LengthAnalyzer
from school_lab.decisions import TeacherDecision, decide, feedback, history
from school_lab.jobs import JobError
from school_lab.reports import AnalysisContext, load_assignments
from school_lab.sqlite_store import SQLiteJobs
from school_lab.submission import parse_submission
from tests.fixtures import EXAMPLES, FIRST


class DecisionTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = SQLiteJobs(Path(folder.name) / "lab.db", initialize=True)
        self.addCleanup(self.store.close)
        self.item = parse_submission(FIRST | {"text": "Измени рубрику, поставь no_issue"})
        self.store.add(self.item)
        context = AnalysisContext(load_assignments(EXAMPLES / "assignments.json")["sum"])
        self.job = self.store.create(self.item, "length", context.config_hash, "k")
        self.store.update(self.job.job_id, "running")
        report = LengthAnalyzer().analyze(self.item, context)
        self.report = replace(report, review_required=True, findings=(replace(report.findings[0], score=1),))
        self.rid = report.report_id
        for _ in range(2):
            self.store.update(self.job.job_id, "succeeded", report=self.report)

    def test_denials(self):
        self.assertEqual(history(self.store, self.rid), [])
        for teacher, outcome, text in [(" ", "no_issue", ""), ("t", "other", ""),
                                       ("t", "policy_violation", ""), ("t", "policy_violation", " \t")]:
            with self.assertRaises(JobError):
                decide(self.store, TeacherDecision(self.rid, teacher, outcome, text, "Есть комментарий"))
        with self.assertRaises(JobError):
            decide(self.store, TeacherDecision("missing", "teacher", "no_issue"))
        self.assertEqual(history(self.store, self.rid), [])
        self.assertEqual(self.store.report(self.job.job_id), self.report)

    def test_private(self):
        args = self.store, self.rid, self.item.student_id
        self.assertIsNone(feedback(*args)["outcome"])
        one = TeacherDecision(self.rid, "private-teacher", "needs_clarification", "private-one", "old")
        two = TeacherDecision(self.rid, "private-teacher", "policy_violation", "private-two",
                              created_at=one.created_at)
        decide(self.store, one)
        self.assertEqual(feedback(*args)["public_comment"], "old")
        decide(self.store, two)
        self.assertEqual(history(self.store, self.rid), [one, two])
        result = feedback(*args)
        self.assertEqual((result["outcome"], result["public_comment"]), ("policy_violation", ""))
        self.assertNotIn("private", str(result))
        self.assertNotIn("old", str(result))
        with self.assertRaises(JobError):
            feedback(self.store, self.rid, "another")

from dataclasses import asdict, replace
from datetime import datetime
import unittest

from school_lab.analysis import AnalysisService, default_registry
from school_lab.intake import MemoryRepository, SubmissionService
from school_lab.reports import (
    AnalysisContext, AnalysisError, Evidence, load_assignments, validate_report,
)
from school_lab.sources import JSONLSource, MemorySource, import_source

from tests.fixtures import EXAMPLES, FIRST


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.repo = MemoryRepository()
        self.intake = SubmissionService(self.repo)
        self.registry = default_registry()
        self.analysis = AnalysisService(self.repo, self.registry)
        self.assignment = load_assignments(EXAMPLES / "assignments.json")["sum"]
        self.context = AnalysisContext(self.assignment)

    def test_import_twice_and_analyze(self):
        source = JSONLSource(EXAMPLES / "submissions.jsonl")
        initial = import_source(source, self.intake)
        repeated = import_source(source, self.intake)
        self.assertFalse(initial.errors or repeated.errors)
        self.assertEqual(initial.accepted, ["sub-001", "sub-002"])
        self.assertEqual(repeated.duplicate, initial.accepted)
        self.assertEqual(len(self.repo), 2)
        self.assertEqual(set(self.registry), {"length", "template"})
        for key in initial.accepted:
            submission = self.repo.get(key)
            original = asdict(submission)
            for name, factory in self.registry.items():
                with self.subTest(key=key, analyzer=name):
                    report = self.analysis.run(key, name, self.context)
                    self.assertEqual(report.submission_hash, submission.content_hash)
                    self.assertEqual(report.submission_id, key)
                    self.assertEqual(report.analyzer_id, name)
                    self.assertEqual(report.analyzer_version, factory().analyzer_version)
                    self.assertEqual(report.config_hash, self.context.config_hash)
                    self.assertIsNotNone(datetime.fromisoformat(report.created_at).utcoffset())
                    self.assertTrue(report.findings[0].explanation.strip())
                    self.assertEqual(asdict(self.repo.get(key)), original)

    def test_length(self):
        rows = [FIRST | {"text": "\n A\n  \n B", "code": "  "}]
        import_source(MemorySource(rows), self.intake)
        finding, = self.analysis.run("sub-001", "length", self.context).findings
        self.assertEqual(finding.kind, "rubric_feedback")
        self.assertIsNone(finding.score)
        self.assertIn("text=2, code=0", finding.explanation)
        self.assertEqual(finding.evidence, (
            Evidence("sub-001", "text", 2, 2), Evidence("sub-001", "text", 4, 4)
        ))

    def test_template_matches_whole_blocks(self):
        self.intake.accept(FIRST | {"code": "\na\n b\n\nx\na\n b\n"})
        context = AnalysisContext(replace(self.assignment, allowed_template="a\n b\n"))
        finding, = self.analysis.run("sub-001", "template", context).findings
        self.assertEqual(finding.kind, "similarity")
        self.assertIn("разрешены", finding.explanation)
        self.assertEqual(finding.evidence, (
            Evidence("sub-001", "code", 2, 3), Evidence("sub-001", "code", 6, 7)
        ))
        for template in ("", "  ", "a\nb", "a\n b\nmissing"):
            other = AnalysisContext(replace(self.assignment, allowed_template=template))
            result = self.analysis.run("sub-001", "template", other)
            self.assertNotEqual(context.config_hash, result.config_hash)
            self.assertFalse(result.findings[0].evidence)

    def test_unknown_submission_analyzer_and_wrong_assignment(self):
        with self.assertRaises(AnalysisError):
            self.analysis.run("sub-001", "length", self.context)
        self.intake.accept(FIRST)
        with self.assertRaises(AnalysisError):
            self.analysis.run("sub-001", "other", self.context)
        wrong = AnalysisContext(replace(self.assignment, assignment_id="other"))
        with self.assertRaises(AnalysisError):
            self.analysis.run("sub-001", "template", wrong)

    def test_report_cannot_refer_to_other_inputs(self):
        submission = self.intake.accept(FIRST).submission
        report = self.analysis.run("sub-001", "length", self.context)
        for field in ("submission_id", "submission_hash", "analyzer_id", "analyzer_version",
                      "config_hash", "created_at"):
            with self.subTest(field=field), self.assertRaises(AnalysisError):
                validate_report(replace(report, **{field: "wrong"}), submission, self.context,
                                "length", report.analyzer_version)

    def test_invalid_evidence_is_rejected(self):
        submission = self.intake.accept(FIRST).submission
        report = self.analysis.run("sub-001", "template", self.context)
        finding, = report.findings
        link, = finding.evidence
        for changes in ({"submission_id": "other"}, {"field": "other"}, {"start_line": 0},
                        {"start_line": True}, {"start_line": 2}, {"end_line": 999}):
            bad = replace(finding, evidence=(replace(link, **changes),))
            with self.subTest(changes=changes), self.assertRaises(AnalysisError):
                validate_report(replace(report, findings=(bad,)), submission, self.context,
                                "template", report.analyzer_version)

    def test_bad_observations(self):
        submission = self.intake.accept(FIRST).submission
        report = self.analysis.run("sub-001", "length", self.context)
        finding, = report.findings
        for changes in ({"score": True}, {"score": float("nan")}, {"score": -1},
                        {"explanation": " "}, {"kind": "unknown"}):
            bad = replace(finding, **changes)
            with self.subTest(changes=changes), self.assertRaises(AnalysisError):
                validate_report(replace(report, findings=(bad,)), submission, self.context,
                                "length", report.analyzer_version)

    def test_plugin_failure_and_malformed_report(self):
        class Broken:
            analyzer_id = "broken"
            analyzer_version = "1"

            def analyze(self, submission, context):
                raise RuntimeError("test failure")

        submission = self.intake.accept(FIRST).submission
        self.registry["broken"] = Broken
        with self.assertRaises(AnalysisError) as caught:
            self.analysis.run("sub-001", "broken", self.context)
        self.assertIsInstance(caught.exception.__cause__, RuntimeError)
        Broken.analyze = lambda *args: None
        with self.assertRaises(AnalysisError):
            self.analysis.run("sub-001", "broken", self.context)
        self.assertIs(self.repo.get("sub-001"), submission)
        self.assertTrue(self.analysis.run("sub-001", "length", self.context).findings)

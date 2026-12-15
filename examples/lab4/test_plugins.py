"""Контракт API. Запускается также из каталога примеров рядом с установленным wheel."""

from dataclasses import replace
import json
from pathlib import Path
import unittest

from school_lab.analysis import AnalysisService, default_registry
from school_lab.intake import SubmissionService, MemoryRepository
from school_lab.reports import AnalysisContext, AnalysisError, load_assignments
from school_lab.retry import DependencyUnavailable

if __package__:
    from .plugins import FlakyAnalyzer, SyntaxAnalyzer
else:
    from plugins import FlakyAnalyzer, SyntaxAnalyzer


class PluginContract(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        repo = MemoryRepository()
        raw = json.loads((root / "submissions.jsonl").read_text(encoding="utf-8").splitlines()[0])
        self.item = SubmissionService(repo).accept(raw).submission
        self.context = AnalysisContext(load_assignments(root / "assignments.json")["sum"])
        self.registry = default_registry()
        self.registry.update(syntax=SyntaxAnalyzer, flaky=lambda: FlakyAnalyzer(3))
        self.service = AnalysisService(repo, self.registry)

    def test_contract(self):
        digest = self.item.content_hash
        for key, factory in self.registry.items():
            with self.subTest(plugin=key):
                report = self.service.run(self.item.submission_id, key, self.context)
                self.assertEqual((report.analyzer_id, report.analyzer_version), (key, factory().analyzer_version))
                self.assertEqual((report.submission_hash, report.config_hash), (digest, self.context.config_hash))
                self.assertEqual(self.item.content_hash, digest)
                for finding in report.findings:
                    for link in finding.evidence:
                        size = len(getattr(self.item, link.field).splitlines())
                        self.assertEqual(link.submission_id, self.item.submission_id)
                        self.assertTrue(1 <= link.start_line <= link.end_line <= size)
        self.assertEqual(set(default_registry()), {"length", "template"})

    def test_errors(self):
        class Wrong(SyntaxAnalyzer):
            def analyze(self, item, context):
                report = super().analyze(item, context)
                finding = report.findings[0]
                invalid = replace(finding.evidence[0], end_line=10**6)
                return replace(report, findings=(replace(finding, evidence=(invalid,)),))

        self.registry.update(syntax=Wrong, flaky=FlakyAnalyzer)
        with self.assertRaises(AnalysisError):
            self.service.run(self.item.submission_id, "syntax", self.context)
        with self.assertRaises(DependencyUnavailable):
            self.service.run(self.item.submission_id, "flaky", self.context)
        self.assertEqual(self.service.run(self.item.submission_id, "length", self.context).analyzer_id, "length")


if __name__ == "__main__":
    unittest.main()

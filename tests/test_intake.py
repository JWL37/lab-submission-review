from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from school_lab.intake import MemoryRepository, SubmissionService
from school_lab.sources import JSONLSource, import_source
from school_lab.submission import SubmissionError

from test_submission import EXAMPLES, FIRST


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.repo = MemoryRepository()
        self.service = SubmissionService(self.repo)

    def test_versions(self):
        first = self.service.accept(FIRST)
        duplicate = self.service.accept(dict(reversed(FIRST.items())))
        self.assertEqual((first.status, duplicate.status), ("accepted", "duplicate"))
        self.assertIs(duplicate.submission, first.submission)
        self.assertEqual(duplicate.content_hash, first.content_hash)
        self.assertEqual(len(self.repo), 1)
        with self.assertRaises(SubmissionError) as caught:
            self.service.accept(FIRST | {"code": FIRST["code"] + "\n"})
        self.assertEqual(caught.exception.code, "conflict")
        self.assertIs(self.repo.get(first.submission_id), first.submission)
        second = self.service.accept(FIRST | {"submission_id": "v2"})
        self.assertEqual(second.status, "accepted")
        self.assertEqual(len(self.repo), 2)

    def test_bad_record_does_not_reserve_id(self):
        raw = deepcopy(FIRST)
        raw["ai_declaration"]["used"] = True
        with self.assertRaises(SubmissionError):
            self.service.accept(raw)
        self.assertEqual(len(self.repo), 0)
        self.assertEqual(self.service.accept(FIRST).status, "accepted")

    def test_mixed_import(self):
        summary = import_source(JSONLSource(EXAMPLES / "invalid_submissions.jsonl"), self.service)
        self.assertEqual(summary.accepted, ["sub-001", "sub-002"])
        self.assertEqual(summary.duplicate, ["sub-001"])
        self.assertEqual([(e["line_no"], e["code"], e["field"]) for e in summary.errors], [
            (2, "invalid_json", "json"), (4, "conflict", "submission_id"),
            (5, "schema_error", "student_id"),
        ])
        self.assertEqual(len(self.repo), 2)
        self.assertEqual(self.repo.get("sub-001").text, FIRST["text"])

    def test_format_and_schema_failures_do_not_stop_import(self):
        broken = ["", "{", '{"x":1,"x":2}', '{"a":{"b":1,"b":1}}', "NaN", "Infinity",
                  "-Infinity", "9" * 5000, "[" * 2000]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "in.jsonl"
            lines = broken + ["null", "[]", "1", json.dumps(FIRST)]
            path.write_text("\n".join(lines), encoding="utf-8")
            summary = import_source(JSONLSource(path), self.service)
        self.assertEqual([e["code"] for e in summary.errors],
                         ["invalid_json"] * len(broken) + ["schema_error"] * 3)
        self.assertEqual(summary.accepted, ["sub-001"])

    def test_code_is_data(self):
        code = "raise AssertionError('must never run')"
        accepted = self.service.accept(FIRST | {"code": code})
        self.assertEqual(accepted.submission.code, code)

from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict
import json
from pathlib import Path
import unittest

from school_lab.submission import SubmissionError, parse_submission


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FIRST, SECOND = map(json.loads, (EXAMPLES / "submissions.jsonl").read_text(encoding="utf-8").splitlines())


class ValidationTests(unittest.TestCase):
    def assert_invalid(self, raw, field, code="schema_error"):
        original = deepcopy(raw)
        with self.assertRaises(SubmissionError) as caught:
            parse_submission(raw)
        error = caught.exception
        self.assertEqual((error.code, error.field), (code, field))
        self.assertTrue(error.message.strip())
        self.assertEqual(raw, original)

    def test_round_trip_and_immutability(self):
        for row in (FIRST, SECOND):
            raw = deepcopy(row)
            result = parse_submission(raw)
            self.assertEqual(raw, row)
            self.assertEqual(asdict(result), row)
            with self.assertRaises(FrozenInstanceError):
                result.text = "other"
            with self.assertRaises(FrozenInstanceError):
                result.ai_declaration.used = True
            raw["ai_declaration"]["purpose"] = "other"
            self.assertEqual(asdict(result), row)

    def test_exact_key_sets(self):
        for nested in (False, True):
            path = "ai_declaration." if nested else ""
            for key in list(FIRST["ai_declaration"] if nested else FIRST) + ["unknown"]:
                with self.subTest(field=path + key):
                    raw = deepcopy(FIRST)
                    target = raw["ai_declaration"] if nested else raw
                    if key == "unknown":
                        target[key] = True
                    else:
                        del target[key]
                    self.assert_invalid(raw, path + key)

    def test_bad_values(self):
        for raw in (None, 42, [], "abc"):
            self.assert_invalid(raw, "submission")
        cases = {
            "schema_version": [True, "1", 1.0],
            "submission_id": [" ", None],
            "student_id": [2, "", "   "],
            "assignment_id": ["", False],
            "template_id": [" ", 2],
            "submitted_at": ["2026-02-30T12:00Z", "2026-09-01T10:01", 100, "bad"],
            "text": [None, 2],
            "code": [[], "\ud800"],
            "ai_declaration": [None, True, []],
        }
        for field, values in cases.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    self.assert_invalid(FIRST | {field: value}, field)
        self.assert_invalid(FIRST | {"schema_version": 2}, "schema_version", "unsupported_version")
        self.assert_invalid(FIRST | {"text": " ", "code": "\n"}, "text/code")

    def test_declaration(self):
        for row in (FIRST, SECOND):
            for key in row["ai_declaration"]:
                if key in ("used", "verified_by_student"):
                    invalid = [1, "false", None]
                else:
                    invalid = [3, "  "] + ([None] if row is SECOND else [])
                for value in invalid:
                    with self.subTest(key=key, value=value):
                        declaration = row["ai_declaration"] | {key: value}
                        self.assert_invalid(row | {"ai_declaration": declaration}, f"ai_declaration.{key}")
        declaration = SECOND["ai_declaration"] | {"verified_by_student": False}
        self.assertFalse(parse_submission(SECOND | {"ai_declaration": declaration}).ai_declaration.verified_by_student)

    def test_content_and_hash(self):
        row = FIRST | {"submitted_at": "2026-09-01T10:01:00Z", "template_id": None, "code": ""}
        original = parse_submission(row)
        self.assertEqual(asdict(original), row)
        reordered = dict(reversed(row.items()))
        reordered["ai_declaration"] = dict(reversed(row["ai_declaration"].items()))
        self.assertEqual(original.content_hash, parse_submission(reordered).content_hash)
        for change in ({"code": "\n"}, {"submitted_at": "2026-09-01T10:01:00+00:00"},
                       {"student_id": "other"}, {"ai_declaration": SECOND["ai_declaration"]}):
            self.assertNotEqual(original.content_hash, parse_submission(row | change).content_hash)
        self.assertEqual(parse_submission(FIRST | {"text": ""}).text, "")

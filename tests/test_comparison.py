from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from school_lab.comparison import all_pairs, compare, top_k
from school_lab.corpus import read_rows
from school_lab.experiment import run
from school_lab.features import extractor
from school_lab.reports import Assignment, load_assignments
from school_lab.submission import parse_submission
from school_lab.tokens import token_grams
from tests.fixtures import FIRST
from tests.test_corpus import DATA


def features(sid, code, template=""):
    item = parse_submission(FIRST | {"submission_id": sid, "student_id": sid, "code": code})
    prepare = extractor({"sum": Assignment("sum", template, ())})
    return prepare(item, item.content_hash)


class ComparisonTests(unittest.TestCase):
    def test_text_only_and_template(self):
        for code, block in [("", ""), ("import os", "import os")]:
            a, b = features("a", code, block), features("b", code, block)
            for method in a:
                result = compare(a[method], b[method])
                self.assertIsNone(result["score"])
                self.assertIn("Недостаточно", result["explanation"])
                self.assertEqual(result["left"]["template"], ((1, 1),) if block else ())

    def test_separate_errors(self):
        a = features("bad", "x =")
        b = features("ok", "x = 1")
        fail = compare(a["ast"], b["ast"])
        self.assertIsNone(fail["score"])
        self.assertRegex(fail["explanation"], "bad: SyntaxError")
        self.assertEqual(compare(a["token"], b["token"])["score"], 0)
        broken = features("broken", "x = 2\ny=(")
        self.assertIsNone(compare(broken["token"], b["token"])["score"])
        self.assertEqual(compare(b["ast"], features("c", "z=1")["ast"])["score"], 1)

    def test_disjoint_tokens_and_same_ast(self):
        a, b = features("a", "x = y = 1"), features("b", "u = v = 1")
        self.assertEqual(compare(a["token"], b["token"])["score"], 0)
        self.assertEqual(compare(a["ast"], b["ast"])["score"], 1)

    def test_pairs_and_top_k(self):
        q = features("q", "x=1")["ast"]
        a = features("a", "x=2")["ast"]
        b = replace(a, submission_id="b")
        other = replace(q, submission_id="z", student_id="z", assignment_id="other")
        same = replace(q, submission_id="q2")
        bad = features("bad", "x=")["ast"]
        result = top_k(q, [b, bad, same, other, q, a], 2)
        self.assertEqual([r["right"]["submission_id"] for r in result], ["a", "b"])
        self.assertEqual(len(top_k(q, [b, a], 1)), 1)
        self.assertEqual(len(list(all_pairs([q, a, b, same, other, a]))), 4)
        self.assertEqual(len(top_k(q, [bad, a, b], 10)), 2)
        with self.assertRaises(ValueError):
            compare(q, same)

    def test_line_offsets(self):
        a = features("a", "\nx = \\\n1")["token"]
        b = features("b", "\n\n\n\nx = \\\n1")["token"]
        match = json.loads(json.dumps(compare(a, b)))["evidence"][0]
        self.assertEqual((match["left"], match["right"]), ([2, 3], [5, 6]))

    def test_saved_evidence(self):
        items = {r["submission_id"]: parse_submission(r) for r in read_rows(DATA / "submissions.jsonl")}
        assignments = load_assignments(DATA / "assignments.json")
        with TemporaryDirectory() as folder:
            run(DATA, Path(folder))
            rows = read_rows(Path(folder) / "comparisons.jsonl")
        self.assertEqual(len(rows), 96)
        for row in rows:
            self.assertEqual(row["report_version"], 1)
            self.assertTrue(row["algorithm_version"] and row["config_hash"] and row["explanation"])
            self.assertEqual(bool(row["evidence"]), row["method"] == "token" and bool(row["intersection"]))
            for side in ("left", "right"):
                version = row[side]
                item = items[version["submission_id"]]
                self.assertEqual(version["submission_hash"], item.content_hash)
                lines = item.code.splitlines()
                for start, end in version["template"]:
                    self.assertEqual(lines[start-1:end], assignments[item.assignment_id].allowed_template.splitlines())
                for match in row["evidence"]:
                    start, end = match[side]
                    self.assertTrue(1 <= start <= end <= len(lines))
                    gram = tuple(map(tuple, match["gram"]))
                    self.assertEqual(token_grams(item.code, version["template"])[gram], (start, end))

import ast
import unittest

from school_lab.corpus import read_rows, validate_corpus
from school_lab.reports import load_assignments
from school_lab.submission import parse_submission
from tests.fixtures import EXAMPLES

DATA = EXAMPLES / "lab2"


class CorpusTests(unittest.TestCase):
    def setUp(self):
        rows = read_rows(DATA / "submissions.jsonl")
        self.items = {r["submission_id"]: parse_submission(r) for r in rows}
        self.assertEqual(len(rows), len(self.items))
        self.origins = read_rows(DATA / "origins.jsonl")
        self.pairs = read_rows(DATA / "pairs.jsonl")

    def validate(self):
        return validate_corpus(self.items, self.origins, self.pairs)

    def test_examples(self):
        groups = self.validate()
        self.assertEqual([len(g) for g in groups.values()], [22, 26])
        assignments = load_assignments(DATA / "assignments.json")
        for pair in self.pairs:
            if pair["template_only"]:
                for key in ("left", "right"):
                    item = self.items[pair[key]]
                    self.assertTrue(item.code.startswith(assignments[item.assignment_id].allowed_template))
        for row in self.origins:
            if row["parent_id"] is None:
                continue
            code = self.items[row["submission_id"]].code
            original = self.items[row["parent_id"]].code
            self.assertEqual(code == original, row["transformation"] == "copy")
            self.assertEqual(ast.dump(ast.parse(code)) == ast.dump(ast.parse(original)),
                             row["transformation"] != "rename")

    def test_unknown(self):
        self.pairs[0]["right"] = "missing"
        with self.assertRaisesRegex(ValueError, "missing"):
            self.validate()

    def test_mirror(self):
        self.pairs.append(self.pairs[0] | {"left": "a1", "right": "a0"})
        with self.assertRaisesRegex(ValueError, "Повтор"):
            self.validate()

    def test_family_leak(self):
        self.origins[1]["split"] = "evaluation"
        with self.assertRaisesRegex(ValueError, "семейства a"):
            self.validate()

    def test_cross_split(self):
        self.pairs[0]["right"] = "e0"
        with self.assertRaisesRegex(ValueError, "разных частей"):
            self.validate()

    def test_bad_parent(self):
        self.origins[1]["parent_id"] = "b0"
        with self.assertRaisesRegex(ValueError, "родитель"):
            self.validate()

    def test_invalid_label(self):
        self.pairs[0]["template_only"] = 0
        with self.assertRaisesRegex(ValueError, "логические"):
            self.validate()

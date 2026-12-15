import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from school_lab.corpus import read_rows
from school_lab.evaluation import metrics, review, select_threshold
from school_lab.experiment import prepare_corpus, run
from tests.test_corpus import DATA


class EvaluationTests(unittest.TestCase):
    def test_control(self):
        rows = [(.7, True), (.8, False), (.5, False), (.69, True), (None, True)]
        result = metrics(rows, .7)
        for key in ("TP", "FP", "TN", "FN", "undefined"):
            self.assertEqual(result[key], 1)
        for key in ("precision", "recall", "F1"):
            self.assertEqual(result[key], .5)
        self.assertEqual(result["undefined_fraction"], .2)
        self.assertEqual([review(s, .7) for s in (.69, .7, None)], [False, True, None])

    def test_zero_denominators(self):
        for key in ("precision", "recall", "F1", "undefined_fraction"):
            self.assertIsNone(metrics([], .5)[key])
        self.assertEqual(metrics([(.2, True)], .5)["F1"], 0)
        with self.assertRaises(ValueError):
            select_threshold([(None, True), (.9, False)])

    def test_highest_threshold_on_tie(self):
        self.assertEqual(select_threshold([(1, True), (.9, False), (.8, False), (.7, True)]), 1)

    def test_fixed_pairs_and_replay(self):
        with TemporaryDirectory() as folder:
            out = Path(folder)
            run(DATA, out)
            quality = json.loads((out / "metrics.json").read_text())
            rows = read_rows(out / "comparisons.jsonl")
            _, groups, _ = prepare_corpus(DATA)
            for split, pairs in groups.items():
                for method, values in quality[split].items():
                    ids = [(r["left"]["submission_id"], r["right"]["submission_id"])
                           for r in rows if r["split"] == split and r["method"] == method]
                    self.assertEqual(ids, [(p["left"], p["right"]) for p in pairs])
                    self.assertEqual(sum(values[k] for k in ("TP", "FP", "TN", "FN", "undefined")), len(ids))
            replay = out / "replay"
            with patch("school_lab.experiment.select_threshold", side_effect=AssertionError):
                run(DATA, replay, thresholds_file=out / "thresholds.json")
            for path in replay.iterdir():
                self.assertEqual(path.read_bytes(), (out / path.name).read_bytes())

    def test_evaluation_labels_have_no_effect_on_selection_or_signals(self):
        index, groups, settings = prepare_corpus(DATA)
        with TemporaryDirectory() as folder:
            out = Path(folder)
            run(DATA, out)
            before = read_rows(out / "comparisons.jsonl")
            # Изменяем метки после проверки согласованности с происхождением.
            for pair in groups["evaluation"]:
                pair["derivation_relation"] = not pair["derivation_relation"]
            with patch("school_lab.experiment.prepare_corpus", return_value=(index, groups, settings)):
                run(DATA, out)
            after = read_rows(out / "comparisons.jsonl")
            self.assertNotEqual(before, after)
            for key in ("threshold", "review_required"):
                self.assertEqual([r[key] for r in before], [r[key] for r in after])

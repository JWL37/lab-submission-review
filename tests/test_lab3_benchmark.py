import json
from statistics import median
import unittest

from examples.lab3.benchmark import analyze_ast, measure
from school_lab.submission import parse_submission
from tests.fixtures import EXAMPLES, FIRST


class MeasurementTests(unittest.TestCase):
    def test_saved_measurements(self):
        data = json.loads((EXAMPLES.parent / "results/lab3/measurements.json").read_text())
        for load, mode, size in (("source", "threads", 20), ("ast", "processes", 5000)):
            case = data[load]
            self.assertEqual(case["count"], size)
            for name in ("sequential", mode):
                samples = case[name]["samples"]
                self.assertEqual(len(samples), 3)
                for sample in samples:
                    self.assertGreater(sample["seconds"], 0)
                    self.assertAlmostEqual(sample["throughput"], size / sample["seconds"])
                    self.assertEqual(sample["errors"], 0)
                for key in ("seconds", "throughput", "errors"):
                    self.assertEqual(case[name]["median"][key], median(s[key] for s in samples))

    def test_spawn_and_error_count(self):
        inputs = [parse_submission(FIRST), parse_submission(FIRST | {"submission_id": "bad", "code": "x ="})]
        expected, _ = measure(analyze_ast, inputs, "sequential")
        rows, result = measure(analyze_ast, inputs, "processes")
        self.assertEqual(rows, expected)
        self.assertEqual(result["errors"], 1)

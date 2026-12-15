from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import unittest

from examples.lab2.benchmark import SIZES, generate, measure
from school_lab.corpus import read_rows
from tests.test_corpus import DATA


class BenchmarkTests(unittest.TestCase):
    def test_sizes_and_separation(self):
        real_ids = {row["submission_id"] for row in read_rows(DATA / "submissions.jsonl")}
        with TemporaryDirectory() as folder:
            for count in SIZES:
                path = Path(folder) / "load.jsonl"
                generate(path, count)
                first = path.read_bytes()
                rows = read_rows(path)
                self.assertEqual(len(rows), count)
                ids = {row["submission_id"] for row in rows}
                self.assertEqual(len(ids), count)
                self.assertTrue(ids.isdisjoint(real_ids))
                generate(path, count)
                self.assertEqual(path.read_bytes(), first)

    def test_separate_runs(self):
        calls = []
        report = measure(lambda: calls.append(1))
        self.assertEqual(len(calls), 6)
        for data in report.values():
            self.assertEqual(len(data["samples"]), 3)
            self.assertEqual(data["median"], median(data["samples"]))

"""Последовательные измерения подготовки признаков и сравнения размеченных пар."""

import argparse
import cProfile
import gc
import hashlib
import io
import json
from pathlib import Path
import platform
import pstats
from random import Random
from statistics import median
import sys
from time import perf_counter
import tracemalloc

from school_lab.experiment import comparisons, prepare_corpus, save
from school_lab.features import METHODS, extractor, feature_stream
from school_lab.reports import load_assignments
from school_lab.sources import ImportSummary, JSONLSource

DATA = Path(__file__).parent
SIZES = (100, 1000, 5000)
SEED = 3217
REPEATS = 3


def generate(path, count):
    rng = Random(SEED)
    with path.open("w", encoding="utf-8") as file:
        for i in range(count):
            name = f"values_{rng.randrange(10000)}"
            code = (
                "from typing import Iterable\n\n"
                f"def solve({name}):\n"
                "    total = 0\n"
                f"    for x in {name}:\n"
                "        total += x\n"
                "    return total\n"
            )
            row = {
                "schema_version": 1, "submission_id": f"load-{i}", "student_id": f"synthetic-{i}",
                "assignment_id": "sum", "submitted_at": "2026-09-10T12:00:00+03:00",
                "text": "", "code": code, "template_id": "sum-header",
                "ai_declaration": {"used": False, "tool": None, "purpose": None, "verified_by_student": True},
            }
            print(json.dumps(row, separators=(",", ":")), file=file)


def collect(path, prepare, method):
    summary = ImportSummary()
    with feature_stream(JSONLSource(path), prepare, summary) as rows:
        index = {row[method].submission_id: row[method] for row in rows}
    if summary.errors or summary.duplicate:
        raise ValueError(summary)
    return index


def measure(operation):
    times, peaks, retained = [], [], []
    for _ in range(REPEATS):
        gc.collect()
        start = perf_counter()
        result = operation()
        times.append(perf_counter() - start)
        del result
    for _ in range(REPEATS):
        gc.collect()
        tracemalloc.start()
        try:
            result = operation()
            current, peak = tracemalloc.get_traced_memory()
            retained.append(current)
            peaks.append(peak)
            del result
        finally:
            tracemalloc.stop()
    report = {}
    for key, values in (("seconds", times), ("peak_bytes", peaks), ("retained_bytes", retained)):
        report[key] = {"samples": values, "median": median(values)}
    return report


def profile(operation):
    profiler = cProfile.Profile()
    profiler.runcall(operation)
    stream = io.StringIO()
    stats = pstats.Stats(profiler, stream=stream).strip_dirs()
    for order in ("cumulative", "tottime"):
        stats.sort_stats(order).print_stats(15)
    return stream.getvalue().rstrip() + "\n"


def benchmark(output, inputs):
    output.mkdir(parents=True, exist_ok=True)
    inputs.mkdir(parents=True, exist_ok=True)
    files = {}
    for count in SIZES:
        path = inputs / f"load-{count}.jsonl"
        generate(path, count)
        files[count] = path
    assignments = load_assignments(DATA / "assignments.json")
    index, groups, settings = prepare_corpus(DATA)
    pairs = groups["tune"] + groups["evaluation"]
    report = {
        "python": sys.version, "os": platform.platform(), "machine": platform.machine(),
        "seed": SEED, "repeats": REPEATS, "settings": settings,
        "sha256": {n: hashlib.sha256(path.read_bytes()).hexdigest() for n, path in files.items()},
        "preparation": "JSONL read + validation + hashes + template + trigrams + index",
        "comparison": "48 labelled pairs from prepared index, including explanations, no file output",
        "measurement": "perf_counter and tracemalloc in separate runs, gc.collect before each",
        "methods": {},
    }
    for method in METHODS:
        prepare = extractor(assignments, (method,))
        results = {"pairs": measure(lambda: comparisons(index, pairs, method))}
        report["methods"][method] = results
        for count, path in files.items():
            def operation():
                return collect(path, prepare, method)

            sample = operation()
            if len(sample) != count or any(item.error for item in sample.values()):
                raise ValueError(f"Некорректная подготовка {path}")
            grams = sum(len(item.grams) for item in sample.values())
            del sample
            if count == 1000:
                (output / f"{method}.txt").write_text(profile(operation), encoding="utf-8")
            results[count] = {"grams": grams, **measure(operation)}
            print(method, count, results[count]["seconds"]["median"], flush=True)
    save(output / "measurements.json", report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, default=Path("build/load"))
    args = parser.parse_args()
    benchmark(args.output, args.inputs)

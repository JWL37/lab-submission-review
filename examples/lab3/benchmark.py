"""Два сравнения на одинаковых входах внутри каждой пары режимов."""

import argparse
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import cache
import json
import multiprocessing
from pathlib import Path
import platform
from statistics import median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from examples.lab2.benchmark import DATA, SEED, generate
from school_lab.corpus import read_rows
from school_lab.features import extractor
from school_lab.reports import load_assignments
from school_lab.submission import Submission, parse_submission, stable_hash

WORKERS = 3
DELAY = 0.05
CHUNK = 32


def delayed(number: int) -> tuple:
    sleep(DELAY)
    return number, number, None


@cache
def prepare_ast():
    return extractor(load_assignments(DATA / "assignments.json"), ("ast",))


def analyze_ast(item: Submission) -> tuple:
    result = prepare_ast()(item, item.content_hash)["ast"]
    return item.submission_id, stable_hash(sorted(result.grams)), result.error


def measure(operation, inputs, mode: str) -> tuple[list, dict]:
    start = perf_counter()
    if mode == "threads":
        with ThreadPoolExecutor(WORKERS) as pool:
            rows = list(pool.map(operation, inputs))
    elif mode == "processes":
        with ProcessPoolExecutor(WORKERS, mp_context=multiprocessing.get_context("spawn")) as pool:
            rows = list(pool.map(operation, inputs, chunksize=CHUNK))
    else:
        rows = list(map(operation, inputs))
    elapsed = perf_counter() - start
    return rows, {"seconds": elapsed, "throughput": len(rows) / elapsed,
                  "errors": sum(row[-1] is not None for row in rows)}


def compare(operation, inputs, mode: str, digest: str) -> dict:
    results = {"count": len(inputs), "input_hash": digest}
    reference = None
    for name in ("sequential", mode):
        samples = []
        for _ in range(3):
            prepare_ast.cache_clear()
            rows, sample = measure(operation, inputs, name)
            if reference is None:
                reference = rows
                results["result_hash"] = stable_hash(rows)
            if len(rows) != len(inputs) or rows != reference:
                raise ValueError("Различаются результаты обработки")
            samples.append(sample)
        results[name] = {"samples": samples,
                         "median": {k: median(s[k] for s in samples) for k in samples[0]}}
    return results


def benchmark() -> dict:
    with TemporaryDirectory() as folder:
        path = Path(folder) / "load.jsonl"
        generate(path, 5000)
        raw = read_rows(path)
    items = list(map(parse_submission, raw))
    numbers = list(range(20))
    return {
        "python": sys.version, "os": platform.platform(), "machine": platform.machine(),
        "workers": WORKERS, "seed": SEED, "delay_seconds": DELAY, "chunksize": CHUNK,
        "start_method": "spawn", "measurement": "Готовые входы, создание и закрытие пула, сбор итогов",
        "source": compare(delayed, numbers, "threads", stable_hash([numbers, DELAY])),
        "ast": compare(analyze_ast, items, "processes", stable_hash(raw)),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    file = parser.parse_args().output
    result = benchmark()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for load, mode in (("source", "threads"), ("ast", "processes")):
        for name in ("sequential", mode):
            print(load, name, result[load][name]["median"])

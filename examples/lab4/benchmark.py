"""Сопоставление лимитов и двух точек остановки на новых базах."""

import argparse
from contextlib import closing, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import platform
import random
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from plugins import PLUGINS
from school_lab.cli import main
from school_lab.diagnostics import diagnostics
from school_lab.sqlite_store import SQLiteJobs


HERE = Path(__file__).resolve().parent
DATA = HERE.parent
SEED = 3217


def invoke(*args, expected=0):
    stream = io.StringIO()
    with redirect_stdout(stream):
        code = main(list(map(str, args)), plugins=PLUGINS)
    if code != expected:
        raise RuntimeError(stream.getvalue())
    return json.loads(stream.getvalue())


def prepare(db, batch):
    invoke("submit", DATA / "submissions.jsonl", "--db", db)
    return ["analyze", "--db", db, "--batch", batch, "--assignments", DATA / "assignments.json"]


def measure(path, limit):
    db = path / f"limit-{limit}.db"
    args = prepare(db, HERE / "requests.jsonl")
    random.seed(SEED)
    start = perf_counter()
    response = invoke(*args, "--max-attempts", limit, expected=1)
    elapsed = perf_counter() - start
    stats = invoke("diagnostics", "--db", db)
    outcomes = [job["status"] for job in response["jobs"]]
    if outcomes != ["succeeded", "succeeded" if limit == 3 else "failed", "failed", "succeeded"]:
        raise RuntimeError(outcomes)
    return dict(limit=limit, wall_s=elapsed, jobs_per_second=stats["logical_jobs"] / elapsed,
                outcomes=outcomes, **stats)


def recover(path, point):
    db, calls = path / f"{point}.db", path / f"{point}.txt"
    batch = path / "single.jsonl"
    batch.write_text((HERE / "requests.jsonl").read_text().splitlines()[0] + "\n")
    args = prepare(db, batch)
    cmd = [sys.executable, HERE / "crash.py"]
    crash = subprocess.run([*cmd, point, calls, *args, "--max-attempts", "3"], timeout=15)
    if crash.returncode != {"before": 71, "after": 72}[point]:
        raise RuntimeError("Остановка в заданной точке не произошла")

    def reports():
        with closing(SQLiteJobs(db, readonly=True)) as store:
            return set(store.db.execute("SELECT report_id, payload_json FROM analysis_reports").fetchall())

    saved = reports()
    start = perf_counter()
    subprocess.run([*cmd, "normal", calls, *args, "--resume"], check=True,
                   stdout=subprocess.PIPE, timeout=15)
    elapsed = perf_counter() - start
    final = reports()
    with closing(SQLiteJobs(db, readonly=True)) as store:
        stats = diagnostics(store)
    repeated = len(calls.read_text().splitlines()) - 1
    if len(final) != 1 or saved - final or repeated != int(point == "before"):
        raise RuntimeError("Нарушена единственность или сохранность результата")
    return dict(point=point, recovery_s=elapsed, repeated_calls=repeated, lost=len(saved - final),
                duplicates=len(final) - 1, saved_before=len(saved), **stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    files = [DATA / "submissions.jsonl", DATA / "assignments.json", HERE / "requests.jsonl"]
    with TemporaryDirectory() as folder:
        root = Path(folder)
        result = dict(seed=SEED, python=platform.python_version(), system=platform.platform(),
                      sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
                      runs=[measure(root, n) for n in (1, 3)],
                      crashes=[recover(root, point) for point in ("before", "after")])
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(output.read_text())

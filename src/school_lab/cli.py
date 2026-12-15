"""Приём сдач и пакетный запуск проверок."""

import argparse
import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .intake import MemoryRepository, SubmissionService
from .jobs import JobError, MemoryJobs
from .reports import AnalysisContext, Assignment, load_assignments
from .runner import JobRunner
from .sources import JSONLSource, Record, import_source
from .submission import SubmissionError


def _request(record: Record, store: MemoryJobs, runner: JobRunner,
             assignments: dict[str, Assignment]) -> str:
    if record.error:
        raise record.error
    row = record.raw
    fields = {"submission_id", "analyzer_id"}
    if not isinstance(row, dict) or row.keys() != fields or not all(
        isinstance(value, str) and value.strip() for value in row.values()
    ):
        raise JobError("invalid_request", "Проверьте поля запроса анализа")
    item = store.get(row["submission_id"])
    if item is None:
        raise JobError("submission_not_found", "Сдача не найдена")
    assignment = assignments.get(item.assignment_id)
    if assignment is None:
        raise JobError("assignment_not_found", "Нет описания задания")
    return runner.submit(item.submission_id, row["analyzer_id"], AnalysisContext(assignment)).job_id


async def _batch(args: argparse.Namespace, store: MemoryJobs) -> dict:
    assignments = load_assignments(args.assignments)
    jobs, errors = [], []
    async with JobRunner(store, concurrency_limit=args.concurrency_limit,
                         queue_limit=args.queue_limit, timeout=args.timeout) as runner:
        with JSONLSource(args.batch).open() as records:
            for record in records:
                try:
                    job_id = _request(record, store, runner, assignments)
                except (JobError, SubmissionError) as error:
                    errors.append({"line_no": record.line_no, "code": error.code, "message": str(error)})
                else:
                    jobs.append((record.line_no, job_id))
                await asyncio.sleep(0)  # Передать управление работникам между запросами.
    return {"jobs": [{"line_no": n, **asdict(store.job(i))} for n, i in jobs], "errors": errors}


def _run(args: argparse.Namespace) -> int:
    if args.command == "import":
        summary = import_source(JSONLSource(args.path), SubmissionService(MemoryRepository()))
        print(json.dumps(asdict(summary)))
        return 1 if summary.errors else 0

    store = MemoryJobs()
    summary = import_source(JSONLSource(args.submissions), SubmissionService(store))
    result = asyncio.run(_batch(args, store))
    result["import"] = asdict(summary)
    print(json.dumps(result))
    return int(bool(summary.errors or result["errors"]) or
               any(job["status"] != "succeeded" for job in result["jobs"]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="school-lab")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("import", help="Принять работы из JSONL")
    command.add_argument("path", type=Path)
    analyze = commands.add_parser("analyze", help="Запустить пакет проверок")
    analyze.add_argument("--batch", type=Path, required=True)
    analyze.add_argument("--submissions", type=Path, required=True)
    analyze.add_argument("--assignments", type=Path, required=True)
    analyze.add_argument("--concurrency-limit", type=int, default=3)
    analyze.add_argument("--queue-limit", type=int, default=20)
    analyze.add_argument("--timeout", type=float, default=10)
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except (OSError, UnicodeDecodeError):
        error = {"code": "source_unavailable", "message": "Не удалось прочитать файл в UTF-8"}
    except ValueError as exc:
        error = {"code": "invalid_config", "message": str(exc)}
    print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

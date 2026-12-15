"""Приём сдач, запуск проверок и чтение сохранённой истории."""

import argparse
import asyncio
from contextlib import closing, nullcontext
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import sys

from .intake import MemoryRepository, Repository, SubmissionService
from .jobs import JobError, JobStore, MemoryJobs, existing
from .reports import AnalysisContext, Assignment, load_assignments
from .runner import JobRunner
from .sources import JSONLSource, MemorySource, Record, SubmissionSource, import_source
from .sqlite_store import SQLiteJobs
from .submission import SubmissionError


def _request(record: Record, store: JobStore, runner: JobRunner | None,
             assignments: dict[str, Assignment]) -> str:
    if record.error:
        raise record.error
    row = record.raw
    fields = {"submission_id", "analyzer_id"}
    if not isinstance(row, dict) or row.keys() not in (fields, fields | {"idempotency_key"}):
        raise JobError("invalid_request", "Проверьте поля запроса анализа")
    if not all(isinstance(v, str) and v.strip() for v in row.values()):
        raise JobError("invalid_request", "Нужны непустые строки")
    try:
        for value in row.values():
            value.encode("utf-8")
    except UnicodeEncodeError:
        raise JobError("invalid_request", "Нужны непустые строки UTF-8")
    item = store.get(row["submission_id"])
    if item is None:
        raise JobError("submission_not_found", "Сдача не найдена")
    assignment = assignments.get(item.assignment_id)
    if assignment is None:
        raise JobError("assignment_not_found", "Нет описания задания")
    context = AnalysisContext(assignment)
    key = row.get("idempotency_key")
    if runner is None:
        previous = existing(store, key, item, row["analyzer_id"], context.config_hash)
        if previous is None:
            raise JobError("executor_busy", "С этой базой уже работает исполнитель")
        return previous.job_id
    return runner.submit(item.submission_id, row["analyzer_id"], context, key).job_id


async def _batch(args: argparse.Namespace, store: JobStore, source: SubmissionSource,
                 owner: bool) -> dict:
    assignments = load_assignments(args.assignments)
    jobs, errors = [], []
    executor = JobRunner(store, concurrency_limit=args.concurrency_limit, queue_limit=args.queue_limit,
                         timeout=args.timeout) if owner else nullcontext(None)
    async with executor as runner:
        with source.open() as records:
            for record in records:
                try:
                    job_id = _request(record, store, runner, assignments)
                except (JobError, SubmissionError) as error:
                    errors.append({"line_no": record.line_no, "code": error.code, "message": str(error)})
                else:
                    jobs.append((record.line_no, job_id))
                await asyncio.sleep(0)  # Передать управление работникам между запросами.
    return {"jobs": [{"line_no": n, **asdict(store.job(i))} for n, i in jobs], "errors": errors}


def _analyze(args: argparse.Namespace) -> int:
    source: SubmissionSource
    if args.batch:
        source = JSONLSource(args.batch)
    else:
        source = MemorySource([{"submission_id": args.submission_id, "analyzer_id": args.analyzer,
                                "idempotency_key": args.key}])
    if args.db:
        with closing(SQLiteJobs(args.db)) as store, store.executor_lock() as owner:
            result = asyncio.run(_batch(args, store, source, owner))
    else:
        memory = MemoryJobs()
        summary = import_source(JSONLSource(args.submissions), SubmissionService(memory))
        result = asyncio.run(_batch(args, memory, source, True))
        result["import"] = asdict(summary)

    failed = any(job["status"] in ("failed", "cancelled", "timed_out") for job in result["jobs"])
    if args.batch:
        print(json.dumps(result))
    else:
        row = (result["errors"] or result["jobs"])[0]
        row.pop("line_no")
        print(json.dumps(row))
    return int(failed or bool(result["errors"]) or bool(result.get("import", {}).get("errors")))


def _import(path: Path, repository: Repository) -> int:
    summary = import_source(JSONLSource(path), SubmissionService(repository))
    print(json.dumps(asdict(summary)))
    return 1 if summary.errors else 0


def _run(args: argparse.Namespace) -> int:
    if args.command == "import":
        return _import(args.path, MemoryRepository())
    if args.command == "analyze":
        return _analyze(args)
    if args.command == "submit":
        with closing(SQLiteJobs(args.db, initialize=True)) as store:
            return _import(args.path, store)
    with closing(SQLiteJobs(args.db, readonly=True)) as store:
        data = store.job(args.job_id) if args.command == "status" else store.report(args.job_id)
        print(json.dumps(asdict(data)))
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="school-lab")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("import", help="Принять работы из JSONL в память")
    command.add_argument("path", type=Path)
    submit = commands.add_parser("submit", help="Сохранить сдачи из JSONL в SQLite")
    submit.add_argument("path", type=Path)
    submit.add_argument("--db", type=Path, required=True)
    for name, help_text in (("status", "Состояние задания"), ("report", "Сохранённый отчёт")):
        read = commands.add_parser(name, help=help_text)
        read.add_argument("job_id")
        read.add_argument("--db", type=Path, required=True)
    analyze = commands.add_parser("analyze", help="Запустить одну проверку или пакет")
    inputs = analyze.add_mutually_exclusive_group(required=True)
    inputs.add_argument("submission_id", nargs="?")
    inputs.add_argument("--batch", type=Path)
    storage = analyze.add_mutually_exclusive_group(required=True)
    storage.add_argument("--submissions", type=Path)
    storage.add_argument("--db", type=Path)
    analyze.add_argument("--analyzer")
    analyze.add_argument("--key")
    analyze.add_argument("--assignments", type=Path, required=True)
    analyze.add_argument("--concurrency-limit", type=int, default=3)
    analyze.add_argument("--queue-limit", type=int, default=20)
    analyze.add_argument("--timeout", type=float, default=10)
    args = parser.parse_args(argv)
    if args.command == "analyze":
        if args.batch and (args.analyzer is not None or args.key is not None):
            parser.error("В пакете анализатор и ключ задаются в каждой строке")
        if not args.batch and (not args.db or not args.analyzer or not args.key):
            parser.error("Для одной проверки нужны --db, --analyzer и --key")
    try:
        return _run(args)
    except JobError as exc:
        print(json.dumps({"code": exc.code, "message": str(exc)}), file=sys.stderr)
        return 1
    except sqlite3.Error:
        error = {"code": "storage_error", "message": "Проверьте путь и доступность базы SQLite"}
    except (OSError, UnicodeDecodeError):
        error = {"code": "source_unavailable", "message": "Не удалось прочитать файл в UTF-8"}
    except ValueError as exc:
        error = {"code": "invalid_config", "message": str(exc)}
    print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

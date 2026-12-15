"""Приём сдач, запуск проверок и чтение сохранённой истории."""

import argparse
import asyncio
from contextlib import closing, nullcontext
from dataclasses import asdict
import json
from pathlib import Path
import sqlite3
import sys

from .backup import copy_database
from .decisions import TeacherDecision, decide, feedback, history
from .diagnostics import Journal, diagnostics, outcome
from .intake import MemoryRepository, Repository, SubmissionService
from .jobs import JobError, JobStore, MemoryJobs, existing
from .reports import AnalysisContext, Assignment, load_assignments
from .review_similarity import similarity
from .runner import JobRunner, Plugin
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
                 owner: bool, journal: Journal | None) -> dict:
    assignments = load_assignments(args.assignments)
    jobs, errors = [], []
    executor = JobRunner(store, concurrency_limit=args.concurrency_limit, queue_limit=args.queue_limit,
                         timeout=args.timeout, plugins=args.plugins, emit=journal,
                         resume=args.resume, max_attempts=args.max_attempts or 1) if owner else nullcontext(None)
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
    rows = []
    for line, job_id in jobs:
        if args.resume or args.max_attempts is not None:
            data = outcome(store.chain(job_id))
            if runner and data["root_job_id"] in runner.rejections:
                errors.append({"line_no": line, "code": "queue_full", "message": "Нет места для повтора"})
        else:
            data = asdict(store.job(job_id))
        rows.append({"line_no": line, **data})
    return {"jobs": rows, "errors": errors}


def _process(args, store, source, owner=True):
    if args.resume and not owner:
        raise JobError("executor_busy", "С этой базой уже работает исполнитель")
    output = args.log_file.open("a", encoding="utf-8") if args.log_file else nullcontext(None)
    with output as stream:
        journal = Journal(store, stream) if stream else None
        if journal and isinstance(store, SQLiteJobs):
            for job_id in store.interrupted:
                journal("interrupted", job_id)
        return asyncio.run(_batch(args, store, source, owner, journal))


def _analyze(args: argparse.Namespace) -> int:
    source: SubmissionSource
    if args.batch:
        source = JSONLSource(args.batch)
    else:
        source = MemorySource([{"submission_id": args.submission_id, "analyzer_id": args.analyzer,
                                "idempotency_key": args.key}])
    if args.db:
        with closing(SQLiteJobs(args.db)) as store, store.executor_lock() as owner:
            result = _process(args, store, source, owner)
    else:
        memory = MemoryJobs()
        summary = import_source(JSONLSource(args.submissions), SubmissionService(memory))
        result = _process(args, memory, source)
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
    if args.command in ("backup", "restore"):
        source, target = (args.db, args.output) if args.command == "backup" else (args.input, args.db)
        copy_database(source, target)
        print(json.dumps({"path": str(target), "bytes": target.stat().st_size}))
        return 0
    if args.command == "import":
        return _import(args.path, MemoryRepository())
    if args.command == "analyze":
        return _analyze(args)
    if args.command == "submit":
        with closing(SQLiteJobs(args.db, initialize=True)) as store:
            return _import(args.path, store)
    if args.command == "similarity":
        config = load_assignments(args.assignments) if args.assignments else None
        with closing(SQLiteJobs(args.db, readonly=config is None)) as store:
            result = similarity(store, args.report_id, config, args.k)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "decide":
        decision = TeacherDecision(args.report_id, args.teacher_id, args.outcome,
                                   args.rationale, args.public_comment)
        with closing(SQLiteJobs(args.db)) as store:
            decide(store, decision)
        print(json.dumps(asdict(decision), ensure_ascii=False))
        return 0
    with closing(SQLiteJobs(args.db, readonly=True)) as store:
        if args.command == "decisions":
            print(json.dumps([asdict(d) for d in history(store, args.report_id)], ensure_ascii=False))
            return 0
        if args.command == "feedback":
            print(json.dumps(feedback(store, args.report_id, args.student_id), ensure_ascii=False))
            return 0
        if args.command == "diagnostics":
            print(json.dumps(diagnostics(store)))
            return 0
        data = store.job(args.job_id) if args.command == "status" else store.report(args.job_id)
        print(json.dumps(asdict(data)))
        return 0


def main(argv: list[str] | None = None, *, plugins: dict[str, Plugin] | None = None) -> int:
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
    for name, help_text in (("similarity", "Сравнить сдачу с другими работами для преподавателя"),
                            ("decide", "Добавить решение преподавателя"),
                            ("decisions", "Прочитать историю решений"),
                            ("feedback", "Показать отзыв владельцу сдачи")):
        review = commands.add_parser(name, help=help_text)
        review.add_argument("report_id")
        review.add_argument("--db", type=Path, required=True)
        if name == "similarity":
            review.add_argument("--assignments", type=Path,
                                help="Задания для расчёта. Без файла только чтение сохранённых пар")
            review.add_argument("-k", type=int, default=3, help="Число ближайших работ на метод (по умолчанию 3)")
        elif name == "decide":
            review.add_argument("--teacher-id", required=True)
            review.add_argument("--outcome", required=True)
            review.add_argument("--rationale", default="")
            review.add_argument("--public-comment", default="")
        elif name == "feedback":
            review.add_argument("--student-id", required=True)
    backup = commands.add_parser("backup", help="Создать резервную копию SQLite")
    backup.add_argument("--db", type=Path, required=True)
    backup.add_argument("--output", type=Path, required=True)
    restore = commands.add_parser("restore", help="Восстановить SQLite в новый файл")
    restore.add_argument("--input", type=Path, required=True)
    restore.add_argument("--db", type=Path, required=True)
    diag = commands.add_parser("diagnostics", help="Сводка сохранённых попыток")
    diag.add_argument("--db", type=Path, required=True)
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
    analyze.add_argument("--max-attempts", type=int, help="Лимит новой цепочки, включая первый запуск")
    analyze.add_argument("--resume", action="store_true", help="Продолжить пакет по журналу SQLite")
    analyze.add_argument("--log-file", type=Path, help="Журнал событий в формате JSONL")
    args = parser.parse_args(argv)
    args.plugins = plugins
    if args.command == "similarity" and args.k < 1:
        parser.error("Нужно положительное целое k")
    if args.command == "analyze":
        if args.max_attempts is not None and not 1 <= args.max_attempts <= 2**63 - 1:
            parser.error("Нужен положительный целый лимит попыток в диапазоне SQLite")
        if args.resume and not (args.batch and args.db):
            parser.error("Для --resume требуются --batch и --db")
        if args.log_file:
            for path in (args.db, args.batch, args.submissions, args.assignments):
                if path and (args.log_file.resolve() == path.resolve() or
                             args.log_file.exists() and path.exists() and args.log_file.samefile(path)):
                    parser.error("Для журнала нужен отдельный файл")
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

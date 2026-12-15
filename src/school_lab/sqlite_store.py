"""Локальная история проверок. Соединение принадлежит координатору CLI."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import json
from pathlib import Path
import sqlite3

from .jobs import AnalysisJob, JobError, Status, now
from .reports import AnalysisReport, Evidence, Finding
from .submission import Submission, SubmissionError, parse_submission


_SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    submission_id TEXT PRIMARY KEY,
    submission_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    UNIQUE (submission_id, submission_hash)
);
CREATE TABLE IF NOT EXISTS analysis_jobs (
    job_id TEXT PRIMARY KEY,
    submission_id TEXT NOT NULL,
    submission_hash TEXT NOT NULL,
    analyzer_id TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE CHECK(length(trim(idempotency_key)) > 0),
    attempt_no INTEGER NOT NULL CHECK(attempt_no > 0),
    status TEXT NOT NULL CHECK(status IN
        ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'timed_out')),
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    error_code TEXT,
    FOREIGN KEY (submission_id, submission_hash) REFERENCES submissions(submission_id, submission_hash),
    UNIQUE (submission_hash, analyzer_id, config_hash, attempt_no)
);
CREATE TABLE IF NOT EXISTS analysis_reports (
    report_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL UNIQUE REFERENCES analysis_jobs(job_id),
    payload_json TEXT NOT NULL
);
"""


def _decode_report(payload: str) -> AnalysisReport:
    data = json.loads(payload)
    findings = []
    for row in data.pop("findings"):
        links = tuple(Evidence(**link) for link in row.pop("evidence"))
        findings.append(Finding(**row, evidence=links))
    return AnalysisReport(**data, findings=tuple(findings))


class SQLiteJobs:
    requires_key = True

    def __init__(self, path: Path, *, initialize: bool = False, readonly: bool = False) -> None:
        self.path = path.resolve()
        mode = "ro" if readonly else "rwc" if initialize else "rw"
        self.db = sqlite3.connect(f"{self.path.as_uri()}?mode={mode}", uri=True)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA foreign_keys = ON")
            if initialize:
                self.db.executescript(_SCHEMA)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self.db.close()

    def get(self, submission_id: str) -> Submission | None:
        row = self.db.execute("SELECT payload_json FROM submissions WHERE submission_id = ?",
                              (submission_id,)).fetchone()
        return parse_submission(json.loads(row[0])) if row else None

    def add(self, submission: Submission) -> None:
        try:
            with self.db:
                self.db.execute("INSERT INTO submissions VALUES (?, ?, ?)", (
                    submission.submission_id, submission.content_hash, json.dumps(asdict(submission)),
                ))
        except sqlite3.IntegrityError as exc:
            raise SubmissionError("conflict", "submission_id", "Версия уже сохранена") from exc

    def job(self, job_id: str) -> AnalysisJob:
        row = self.db.execute("SELECT * FROM analysis_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise JobError("job_not_found", "Задание не найдено")
        return AnalysisJob(**row)

    def report(self, job_id: str) -> AnalysisReport:
        job = self.job(job_id)
        row = self.db.execute("SELECT payload_json FROM analysis_reports WHERE job_id = ?",
                              (job_id,)).fetchone()
        if not row or job.status != "succeeded":
            raise JobError("report_unavailable", "Нет готового отчёта")
        return _decode_report(row[0])

    def find(self, key: str) -> AnalysisJob | None:
        row = self.db.execute("SELECT * FROM analysis_jobs WHERE idempotency_key = ?",
                              (key,)).fetchone()
        return AnalysisJob(**row) if row else None

    def create(self, item: Submission, analyzer: str, config: str, key: str) -> AnalysisJob:
        if not key.strip():
            raise JobError("invalid_request", "Нужен непустой ключ")
        payload = item.content_hash, analyzer, config
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                number = self.db.execute("""
                    SELECT coalesce(max(attempt_no), 0) + 1 FROM analysis_jobs
                    WHERE submission_hash = ? AND analyzer_id = ? AND config_hash = ?
                """, payload).fetchone()[0]
                job = AnalysisJob(item.submission_id, *payload, number, key)
                self.db.execute("""
                    INSERT INTO analysis_jobs
                    (job_id, submission_id, submission_hash, analyzer_id, config_hash,
                     idempotency_key, attempt_no, status, created_at)
                    VALUES (:job_id, :submission_id, :submission_hash, :analyzer_id, :config_hash,
                            :idempotency_key, :attempt_no, :status, :created_at)
                """, asdict(job))
        except sqlite3.IntegrityError as exc:
            raise JobError("invalid_request", "Нужны принятая сдача и свободный ключ") from exc
        return job

    def update(self, job_id: str, status: Status, error: str | None = None,
               report: AnalysisReport | None = None) -> None:
        current = self.job(job_id)
        updated = current.transition(status, error)
        updated.check_report(report)
        try:
            with self.db:
                if report is not None:
                    self.db.execute("INSERT INTO analysis_reports VALUES (?, ?, ?)",
                                    (report.report_id, job_id, json.dumps(asdict(report), allow_nan=False)))
                changed = self.db.execute("""
                    UPDATE analysis_jobs SET status=?, started_at=?, finished_at=?, error_code=?
                    WHERE job_id=? AND status=?
                """, (status, updated.started_at, updated.finished_at, error, job_id, current.status))
                if changed.rowcount != 1:
                    raise JobError("invalid_transition", "Состояние уже изменилось")
        except sqlite3.Error as exc:
            raise JobError("storage_error", "Не удалось записать результат") from exc

    @contextmanager
    def executor_lock(self) -> Iterator[bool]:
        """При занятой блокировке доступны только повторы уже известных ключей."""
        with self.path.with_name(self.path.name + ".lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            with self.db:
                self.db.execute("""
                    UPDATE analysis_jobs SET status='failed', error_code='interrupted', finished_at=?
                    WHERE status IN ('queued', 'running')
                """, (now(),))
            yield True

"""Локальная история проверок. Соединение принадлежит координатору CLI."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from .jobs import AnalysisJob, Chain, JobError, Status, check_limit, check_replay, now
from .retry import category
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
CREATE TABLE IF NOT EXISTS analysis_chains (
    correlation_id TEXT PRIMARY KEY,
    root_id TEXT NOT NULL UNIQUE REFERENCES analysis_jobs(job_id),
    max_attempts INTEGER NOT NULL CHECK(max_attempts > 0),
    analyzer_version TEXT,
    stop_reason TEXT,
    report_id TEXT UNIQUE REFERENCES analysis_reports(report_id)
);
CREATE TABLE IF NOT EXISTS chain_attempts (
    job_id TEXT PRIMARY KEY REFERENCES analysis_jobs(job_id),
    correlation_id TEXT NOT NULL REFERENCES analysis_chains(correlation_id),
    position INTEGER NOT NULL CHECK(position > 0),
    category TEXT,
    duration_ms REAL,
    UNIQUE (correlation_id, position)
);
CREATE TABLE IF NOT EXISTS teacher_decisions (
    seq INTEGER PRIMARY KEY,
    decision_id TEXT NOT NULL UNIQUE,
    report_id TEXT NOT NULL REFERENCES analysis_reports(report_id),
    teacher_id TEXT NOT NULL CHECK(length(trim(teacher_id)) > 0),
    outcome TEXT NOT NULL CHECK(outcome IN ('no_issue','needs_clarification','policy_violation')),
    rationale TEXT NOT NULL CHECK(outcome != 'policy_violation' OR length(trim(rationale)) > 0),
    public_comment TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS decisions_by_report ON teacher_decisions(report_id, seq);
CREATE TABLE IF NOT EXISTS review_similarity (
    report_id TEXT PRIMARY KEY NOT NULL REFERENCES analysis_reports(report_id),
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
            if not readonly:
                if not initialize:
                    self.db.execute("SELECT job_id FROM analysis_jobs LIMIT 0")
                self.db.executescript(_SCHEMA)
            tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.has_chains = "analysis_chains" in tables
            self.has_decisions = "teacher_decisions" in tables
            self.has_similarity = "review_similarity" in tables
            self.interrupted: list[str] = []
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self.db.close()

    def get(self, submission_id: str) -> Submission | None:
        row = self.db.execute("SELECT payload_json FROM submissions WHERE submission_id = ?",
                              (submission_id,)).fetchone()
        return parse_submission(json.loads(row[0])) if row else None

    def submissions(self) -> Iterator[Submission]:
        """Один курсор сохраняет согласованный снимок на время перебора."""
        for sid, digest, payload in self.db.execute(
            "SELECT submission_id, submission_hash, payload_json FROM submissions ORDER BY submission_id"
        ):
            item = parse_submission(json.loads(payload))
            if item.submission_id != sid or item.content_hash != digest:
                raise JobError("conflict", "Содержимое версии не соответствует записи")
            yield item

    def published_job(self, report_id: str) -> AnalysisJob:
        row = self.db.execute("""
            SELECT j.* FROM analysis_reports r JOIN analysis_jobs j USING (job_id)
            WHERE r.report_id=? AND j.status='succeeded'
        """, (report_id,)).fetchone()
        if row is None:
            raise JobError("report_not_found", "Опубликованный отчёт не найден")
        return AnalysisJob(**row)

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

    def chain(self, job_id: str) -> Chain:
        row = self.db.execute("""
            SELECT c.* FROM analysis_chains c JOIN chain_attempts a USING (correlation_id)
            WHERE a.job_id=?
        """, (job_id,)).fetchone() if self.has_chains else None
        if row is None:
            job = self.job(job_id)
            saved = self.report(job_id) if job.status == "succeeded" else None
            return Chain(job_id, 1, saved.analyzer_version if saved else None,
                         (job,), report_id=saved.report_id if saved else None)
        jobs = self.db.execute("""
            SELECT j.* FROM chain_attempts a JOIN analysis_jobs j USING (job_id)
            WHERE a.correlation_id=? ORDER BY a.position
        """, (row["correlation_id"],))
        return Chain(row["correlation_id"], row["max_attempts"], row["analyzer_version"],
                     tuple(AnalysisJob(**j) for j in jobs), bool(row["stop_reason"]), row["report_id"])

    def stop_retries(self, job_id: str) -> None:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            chain = self.chain(job_id)
            if chain.retryable:
                self.db.execute("UPDATE analysis_chains SET stop_reason='cancelled' WHERE correlation_id=?",
                                (chain.correlation_id,))

    def create(self, item: Submission, analyzer: str, config: str, key: str, *,
               limit: int = 1, version: str | None = None, previous: str | None = None) -> AnalysisJob:
        check_limit(limit)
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
                if previous is None:
                    cid, position = str(uuid4()), 1
                    self.db.execute("""
                        INSERT INTO analysis_chains (correlation_id,root_id,max_attempts,analyzer_version)
                        VALUES (?,?,?,?)
                    """, (cid, job.job_id, limit, version))
                else:
                    chain = self.chain(previous)
                    chain.check_next(previous, payload, version)
                    cid, position = chain.correlation_id, len(chain.jobs) + 1
                self.db.execute("INSERT INTO chain_attempts(job_id,correlation_id,position) VALUES (?,?,?)",
                                (job.job_id, cid, position))
        except sqlite3.IntegrityError as exc:
            raise JobError("invalid_request", "Нужны принятая сдача и свободный ключ") from exc
        return job

    def update(self, job_id: str, status: Status, error: str | None = None,
               report: AnalysisReport | None = None, *, duration: float | None = None) -> AnalysisReport | None:
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                current = self.job(job_id)
                if current.status == status == "succeeded" and error is None:
                    return check_replay(self.report(job_id), report)
                if report is not None and self.chain(job_id).report_id is not None:
                    raise JobError("conflict", "Цепочка уже завершена")
                updated = current.transition(status, error)
                updated.check_report(report)
                if report is not None:
                    self.db.execute("INSERT INTO analysis_reports VALUES (?, ?, ?)",
                                    (report.report_id, job_id, json.dumps(asdict(report), allow_nan=False)))
                    claimed = self.db.execute("""
                        UPDATE analysis_chains SET report_id=? WHERE report_id IS NULL
                        AND correlation_id=(SELECT correlation_id FROM chain_attempts WHERE job_id=?)
                    """, (report.report_id, job_id))
                    if claimed.rowcount != 1:
                        raise JobError("conflict", "Не удалось связать результат с цепочкой")
                self.db.execute("UPDATE chain_attempts SET category=?, duration_ms=? WHERE job_id=?",
                                (category(error), duration, job_id))
                changed = self.db.execute("""
                    UPDATE analysis_jobs SET status=?, started_at=?, finished_at=?, error_code=?
                    WHERE job_id=? AND status=?
                """, (status, updated.started_at, updated.finished_at, error, job_id, current.status))
                if changed.rowcount != 1:
                    raise JobError("invalid_transition", "Состояние уже изменилось")
            return report
        except sqlite3.Error as exc:
            if report is not None:
                # После ошибки подтверждения исход определяет независимый читатель.
                saved = self._confirmed(job_id, report)
                if saved is not None:
                    return saved
                if getattr(exc, "sqlite_errorname", "") in ("SQLITE_CONSTRAINT_PRIMARYKEY",
                                                            "SQLITE_CONSTRAINT_UNIQUE"):
                    raise JobError("conflict", "Идентификатор отчёта занят") from exc
            raise JobError("storage_error", "Не удалось записать результат") from exc

    def _confirmed(self, job_id: str, expected: AnalysisReport) -> AnalysisReport | None:
        reader = SQLiteJobs(self.path, readonly=True)
        try:
            if reader.job(job_id).status == "succeeded":
                return check_replay(reader.report(job_id), expected)
            return None
        finally:
            reader.close()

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
                self.db.execute("BEGIN IMMEDIATE")
                self.interrupted = [row[0] for row in self.db.execute("""
                    UPDATE analysis_jobs SET status='failed', error_code='interrupted', finished_at=?
                    WHERE status IN ('queued', 'running')
                    RETURNING job_id
                """, (now(),))]
            yield True

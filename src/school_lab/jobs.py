"""Состояние одной попытки анализа принятой версии."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Literal, Protocol
from uuid import uuid4

from .intake import MemoryRepository, Repository
from .reports import AnalysisReport
from .submission import Submission
from .retry import category

type Status = Literal["queued", "running", "succeeded", "failed", "cancelled", "timed_out"]


def now() -> str:
    return datetime.now(UTC).isoformat()


class JobError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class AnalysisJob:
    submission_id: str
    submission_hash: str
    analyzer_id: str
    config_hash: str
    attempt_no: int
    idempotency_key: str = field(default_factory=lambda: str(uuid4()))
    job_id: str = field(default_factory=lambda: str(uuid4()))
    status: Status = "queued"
    created_at: str = field(default_factory=now)
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None

    @property
    def payload(self) -> tuple[str, str, str]:
        return self.submission_hash, self.analyzer_id, self.config_hash

    def transition(self, status: Status, error: str | None = None) -> AnalysisJob:
        if self.status == "queued" and status == "running" and error is None:
            return replace(self, status=status, started_at=now())
        allowed = (
            self.status == "queued" and status == "cancelled"
            or self.status == "queued" and status == "failed" and error == "interrupted"
            or self.status == "running" and status in ("succeeded", "failed", "cancelled", "timed_out")
        )
        if not allowed or (status == "succeeded") != (error is None):
            raise JobError("invalid_transition", f"Недопустимый переход {self.status} -> {status}")
        return replace(self, status=status, finished_at=now(), error_code=error)

    def check_report(self, report: AnalysisReport | None) -> None:
        if (self.status == "succeeded") != (report is not None):
            raise JobError("invalid_report", "Отчёт обязателен только для успешной попытки")
        if report is not None and (
            self.submission_id != report.submission_id
            or self.payload != (report.submission_hash, report.analyzer_id, report.config_hash)
        ):
            raise JobError("invalid_report", "Отчёт относится к другой попытке анализа")


@dataclass(frozen=True, slots=True)
class Chain:
    correlation_id: str
    limit: int
    version: str | None
    jobs: tuple[AnalysisJob, ...]
    stopped: bool = False
    report_id: str | None = None

    @property
    def latest(self) -> AnalysisJob:
        return self.jobs[-1]

    @property
    def retryable(self) -> bool:
        error = self.latest.error_code
        return (not self.stopped and self.report_id is None and len(self.jobs) < self.limit
                and self.latest.status == "failed"
                and (category(error) == "transient" or error == "interrupted"))

    @property
    def status(self) -> Status:
        return "cancelled" if self.stopped else self.latest.status

    def check_next(self, previous: str, payload: tuple[str, str, str], version: str | None) -> None:
        if (not self.retryable or self.latest.job_id != previous or self.latest.payload != payload
                or self.version != version):
            raise JobError("conflict", "Продолжение цепочки недопустимо")


def check_limit(limit: int) -> None:
    if type(limit) is not int or not 1 <= limit <= 2**63 - 1:
        raise ValueError("Нужен положительный целый лимит попыток в диапазоне SQLite")


def check_replay(saved: AnalysisReport, report: AnalysisReport | None) -> AnalysisReport:
    if saved != report:
        raise JobError("conflict", "Опубликованный отчёт нельзя заменить")
    return saved


class JobStore(Repository, Protocol):
    requires_key: bool

    def find(self, key: str) -> AnalysisJob | None: ...
    def chain(self, job_id: str) -> Chain: ...
    def stop_retries(self, job_id: str) -> None: ...
    def create(self, item: Submission, analyzer: str, config: str, key: str, *,
               limit: int = 1, version: str | None = None, previous: str | None = None) -> AnalysisJob: ...
    def job(self, job_id: str) -> AnalysisJob: ...
    def report(self, job_id: str) -> AnalysisReport: ...
    def update(self, job_id: str, status: Status, error: str | None = None,
               report: AnalysisReport | None = None, *, duration: float | None = None) -> AnalysisReport | None: ...


def existing(store: JobStore, key: str | None, item: Submission, analyzer: str,
             config: str) -> AnalysisJob | None:
    if not isinstance(key, str) or not key.strip():
        raise JobError("invalid_key", "Нужен непустой ключ запуска")
    previous = store.find(key)
    if previous and previous.payload != (item.content_hash, analyzer, config):
        raise JobError("conflict", "Ключ уже использован для другого запроса")
    return previous


class MemoryJobs(MemoryRepository):
    requires_key = False

    def __init__(self) -> None:
        super().__init__()
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}
        self._chains: dict[str, Chain] = {}
        self._links: dict[str, str] = {}
        self._keys: dict[str, str] = {}
        self._counts: dict[tuple[str, str, str], int] = {}

    def find(self, key: str) -> AnalysisJob | None:
        return self.job(self._keys[key]) if key in self._keys else None

    def create(self, item: Submission, analyzer: str, config: str, key: str, *,
               limit: int = 1, version: str | None = None, previous: str | None = None) -> AnalysisJob:
        check_limit(limit)
        if not key.strip() or key in self._keys or self.get(item.submission_id) != item:
            raise JobError("invalid_request", "Нужны принятая сдача и свободный ключ")
        payload = item.content_hash, analyzer, config
        number = self._counts.get(payload, 0) + 1
        job = AnalysisJob(item.submission_id, *payload, number, key)
        if previous is None:
            chain = Chain(str(uuid4()), limit, version, ())
        else:
            chain = self.chain(previous)
            chain.check_next(previous, payload, version)
        self._links[job.job_id] = chain.correlation_id
        self._chains[chain.correlation_id] = replace(chain, jobs=(*chain.jobs, job))
        self._counts[payload] = number
        self._keys[key] = job.job_id
        self._jobs[job.job_id] = job
        return job

    def chain(self, job_id: str) -> Chain:
        self.job(job_id)
        return self._chains[self._links[job_id]]

    def stop_retries(self, job_id: str) -> None:
        chain = self.chain(job_id)
        if chain.retryable:
            self._chains[chain.correlation_id] = replace(chain, stopped=True)

    def job(self, job_id: str) -> AnalysisJob:
        if job_id not in self._jobs:
            raise JobError("job_not_found", "Задание не найдено")
        return self._jobs[job_id]

    def report(self, job_id: str) -> AnalysisReport:
        self.job(job_id)
        if job_id not in self._reports:
            raise JobError("report_unavailable", "Нет готового отчёта")
        return self._reports[job_id]

    def update(self, job_id: str, status: Status, error: str | None = None,
               report: AnalysisReport | None = None, *, duration: float | None = None) -> AnalysisReport | None:
        current = self.job(job_id)
        if current.status == status == "succeeded" and error is None:
            return check_replay(self.report(job_id), report)
        chain = self.chain(job_id)
        if status == "succeeded" and chain.report_id is not None:
            raise JobError("conflict", "Цепочка уже завершена")
        updated = current.transition(status, error)
        updated.check_report(report)
        if report is not None:
            if any(r.report_id == report.report_id for r in self._reports.values()):
                raise JobError("conflict", "Идентификатор отчёта занят")
            self._reports[job_id] = report
        self._jobs[job_id] = updated
        self._chains[chain.correlation_id] = replace(
            chain, jobs=(*chain.jobs[:-1], updated), report_id=report.report_id if report else None,
        )
        return report

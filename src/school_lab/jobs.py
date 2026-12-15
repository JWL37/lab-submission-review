"""Состояние одной попытки анализа принятой версии."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from .intake import MemoryRepository
from .reports import AnalysisReport
from .submission import Submission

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
    job_id: str = field(default_factory=lambda: str(uuid4()))
    status: Status = "queued"
    created_at: str = field(default_factory=now)
    started_at: str | None = None
    finished_at: str | None = None
    error_code: str | None = None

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


class MemoryJobs(MemoryRepository):
    def __init__(self) -> None:
        super().__init__()
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}

    def create(self, item: Submission, analyzer: str, config: str) -> AnalysisJob:
        job = AnalysisJob(item.submission_id, item.content_hash, analyzer, config, 1)
        self._jobs[job.job_id] = job
        return job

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
               report: AnalysisReport | None = None) -> None:
        updated = self.job(job_id).transition(status, error)
        if (status == "succeeded") != (report is not None):
            raise JobError("invalid_report", "Отчёт обязателен только для успешной попытки")
        if report is not None:
            self._reports[job_id] = report
        self._jobs[job_id] = updated

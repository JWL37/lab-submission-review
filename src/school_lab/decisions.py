"""Ручной разбор опубликованных отчётов в локальной базе."""

from dataclasses import asdict, dataclass, field
from typing import Literal
from uuid import uuid4

from .jobs import JobError, now
from .sqlite_store import SQLiteJobs


@dataclass(frozen=True, slots=True)
class TeacherDecision:
    report_id: str
    teacher_id: str
    outcome: Literal["no_issue", "needs_clarification", "policy_violation"]
    rationale: str = ""
    public_comment: str = ""
    decision_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: str = field(default_factory=now)

    def __post_init__(self):
        if not self.teacher_id.strip():
            raise JobError("invalid_teacher", "Требуется идентификатор преподавателя")
        if self.outcome not in ("no_issue", "needs_clarification", "policy_violation"):
            raise JobError("invalid_outcome", "Неизвестный исход разбора")
        if self.outcome == "policy_violation" and not self.rationale.strip():
            raise JobError("missing_rationale", "Обоснуйте решение о нарушении")


def _published(store: SQLiteJobs, report_id: str):
    row = store.db.execute("""
        SELECT j.job_id, j.submission_id FROM analysis_reports r
        JOIN analysis_jobs j USING (job_id)
        WHERE r.report_id=? AND j.status='succeeded'
    """, (report_id,)).fetchone()
    if row is None:
        raise JobError("report_not_found", "Опубликованный отчёт не найден")
    return row


def decide(store: SQLiteJobs, decision: TeacherDecision) -> None:
    with store.db:
        _published(store, decision.report_id)
        store.db.execute("""
            INSERT INTO teacher_decisions
                (decision_id, report_id, teacher_id, outcome, rationale, public_comment, created_at)
            VALUES (:decision_id, :report_id, :teacher_id, :outcome, :rationale, :public_comment, :created_at)
        """, asdict(decision))


def history(store: SQLiteJobs, report_id: str) -> list[TeacherDecision]:
    _published(store, report_id)
    if not store.has_decisions:
        return []
    return [TeacherDecision(**row) for row in store.db.execute("""
        SELECT decision_id, report_id, teacher_id, outcome, rationale, public_comment, created_at
        FROM teacher_decisions WHERE report_id=? ORDER BY seq
    """, (report_id,))]


def feedback(store: SQLiteJobs, report_id: str, student_id: str) -> dict:
    job_id, submission_id = _published(store, report_id)
    item = store.get(submission_id)
    if item is None or item.student_id != student_id:
        raise JobError("not_owner", "Сдача не принадлежит указанному студенту")
    # Закрытые поля вообще не выбираются из истории решений.
    row = store.db.execute("""
        SELECT outcome, public_comment FROM teacher_decisions
        WHERE report_id=? ORDER BY seq DESC LIMIT 1
    """, (report_id,)).fetchone() if store.has_decisions else None
    return {"report": asdict(store.report(job_id)), "outcome": row[0] if row else None,
            "public_comment": row[1] if row else None}

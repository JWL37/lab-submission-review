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


def decide(store: SQLiteJobs, decision: TeacherDecision) -> None:
    with store.db:
        store.published_job(decision.report_id)
        store.db.execute("""
            INSERT INTO teacher_decisions
                (decision_id, report_id, teacher_id, outcome, rationale, public_comment, created_at)
            VALUES (:decision_id, :report_id, :teacher_id, :outcome, :rationale, :public_comment, :created_at)
        """, asdict(decision))


def history(store: SQLiteJobs, report_id: str) -> list[TeacherDecision]:
    store.published_job(report_id)
    if not store.has_decisions:
        return []
    return [TeacherDecision(**row) for row in store.db.execute("""
        SELECT decision_id, report_id, teacher_id, outcome, rationale, public_comment, created_at
        FROM teacher_decisions WHERE report_id=? ORDER BY seq
    """, (report_id,))]


def feedback(store: SQLiteJobs, report_id: str, student_id: str) -> dict:
    job = store.published_job(report_id)
    item = store.get(job.submission_id)
    if item is None or item.student_id != student_id:
        raise JobError("not_owner", "Сдача не принадлежит указанному студенту")
    # Закрытые поля вообще не выбираются из истории решений.
    row = store.db.execute("""
        SELECT outcome, public_comment FROM teacher_decisions
        WHERE report_id=? ORDER BY seq DESC LIMIT 1
    """, (report_id,)).fetchone() if store.has_decisions else None
    return {"report": asdict(store.report(job.job_id)), "outcome": row[0] if row else None,
            "public_comment": row[1] if row else None}

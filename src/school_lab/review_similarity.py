"""Сравнения для преподавателя. Один неизменяемый набор на опубликованный отчёт."""

from dataclasses import asdict
import json

from .comparison import compare, rank_pairs
from .corpus import eligible
from .features import extractor
from .jobs import JobError
from .reports import AnalysisContext, Assignment
from .sqlite_store import SQLiteJobs
from .submission import Submission


def _calculate(store: SQLiteJobs, item: Submission, assignment: Assignment) -> dict:
    prepare = extractor({item.assignment_id: assignment})
    left = prepare(item, item.content_hash)
    pairs = {method: [] for method in left}
    for candidate in store.submissions():
        if eligible(item, candidate):
            right = prepare(candidate, candidate.content_hash)
            for method in left:
                pairs[method].append(compare(left[method], right[method]))
    return {"version": 1, "submission_id": item.submission_id,
            "submission_hash": item.content_hash, "pairs": pairs}


def _snapshot(store: SQLiteJobs, rid: str, item: Submission, assignment: Assignment | None) -> dict:
    query = "SELECT payload_json FROM review_similarity WHERE report_id=?"
    row = store.db.execute(query, (rid,)).fetchone() if store.has_similarity else None
    if row is None:
        if assignment is None:
            raise JobError("similarity_not_found", "Сравнение ещё не проводилось")
        payload = json.dumps(_calculate(store, item, assignment), ensure_ascii=False)
        # При одновременном расчёте оба процесса читают первую зафиксированную версию.
        with store.db:
            store.db.execute("""
                INSERT INTO review_similarity (report_id, payload_json) VALUES (?, ?)
                ON CONFLICT(report_id) DO NOTHING
            """, (rid, payload))
        row = store.db.execute(query, (rid,)).fetchone()
    data = json.loads(row[0])
    if (data["version"] != 1 or data["submission_id"] != item.submission_id
            or data["submission_hash"] != item.content_hash):
        raise JobError("conflict", "Сохранённые сравнения не соответствуют версии")
    return data["pairs"]


def similarity(store: SQLiteJobs, report_id: str, assignments: dict[str, Assignment] | None = None,
               k: int = 3) -> dict:
    """Без конфигурации доступно только чтение ранее сохранённых сравнений."""
    if type(k) is not int or k < 1:
        raise ValueError("Нужно положительное целое k")
    job = store.published_job(report_id)
    report = store.report(job.job_id)
    item = store.get(job.submission_id)
    if (item is None or report.report_id != report_id
            or not item.submission_id == job.submission_id == report.submission_id
            or not item.content_hash == job.submission_hash == report.submission_hash
            or report.config_hash != job.config_hash):
        raise JobError("conflict", "Отчёт не соответствует заданию или версии сдачи")

    assignment = None
    if assignments is not None:
        assignment = assignments.get(item.assignment_id)
        if assignment is None:
            raise JobError("assignment_not_found", "Нет описания задания")
        if AnalysisContext(assignment).config_hash != report.config_hash:
            raise JobError("conflict", "Конфигурация задания отличается от исходной")

    pairs = _snapshot(store, report_id, item, assignment)
    result = {"report": asdict(report), "ai_declaration": asdict(item.ai_declaration)}
    if not any(pairs.values()):
        result["explanation"] = "Нет работ других студентов по этому заданию."
    for method, rows in pairs.items():
        result[method] = {"top_k": rank_pairs(rows, k),
                          "unscored": [row for row in rows if row["score"] is None]}
    return result

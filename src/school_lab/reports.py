"""Задания, результаты анализаторов и проверка ссылок на оригинал."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Literal
from uuid import uuid4

from .submission import Submission, stable_hash


class AnalysisError(Exception):
    """Проверка не выполнена или вернула недостоверный отчёт."""


@dataclass(frozen=True, slots=True)
class Assignment:
    assignment_id: str
    allowed_template: str
    requirements: tuple[str, ...]


def load_assignments(path: Path) -> dict[str, Assignment]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    assignments = {}
    if not isinstance(rows, list):
        raise ValueError("Ожидается список заданий")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Ожидается объект задания")
        key = row.get("assignment_id")
        template = row.get("allowed_template")
        requirements = row.get("requirements")
        if not isinstance(key, str) or not key.strip() or key in assignments:
            raise ValueError("Заданию нужен уникальный непустой идентификатор")
        if not isinstance(template, str) or not isinstance(requirements, list) or not all(
            isinstance(item, str) for item in requirements
        ):
            raise ValueError("Проверьте шаблон и список требований задания")
        assignments[key] = Assignment(key, template, tuple(requirements))
    return assignments


@dataclass(frozen=True, slots=True)
class AnalysisContext:
    assignment: Assignment
    config_version: str = "1"

    @property
    def config_hash(self) -> str:
        return stable_hash(asdict(self))


@dataclass(frozen=True, slots=True)
class Evidence:
    submission_id: str
    field: Literal["text", "code"]
    start_line: int
    end_line: int


@dataclass(frozen=True, slots=True)
class Finding:
    kind: Literal["similarity", "rubric_feedback"]
    explanation: str
    evidence: tuple[Evidence, ...] = ()
    score: float | None = None


@dataclass(frozen=True, slots=True)
class AnalysisReport:
    report_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    analyzer_version: str
    config_hash: str
    findings: tuple[Finding, ...]
    created_at: str
    review_required: bool = False


def make_report(
    submission: Submission, context: AnalysisContext, analyzer_id: str,
    version: str, finding: Finding,
) -> AnalysisReport:
    return AnalysisReport(
        report_id=str(uuid4()),
        submission_id=submission.submission_id,
        submission_hash=submission.content_hash,
        analyzer_id=analyzer_id,
        analyzer_version=version,
        config_hash=context.config_hash,
        findings=(finding,),
        created_at=datetime.now(timezone.utc).isoformat(),
    )


def validate_report(
    report: AnalysisReport, submission: Submission, context: AnalysisContext,
    analyzer_id: str, version: str,
) -> None:
    if not isinstance(report, AnalysisReport):
        raise AnalysisError("Ожидается отчёт анализатора")
    if not all(isinstance(s, str) and s.strip() for s in (report.report_id, analyzer_id, version)):
        raise AnalysisError("Ожидается отчёт с идентификатором")
    if (
        report.submission_id != submission.submission_id
        or report.submission_hash != submission.content_hash
        or report.config_hash != context.config_hash
        or report.analyzer_id != analyzer_id
        or report.analyzer_version != version
    ):
        raise AnalysisError("Отчёт не соответствует запуску")
    try:
        created = datetime.fromisoformat(report.created_at)
    except (ValueError, TypeError) as exc:
        raise AnalysisError("Некорректная дата отчёта") from exc
    if created.utcoffset() is None or type(report.review_required) is not bool:
        raise AnalysisError("Проверьте часовой пояс отчёта и признак ручной проверки")
    if not isinstance(report.findings, tuple) or not report.findings:
        raise AnalysisError("В отчёте нет наблюдений")
    limits = {"text": len(submission.text.splitlines()), "code": len(submission.code.splitlines())}
    for finding in report.findings:
        if not isinstance(finding, Finding) or not isinstance(finding.explanation, str):
            raise AnalysisError("Некорректное наблюдение")
        if not finding.explanation.strip():
            raise AnalysisError("Требуется пояснение результата")
        if finding.kind not in ("similarity", "rubric_feedback") or not isinstance(finding.evidence, tuple):
            raise AnalysisError("Некорректное наблюдение")
        score = finding.score
        if score is not None and (type(score) not in (int, float) or not 0 <= score <= 1):
            raise AnalysisError("Оценка должна лежать в диапазоне от 0 до 1")
        for link in finding.evidence:
            if (
                not isinstance(link, Evidence)
                or link.submission_id != submission.submission_id
                or link.field not in ("text", "code")
                or type(link.start_line) is not int
                or type(link.end_line) is not int
                or not 1 <= link.start_line <= link.end_line <= limits[link.field]
            ):
                raise AnalysisError("Ссылка за пределами исходной сдачи")

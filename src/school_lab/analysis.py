"""Синхронный запуск анализаторов по идентификатору."""

from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError
from typing import Protocol

from .intake import Repository
from .reports import (
    AnalysisContext, AnalysisError, AnalysisReport, Evidence, Finding, make_report, validate_report,
)
from .submission import Submission


class Analyzer(Protocol):
    analyzer_id: str
    analyzer_version: str

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport: ...


class LengthAnalyzer:
    analyzer_id = "length"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        evidence = []
        counts = {}
        for field in ("text", "code"):
            numbers = [
                i for i, line in enumerate(getattr(submission, field).splitlines(), 1) if line.strip()
            ]
            counts[field] = len(numbers)
            evidence.extend(Evidence(submission.submission_id, field, i, i) for i in numbers)

        message = f"Непустые строки: text={counts['text']}, code={counts['code']}."
        finding = Finding("rubric_feedback", message, tuple(evidence))
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, finding)


def template_ranges(code: str, template: str) -> tuple[tuple[int, int], ...]:
    if not template.strip():
        return ()
    lines, block = code.splitlines(), template.splitlines()
    width = len(block)
    return tuple(
        (i + 1, i + width) for i in range(len(lines) - width + 1)
        if lines[i:i + width] == block
    )


class TemplateAnalyzer:
    analyzer_id = "template"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        matches = [
            Evidence(submission.submission_id, "code", start, end)
            for start, end in template_ranges(submission.code, context.assignment.allowed_template)
        ]

        if matches:
            message = f"Число точных совпадений с шаблоном: {len(matches)}. Эти совпадения разрешены."
        else:
            message = "Точных совпадений с разрешённым шаблоном нет."
        finding = Finding("similarity", message, tuple(matches))
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, finding)


def default_registry() -> dict[str, Callable[[], Analyzer]]:
    return {LengthAnalyzer.analyzer_id: LengthAnalyzer, TemplateAnalyzer.analyzer_id: TemplateAnalyzer}


class AnalysisService:
    def __init__(self, repository: Repository, registry: Mapping[str, Callable[[], Analyzer]]) -> None:
        self.repository = repository
        self.registry = registry

    def run(self, submission_id: str, analyzer_id: str, context: AnalysisContext) -> AnalysisReport:
        submission = self.repository.get(submission_id)
        if submission is None:
            raise AnalysisError("Сдача не найдена")
        if context.assignment.assignment_id != submission.assignment_id:
            raise AnalysisError("Сдача относится к другому заданию")
        factory = self.registry.get(analyzer_id)
        if factory is None:
            raise AnalysisError("Неизвестный анализатор")

        try:
            analyzer = factory()
            if analyzer.analyzer_id != analyzer_id:
                raise AnalysisError("Идентификатор анализатора не совпадает с ключом реестра")
            report = analyzer.analyze(submission, context)
            validate_report(report, submission, context, analyzer_id, analyzer.analyzer_version)
            return report
        except (AnalysisError, CancelledError):
            raise
        except Exception as exc:
            raise AnalysisError(f"Ошибка анализатора {analyzer_id}") from exc

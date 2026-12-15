"""Запуск штатных анализаторов и подключение третьего через реестр."""

from dataclasses import asdict
import json
from pathlib import Path

from school_lab.analysis import AnalysisService, default_registry
from school_lab.intake import MemoryRepository, SubmissionService
from school_lab.reports import AnalysisContext, AnalysisReport, Finding, load_assignments, make_report
from school_lab.sources import JSONLSource, import_source
from school_lab.submission import Submission


class DeclarationAnalyzer:
    analyzer_id = "declaration"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        declaration = submission.ai_declaration
        if not declaration.used:
            message = "Студент указал, что не использовал ИИ."
        elif all(value and value.strip() for value in (declaration.tool, declaration.purpose)):
            message = "Студент указал инструмент и цель использования ИИ."
        else:
            message = "Отсутствует инструмент или цель использования ИИ."
        finding = Finding("rubric_feedback", message)
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, finding)


def main() -> None:
    folder = Path(__file__).parent
    assignments = load_assignments(folder / "assignments.json")
    repository = MemoryRepository()
    intake = SubmissionService(repository)
    summary = import_source(JSONLSource(folder / "invalid_submissions.jsonl"), intake)
    registry = default_registry()
    registry[DeclarationAnalyzer.analyzer_id] = DeclarationAnalyzer
    analysis = AnalysisService(repository, registry)
    reports = []
    for key in summary.accepted:
        submission = repository.get(key)
        if submission is None:
            raise RuntimeError("Принятая сдача не найдена")
        context = AnalysisContext(assignments[submission.assignment_id])
        for name in registry:
            reports.append(asdict(analysis.run(key, name, context)))
    print(json.dumps({"import": asdict(summary), "reports": reports}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

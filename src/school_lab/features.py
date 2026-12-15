"""Поток признаков без накопления полных текстов сдач."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass

from .analysis import template_ranges
from .reports import Assignment
from .structure import Structure, ast_grams
from .tokens import Gram, Span, token_grams
from .sources import ImportSummary, Record, SubmissionSource
from .submission import Submission, SubmissionError, parse_submission, stable_hash


def _extract[T](
    records: Iterator[Record], extract: Callable[[Submission, str], T], summary: ImportSummary,
) -> Iterator[T]:
    seen = {}
    for record in records:
        try:
            if record.error:
                raise record.error
            item = parse_submission(record.raw)
            sid = item.submission_id
            digest = item.content_hash
            if sid in seen:
                if seen[sid] != digest:
                    raise SubmissionError("conflict", "submission_id", "Для новой версии нужен новый идентификатор")
                summary.duplicate.append(sid)
                continue
        except SubmissionError as error:
            summary.errors.append({
                "line_no": record.line_no, "code": error.code,
                "field": error.field, "message": error.message,
            })
            continue
        seen[sid] = digest
        summary.accepted.append(sid)
        yield extract(item, digest)


@contextmanager
def feature_stream[T](
    source: SubmissionSource, extract: Callable[[Submission, str], T], summary: ImportSummary,
) -> Iterator[Iterator[T]]:
    with source.open() as records:
        yield _extract(records, extract, summary)


METHODS = {"token": token_grams, "ast": ast_grams}
ALGORITHM_VERSION = "1.0"


@dataclass(slots=True)
class Features:
    submission_id: str
    student_id: str
    assignment_id: str
    submission_hash: str
    method: str
    config_hash: str
    template: tuple[Span, ...]
    grams: dict[Gram, Span] | set[Structure]
    error: str | None


def extractor(assignments: dict[str, Assignment], methods: tuple[str, ...] = ("token", "ast")):
    configs = {
        (key, method): stable_hash({
            "assignment": asdict(assignment), "method": method,
            "algorithm_version": ALGORITHM_VERSION, "n": 3,
        })
        for key, assignment in assignments.items() for method in methods
    }

    def prepare(item: Submission, digest: str) -> dict[str, Features]:
        if item.assignment_id not in assignments:
            raise ValueError(f"Неизвестное задание {item.assignment_id} у {item.submission_id}")
        assignment = assignments[item.assignment_id]
        template = template_ranges(item.code, assignment.allowed_template)
        result = {}
        for method in methods:
            error = None
            try:
                grams = METHODS[method](item.code, template)
            except ValueError as exc:
                grams, error = set(), str(exc)
            result[method] = Features(
                item.submission_id, item.student_id, item.assignment_id, digest,
                method, configs[item.assignment_id, method], template, grams, error,
            )
        return result

    return prepare

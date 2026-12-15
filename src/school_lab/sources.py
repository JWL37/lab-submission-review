"""Построчное чтение и импорт с частичным успехом."""

from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Protocol

from .intake import SubmissionService
from .submission import SubmissionError


@dataclass(frozen=True, slots=True)
class Record:
    line_no: int
    raw: object = None
    error: SubmissionError | None = None


class SubmissionSource(Protocol):
    def open(self) -> AbstractContextManager[Iterator[Record]]: ...


class MemorySource:
    def __init__(self, rows: Iterable[object]) -> None:
        self._rows = deepcopy(list(rows))

    @contextmanager
    def open(self) -> Iterator[Iterator[Record]]:
        yield (Record(i, deepcopy(raw)) for i, raw in enumerate(self._rows, start=1))


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise SubmissionError("invalid_json", key, "Повтор ключа в JSON")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise SubmissionError("invalid_json", "json", f"Недопустимое значение {value}")


def _records(lines: Iterator[str]) -> Iterator[Record]:
    for number, line in enumerate(lines, start=1):
        try:
            raw = json.loads(line, object_pairs_hook=_unique_keys, parse_constant=_reject_constant)
        except SubmissionError as error:
            yield Record(number, error=error)
        except json.JSONDecodeError as error:
            message = f"Ошибка JSON в столбце {error.colno}"
            yield Record(number, error=SubmissionError("invalid_json", "json", message))
        except (ValueError, RecursionError):
            yield Record(number, error=SubmissionError("invalid_json", "json", "Превышен лимит парсера"))
        else:
            yield Record(number, raw)


@dataclass(frozen=True)
class JSONLSource:
    path: Path

    @contextmanager
    def open(self) -> Iterator[Iterator[Record]]:
        with self.path.open(encoding="utf-8") as stream:
            yield _records(stream)


@dataclass
class ImportSummary:
    accepted: list[str] = field(default_factory=list)
    duplicate: list[str] = field(default_factory=list)
    errors: list[dict[str, str | int]] = field(default_factory=list)


def import_source(source: SubmissionSource, service: SubmissionService) -> ImportSummary:
    summary = ImportSummary()
    with source.open() as records:
        for record in records:
            try:
                if record.error is not None:
                    raise record.error
                result = service.accept(record.raw)
            except SubmissionError as error:
                summary.errors.append({
                    "line_no": record.line_no,
                    "code": error.code,
                    "field": error.field,
                    "message": error.message,
                })
            else:
                target = summary.accepted if result.status == "accepted" else summary.duplicate
                target.append(result.submission_id)
    return summary

"""Хранение версий и приём одной записи."""

from dataclasses import dataclass
from typing import Literal, Protocol

from .submission import Submission, SubmissionError, parse_submission


class Repository(Protocol):
    def get(self, submission_id: str) -> Submission | None: ...
    def add(self, submission: Submission) -> None: ...


class MemoryRepository:
    def __init__(self) -> None:
        self._items: dict[str, Submission] = {}

    def get(self, submission_id: str) -> Submission | None:
        return self._items.get(submission_id)

    def add(self, submission: Submission) -> None:
        if submission.submission_id in self._items:
            raise SubmissionError("conflict", "submission_id", "Версия уже сохранена")
        self._items[submission.submission_id] = submission

    def __len__(self) -> int:
        return len(self._items)


@dataclass(frozen=True, slots=True)
class Acceptance:
    status: Literal["accepted", "duplicate"]
    submission: Submission

    @property
    def submission_id(self) -> str:
        return self.submission.submission_id

    @property
    def content_hash(self) -> str:
        return self.submission.content_hash


class SubmissionService:
    def __init__(self, repository: Repository) -> None:
        self.repository = repository

    def accept(self, raw: object) -> Acceptance:
        submission = parse_submission(raw)
        previous = self.repository.get(submission.submission_id)
        if previous is None:
            self.repository.add(submission)
            return Acceptance("accepted", submission)
        if previous.content_hash != submission.content_hash:
            raise SubmissionError("conflict", "submission_id", "Для новой версии нужен новый идентификатор")
        return Acceptance("duplicate", previous)

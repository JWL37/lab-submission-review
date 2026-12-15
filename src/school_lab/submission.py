"""Строгая проверка одной сдачи без файлового ввода."""

from dataclasses import asdict, dataclass, fields
from datetime import datetime
import hashlib
import json


class SubmissionError(Exception):
    def __init__(self, code: str, field: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.field = field
        self.message = message


@dataclass(frozen=True, slots=True)
class AIDeclaration:
    used: bool
    tool: str | None
    purpose: str | None
    verified_by_student: bool


@dataclass(frozen=True, slots=True)
class Submission:
    schema_version: int
    submission_id: str
    student_id: str
    assignment_id: str
    submitted_at: str
    text: str
    code: str
    template_id: str | None
    ai_declaration: AIDeclaration

    @property
    def content_hash(self) -> str:
        return stable_hash(asdict(self))


def stable_hash(data: object) -> str:
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _object(raw: object, model: type, name: str) -> dict:
    if not isinstance(raw, dict) or not all(isinstance(k, str) for k in raw):
        raise SubmissionError("schema_error", name, "Ожидается объект со строковыми ключами")
    expected = {field.name for field in fields(model)}
    prefix = "" if name == "submission" else f"{name}."
    if missing := expected - raw.keys():
        raise SubmissionError("schema_error", prefix + min(missing), "Обязательное поле отсутствует")
    if extra := raw.keys() - expected:
        raise SubmissionError("schema_error", prefix + min(extra), "Неизвестное поле")
    return raw


def _string(value: object, field: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise SubmissionError("schema_error", field, "Ожидается строка")
    if not allow_empty and not value.strip():
        raise SubmissionError("schema_error", field, "Строка не должна быть пустой")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise SubmissionError("schema_error", field, "Некорректная строка Unicode") from exc
    return value


def _declaration(raw: object) -> AIDeclaration:
    data = _object(raw, AIDeclaration, "ai_declaration")
    for key in ("used", "verified_by_student"):
        if type(data[key]) is not bool:
            raise SubmissionError("schema_error", f"ai_declaration.{key}", "Ожидается true или false")
    for key in ("tool", "purpose"):
        if data["used"] or data[key] is not None:
            _string(data[key], f"ai_declaration.{key}")
    return AIDeclaration(**data)


def parse_submission(raw: object) -> Submission:
    data = _object(raw, Submission, "submission")
    version = data["schema_version"]
    if type(version) is not int:
        raise SubmissionError("schema_error", "schema_version", "Ожидается целое число")
    if version != 1:
        raise SubmissionError("unsupported_version", "schema_version", "Поддерживается версия 1")

    for key in ("submission_id", "student_id", "assignment_id"):
        _string(data[key], key)
    if data["template_id"] is not None:
        _string(data["template_id"], "template_id")

    timestamp = _string(data["submitted_at"], "submitted_at")
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError as exc:
        raise SubmissionError("schema_error", "submitted_at", "Ожидается дата и время ISO 8601") from exc
    if parsed.utcoffset() is None:
        raise SubmissionError("schema_error", "submitted_at", "Укажите часовой пояс")

    text = _string(data["text"], "text", allow_empty=True)
    code = _string(data["code"], "code", allow_empty=True)
    if not text.strip() and not code.strip():
        raise SubmissionError("schema_error", "text/code", "Заполните текст или код")

    declaration = _declaration(data["ai_declaration"])
    return Submission(**(data | {"ai_declaration": declaration}))

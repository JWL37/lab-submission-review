"""Политика повторов синхронных проверок."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import random

from .reports import AnalysisError


class DependencyUnavailable(AnalysisError):
    """Плагин сообщает о временной недоступности зависимости."""


class InvalidCode(AnalysisError):
    """Исходный текст не подходит для выбранной проверки."""


def error_code(exc: AnalysisError) -> str:
    if isinstance(exc, DependencyUnavailable):
        return "dependency_unavailable"
    if isinstance(exc, InvalidCode):
        return "invalid_code"
    return "analysis_error"


def category(code: str | None) -> str | None:
    if code in (None, "cancelled", "timeout", "interrupted"):
        return None
    return "transient" if code == "dependency_unavailable" else "permanent"


@dataclass(frozen=True)
class RetryPolicy:
    uniform: Callable[[float, float], float] = random.uniform
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    def delay(self, retry_no: int) -> float:
        if retry_no < 1:
            raise ValueError("Повторы нумеруются с единицы")
        return self.uniform(0, min(5, 0.5 * 2 ** min(4, retry_no - 1)))

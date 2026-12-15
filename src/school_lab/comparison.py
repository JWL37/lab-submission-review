"""Сравнение признаков двух версий."""

from collections.abc import Iterable, Iterator, Set
from itertools import combinations

from .corpus import eligible
from .features import ALGORITHM_VERSION, Features


def jaccard(a: Set, b: Set) -> tuple[float | None, int, int]:
    common = len(a & b)
    union = len(a) + len(b) - common
    return (common / union if union else None), common, union


def _side(item: Features) -> dict:
    return {
        "submission_id": item.submission_id, "submission_hash": item.submission_hash,
        "template": item.template, "size": None if item.error else len(item.grams),
    }


def compare(a: Features, b: Features) -> dict:
    if not eligible(a, b) or a.method != b.method or a.config_hash != b.config_hash:
        raise ValueError("Несовместимые версии или настройки сравнения")
    errors = [f"{item.submission_id}: {item.error}" for item in (a, b) if item.error]
    score = common = union = None
    evidence = []
    if errors:
        explanation = " / ".join(errors)
    else:
        left = a.grams.keys() if isinstance(a.grams, dict) else a.grams
        right = b.grams.keys() if isinstance(b.grams, dict) else b.grams
        score, common, union = jaccard(left, right)
        if score is None:
            explanation = "Недостаточно данных: оба множества троек пусты."
        elif a.method == "ast":
            explanation = "Жаккар по тройкам AST после нормализации имён по первому появлению."
        else:
            explanation = "Жаккар по тройкам токенов вне шаблона."
            if common:
                gram = next(g for g in left if g in right)
                evidence.append({
                    "field": "code", "gram": gram, "left": a.grams[gram], "right": b.grams[gram],
                })
        if common == 0 and union:
            explanation += " Общих троек нет."
    return {
        "report_version": 1, "method": a.method, "algorithm_version": ALGORITHM_VERSION,
        "assignment_id": a.assignment_id, "config_hash": a.config_hash,
        "left": _side(a), "right": _side(b), "score": score,
        "intersection": common, "union": union, "explanation": explanation, "evidence": evidence,
    }


def all_pairs(items: Iterable[Features]) -> Iterator[dict]:
    versions = {item.submission_id: item for item in items}
    for a, b in combinations(versions.values(), 2):
        if eligible(a, b):
            yield compare(a, b)


def top_k(query: Features, candidates: Iterable[Features], k: int) -> list[dict]:
    results = (compare(query, item) for item in candidates if eligible(query, item))
    return rank_pairs(results, k)


def rank_pairs(results: Iterable[dict], k: int) -> list[dict]:
    """Выбрать ближайшие работы из вычисленных или сохранённых пар одного метода."""
    if k < 0:
        raise ValueError("k должно быть неотрицательным")
    return sorted(
        (row for row in results if row["score"] is not None),
        key=lambda row: (-row["score"], row["right"]["submission_id"]),
    )[:k]

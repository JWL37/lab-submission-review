"""Проверка происхождения учебных примеров до расчёта метрик."""

from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

from .sources import JSONLSource


class Version(Protocol):
    submission_id: str
    student_id: str
    assignment_id: str


def eligible(a: Version, b: Version) -> bool:
    return (
        a.assignment_id == b.assignment_id
        and a.submission_id != b.submission_id
        and a.student_id != b.student_id
    )


def read_rows(path: Path) -> list[dict]:
    rows = []
    with JSONLSource(path).open() as records:
        for record in records:
            if record.error or not isinstance(record.raw, dict):
                raise ValueError(f"{path}:{record.line_no}: {record.error or 'ожидается объект'}")
            rows.append(record.raw)
    return rows


def validate_corpus(
    versions: Mapping[str, Version], origins: list[dict], pairs: list[dict],
) -> dict[str, list[dict]]:
    groups = {"tune": [], "evaluation": []}
    by_id = {}
    families = {}
    roots = {}
    kinds = {"original", "copy", "format", "rename"}
    for row in origins:
        for key in ("submission_id", "family_id", "transformation", "split"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError(f"Некорректное поле {key} в происхождении")
        sid = row["submission_id"]
        family, split = row["family_id"], row["split"]
        if sid not in versions or sid in by_id:
            raise ValueError(f"Неизвестный или повторный ID {sid}")
        version = versions[sid]
        if (row["assignment_id"], row["student_id"]) != (version.assignment_id, version.student_id):
            raise ValueError(f"Расхождение с исходной версией {sid}")
        if split not in groups:
            raise ValueError(f"Нет семейства или части для {sid}")
        if families.setdefault(family, split) != split:
            raise ValueError(f"Утечка семейства {family}")
        if row["transformation"] not in kinds:
            raise ValueError(f"Неизвестное преобразование {sid}")
        if row["transformation"] == "original":
            if row["parent_id"] is not None or family in roots:
                raise ValueError(f"Неверный исходник семейства {family}")
            roots[family] = sid
        by_id[sid] = row

    for sid, row in by_id.items():
        parent = roots.get(row["family_id"])
        if not parent or versions[parent].assignment_id != versions[sid].assignment_id:
            raise ValueError(f"Нет исходника того же задания для {sid}")
        if sid != parent and row["parent_id"] != parent:
            raise ValueError(f"Неверный родитель {sid}")
    if len(versions) < 30 or by_id.keys() != versions.keys():
        raise ValueError("Нужно минимум 30 версий с описанным происхождением")
    if {r["transformation"] for r in origins} != kinds:
        raise ValueError("Нет всех видов преобразований")

    seen = set()
    for pair in pairs:
        if not all(isinstance(pair.get(key), str) for key in ("left", "right")):
            raise ValueError("Пара должна содержать два строковых ID")
        left, right = pair["left"], pair["right"]
        key = tuple(sorted((left, right)))
        if left not in by_id or right not in by_id:
            raise ValueError(f"Неизвестный ID в паре {key}")
        if key in seen or not eligible(versions[left], versions[right]):
            raise ValueError(f"Повтор или недопустимая пара {key}")
        seen.add(key)
        a, b = by_id[left], by_id[right]
        if a["split"] != b["split"]:
            raise ValueError(f"Пара из разных частей {key}")
        related = pair.get("derivation_relation")
        if type(related) is not bool or type(pair.get("template_only")) is not bool:
            raise ValueError(f"Нужны логические метки {key}")
        if related != (a["family_id"] == b["family_id"]) or (related and pair["template_only"]):
            raise ValueError(f"Метки противоречат происхождению {key}")
        groups[a["split"]].append(pair)
    if len(seen) < 40 or sum(p["template_only"] for p in pairs) < 5:
        raise ValueError("Нужно 40 пар, включая пять с общим шаблоном")
    for split, rows in groups.items():
        if len({r["derivation_relation"] for r in rows}) != 2:
            raise ValueError(f"Нужны оба класса в {split}")
    return groups

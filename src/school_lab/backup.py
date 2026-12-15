"""Согласованная копия базы в новый файл без перезаписи назначения."""

from contextlib import closing
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .jobs import JobError
from .sqlite_store import _SCHEMA


def _structure(db: sqlite3.Connection) -> dict:
    return {name: sql for name, sql in db.execute("""
        SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'
    """)}


def _verify(db: sqlite3.Connection) -> None:
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(_SCHEMA)
        actual = _structure(db)
        expected = _structure(reference)
        # У первой версии ЛР 4 отсутствовала только таблица сравнений.
        if "review_similarity" not in actual:
            del expected["review_similarity"]
        if actual != expected:
            raise JobError("invalid_backup", "Ожидается база релиза 1.0")
    if (db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone()):
        raise JobError("invalid_backup", "Нарушена целостность базы")


def copy_database(source: Path, target: Path) -> None:
    if target.exists() or target.is_symlink():
        raise JobError("destination_exists", "Для копии нужен свободный путь")
    try:
        # Временный каталог на той же файловой системе. link не заменит чужой файл.
        with TemporaryDirectory(dir=target.parent) as temp:
            path = Path(temp) / "copy.sqlite3"
            path.touch(mode=0o600)
            uri = source.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as src, closing(sqlite3.connect(path)) as dst:
                _verify(src)
                src.backup(dst)
                _verify(dst)
            os.link(path, target)
    except FileExistsError as exc:
        raise JobError("destination_exists", "Назначение уже занято") from exc
    except (sqlite3.Error, OSError) as exc:
        raise JobError("backup_error", "Проверьте доступность файлов и целостность базы") from exc

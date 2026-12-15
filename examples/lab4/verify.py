"""Проверка установленного релиза из каталога с примерами и wheel."""

from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import school_lab
from school_lab.sqlite_store import SQLiteJobs
from demo import call, demonstrate


def verify():
    package = Path(school_lab.__file__).resolve()
    release = version("lab-submission-review")
    wheel, = Path.cwd().glob("lab_submission_review-*.whl")
    if release != "1.0.0" or not package.is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError("Проверьте установку wheel в виртуальное окружение")
    print("Импорт из виртуального окружения", package.relative_to(sys.prefix))
    subprocess.run([sys.executable, Path(__file__).with_name("test_plugins.py"), "-v"], check=True)
    stats = dict(version=release, wheel_sha256=sha256(wheel.read_bytes()).hexdigest(),
                 python=platform.python_version(), system=platform.system(), machine=platform.machine())
    with TemporaryDirectory() as folder:
        root = Path(folder)
        db, backup, restored = (root / f"{name}.db" for name in ("source", "backup", "restored"))
        rid = demonstrate(db)
        start = perf_counter()
        call(db, "backup", "--output", backup)
        stats["backup_s"] = perf_counter() - start
        start = perf_counter()
        call(restored, "restore", "--input", backup)
        stats["restore_s"] = perf_counter() - start
        stats["bytes"] = backup.stat().st_size
        with closing(SQLiteJobs(db, readonly=True)) as src, closing(SQLiteJobs(restored, readonly=True)) as dst:
            if list(src.db.iterdump()) != list(dst.db.iterdump()):
                raise RuntimeError("Содержимое базы после восстановления отличается")
        for args in [("decisions", rid), ("feedback", rid, "--student-id", "student-002")]:
            if call(db, *args) != call(restored, *args):
                raise RuntimeError("Отличаются решения или обратная связь")
        stats["verification"] = "ok"
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    verify()

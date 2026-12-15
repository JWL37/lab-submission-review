"""Испытательный процесс. Останавливается только при публикации в учебной базе."""

import os
from pathlib import Path
import sys
from unittest.mock import patch

from school_lab.cli import main
from school_lab.sqlite_store import SQLiteJobs


def child(point, marker, argv):
    update = SQLiteJobs.update

    def controlled(store, job_id, status, error=None, report=None, **options):
        if report is not None:
            with Path(marker).open("a", encoding="utf-8") as log:
                print(report.report_id, file=log)
            if point == "before":
                os._exit(71)
        result = update(store, job_id, status, error, report, **options)
        if report is not None and point == "after":
            os._exit(72)
        return result

    with patch.object(SQLiteJobs, "update", controlled):
        return main(argv)


if __name__ == "__main__":
    raise SystemExit(child(sys.argv[1], sys.argv[2], sys.argv[3:]))

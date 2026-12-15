"""Команда импорта JSONL."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .intake import MemoryRepository, SubmissionService
from .sources import JSONLSource, import_source


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="school-lab")
    commands = parser.add_subparsers(required=True)
    command = commands.add_parser("import", help="Принять работы из JSONL")
    command.add_argument("path", type=Path)
    args = parser.parse_args(argv)

    service = SubmissionService(MemoryRepository())
    try:
        summary = import_source(JSONLSource(args.path), service)
    except (OSError, UnicodeDecodeError):
        error = {"code": "source_unavailable", "message": "Не удалось прочитать файл в UTF-8"}
        print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(asdict(summary)))
    return 1 if summary.errors else 0


if __name__ == "__main__":
    sys.exit(main())

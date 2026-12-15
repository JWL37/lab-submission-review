"""Два сравнения одной пары с разными разрешёнными блоками."""

import argparse
from dataclasses import replace
import json
from pathlib import Path

from school_lab.comparison import compare
from school_lab.features import METHODS, extractor, feature_stream
from school_lab.reports import load_assignments
from school_lab.sources import ImportSummary, JSONLSource

DATA = Path(__file__).parent


def demonstrate(template: str) -> dict:
    assignments = load_assignments(DATA / "assignments.json")
    assignment = assignments["sum"]
    runs = {}
    for label, config in (("before", assignment), ("after", replace(assignment, allowed_template=template))):
        prepare = extractor(assignments | {"sum": config})
        with feature_stream(JSONLSource(DATA / "submissions.jsonl"), prepare, ImportSummary()) as rows:
            pair = {
                row["token"].submission_id: row for row in rows
                if row["token"].submission_id in ("e0", "e1")
            }
        runs[label] = {
            "allowed_template": config.allowed_template,
            **{method: compare(pair["e0"][method], pair["e1"][method]) for method in METHODS},
        }
    return runs


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", type=Path, default=DATA / "extended.txt")
    args = parser.parse_args()
    print(json.dumps(demonstrate(args.template.read_text(encoding="utf-8")), ensure_ascii=False, indent=2))

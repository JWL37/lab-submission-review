import json
from pathlib import Path


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FIRST, SECOND = map(json.loads, (EXAMPLES / "submissions.jsonl").read_text(encoding="utf-8").splitlines())

"""Сравнение фиксированных учебных пар, отдельно от поиска ближайших работ."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path

from .comparison import compare, top_k
from .corpus import read_rows, validate_corpus
from .evaluation import metrics, review, select_threshold
from .features import METHODS, extractor, feature_stream
from .reports import load_assignments
from .sources import ImportSummary, JSONLSource
from .submission import stable_hash


def prepare_corpus(data: Path):
    assignments = load_assignments(data / "assignments.json")
    summary = ImportSummary()
    with feature_stream(JSONLSource(data / "submissions.jsonl"), extractor(assignments), summary) as rows:
        index = {row["token"].submission_id: row for row in rows}
    if summary.errors or summary.duplicate:
        raise ValueError(f"Ошибки или повторы корпуса: {summary}")
    origins = read_rows(data / "origins.jsonl")
    pairs = read_rows(data / "pairs.jsonl")
    versions = {key: row["token"] for key, row in index.items()}
    groups = validate_corpus(versions, origins, pairs)
    for pair in pairs:
        if pair["template_only"] and not all(versions[pair[key]].template for key in ("left", "right")):
            raise ValueError(f"Не найден заявленный шаблон {pair}")
    settings = {
        "assignments": [asdict(a) for a in assignments.values()],
        "origins_hash": stable_hash(origins), "pairs_hash": stable_hash(pairs),
        "submissions_hash": stable_hash({k: v.submission_hash for k, v in versions.items()}),
    }
    return index, groups, settings


def comparisons(index, pairs, method):
    return [compare(index[p["left"]][method], index[p["right"]][method]) for p in pairs]


def save(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def observations(results, pairs):
    return [
        (result["score"], pair["derivation_relation"])
        for result, pair in zip(results, pairs, strict=True)
    ]


def run(
    data: Path, output: Path, query: str | None = None, k: int = 3,
    thresholds_file: Path | None = None,
):
    index, groups, settings = prepare_corpus(data)
    if query is not None and query not in index:
        raise ValueError(f"Неизвестная версия {query}")
    if k < 0:
        raise ValueError("k должно быть неотрицательным")
    output.mkdir(parents=True, exist_ok=True)
    tune = {method: comparisons(index, groups["tune"], method) for method in METHODS}
    if thresholds_file is None:
        thresholds = {
            method: select_threshold(observations(results, groups["tune"]))
            for method, results in tune.items()
        }
    else:
        thresholds = json.loads(thresholds_file.read_text(encoding="utf-8"))
        if set(thresholds) != METHODS.keys() or not all(
            type(t) in (float, int) and 0 <= t <= 1 for t in thresholds.values()
        ):
            raise ValueError("Нужны пороги token и ast от 0 до 1")
    save(output / "thresholds.json", thresholds)
    save(output / "settings.json", settings)
    quality = {}
    with (output / "comparisons.jsonl").open("w", encoding="utf-8") as file:
        for split, pairs in groups.items():
            quality[split] = {}
            for method, threshold in thresholds.items():
                results = tune[method] if split == "tune" else comparisons(index, pairs, method)
                quality[split][method] = metrics(observations(results, pairs), threshold)
                for result, pair in zip(results, pairs, strict=True):
                    row = {
                        "split": split, **result, "threshold": threshold,
                        "review_required": review(result["score"], threshold),
                        "derivation_relation": pair["derivation_relation"],
                        "template_only": pair["template_only"],
                    }
                    print(json.dumps(row, ensure_ascii=False), file=file)
    save(output / "metrics.json", quality)
    if query:
        for method in METHODS:
            nearest = top_k(index[query][method], (row[method] for row in index.values()), k)
            print(method, [(r["right"]["submission_id"], r["score"]) for r in nearest])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("examples/lab2"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--thresholds", type=Path)
    parser.add_argument("--query")
    parser.add_argument("-k", type=int, default=3)
    args = parser.parse_args()
    try:
        run(args.data, args.output, args.query, args.k, args.thresholds)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

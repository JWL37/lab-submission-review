"""Сквозная демонстрация через установленную команду из каталога с примерами."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parents[1]
CLI = Path(sys.executable).with_name("school-lab")


def call(db, *args):
    raw = subprocess.check_output([CLI, *args, "--db", db], text=True, timeout=20)
    value = json.loads(raw)
    print(args[0], json.dumps(value, ensure_ascii=False))
    return value


def demonstrate(db):
    if db.exists():
        raise FileExistsError("Для демонстрации нужен свободный путь")
    call(db, "submit", HERE / "submissions.jsonl")
    job = call(db, "analyze", "sub-002", "--assignments", HERE / "assignments.json",
               "--analyzer", "length", "--key", "review-example")
    report = call(db, "report", job["job_id"])
    rid = report["report_id"]
    review = call(db, "similarity", rid, "--assignments", HERE / "assignments.json")
    if review["report"] != report or not review["ai_declaration"]["used"]:
        raise RuntimeError("Проверьте связь сравнения с отчётом и декларацией")
    for method in ("token", "ast"):
        row, = review[method]["top_k"]
        if row["right"]["submission_id"] != "sub-001":
            raise RuntimeError("Ожидалось сравнение с sub-001")
        print(f"{method} · {row['intersection']}/{row['union']} = {row['score']:.2%}", flush=True)
    if call(db, "decisions", rid):
        raise RuntimeError("До ручного разбора решений быть не должно")
    call(db, "decide", rid, "--teacher-id", "t1", "--outcome", "needs_clarification",
         "--rationale", "Совпадает начало объявления solve. Хочу уточнить логику цикла.",
         "--public-comment", "Объясните цикл.")
    call(db, "decide", rid, "--teacher-id", "t1", "--outcome", "no_issue",
         "--rationale", "Студент объяснил накопление суммы", "--public-comment", "Вопросов больше нет.")
    decisions = call(db, "decisions", rid)
    result = call(db, "feedback", rid, "--student-id", "student-002")
    expected = {"report": report, "outcome": "no_issue", "public_comment": "Вопросов больше нет."}
    if (not report["findings"][0]["evidence"] or result != expected
            or [d["outcome"] for d in decisions] != ["needs_clarification", "no_issue"]):
        raise RuntimeError("Проверьте основания и выдачу решения")
    return rid


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    demonstrate(parser.parse_args().db)

"""Отмена одной проверки после входа в анализатор."""

import asyncio
import json
from pathlib import Path
from threading import Event

from school_lab.analysis import LengthAnalyzer
from school_lab.intake import SubmissionService
from school_lab.jobs import JobError, MemoryJobs
from school_lab.reports import AnalysisContext, AnalysisReport, load_assignments
from school_lab.runner import JobRunner
from school_lab.sources import JSONLSource, import_source
from school_lab.submission import Submission


class ControlledAnalyzer(LengthAnalyzer):
    analyzer_id = "controlled"

    def __init__(self, stop: Event, entered: Event, exited: Event, fail: bool = False):
        self.stop = stop
        self.entered = entered
        self.exited = exited
        self.fail = fail

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        self.entered.set()
        try:
            if self.fail:
                raise RuntimeError("Учебный сбой")
            if not self.stop.wait(10):
                raise TimeoutError("Не получен сигнал остановки")
            # Имитируем поздний результат, который координатор обязан отбросить.
            return super().analyze(submission, context)
        finally:
            self.exited.set()


async def demonstrate() -> dict:
    data = Path(__file__).resolve().parents[1]
    store = MemoryJobs()
    import_source(JSONLSource(data / "submissions.jsonl"), SubmissionService(store))
    context = AnalysisContext(load_assignments(data / "assignments.json")["sum"])
    entered, exited = Event(), Event()
    adapters = {"controlled": lambda stop: ControlledAnalyzer(stop, entered, exited)}
    async with JobRunner(store, adapters=adapters) as runner:
        first = runner.submit("sub-001", "controlled", context)
        other = runner.submit("sub-002", "template", context)
        if not await asyncio.to_thread(entered.wait, 5):
            raise RuntimeError("Проверка не началась")
        before = store.job(first.job_id).status
        runner.cancel(first.job_id)
    try:
        store.report(first.job_id)
    except JobError as exc:
        result = exc.code
    else:
        raise RuntimeError("Опубликован поздний отчёт")
    return {"before": before, "after": store.job(first.job_id).status,
            "exited": exited.is_set(), "report": result, "other": store.job(other.job_id).status}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(demonstrate())))

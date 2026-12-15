"""События проверок и сводка сохранённой истории."""

from collections import Counter
import json
from typing import TextIO

from .jobs import Chain, JobStore, now
from .sqlite_store import SQLiteJobs


def outcome(chain: Chain) -> dict:
    return {
        "correlation_id": chain.correlation_id, "root_job_id": chain.jobs[0].job_id,
        "job_id": chain.latest.job_id, "status": chain.status, "report_id": chain.report_id,
        "error_code": "cancelled" if chain.stopped else chain.latest.error_code,
        "max_attempts": chain.limit,
        "attempts": [{"job_id": j.job_id, "attempt_no": j.attempt_no,
                      "status": j.status, "error_code": j.error_code} for j in chain.jobs],
    }


class Journal:
    def __init__(self, store: JobStore, output: TextIO) -> None:
        self.store = store
        self.output = output

    def __call__(self, event: str, job_id: str, *, duration: float | None = None,
                 delay: float | None = None) -> None:
        job = self.store.job(job_id)
        chain = self.store.chain(job_id)
        # Только поля координатора. Не сериализуем запрос, ключ, отчёт или исключение.
        row = dict(timestamp=now(), event=event, correlation_id=chain.correlation_id,
                   job_id=job_id, attempt_no=job.attempt_no, status=job.status,
                   duration_ms=duration, error_code=job.error_code, analyzer_version=chain.version)
        if delay is not None:
            row["retry_delay_ms"] = delay * 1000
        print(json.dumps(row, allow_nan=False), file=self.output, flush=True)


def diagnostics(store: SQLiteJobs) -> dict:
    statuses = Counter()
    errors = Counter()
    count = unknown = 0
    elapsed = 0.0
    # Единый снимок, в том числе при чтении во время работы исполнителя.
    links = """
        LEFT JOIN chain_attempts a USING(job_id)
        LEFT JOIN analysis_chains c USING(correlation_id)
    """ if store.has_chains else ""
    extra = "a.correlation_id, a.duration_ms, c.stop_reason" if links else "NULL, NULL, NULL"
    latest = {}
    for job, status, code, cid, duration, stopped in store.db.execute(f"""
        SELECT j.job_id, j.status, j.error_code, {extra} FROM analysis_jobs j
        {links} ORDER BY j.attempt_no
    """):
        count += 1
        latest[cid or job] = "cancelled" if stopped else status
        if code:
            errors[code] += 1
        if duration is None:
            unknown += 1
        else:
            elapsed += duration
    statuses.update(latest.values())
    return dict(logical_jobs=len(latest), attempts=count, retries=count - len(latest),
                statuses=statuses, errors=errors, duration_ms=elapsed, unknown_durations=unknown)

"""Один координатор управляет очередью и результатами синхронных проверок."""

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import math
from threading import Event
from typing import Self
from uuid import uuid4

from .analysis import AnalysisService, Analyzer, default_registry
from .intake import MemoryRepository
from .jobs import AnalysisJob, JobError, JobStore, existing
from .reports import AnalysisContext, AnalysisError, AnalysisReport
from .submission import Submission


@dataclass
class _Work:
    job: AnalysisJob
    submission: Submission
    context: AnalysisContext
    stop: Event = field(default_factory=Event)
    deadline: float | None = None


def _analyze(work: _Work, factory: Callable[[Event], Analyzer]) -> AnalysisReport:
    # Работник получает только одну версию. Хранилищем заданий владеет координатор.
    local = MemoryRepository()
    local.add(work.submission)
    name = work.job.analyzer_id
    service = AnalysisService(local, {name: lambda: factory(work.stop)})
    return service.run(work.job.submission_id, name, work.context)


class JobRunner:
    def __init__(
        self, store: JobStore, *, concurrency_limit: int = 3, queue_limit: int = 20,
        timeout: float = 10, adapters: Mapping[str, Callable[[Event], Analyzer]] | None = None,
    ) -> None:
        if any(type(n) is not int or n <= 0 for n in (concurrency_limit, queue_limit)):
            raise ValueError("Лимиты должны быть положительными целыми числами")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Тайм-аут должен быть конечным положительным числом")
        self.store = store
        self.limit = concurrency_limit
        self.queue_limit = queue_limit
        self.timeout = timeout
        self.factories = {k: (lambda stop, factory=f: factory()) for k, f in default_registry().items()}
        self.factories.update(adapters or {})
        self._queue: OrderedDict[str, _Work] = OrderedDict()
        self._active: dict[str, _Work] = {}
        self._tasks: set[asyncio.Task] = set()
        self._failure: BaseException | None = None
        self._closed = False
        self._pool = ThreadPoolExecutor(max_workers=self.limit, thread_name_prefix="school-lab")

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                await self.wait()
        finally:
            await self.close()

    def submit(self, submission_id: str, analyzer_id: str, context: AnalysisContext,
               key: str | None = None) -> AnalysisJob:
        if self._closed:
            raise JobError("closed", "Исполнитель остановлен")
        item = self.store.get(submission_id)
        if item is None:
            raise JobError("submission_not_found", "Сдача не найдена")
        if item.assignment_id != context.assignment.assignment_id:
            raise JobError("wrong_assignment", "Задание не соответствует сдаче")
        if key is None:
            if self.store.requires_key:
                raise JobError("invalid_key", "Нужен ключ запуска")
            key = str(uuid4())
        config = context.config_hash
        if previous := existing(self.store, key, item, analyzer_id, config):
            return previous
        if analyzer_id not in self.factories:
            raise JobError("unknown_analyzer", "Неизвестный анализатор")
        if len(self._active) >= self.limit and len(self._queue) >= self.queue_limit:
            raise JobError("queue_full", "Очередь заполнена")
        job = self.store.create(item, analyzer_id, config, key)
        self._queue[job.job_id] = _Work(job, item, context)
        self._dispatch()
        return job

    def _dispatch(self) -> None:
        while self._queue and len(self._active) < self.limit and not self._closed:
            job_id, work = self._queue.popitem(last=False)
            self._active[job_id] = work
            task = asyncio.create_task(self._execute(work))
            self._tasks.add(task)
            task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task) -> None:
        self._tasks.remove(task)
        if task.cancelled():
            self._failure = asyncio.CancelledError()
        elif error := task.exception():
            self._failure = error
        if self._failure is None:
            self._dispatch()

    def cancel(self, job_id: str) -> bool:
        """Принять запрос отмены один раз. Просроченная попытка остаётся тайм-аутом."""
        work = self._queue.pop(job_id, None) or self._active.get(job_id)
        if work is None or work.stop.is_set():
            return False
        work.stop.set()
        if work.deadline is not None and asyncio.get_running_loop().time() >= work.deadline:
            self.store.update(job_id, "timed_out", "timeout")
        else:
            self.store.update(job_id, "cancelled", "cancelled")
        return True

    async def _execute(self, work: _Work) -> None:
        job = work.job
        loop = asyncio.get_running_loop()
        try:
            if work.stop.is_set():
                return
            self.store.update(job.job_id, "running")
            work.deadline = loop.time() + self.timeout
            future = loop.run_in_executor(self._pool, _analyze, work, self.factories[job.analyzer_id])
            # Срок завершает попытку, но слот занят до выхода из синхронного вызова.
            done, _ = await asyncio.wait((future,), timeout=work.deadline - loop.time())
            if not work.stop.is_set() and (not done or loop.time() >= work.deadline):
                work.stop.set()
                self.store.update(job.job_id, "timed_out", "timeout")
            try:
                report = await asyncio.shield(future)
            except AnalysisError:
                if not work.stop.is_set():
                    self.store.update(job.job_id, "failed", "analysis_error")
                return
            if work.stop.is_set():
                return
            try:
                self.store.update(job.job_id, "succeeded", report=report)
            except JobError as exc:
                if exc.code != "storage_error":
                    raise
                # Первая транзакция уже отменена. Ошибку пишем отдельно.
                self.store.update(job.job_id, "failed", exc.code)
        except asyncio.CancelledError:
            self.cancel(job.job_id)
            raise
        finally:
            del self._active[job.job_id]

    async def wait(self) -> None:
        while self._tasks and self._failure is None:
            await asyncio.wait(self._tasks, return_when=asyncio.FIRST_COMPLETED)
        if self._failure is not None:
            raise self._failure

    async def close(self) -> None:
        self._closed = True
        try:
            for job_id in (*self._queue, *self._active):
                self.cancel(job_id)
            if self._tasks:
                await asyncio.wait(self._tasks)
        finally:
            self._pool.shutdown(wait=True, cancel_futures=True)

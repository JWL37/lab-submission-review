"""Один координатор управляет очередью и результатами синхронных проверок."""

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import math
import time
from threading import Event
from typing import Self
from uuid import uuid4

from .analysis import AnalysisService, Analyzer, default_registry
from .intake import MemoryRepository
from .jobs import AnalysisJob, Chain, JobError, JobStore, Status, check_limit, existing
from .retry import RetryPolicy, error_code
from .reports import AnalysisContext, AnalysisError, AnalysisReport
from .submission import Submission


@dataclass(frozen=True)
class Plugin:
    version: str
    factory: Callable[[int], Analyzer]


@dataclass
class _Work:
    job: AnalysisJob
    submission: Submission
    context: AnalysisContext
    stop: Event = field(default_factory=Event)
    deadline: float | None = None
    started: float | None = None
    position: int = 1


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
        plugins: Mapping[str, Plugin] | None = None, policy: RetryPolicy = RetryPolicy(),
        max_attempts: int = 1, resume: bool = False, emit: Callable | None = None,
    ) -> None:
        check_limit(max_attempts)
        self.max_attempts = max_attempts
        self.resume = resume
        self.policy = policy
        self.emit = emit
        self.plugins = dict(plugins or {})
        self.versions = {k: f.analyzer_version for k, f in default_registry().items()}
        self.versions.update({k: p.version for k, p in self.plugins.items()})
        self._delayed: dict[str, asyncio.Task] = {}
        self.rejections: dict[str, str] = {}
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
        self._cancelled_timers: set[asyncio.Task] = set()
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
            if self.resume:
                chain = self.store.chain(previous.job_id)
                if self.emit:
                    self.emit("resume_checked", chain.latest.job_id)
                if chain.retryable:
                    if chain.version != self.versions.get(analyzer_id) or not chain.version:
                        raise JobError("conflict", "Изменилась версия анализатора")
                    self._schedule(chain, item, context)
            return previous
        if analyzer_id not in self.factories and analyzer_id not in self.plugins:
            raise JobError("unknown_analyzer", "Неизвестный анализатор")
        if len(self._active) >= self.limit and self._waiting >= self.queue_limit:
            raise JobError("queue_full", "Очередь заполнена")
        job = self.store.create(item, analyzer_id, config, key, limit=self.max_attempts,
                                version=self.versions.get(analyzer_id))
        self._enqueue(_Work(job, item, context))
        return job

    @property
    def _waiting(self) -> int:
        return len(self._queue) + len(self._delayed)

    def _enqueue(self, work: _Work) -> None:
        self._queue[work.job.job_id] = work
        if self.emit:
            self.emit("queued", work.job.job_id)
        self._dispatch()

    def _schedule(self, chain: Chain, item: Submission, context: AnalysisContext) -> None:
        root = chain.jobs[0].job_id
        if root in self._delayed or self._closed:
            return
        if self._waiting >= self.queue_limit:
            self.rejections[root] = "queue_full"
            return
        self.rejections.pop(root, None)
        delay = self.policy.delay(len(chain.jobs))
        if self.emit:
            self.emit("retry_scheduled", chain.latest.job_id, delay=delay)
        task = asyncio.create_task(self._retry(chain, item, context, delay))
        self._delayed[root] = task
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    async def _retry(self, chain: Chain, item: Submission, context: AnalysisContext, delay: float) -> None:
        root = chain.jobs[0].job_id
        try:
            await self.policy.sleep(delay)
            if self._closed or root not in self._delayed:
                return
            previous = chain.latest
            job = self.store.create(item, previous.analyzer_id, context.config_hash, str(uuid4()),
                                    version=chain.version, previous=previous.job_id)
            self._enqueue(_Work(job, item, context, position=len(chain.jobs) + 1))
        finally:
            self._delayed.pop(root, None)

    def _update(self, work: _Work, status: Status, error: str | None = None,
                report: AnalysisReport | None = None) -> None:
        duration = None if work.started is None else (time.monotonic() - work.started) * 1000
        self.store.update(work.job.job_id, status, error, report, duration=duration)
        if self.emit:
            self.emit("started" if status == "running" else "finished", work.job.job_id, duration=duration)

    def _dispatch(self) -> None:
        while self._queue and len(self._active) < self.limit and not self._closed:
            job_id, work = self._queue.popitem(last=False)
            self._active[job_id] = work
            task = asyncio.create_task(self._execute(work))
            self._tasks.add(task)
            task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task) -> None:
        self._tasks.remove(task)
        if task in self._cancelled_timers:
            self._cancelled_timers.remove(task)
        elif task.cancelled():
            self._failure = asyncio.CancelledError()
        elif error := task.exception():
            self._failure = error
        if self._failure is None:
            self._dispatch()

    def cancel(self, job_id: str) -> bool:
        """Принять запрос отмены один раз. Просроченная попытка остаётся тайм-аутом."""
        if timer := self._delayed.pop(job_id, None):
            self.store.stop_retries(job_id)
            self._cancelled_timers.add(timer)
            timer.cancel()
            return True
        work = self._queue.pop(job_id, None) or self._active.get(job_id)
        if work is None or work.stop.is_set():
            return False
        work.stop.set()
        if work.deadline is not None and asyncio.get_running_loop().time() >= work.deadline:
            self._update(work, "timed_out", "timeout")
        else:
            self._update(work, "cancelled", "cancelled")
        return True

    async def _execute(self, work: _Work) -> None:
        job = work.job
        loop = asyncio.get_running_loop()
        try:
            if work.stop.is_set():
                return
            self._update(work, "running")
            work.started = time.monotonic()
            work.deadline = loop.time() + self.timeout
            if plugin := self.plugins.get(job.analyzer_id):
                def factory(stop):
                    analyzer = plugin.factory(work.position)
                    if analyzer.analyzer_version != plugin.version:
                        raise AnalysisError("Версия анализатора не совпадает с регистрацией")
                    return analyzer
            else:
                factory = self.factories[job.analyzer_id]
            future = loop.run_in_executor(self._pool, _analyze, work, factory)
            # Срок завершает попытку, но слот занят до выхода из синхронного вызова.
            done, _ = await asyncio.wait((future,), timeout=work.deadline - loop.time())
            if not work.stop.is_set() and (not done or loop.time() >= work.deadline):
                work.stop.set()
                self._update(work, "timed_out", "timeout")
            try:
                report = await asyncio.shield(future)
            except AnalysisError as exc:
                if not work.stop.is_set():
                    self._update(work, "failed", error_code(exc))
                    chain = self.store.chain(job.job_id)
                    if chain.retryable:
                        self._schedule(chain, work.submission, work.context)
                return
            if work.stop.is_set():
                return
            try:
                self._update(work, "succeeded", report=report)
            except JobError as exc:
                if exc.code not in ("storage_error", "conflict"):
                    raise
                # Запись откатилась. Отказ одного отчёта не останавливает пакет.
                self._update(work, "failed", exc.code)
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
            for job_id in (*self._queue, *self._active, *self._delayed):
                self.cancel(job_id)
            if self._tasks:
                await asyncio.wait(self._tasks)
        finally:
            self._pool.shutdown(wait=True, cancel_futures=True)

"""Background invoice jobs, so the UI doesn't hold one HTTP request open for the whole
agent run (15-30 s on a busy quota) and can show each tool call as it happens.

POST /api/jobs starts a job and returns its id at once; GET /api/jobs/{id}/events
streams the steps over server-sent events. Jobs live in this process's memory: a
second server process can't see them, so a deployment with several instances needs
session affinity (or one instance). The synchronous /api/process-invoice still works
everywhere.
"""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

Step = dict[str, Any]
OnStep = Callable[[Step], Awaitable[None]]
AgentRun = Callable[[OnStep], Awaitable[dict[str, Any]]]
ErrorMapper = Callable[[BaseException], dict[str, Any]]

KEEPALIVE_SECONDS = 15.0


@dataclass
class Job:
    id: str
    status: str = "queued"  # queued -> running -> done | error
    steps: list[Step] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None  # {"status": http_code, "detail": message}
    finished_at: float | None = None
    changed: asyncio.Condition = field(default_factory=asyncio.Condition)

    @property
    def finished(self) -> bool:
        return self.status in ("done", "error")

    def public(self) -> dict[str, Any]:
        return {
            "job_id": self.id,
            "status": self.status,
            "steps": self.steps,
            "result": self.result,
            "error": self.error,
        }

    async def _notify(self) -> None:
        async with self.changed:
            self.changed.notify_all()


class JobRegistry:
    def __init__(self, max_concurrent: int = 2, ttl_seconds: float = 900.0):
        self.max_concurrent = max_concurrent
        self.ttl_seconds = ttl_seconds
        self.jobs: dict[str, Job] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        # A semaphore belongs to the event loop it was first used on; tests and server
        # restarts bring new loops, so keep one per loop.
        self._semaphores: dict[asyncio.AbstractEventLoop, asyncio.Semaphore] = {}

    def _semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if loop not in self._semaphores:
            self._semaphores = {lp: s for lp, s in self._semaphores.items() if not lp.is_closed()}
            # The cap on concurrent agent runs is what protects the Gemini quota.
            self._semaphores[loop] = asyncio.Semaphore(self.max_concurrent)
        return self._semaphores[loop]

    def prune(self) -> None:
        cutoff = time.monotonic() - self.ttl_seconds
        for job_id in [j.id for j in self.jobs.values() if j.finished_at and j.finished_at < cutoff]:
            del self.jobs[job_id]

    def get(self, job_id: str) -> Job | None:
        self.prune()
        return self.jobs.get(job_id)

    def start(self, run: AgentRun, map_error: ErrorMapper) -> Job:
        """Must be called on the event loop (e.g. from an async endpoint)."""
        self.prune()
        job = Job(id=uuid.uuid4().hex)
        self.jobs[job.id] = job
        task = asyncio.create_task(self._run(job, run, map_error))
        # Keep a reference, or the task can be garbage-collected mid-run.
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    async def _run(self, job: Job, run: AgentRun, map_error: ErrorMapper) -> None:
        async with self._semaphore():
            job.status = "running"
            await job._notify()

            async def on_step(step: Step) -> None:
                job.steps.append(step)
                await job._notify()

            try:
                job.result = await run(on_step)
                job.status = "done"
            except Exception as exc:
                job.error = map_error(exc)
                job.status = "error"
            finally:
                job.finished_at = time.monotonic()
                await job._notify()

    async def events(self, job: Job) -> AsyncIterator[tuple[str, Any]]:
        """("step", step) for every step, past ones first; then ("done", result) or
        ("error", error). ("keepalive", None) when nothing happened for a while, so
        proxies don't close an idle stream."""
        sent = 0
        while True:
            async with job.changed:
                if sent >= len(job.steps) and not job.finished:
                    try:
                        await asyncio.wait_for(job.changed.wait(), KEEPALIVE_SECONDS)
                    except TimeoutError:
                        pass
                new_steps, finished = job.steps[sent:], job.finished
            if not new_steps and not finished:
                yield "keepalive", None
            for step in new_steps:
                yield "step", step
            sent += len(new_steps)
            if finished and sent >= len(job.steps):
                if job.status == "done":
                    yield "done", job.result
                else:
                    yield "error", job.error
                return

from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from app.models import ClauseResult, JobSnapshot


@dataclass
class Job:
    id: str
    document_id: str
    filename: str
    clauses: list[str]
    created_at: float = field(default_factory=time.time)
    status: str = "queued"
    stage: str = "queued"
    error: str | None = None
    results: dict[int, ClauseResult] = field(default_factory=dict)
    document: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    timings: dict[str, float | bool | str] = field(default_factory=dict)
    provider: dict[str, str] | None = None
    finished_at: float | None = None
    closed: bool = False
    payload: bytes | None = None
    _condition: asyncio.Condition | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self._condition = asyncio.Condition()
        for index, clause in enumerate(self.clauses):
            self.results[index] = ClauseResult(index=index, clause=clause, mode="pending")

    @property
    def condition(self) -> asyncio.Condition:
        assert self._condition is not None
        return self._condition

    def update_result(self, result: ClauseResult) -> None:
        self.results[result.index] = result

    async def publish(self, event_type: str, **data: Any) -> None:
        event = {"type": event_type, "ts": int(time.time() * 1000), **data}
        async with self.condition:
            self.events.append(event)
            self.condition.notify_all()

    async def set_stage(self, stage: str, message: str = "") -> None:
        self.stage = stage
        await self.publish("status", stage=stage, message=message)

    async def finish(self, status: str, error: str | None = None) -> None:
        async with self.condition:
            self.status = status
            self.error = error
            self.finished_at = time.time()
            self.closed = True
            self.condition.notify_all()

    async def wait_for_events(
        self, after: int, timeout: float = 15.0
    ) -> tuple[list[dict[str, Any]], bool]:
        async with self.condition:
            if len(self.events) <= after and not self.closed:
                try:
                    await asyncio.wait_for(self.condition.wait(), timeout=timeout)
                except asyncio.TimeoutError:
                    return [], self.closed
            return self.events[after:], self.closed

    def snapshot(self) -> JobSnapshot:
        return JobSnapshot(
            id=self.id,
            document_id=self.document_id,
            filename=self.filename,
            status=self.status,  # type: ignore[arg-type]
            stage=self.stage,
            clauses=[self.results[index] for index in sorted(self.results)],
            document=self.document,
            error=self.error,
            created_at=self.created_at,
            finished_at=self.finished_at,
            timings={k: float(v) for k, v in self.timings.items() if isinstance(v, (int, float))},
        )


class JobManager:
    def __init__(self, max_jobs: int = 100) -> None:
        self.max_jobs = max_jobs
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self.tasks: set[asyncio.Task] = set()

    def create(
        self,
        document_id: str,
        filename: str,
        clauses: list[str],
        payload: bytes | None = None,
    ) -> Job:
        job = Job(
            id=uuid.uuid4().hex,
            document_id=document_id,
            filename=filename,
            clauses=clauses,
            payload=payload,
        )
        self.jobs[job.id] = job
        self.jobs.move_to_end(job.id)
        while len(self.jobs) > self.max_jobs:
            oldest_id, oldest = next(iter(self.jobs.items()))
            if not oldest.closed:
                break
            self.jobs.pop(oldest_id)
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def launch(self, job: Job, coroutine) -> None:
        job.status = "running"
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

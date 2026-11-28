"""In-process orchestrator: used by tests and when running without Paperclip."""
from __future__ import annotations

import asyncio
import uuid
from typing import Awaitable, Callable

from .base import HUMAN, Comment, Task

Dispatch = Callable[[str, Task], Awaitable[None]]


class LocalOrchestrator:
    def __init__(self, dispatch: Dispatch | None = None):
        self.dispatch = dispatch
        self.tasks: dict[str, Task] = {}
        self.queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self.cost_events: list[dict] = []

    def _enqueue(self, task: Task) -> None:
        if task.assignee != HUMAN:
            self.queue.put_nowait((task.assignee, task.id))

    async def create_task(self, title: str, payload: dict, assignee: str, author: str) -> str:
        tid = uuid.uuid4().hex[:10]
        t = Task(id=tid, title=title, assignee=assignee, payload=dict(payload),
                 comments=[Comment(author, f"Created: {title}", dict(payload))])
        self.tasks[tid] = t
        self._enqueue(t)
        return tid

    async def get_task(self, task_id: str) -> Task:
        return self.tasks[task_id]

    async def handoff(self, task_id, from_agent, to_agent, message, data=None) -> None:
        t = self.tasks[task_id]
        t.payload.update(data or {})
        t.comments.append(Comment(from_agent, message, dict(data or {})))
        t.assignee, t.status = to_agent, "todo"
        self._enqueue(t)

    async def request_review(self, task_id, from_agent, message, data=None) -> None:
        t = self.tasks[task_id]
        t.payload.update(data or {})
        t.payload["review_requested_by"] = from_agent
        t.payload.pop("review_decision", None)
        t.comments.append(Comment(from_agent, message, dict(data or {})))
        t.assignee, t.status = HUMAN, "in_review"

    async def complete(self, task_id, agent, message, data=None) -> None:
        t = self.tasks[task_id]
        t.payload.update(data or {})
        t.comments.append(Comment(agent, message, dict(data or {})))
        t.status = "done"

    async def block(self, task_id, agent, reason) -> None:
        t = self.tasks[task_id]
        t.comments.append(Comment(agent, f"Blocked: {reason}", {"reason": reason}))
        t.status = "blocked"

    async def report_cost(self, agent, model, input_tokens, output_tokens, cost_cents) -> None:
        self.cost_events.append({"agent": agent, "model": model, "input_tokens": input_tokens,
                                 "output_tokens": output_tokens, "cost_cents": cost_cents})

    # ---- human side (ops page / tests)
    async def pending_reviews(self) -> list[Task]:
        return [t for t in self.tasks.values() if t.status == "in_review"]

    async def approve(self, task_id: str, note: str = "") -> None:
        await self._decide(task_id, "approved", note)

    async def reject(self, task_id: str, note: str = "") -> None:
        await self._decide(task_id, "rejected", note)

    async def _decide(self, task_id: str, decision: str, note: str) -> None:
        t = self.tasks[task_id]
        if t.status != "in_review":
            raise ValueError(f"task {task_id} is not awaiting review")
        requester = t.payload.get("review_requested_by")
        await self.handoff(task_id, HUMAN, requester, f"{decision.capitalize()}. {note}".strip(),
                           {"review_decision": decision, "review_note": note})

    # ---- execution
    async def _step(self, agent: str, tid: str) -> bool:
        t = self.tasks[tid]
        if t.assignee != agent or t.status != "todo":
            return False  # stale wake
        t.status = "in_progress"
        if self.dispatch:
            await self.dispatch(agent, t)
        return True

    async def run_until_idle(self, max_steps: int = 500) -> int:
        steps = 0
        while not self.queue.empty() and steps < max_steps:
            agent, tid = self.queue.get_nowait()
            steps += await self._step(agent, tid)
        return steps

    async def serve(self) -> None:
        """Process wakes forever (used by the running app)."""
        while True:
            agent, tid = await self.queue.get()
            try:
                await self._step(agent, tid)
            except Exception:  # dispatch already parks failing tasks; keep serving
                pass

    def list_tasks(self, limit: int = 100) -> list[Task]:
        return list(self.tasks.values())[-limit:][::-1]

"""How agents talk to each other.

A Task is one unit of work (normally: one call attempt for one lead). Agents hand
a task to each other with a message + data; the data accumulates in the task
payload so the next agent has everything it needs. Paperclip implements this as
issues + comments + an issue document; LocalOrchestrator does it in memory.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

TaskStatus = Literal["todo", "in_progress", "in_review", "blocked", "done", "cancelled"]
HUMAN = "human"


@dataclass
class Comment:
    author: str
    text: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Task:
    id: str
    title: str
    assignee: str
    status: TaskStatus = "todo"
    payload: dict[str, Any] = field(default_factory=dict)
    comments: list[Comment] = field(default_factory=list)


class Orchestrator(Protocol):
    async def create_task(self, title: str, payload: dict, assignee: str, author: str) -> str: ...

    async def get_task(self, task_id: str) -> Task: ...

    async def handoff(self, task_id: str, from_agent: str, to_agent: str, message: str,
                      data: dict | None = None) -> None: ...

    async def request_review(self, task_id: str, from_agent: str, message: str,
                             data: dict | None = None) -> None: ...

    async def complete(self, task_id: str, agent: str, message: str,
                       data: dict | None = None) -> None: ...

    async def block(self, task_id: str, agent: str, reason: str) -> None: ...

    async def pending_reviews(self) -> list[Task]: ...

    async def approve(self, task_id: str, note: str = "") -> None: ...

    async def reject(self, task_id: str, note: str = "") -> None: ...

    async def report_cost(self, agent: str, model: str, input_tokens: int, output_tokens: int,
                          cost_cents: float) -> None: ...


def review_decision(task: Task, agent: str) -> str | None:
    """'approved' / 'rejected' if a human decided on a review *this agent* requested."""
    if task.payload.get("review_requested_by") != agent:
        return None
    return task.payload.get("review_decision")

"""Domain models shared by every agent."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class CallStatus(str, Enum):
    NEW = "NEW"
    CALL_QUEUED = "CALL_QUEUED"
    CALLING = "CALLING"
    NO_ANSWER = "NO_ANSWER"
    BUSY = "BUSY"
    CALLBACK_REQUESTED = "CALLBACK_REQUESTED"
    INTERESTED = "INTERESTED"
    SITE_VISIT_REQUESTED = "SITE_VISIT_REQUESTED"
    NOT_INTERESTED = "NOT_INTERESTED"
    WRONG_NUMBER = "WRONG_NUMBER"
    DO_NOT_CALL = "DO_NOT_CALL"
    NEEDS_HUMAN = "NEEDS_HUMAN"
    BLOCKED_COMPLIANCE = "BLOCKED_COMPLIANCE"


class Lead(BaseModel):
    id: str
    crm: str = "mock"
    name: str = ""
    phone: str | None = None
    email: str | None = None
    source: str | None = None
    project_type: str | None = None
    location: str | None = None
    budget_range: str | None = None
    timeline: str | None = None
    consent: bool = True
    ai_call_status: CallStatus | None = None
    attempts: int = 0
    last_call_at: datetime | None = None
    owner: str | None = None

    @property
    def ref(self) -> str:
        return f"{self.crm}:{self.id}"


class Turn(BaseModel):
    role: Literal["agent", "lead"]
    text: str


class ToolEvent(BaseModel):
    name: str
    args: dict[str, Any] = Field(default_factory=dict)


class CallRecord(BaseModel):
    call_id: str
    task_id: str
    lead_ref: str
    attempt: int = 1
    transport: str = "simulated"
    status: Literal["completed", "no_answer", "busy", "failed"] = "completed"
    transcript: list[Turn] = Field(default_factory=list)
    tool_events: list[ToolEvent] = Field(default_factory=list)
    duration_s: float = 0.0
    started_at: datetime | None = None
    ended_at: datetime | None = None
    cost_cents: float = 0.0


class Analysis(BaseModel):
    summary: str
    outcome: CallStatus
    sentiment: Literal["positive", "neutral", "negative"] = "neutral"
    qualification: dict[str, Any] = Field(default_factory=dict)
    objections: list[str] = Field(default_factory=list)
    follow_up_at: datetime | None = None
    needs_human: bool = False

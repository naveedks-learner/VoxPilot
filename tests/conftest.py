from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from voiceops.agents import dispatch
from voiceops.agents.context import AgentContext
from voiceops.config import load_config
from voiceops.crm.mock import MockCRM
from voiceops.models import CallRecord, Lead, ToolEvent, Turn
from voiceops.orchestrator.local import LocalOrchestrator
from voiceops.store import Store

from .fakes import FakeLLM

IST = ZoneInfo("Asia/Kolkata")


class Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now = self.now + timedelta(**kw)


class FakeLauncher:
    """Finishes every call immediately with the next scripted CallRecord shape."""

    def __init__(self):
        self.script: list[dict] = []
        self.started: list[dict] = []

    async def start_call(self, task_id, lead: Lead, phone, attempt, on_finished):
        call_id = uuid.uuid4().hex[:8]
        self.started.append({"task_id": task_id, "lead": lead, "phone": phone, "attempt": attempt})
        spec = self.script.pop(0) if self.script else {"status": "completed"}
        rec = CallRecord(
            call_id=call_id, task_id=task_id, lead_ref=lead.ref, attempt=attempt,
            status=spec.get("status", "completed"),
            transcript=[Turn(**t) for t in spec.get("transcript", [
                {"role": "agent", "text": "Hello, this is Asha, an AI assistant."},
                {"role": "lead", "text": "Yes, I want a villa."}])],
            tool_events=[ToolEvent(**e) for e in spec.get("tools", [])],
            started_at=datetime(2026, 11, 28, 5, 30), ended_at=datetime(2026, 11, 28, 5, 33),
            duration_s=180)
        await on_finished(rec)
        return call_id


@pytest.fixture
def env():
    cfg = load_config()
    cfg.app.require_call_approval = False
    cfg.voice.transport = "browser"
    store = Store("sqlite://")
    store.init()
    crm = MockCRM(store)
    llm = FakeLLM()
    launcher = FakeLauncher()
    clock = Clock(datetime(2026, 11, 28, 11, 0, tzinfo=IST))
    holder: dict = {}

    async def _dispatch(agent, task):
        await dispatch(agent, task, holder["ctx"])

    orch = LocalOrchestrator(_dispatch)
    ctx = AgentContext(cfg=cfg, store=store, crm=crm, orch=orch, llm=llm, launcher=launcher,
                       clock=clock)
    holder["ctx"] = ctx
    return ctx

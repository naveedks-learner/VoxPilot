"""Text-only call: the lead's side is a script (or typed by a tester). No audio, no cost
besides the LLM. Useful to exercise the whole agent team without any voice keys."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from ..config import AppConfig
from ..conversation.engine import ConversationEngine
from ..conversation.tools import CallSession
from ..models import CallRecord, Lead
from .base import OnFinished, guard_allowlist

DEFAULT_SCRIPT = [
    "Yes, I have a couple of minutes.",
    "I'm planning to build a house on my plot in Whitefield. Roughly what does it cost per square foot?",
    "It's a 30 by 40 plot, budget around 80 lakhs, and we want to start in March.",
    "Sure, a site visit next Saturday at 11 works.",
    "No, that's all. Thank you.",
]


class SimulatedLauncher:
    def __init__(self, cfg: AppConfig, llm, script: list[str] | None = None,
                 outcome: str = "completed"):
        self.cfg, self.llm, self.outcome = cfg, llm, outcome
        self.script = DEFAULT_SCRIPT if script is None and outcome == "completed" else (script or [])

    async def start_call(self, task_id: str, lead: Lead, phone: str, attempt: int,
                         on_finished: OnFinished) -> str:
        guard_allowlist(self.cfg, phone)
        call_id = uuid.uuid4().hex[:12]
        started = datetime.now(timezone.utc)
        rec = CallRecord(call_id=call_id, task_id=task_id, lead_ref=lead.ref, attempt=attempt,
                         transport="simulated", started_at=started)
        if self.outcome != "completed":
            rec.status = self.outcome  # type: ignore[assignment]
        else:
            session = CallSession(self.cfg)
            eng = ConversationEngine(self.llm, self.cfg, lead, session)
            eng.start()
            for line in self.script:
                if session.ended:
                    break
                await eng.respond(line)
            rec.transcript, rec.tool_events = eng.transcript, session.events
            rec.cost_cents = eng.cost_cents
        rec.ended_at = datetime.now(timezone.utc)
        rec.duration_s = (rec.ended_at - started).total_seconds()
        await on_finished(rec)
        return call_id

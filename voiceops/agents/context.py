"""Everything an agent needs, injected (so tests can swap any piece)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from ..config import AppConfig
from ..crm.base import CRMAdapter
from ..launchers.base import CallLauncher
from ..orchestrator.base import Orchestrator
from ..store import Store


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class AgentContext:
    cfg: AppConfig
    store: Store
    crm: CRMAdapter
    orch: Orchestrator
    llm: Any  # LLMClient-compatible: async chat(agent, messages, tools=None, json_mode=False)
    launcher: CallLauncher
    clock: Callable[[], datetime] = field(default=_utcnow)

    async def record_cost(self, agent: str, result: Any) -> None:
        if result is None:
            return
        self.store.add_cost(agent, result.cost_cents, self.clock())
        await self.orch.report_cost(agent, result.model or self.cfg.llm.model_for(agent),
                                    result.input_tokens, result.output_tokens, result.cost_cents)


def lead_id_from_ref(ref: str) -> str:
    return ref.split(":", 1)[1]

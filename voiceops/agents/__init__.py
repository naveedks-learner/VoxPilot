"""The agent team. Each agent is `async run(task | None, ctx)`."""
from __future__ import annotations

import logging

from ..models import CallStatus
from ..orchestrator.base import Task
from . import analyst, caller, compliance, crm_writer, followup, intake, manager
from .claims import release
from .context import AgentContext

log = logging.getLogger(__name__)

AGENTS = {
    "manager": manager.run,
    "intake": intake.run,
    "compliance": compliance.run,
    "caller": caller.run,
    "analyst": analyst.run,
    "crm_writer": crm_writer.run,
    "followup": followup.run,
}

# Shown in Paperclip's org chart (title, capabilities, reports_to)
ROSTER = {
    "manager": ("Sales Ops Manager", "Daily digest, escalations, oversees the calling team", None),
    "intake": ("Lead Intake", "Polls the CRM for new leads and opens call tasks", "manager"),
    "compliance": ("Compliance Guard", "Deterministic TRAI/consent/DND/time-window checks",
                   "manager"),
    "caller": ("Voice Caller", "Places outbound AI voice calls", "manager"),
    "analyst": ("Post-call Analyst", "Summarises calls and decides outcomes", "manager"),
    "crm_writer": ("CRM Writer", "Writes outcomes to the CRM; sensitive changes need review",
                   "manager"),
    "followup": ("Follow-up Scheduler", "Re-queues leads per follow-up rules", "manager"),
}


async def dispatch(agent: str, task: Task | None, ctx: AgentContext) -> None:
    handler = AGENTS.get(agent)
    if handler is None:
        raise KeyError(f"unknown agent {agent!r}")
    try:
        await handler(task, ctx)
    except Exception as e:  # an agent failure must not kill the loop; park the task
        log.exception("agent %s failed", agent)
        if task is None:
            raise
        p = task.payload
        if p.get("lead_ref"):  # never leave a lead claimed by a dead task
            release(ctx.store, p["lead_ref"], p.get("phone"))
            try:
                await ctx.crm.update_lead(p["lead_id"], {"ai_call_status": CallStatus.NEEDS_HUMAN})
                await ctx.crm.add_note(p["lead_id"], f"AI calling error in {agent}: "
                                                     f"{type(e).__name__}. Please follow up manually.")
            except Exception:
                log.exception("could not flag lead after %s failure", agent)
        await ctx.orch.block(task.id, agent, f"agent error: {type(e).__name__}: {e}")

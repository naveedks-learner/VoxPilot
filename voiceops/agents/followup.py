"""Follow-up Scheduler (autonomous, routine). Re-opens call tasks that are due."""
from __future__ import annotations

from ..crm.base import CRMError
from ..models import CallStatus
from ..orchestrator.base import Task
from ..phone import normalize_phone
from .claims import claim, set_task
from .context import AgentContext, lead_id_from_ref

NAME = "followup"
TERMINAL = {CallStatus.DO_NOT_CALL, CallStatus.NOT_INTERESTED, CallStatus.WRONG_NUMBER}


async def run(task: Task | None, ctx: AgentContext) -> None:
    queued = 0
    for f in ctx.store.due_followups(ctx.clock()):
        lead_id = lead_id_from_ref(f.lead_ref)
        try:
            lead = await ctx.crm.get_lead(lead_id)
        except CRMError:
            ctx.store.mark_followup(f.id, "cancelled")
            continue
        phone = normalize_phone(lead.phone)
        if not phone or lead.ai_call_status in TERMINAL:
            ctx.store.mark_followup(f.id, "cancelled")
            continue
        if claim(ctx.store, lead.ref, phone):
            continue  # a call for this lead is in progress; try next run
        tid = await ctx.orch.create_task(
            f"Follow-up call #{f.attempt} ({f.reason}): {lead.name or 'Unknown'} ({lead.ref})",
            {"lead_ref": lead.ref, "lead_id": lead.id, "lead_name": lead.name, "phone": phone,
             "attempt": f.attempt, "followup_id": f.id},
            "compliance", NAME)
        set_task(ctx.store, lead.ref, phone, tid)
        ctx.store.mark_followup(f.id, "queued")
        queued += 1
    if task is not None:
        await ctx.orch.complete(task.id, NAME, f"Follow-up run: {queued} call tasks queued.",
                                {"queued": queued})

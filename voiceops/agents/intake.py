"""Lead Intake agent (autonomous, routine every few minutes).

Finds new CRM leads, validates the phone number, and opens one call task per lead.
"""
from __future__ import annotations

from ..models import CallStatus
from ..orchestrator.base import Task
from ..phone import normalize_phone
from .claims import claim, set_task
from .context import AgentContext

NAME = "intake"


async def run(task: Task | None, ctx: AgentContext) -> None:
    queued, skipped = 0, 0
    for lead in await ctx.crm.list_new_leads():
        phone = normalize_phone(lead.phone)
        if not phone:
            await ctx.crm.update_lead(lead.id, {"ai_call_status": CallStatus.WRONG_NUMBER})
            await ctx.crm.add_note(lead.id, f"AI calling: phone number {lead.phone!r} is not valid.")
            ctx.store.audit(NAME, "invalid_phone", lead.ref, {"raw": lead.phone})
            skipped += 1
            continue
        conflict = claim(ctx.store, lead.ref, phone)
        if conflict == lead.ref:
            skipped += 1  # already being processed
            continue
        if conflict:
            other = ctx.store.open_task_for(conflict)
            await ctx.crm.update_lead(lead.id, {"ai_call_status": CallStatus.NEEDS_HUMAN})
            await ctx.crm.add_note(lead.id, f"AI calling: Duplicate phone number {phone} — another "
                                            f"lead with this number is already being called "
                                            f"(task {other}). Please merge the records.")
            ctx.store.audit(NAME, "duplicate_phone", lead.ref, {"phone": phone})
            skipped += 1
            continue
        await ctx.crm.update_lead(lead.id, {"ai_call_status": CallStatus.CALL_QUEUED})
        attempt = lead.attempts + 1
        tid = await ctx.orch.create_task(
            f"Call lead: {lead.name or 'Unknown'} ({lead.ref})",
            {"lead_ref": lead.ref, "lead_id": lead.id, "lead_name": lead.name, "phone": phone,
             "attempt": attempt},
            "compliance", NAME)
        set_task(ctx.store, lead.ref, phone, tid)
        ctx.store.audit(NAME, "queued", lead.ref, {"task_id": tid})
        queued += 1
    if task is not None:
        await ctx.orch.complete(task.id, NAME, f"Intake run: {queued} queued, {skipped} skipped.",
                                {"queued": queued, "skipped": skipped})

"""Compliance Guard (autonomous, deterministic — no LLM).

Decides if a call may be placed now; defers, blocks, asks for human approval, or
hands the task to the Caller.
"""
from __future__ import annotations

from ..models import CallStatus
from ..orchestrator.base import Task, review_decision
from ..rules import check_compliance
from .claims import release
from .context import AgentContext

NAME = "compliance"


async def run(task: Task, ctx: AgentContext) -> None:
    p = task.payload
    ref, phone = p["lead_ref"], p["phone"]

    decision = review_decision(task, NAME)
    if decision == "rejected":
        await ctx.crm.update_lead(p["lead_id"], {"ai_call_status": CallStatus.NEEDS_HUMAN})
        await ctx.crm.add_note(p["lead_id"], f"AI call not approved by reviewer. "
                                             f"{p.get('review_note') or ''}".strip())
        release(ctx.store, ref, phone)
        await ctx.orch.complete(task.id, NAME, "Call rejected by human; lead handed to sales team.")
        return

    lead = await ctx.crm.get_lead(p["lead_id"])
    lead.phone = phone
    now = ctx.clock()
    result = check_compliance(lead, ctx.cfg, now, ctx.store.calls_for_lead(ref),
                              ctx.store.is_dnc(phone))
    if result.defer_until is not None:
        ctx.store.add_followup(ref, result.defer_until, f"deferred:{result.reasons[0]}",
                               p["attempt"])
        release(ctx.store, ref, phone)
        await ctx.orch.complete(task.id, NAME,
                                f"Deferred ({', '.join(result.reasons)}) until "
                                f"{result.defer_until.isoformat()}.",
                                {"deferred_until": result.defer_until.isoformat()})
        return
    if not result.ok:
        status = CallStatus.DO_NOT_CALL if "dnc" in result.reasons else CallStatus.BLOCKED_COMPLIANCE
        await ctx.crm.update_lead(p["lead_id"], {"ai_call_status": status})
        await ctx.crm.add_note(p["lead_id"], f"AI call blocked by compliance: "
                                             f"{', '.join(result.reasons)}.")
        ctx.store.audit(NAME, "blocked", ref, {"reasons": result.reasons})
        release(ctx.store, ref, phone)
        await ctx.orch.block(task.id, NAME, ", ".join(result.reasons))
        return
    if ctx.cfg.app.require_call_approval and decision != "approved":
        await ctx.orch.request_review(
            task.id, NAME,
            f"Compliance checks passed. Approve AI call to {p.get('lead_name') or ref} "
            f"({phone}), attempt {p['attempt']}?", {"compliance": "passed"})
        return
    await ctx.orch.handoff(task.id, NAME, "caller",
                           f"Compliance passed (attempt {p['attempt']}). Please place the call.",
                           {"compliance": "passed"})

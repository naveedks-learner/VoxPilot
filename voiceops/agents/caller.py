"""Caller agent (autonomous). Places the call; the live conversation runs in the
voice runtime. When the call ends the task is handed to the Post-call Analyst."""
from __future__ import annotations

from datetime import timedelta

from ..launchers.base import NotAllowed
from ..models import CallRecord, CallStatus
from ..orchestrator.base import Task
from .claims import release
from .context import AgentContext

NAME = "caller"


async def _hand_to_analyst(task: Task, rec: CallRecord, ctx: AgentContext) -> None:
    if rec.cost_cents:
        ctx.store.add_cost(NAME, rec.cost_cents, ctx.clock())
        await ctx.orch.report_cost(NAME, ctx.cfg.llm.model_for(NAME), 0, 0, rec.cost_cents)
    await ctx.orch.handoff(task.id, NAME, "analyst",
                           f"Call finished: {rec.status}, {rec.duration_s:.0f}s, "
                           f"{len(rec.transcript)} turns.", {"call_id": rec.call_id})


async def run(task: Task, ctx: AgentContext) -> None:
    p = task.payload
    finished = ctx.store.call_for_task(task.id, p["attempt"])
    if finished is not None:  # re-woken after a call that ended outside our run
        await _hand_to_analyst(task, finished, ctx)
        return
    spent = ctx.store.month_cost_cents(ctx.clock())
    if spent >= ctx.cfg.app.monthly_budget_cents:
        release(ctx.store, p["lead_ref"], p["phone"])
        await ctx.crm.update_lead(p["lead_id"], {"ai_call_status": CallStatus.CALL_QUEUED})
        ctx.store.add_followup(p["lead_ref"], ctx.clock() + timedelta(days=1), "deferred:budget",
                               p["attempt"])
        await ctx.orch.block(task.id, NAME, f"monthly budget cap reached ({spent:.2f} of "
                                            f"{ctx.cfg.app.monthly_budget_cents} cents)")
        return

    if not ctx.store.claim_lead(f"call:{task.id}:{p['attempt']}", task.id):
        return  # duplicate wake: this attempt's call is already ringing / in progress

    lead = await ctx.crm.get_lead(p["lead_id"])
    await ctx.crm.update_lead(lead.id, {"ai_call_status": CallStatus.CALLING})

    async def on_finished(rec: CallRecord) -> None:
        ctx.store.save_call(rec)
        ctx.store.audit(NAME, f"call_{rec.status}", rec.lead_ref, {"call_id": rec.call_id})
        has_run = getattr(ctx.orch, "has_run", None)
        if has_run is not None and not has_run(NAME):
            # The wake that placed the call has ended (Paperclip ties writes to a live run):
            # ask for a fresh wake; run() then hands the stored call to the analyst.
            await ctx.orch.wake(NAME, task.id, "call_finished")
            return
        await _hand_to_analyst(task, rec, ctx)

    try:
        await ctx.launcher.start_call(task.id, lead, p["phone"], p["attempt"], on_finished)
    except NotAllowed as e:
        await ctx.crm.update_lead(lead.id, {"ai_call_status": CallStatus.BLOCKED_COMPLIANCE})
        release(ctx.store, p["lead_ref"], p["phone"])
        await ctx.orch.block(task.id, NAME, f"launcher refused: {e}")

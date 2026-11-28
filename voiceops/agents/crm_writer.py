"""CRM Writer. Autonomous for normal updates; sensitive statuses need a human first."""
from __future__ import annotations

from ..models import Analysis, CallStatus
from ..orchestrator.base import HUMAN, Task, review_decision
from ..rules import next_followup
from .claims import release
from .context import AgentContext

NAME = "crm_writer"


def _note(a: Analysis, attempt: int) -> str:
    lines = [f"AI call #{attempt} — outcome: {a.outcome.value} ({a.sentiment})", a.summary]
    if a.qualification:
        lines.append("Qualification: " + ", ".join(f"{k}={v}" for k, v in a.qualification.items()))
    if a.objections:
        lines.append("Objections: " + "; ".join(a.objections))
    if a.follow_up_at:
        lines.append(f"Follow-up requested: {a.follow_up_at.isoformat()}")
    return "\n".join(lines)


async def run(task: Task, ctx: AgentContext) -> None:
    p = task.payload
    a = Analysis.model_validate(p["analysis"])
    decision = review_decision(task, NAME)

    if a.outcome in ctx.cfg.app.sensitive_statuses:
        if decision is None:
            await ctx.orch.request_review(
                task.id, NAME,
                f"Analyst proposes status {a.outcome.value} for {p.get('lead_name') or p['lead_ref']}."
                f" Summary: {a.summary} Approve this CRM update?", {})
            return
        if decision == "rejected":
            a.outcome, a.needs_human = CallStatus.NEEDS_HUMAN, True

    now = ctx.clock()
    fields = {"ai_call_status": a.outcome, "summary": a.summary, "last_call_at": now,
              "attempts": p["attempt"], **a.qualification}
    await ctx.crm.update_lead(p["lead_id"], fields)
    await ctx.crm.add_note(p["lead_id"], _note(a, p["attempt"]))
    if a.outcome == CallStatus.DO_NOT_CALL:
        ctx.store.add_dnc(p["phone"], a.summary)
    if a.needs_human or a.outcome == CallStatus.NEEDS_HUMAN:
        await ctx.orch.create_task(
            f"Human follow-up: {p.get('lead_name') or p['lead_ref']} ({a.outcome.value})",
            {"lead_ref": p["lead_ref"], "phone": p["phone"], "summary": a.summary,
             "follow_up_at": a.follow_up_at.isoformat() if a.follow_up_at else None},
            HUMAN, NAME)
    due = next_followup(a.outcome, p["attempt"], now, ctx.cfg, requested_at=a.follow_up_at)
    if due is not None:
        ctx.store.add_followup(p["lead_ref"], due, a.outcome.value, p["attempt"] + 1)
    ctx.store.audit(NAME, "crm_updated", p["lead_ref"], {"status": a.outcome.value})
    release(ctx.store, p["lead_ref"], p["phone"])
    await ctx.orch.complete(task.id, NAME,
                            f"CRM updated: {a.outcome.value}."
                            + (f" Next follow-up {due.isoformat()}." if due else ""),
                            {"next_followup": due.isoformat() if due else None})

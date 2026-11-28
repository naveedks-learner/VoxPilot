"""Sales Ops Manager (root of the org chart). Posts a daily digest."""
from __future__ import annotations

from collections import Counter

from ..orchestrator.base import Task
from .context import AgentContext

NAME = "manager"


def build_digest(ctx: AgentContext) -> str:
    today = ctx.clock().astimezone().date()
    outcomes: Counter = Counter()
    for rec, analysis in ctx.store.recent_calls(500):
        when = rec.ended_at or rec.started_at
        if when and when.astimezone().date() != today:
            continue
        outcomes[analysis.outcome.value if analysis else rec.status] += 1
    pending = ctx.store.list_followups("pending")
    spent = ctx.store.month_cost_cents(ctx.clock())
    lines = [f"Calls today: {sum(outcomes.values())}"]
    lines += [f"{k}: {v}" for k, v in sorted(outcomes.items())]
    lines.append(f"Pending follow-ups: {len(pending)}")
    lines.append(f"LLM spend this month: {spent:.2f} cents of "
                 f"{ctx.cfg.app.monthly_budget_cents} budget")
    return "\n".join(lines)


async def run(task: Task | None, ctx: AgentContext) -> None:
    text = build_digest(ctx)
    tid = task.id if task is not None else await ctx.orch.create_task(
        f"Daily digest {ctx.clock().date().isoformat()}", {}, NAME, NAME)
    await ctx.orch.complete(tid, NAME, text)

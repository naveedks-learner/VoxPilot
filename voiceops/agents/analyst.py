"""Post-call Analyst (autonomous). Turns a call into a structured Analysis.

Deterministic signals win over the LLM: call status (no answer / busy) needs no
LLM at all, and explicit tool events (do-not-call, site visit, human callback)
override whatever outcome the LLM suggests.
"""
from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from ..config import AppConfig
from ..models import Analysis, CallRecord, CallStatus, Lead
from ..orchestrator.base import Task
from .context import AgentContext

NAME = "analyst"
LLM_OUTCOMES = ["INTERESTED", "NOT_INTERESTED", "CALLBACK_REQUESTED", "SITE_VISIT_REQUESTED",
                "WRONG_NUMBER", "NEEDS_HUMAN"]
QUAL_KEYS = ("project_type", "location", "budget_range", "timeline", "plot_size")
FAILED_SUMMARY = "Automatic analysis failed; please review the transcript."

PROMPT = """You analyse sales calls for {company}, a construction company.
Return ONLY a JSON object with keys:
 "summary": 2-3 sentence summary for the sales team,
 "outcome": one of {outcomes},
 "sentiment": "positive" | "neutral" | "negative",
 "qualification": object with any of {qual} that the lead stated (omit unknown),
 "objections": list of short strings,
 "follow_up_at": ISO-8601 datetime with timezone if the lead asked to be called at a specific time, else null,
 "needs_human": true if a human should step in.
Current time: {now}. Timezone: {tz}."""


def _parse_slot(date: str | None, time_: str | None, tz: str) -> datetime | None:
    if not date:
        return None
    try:
        return datetime.fromisoformat(f"{date}T{time_ or '11:00'}").replace(tzinfo=ZoneInfo(tz))
    except ValueError:
        return None


async def analyze(call: CallRecord, lead: Lead, llm, cfg: AppConfig, now: datetime):
    """Returns (Analysis, LLMResult | None)."""
    if call.status in ("no_answer", "busy", "failed"):
        outcome = CallStatus.BUSY if call.status == "busy" else CallStatus.NO_ANSWER
        return Analysis(summary=f"Call attempt {call.attempt}: {call.status.replace('_', ' ')}.",
                        outcome=outcome), None

    tool_names = [e.name for e in call.tool_events]
    qual: dict = {}
    for e in call.tool_events:
        if e.name == "record_qualification":
            qual.update({k: v for k, v in e.args.items() if v})

    transcript = "\n".join(f"{t.role.upper()}: {t.text}" for t in call.transcript)
    tools_txt = json.dumps([e.model_dump() for e in call.tool_events])
    messages = [
        {"role": "system", "content": PROMPT.format(
            company=cfg.business.company.name, outcomes=LLM_OUTCOMES, qual=list(QUAL_KEYS),
            now=now.isoformat(), tz=cfg.app.timezone)},
        {"role": "user", "content": f"Lead: {lead.name}\nTool events: {tools_txt}\n"
                                    f"Transcript:\n{transcript}"},
    ]
    result = None
    try:
        result = await llm.chat(NAME, messages, json_mode=True)
        data = json.loads(result.content)
        if data.get("outcome") not in LLM_OUTCOMES:
            raise ValueError(f"unknown outcome {data.get('outcome')!r}")
        data["qualification"] = {k: v for k, v in (data.get("qualification") or {}).items()
                                 if k in QUAL_KEYS and v}
        analysis = Analysis.model_validate(data)
    except (json.JSONDecodeError, ValueError, ValidationError, TypeError, AttributeError):
        analysis = Analysis(summary=FAILED_SUMMARY, outcome=CallStatus.NEEDS_HUMAN,
                            needs_human=True)
    except Exception:  # LLM/network failure — never lose the call
        analysis = Analysis(summary=FAILED_SUMMARY, outcome=CallStatus.NEEDS_HUMAN,
                            needs_human=True)

    analysis.qualification = {**analysis.qualification, **qual}
    if "mark_do_not_call" in tool_names:
        analysis.outcome, analysis.follow_up_at = CallStatus.DO_NOT_CALL, None
    elif "request_human_callback" in tool_names:
        analysis.outcome, analysis.needs_human = CallStatus.NEEDS_HUMAN, True
    elif "book_site_visit" in tool_names:
        ev = next(e for e in call.tool_events if e.name == "book_site_visit")
        analysis.outcome = CallStatus.SITE_VISIT_REQUESTED
        analysis.follow_up_at = _parse_slot(ev.args.get("preferred_date"),
                                            ev.args.get("preferred_time"), cfg.app.timezone)
        analysis.needs_human = True  # a person confirms the visit
    return analysis, result


async def run(task: Task, ctx: AgentContext) -> None:
    p = task.payload
    call = ctx.store.get_call(p["call_id"])
    lead = await ctx.crm.get_lead(p["lead_id"])
    analysis, result = await analyze(call, lead, ctx.llm, ctx.cfg, ctx.clock())
    ctx.store.save_call(call, analysis)
    await ctx.record_cost(NAME, result)
    await ctx.orch.handoff(task.id, NAME, "crm_writer",
                           f"Outcome {analysis.outcome.value}: {analysis.summary}",
                           {"analysis": analysis.model_dump(mode="json")})

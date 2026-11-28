from datetime import datetime
from zoneinfo import ZoneInfo

from voiceops.agents.analyst import FAILED_SUMMARY, analyze
from voiceops.config import load_config
from voiceops.models import CallRecord, CallStatus, Lead, ToolEvent, Turn

from .fakes import FakeLLM

NOW = datetime(2026, 11, 28, 11, tzinfo=ZoneInfo("Asia/Kolkata"))
LEAD = Lead(id="1", name="Ravi", phone="+919845012345")


def call(**kw):
    base = dict(call_id="c", task_id="t", lead_ref="mock:1",
                transcript=[Turn(role="agent", text="Hi"), Turn(role="lead", text="Hello")])
    base.update(kw)
    return CallRecord(**base)


async def test_analyst_malformed_llm_output():
    for bad in ["not json at all", '{"summary": "x", "outcome": "MAYBE"}', '[1,2]']:
        a, _ = await analyze(call(), LEAD, FakeLLM(bad), load_config(), NOW)
        assert a.outcome == CallStatus.NEEDS_HUMAN and a.needs_human
        assert a.summary == FAILED_SUMMARY


async def test_analyst_llm_exception_does_not_crash():
    class Boom:
        async def chat(self, *a, **k):
            raise RuntimeError("network down")
    a, r = await analyze(call(), LEAD, Boom(), load_config(), NOW)
    assert a.outcome == CallStatus.NEEDS_HUMAN and r is None


async def test_no_answer_skips_llm():
    llm = FakeLLM()
    a, r = await analyze(call(status="no_answer", transcript=[]), LEAD, llm, load_config(), NOW)
    assert a.outcome == CallStatus.NO_ANSWER and r is None and llm.calls == []
    a, _ = await analyze(call(status="busy"), LEAD, llm, load_config(), NOW)
    assert a.outcome == CallStatus.BUSY


async def test_tool_events_take_precedence():
    llm = FakeLLM({"summary": "s", "outcome": "INTERESTED", "qualification": {"budget_range": "50L",
                                                                             "junk": 1}})
    c = call(tool_events=[
        ToolEvent(name="record_qualification", args={"project_type": "villa", "location": ""}),
        ToolEvent(name="book_site_visit", args={"preferred_date": "2026-11-30",
                                                "preferred_time": "15:00"})])
    a, r = await analyze(c, LEAD, llm, load_config(), NOW)
    assert a.outcome == CallStatus.SITE_VISIT_REQUESTED
    assert a.follow_up_at == datetime(2026, 11, 30, 15, tzinfo=ZoneInfo("Asia/Kolkata"))
    assert a.qualification == {"budget_range": "50L", "project_type": "villa"}
    assert llm.calls[0]["json_mode"] is True and r is not None


async def test_do_not_call_beats_everything():
    llm = FakeLLM({"summary": "s", "outcome": "INTERESTED"})
    c = call(tool_events=[ToolEvent(name="book_site_visit", args={}),
                          ToolEvent(name="mark_do_not_call", args={})])
    a, _ = await analyze(c, LEAD, llm, load_config(), NOW)
    assert a.outcome == CallStatus.DO_NOT_CALL and a.follow_up_at is None

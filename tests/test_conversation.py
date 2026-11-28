import pytest

from voiceops.config import load_config
from voiceops.conversation.engine import ConversationEngine
from voiceops.conversation.prompt import build_system_prompt, opening_line
from voiceops.conversation.tools import TOOL_SCHEMAS, CallSession, lookup_info
from voiceops.launchers.base import NotAllowed
from voiceops.launchers.simulated import SimulatedLauncher
from voiceops.models import Lead

from .fakes import FakeLLM, tool_call

LEAD = Lead(id="1", name="Ravi Kumar", phone="+919845012345")


def test_prompt_has_disclosure_and_company_facts():
    cfg = load_config()
    p = build_system_prompt(cfg, LEAD)
    assert "AI assistant" in p and "BuildRight Constructions" in p and "Ravi Kumar" in p
    assert "1,950" in p  # pricing from business.yaml
    assert "AI assistant" in opening_line(cfg, LEAD)


def test_tool_schemas_names():
    names = {t["function"]["name"] for t in TOOL_SCHEMAS}
    assert names == {"lookup_info", "record_qualification", "book_site_visit",
                     "request_human_callback", "mark_do_not_call", "end_call"}


def test_lookup_info_keyword_match():
    cfg = load_config()
    assert "square foot" in lookup_info(cfg, "what is the cost per sqft")
    assert "specialist" in lookup_info(cfg, "do you build swimming pools on mars")


def test_session_records_tools_and_end():
    s = CallSession(load_config())
    s.handle_tool("mark_do_not_call", {})
    assert s.do_not_call and [e.name for e in s.events] == ["mark_do_not_call"]
    s.handle_tool("end_call", {"reason": "done"})
    assert s.ended


async def test_engine_runs_tool_then_replies():
    llm = FakeLLM(tool_call("lookup_info", {"topic": "price"}), "It starts at 1,950 per sqft.")
    eng = ConversationEngine(llm, load_config(), LEAD, CallSession(load_config()))
    eng.start()
    reply = await eng.respond("How much does it cost?")
    assert reply == "It starts at 1,950 per sqft."
    second = llm.calls[1]["messages"]
    assert second[-1]["role"] == "tool" and "square foot" in second[-1]["content"]
    assert [t.role for t in eng.transcript] == ["agent", "lead", "agent"]
    assert eng.cost_cents > 0


async def test_engine_ends_on_end_call():
    llm = FakeLLM(tool_call("end_call", {"reason": "bye"}), "Thank you, goodbye!")
    eng = ConversationEngine(llm, load_config(), LEAD, CallSession(load_config()))
    eng.start()
    await eng.respond("Not now, bye")
    assert eng.session.ended


async def test_simulated_call_transcript_order():
    cfg = load_config()
    cfg.voice.transport = "simulated"
    llm = FakeLLM("Great, what kind of project?", "Thanks, goodbye.")
    launcher = SimulatedLauncher(cfg, llm, script=["Yes, now is fine", "A villa"])
    got = []

    async def done(rec):
        got.append(rec)
    await launcher.start_call("t1", LEAD, LEAD.phone, 1, done)
    (rec,) = got
    assert rec.status == "completed" and rec.transport == "simulated"
    assert [t.role for t in rec.transcript] == ["agent", "lead", "agent", "lead", "agent"]
    assert rec.transcript[1].text == "Yes, now is fine"


async def test_launcher_refuses_non_allowlisted():
    cfg = load_config()
    cfg.voice.transport = "twilio"
    cfg.app.allowlist = ["+919800000000"]
    launcher = SimulatedLauncher(cfg, FakeLLM(), script=[])
    with pytest.raises(NotAllowed):
        await launcher.start_call("t1", LEAD, LEAD.phone, 1, None)


async def test_simulated_no_answer_script():
    cfg = load_config()
    launcher = SimulatedLauncher(cfg, FakeLLM(), script=None, outcome="no_answer")
    got = []

    async def done(rec):
        got.append(rec)
    await launcher.start_call("t1", LEAD, LEAD.phone, 1, done)
    assert got[0].status == "no_answer" and got[0].transcript == []

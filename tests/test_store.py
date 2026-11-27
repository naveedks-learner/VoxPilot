from datetime import datetime, timedelta, timezone

from voiceops.models import Analysis, CallRecord, CallStatus, Turn
from voiceops.store import Store

NOW = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)


def make_store() -> Store:
    s = Store("sqlite://")
    s.init()
    return s


def test_call_roundtrip():
    s = make_store()
    rec = CallRecord(call_id="c1", task_id="t1", lead_ref="mock:1",
                     transcript=[Turn(role="agent", text="Hi")], started_at=NOW)
    s.save_call(rec)
    s.save_call(rec, Analysis(summary="ok", outcome=CallStatus.INTERESTED))
    got = s.get_call("c1")
    assert got.transcript[0].text == "Hi"
    assert s.get_analysis("c1").outcome == CallStatus.INTERESTED
    assert [c.call_id for c in s.calls_for_lead("mock:1")] == ["c1"]


def test_followups_due():
    s = make_store()
    fid = s.add_followup("mock:1", NOW - timedelta(minutes=1), "NO_ANSWER", 2)
    s.add_followup("mock:2", NOW + timedelta(hours=1), "NO_ANSWER", 2)
    due = s.due_followups(NOW)
    assert [f.id for f in due] == [fid]
    assert s.pending_followup_for("mock:1").attempt == 2
    s.mark_followup(fid, "queued")
    assert s.due_followups(NOW) == []


def test_dnc_and_claims():
    s = make_store()
    s.add_dnc("+919845012345", "asked")
    assert s.is_dnc("+919845012345")
    assert not s.is_dnc("+919845000000")
    assert s.claim_lead("mock:1", "t1") is True
    assert s.claim_lead("mock:1", "t2") is False
    assert s.open_task_for("mock:1") == "t1"
    s.release_lead("mock:1")
    assert s.claim_lead("mock:1", "t3") is True


def test_cost_and_audit():
    s = make_store()
    s.add_cost("analyst", 1.5, NOW)
    s.add_cost("caller", 2.0, NOW)
    assert s.month_cost_cents(NOW) == 3.5
    s.audit("intake", "queued", "mock:1", {"x": 1})
    assert s.list_audit(10)[0]["action"] == "queued"

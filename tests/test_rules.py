from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from voiceops.config import load_config
from voiceops.models import CallRecord, CallStatus, Lead
from voiceops.rules import check_compliance, next_followup

IST = ZoneInfo("Asia/Kolkata")
PHONE = "+919845012345"


def cfg(**app):
    c = load_config()
    c.app.allowlist = [PHONE]
    c.voice.transport = "twilio"
    for k, v in app.items():
        setattr(c.app, k, v)
    return c


def at(h, m=0, day=28):
    return datetime(2026, 11, day, h, m, tzinfo=IST)


def lead(**kw):
    base = dict(id="1", name="Ravi", phone=PHONE)
    base.update(kw)
    return Lead(**base)


def test_compliance_pass_in_window():
    r = check_compliance(lead(), cfg(), at(11), [], False)
    assert r.ok and r.reasons == [] and r.defer_until is None


def test_compliance_outside_window_defers():
    r = check_compliance(lead(), cfg(), at(22, 30), [], False)
    assert not r.ok and r.reasons == ["outside_call_window"]
    assert r.defer_until == at(9, 0, day=29)


def test_compliance_before_window_defers_same_day():
    r = check_compliance(lead(), cfg(), at(7, 15), [], False)
    assert r.defer_until == at(9, 0)


@pytest.mark.parametrize("kw,dnc,reason", [
    ({"phone": None}, False, "invalid_phone"),
    ({}, True, "dnc"),
    ({"ai_call_status": CallStatus.DO_NOT_CALL}, False, "dnc"),
    ({"consent": False}, False, "no_consent"),
    ({"phone": "+919800000000"}, False, "not_allowlisted"),
    ({"attempts": 6}, False, "max_attempts"),
])
def test_compliance_hard_blocks(kw, dnc, reason):
    r = check_compliance(lead(**kw), cfg(), at(11), [], dnc)
    assert not r.ok and r.defer_until is None and r.reasons[0] == reason


def test_production_mode_ignores_allowlist():
    r = check_compliance(lead(phone="+919800000000"), cfg(mode="production"), at(11), [], False)
    assert r.ok


def test_min_gap_defers():
    last = CallRecord(call_id="c", task_id="t", lead_ref="mock:1",
                      ended_at=at(10, 30).astimezone(timezone.utc))
    r = check_compliance(lead(), cfg(), at(11), [last], False)
    assert not r.ok and r.reasons == ["min_gap"]
    assert r.defer_until == at(12, 30)


@pytest.mark.parametrize("attempt,delta", [(1, 240), (2, 1440), (3, 4320)])
def test_no_answer_backoff(attempt, delta):
    now = at(11)
    assert next_followup(CallStatus.NO_ANSWER, attempt, now, cfg()) == now + timedelta(minutes=delta)


def test_no_answer_gives_up():
    assert next_followup(CallStatus.NO_ANSWER, 4, at(11), cfg()) is None


def test_callback_uses_requested_time():
    req = at(17, day=29)
    assert next_followup(CallStatus.CALLBACK_REQUESTED, 1, at(11), cfg(), requested_at=req) == req
    assert next_followup(CallStatus.CALLBACK_REQUESTED, 1, at(11), cfg()) == at(11) + timedelta(days=1)


def test_site_visit_confirmation_day_before():
    slot = at(11, day=30)
    assert next_followup(CallStatus.SITE_VISIT_REQUESTED, 1, at(11), cfg(), requested_at=slot) == at(11, day=29)


@pytest.mark.parametrize("s", [CallStatus.NOT_INTERESTED, CallStatus.WRONG_NUMBER,
                               CallStatus.DO_NOT_CALL, CallStatus.NEEDS_HUMAN])
def test_terminal_statuses_no_followup(s):
    assert next_followup(s, 1, at(11), cfg()) is None


def test_poc_browser_transport_skips_allowlist():
    c = cfg()
    c.voice.transport = "browser"
    assert check_compliance(lead(phone="+919800000000"), c, at(11), [], False).ok

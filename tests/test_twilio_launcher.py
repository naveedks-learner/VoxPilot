import httpx
import pytest
import respx

from voiceops.config import load_config
from voiceops.launchers.base import NotAllowed
from voiceops.launchers.twilio import TWILIO_API, TwilioLauncher, map_status
from voiceops.models import Lead

MINE = "+919845012345"
LEAD = Lead(id="1", name="Ravi", phone=MINE)


@pytest.fixture
def launcher(monkeypatch):
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC1")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tok")
    monkeypatch.setenv("TWILIO_FROM_NUMBER", "+14155550100")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://voice.example.com")
    cfg = load_config()
    cfg.voice.transport = "twilio"
    cfg.app.allowlist = [MINE]
    return TwilioLauncher(cfg, client=httpx.AsyncClient())


@pytest.mark.parametrize("tw,talked,ours", [
    ("no-answer", False, "no_answer"), ("busy", False, "busy"), ("failed", False, "failed"),
    ("completed", True, "completed"), ("completed", False, "no_answer"), ("weird", False, "failed")])
def test_map_status(tw, talked, ours):
    assert map_status(tw, talked) == ours


async def test_refuses_number_not_in_allowlist(launcher):
    with pytest.raises(NotAllowed):
        await launcher.start_call("t", LEAD, "+919800000000", 1, None)


@respx.mock
async def test_places_call_with_twiml_and_callback(launcher):
    route = respx.post(f"{TWILIO_API}/Accounts/AC1/Calls.json").mock(
        return_value=httpx.Response(201, json={"sid": "CA1"}))
    cid = await launcher.start_call("t", LEAD, MINE, 1, None)
    form = dict(x.split("=", 1) for x in route.calls[0].request.content.decode().split("&"))
    assert form["To"] == "%2B919845012345" and form["From"] == "%2B14155550100"
    assert cid in httpx.URL("https://x/?" + "u=" + form["Url"]).params["u"]
    assert 'wss://voice.example.com/twilio/ws/' in launcher.twiml(cid)


@respx.mock
async def test_no_answer_status_finishes_call(launcher, monkeypatch):
    respx.post(f"{TWILIO_API}/Accounts/AC1/Calls.json").mock(return_value=httpx.Response(201, json={}))
    got = []

    async def done(rec):
        got.append(rec)
    import voiceops.launchers.twilio as tw

    async def no_sleep(_):
        return None
    monkeypatch.setattr(tw.asyncio, "sleep", no_sleep)
    cid = await launcher.start_call("t", LEAD, MINE, 2, done)
    await launcher.on_status(cid, "no-answer")
    await launcher.on_status(cid, "completed")
    assert [r.status for r in got] == ["no_answer"] and got[0].attempt == 2


async def test_requires_https_public_url(launcher):
    launcher.base = "http://localhost:8000"
    with pytest.raises(NotAllowed):
        await launcher.start_call("t", LEAD, MINE, 1, None)

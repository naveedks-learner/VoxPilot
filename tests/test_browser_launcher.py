import asyncio

from voiceops.config import load_config
from voiceops.launchers.browser import BrowserLauncher
from voiceops.models import Lead

LEAD = Lead(id="1", name="Ravi", phone="+919845012345")


def make(timeout=0.05):
    cfg = load_config()
    cfg.voice.transport = "browser"
    cfg.voice.ring_timeout_s = timeout
    return BrowserLauncher(cfg)


async def test_ring_timeout_is_no_answer():
    launcher, got = make(), []

    async def done(rec):
        got.append(rec)
    cid = await launcher.start_call("t1", LEAD, LEAD.phone, 1, done)
    assert launcher.ringing()[0]["call_id"] == cid
    await asyncio.sleep(0.15)
    assert got[0].status == "no_answer" and got[0].transport == "browser"
    assert launcher.ringing() == []


async def test_decline_is_busy_and_finishes_once():
    launcher, got = make(timeout=5), []

    async def done(rec):
        got.append(rec)
    cid = await launcher.start_call("t1", LEAD, LEAD.phone, 1, done)
    await launcher.decline(cid)
    await launcher.decline(cid)
    assert [r.status for r in got] == ["busy"]


def test_softphone_routes_registered():
    from fastapi.testclient import TestClient

    from voiceops.app import create_app
    cfg = load_config()
    cfg.voice.transport = "browser"
    app = create_app(cfg, database_url="sqlite://", start_background=False)
    c = TestClient(app)
    assert "Softphone" in c.get("/softphone").text
    assert c.get("/softphone/calls").json() == []
    assert c.post("/softphone/nope/decline").status_code == 404


def test_pipeline_module_imports_with_pipecat():
    from voiceops.voice import pipeline
    schema = pipeline._tools_schema()
    assert len(schema.standard_tools) == 6

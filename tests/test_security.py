import base64
import hashlib
import hmac

import pytest
from fastapi.testclient import TestClient

from voiceops.app import create_app
from voiceops.config import load_config

from .fakes import FakeLLM

ON_RAILWAY = "RAILWAY_PROJECT_ID"


def client(transport="simulated"):
    cfg = load_config()
    cfg.voice.transport = transport
    app = create_app(cfg, database_url="sqlite://", llm=FakeLLM(), start_background=False)
    return TestClient(app)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("VOICEOPS_PASSWORD", "VOICEOPS_WAKE_TOKEN", ON_RAILWAY):
        monkeypatch.delenv(k, raising=False)


def test_local_without_password_stays_open():
    assert client().get("/").status_code == 200


def test_password_protects_pages_but_not_healthz(monkeypatch):
    monkeypatch.setenv("VOICEOPS_PASSWORD", "s3cret")
    c = client("browser")
    for path in ("/", "/mock-crm", "/softphone", "/softphone/calls", "/docs", "/openapi.json"):
        r = c.get(path)
        assert r.status_code == 401 and "Basic" in r.headers["www-authenticate"], path
    assert c.post("/mock-crm/sample").status_code == 401
    assert c.get("/", auth=("admin", "wrong")).status_code == 401
    assert c.get("/", headers={"Authorization": "Basic !!!"}).status_code == 401
    assert c.get("/", auth=("admin", "s3cret")).status_code == 200
    assert c.get("/healthz").status_code == 200


def test_hosted_without_password_fails_closed(monkeypatch):
    monkeypatch.setenv(ON_RAILWAY, "p1")
    c = client()
    r = c.get("/")
    assert r.status_code == 503 and "VOICEOPS_PASSWORD" in r.text
    assert c.post("/agents/intake/wake", json={}).status_code == 503
    assert c.get("/healthz").status_code == 200


def test_cross_site_post_rejected(monkeypatch):
    monkeypatch.setenv("VOICEOPS_PASSWORD", "s3cret")
    c = client()
    kw = dict(auth=("admin", "s3cret"), follow_redirects=False)
    assert c.post("/mock-crm/sample", headers={"Origin": "https://evil.example"}, **kw).status_code == 403
    assert c.post("/mock-crm/sample", headers={"Origin": "http://testserver"}, **kw).status_code == 303


def test_wake_needs_its_own_token(monkeypatch):
    monkeypatch.setenv("VOICEOPS_PASSWORD", "s3cret")
    c = client()
    assert c.post("/agents/intake/wake", json={}).status_code == 401
    monkeypatch.setenv("VOICEOPS_WAKE_TOKEN", "tok")
    c = client()
    assert c.post("/agents/intake/wake", json={}, headers={"X-Voiceops-Token": "no"}).status_code == 401
    assert c.post("/agents/intake/wake", json={}, headers={"X-Voiceops-Token": "tok"}).status_code == 202


def test_twilio_webhooks_need_valid_signature(monkeypatch):
    monkeypatch.setenv("VOICEOPS_PASSWORD", "s3cret")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "twtok")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://voice.example.com")
    c = client("twilio")
    assert c.post("/twilio/status/abc", data={"CallStatus": "busy"}).status_code == 403
    msg = "https://voice.example.com/twilio/status/abc" + "CallStatusbusy"
    sig = base64.b64encode(hmac.new(b"twtok", msg.encode(), hashlib.sha1).digest()).decode()
    ok = c.post("/twilio/status/abc", data={"CallStatus": "busy"}, headers={"X-Twilio-Signature": sig})
    assert ok.status_code == 204


def test_healthz_reports_database_kind():
    assert client().get("/healthz").json()["database"] == "sqlite"


async def test_startup_creates_crm_fields_and_survives_failure():
    from voiceops.crm.base import CRMError
    from voiceops.runtime import build_runtime
    cfg = load_config()
    cfg.voice.transport = "simulated"
    rt = build_runtime(cfg, database_url="sqlite://", llm=FakeLLM())
    calls = []

    async def ok():
        calls.append(1)
        return ["ai_call_status"]

    async def boom():
        raise CRMError("bad token")
    rt.crm.ensure_schema = ok
    await rt.prepare_crm()
    assert calls == [1] and rt.crm_error is None
    rt.crm.ensure_schema = boom
    await rt.prepare_crm()
    assert "bad token" in rt.crm_error


def test_softphone_offer_route_accepts_browser_request():
    c = client("browser")
    launcher = c.app.state.rt.ctx.launcher
    launcher.calls["c1"] = object()

    async def answer(call_id, sdp, type_):
        return {"sdp": f"{call_id}:{sdp}", "type": "answer"}
    launcher.answer = answer
    r = c.post("/softphone/c1/offer", json={"sdp": "x", "type": "offer"})
    assert r.status_code == 200 and r.json() == {"sdp": "c1:x", "type": "answer"}


def test_twilio_media_socket_connects():
    c = client("twilio")
    seen = []

    async def media(call_id, websocket):
        seen.append(call_id)
        await websocket.close()
    c.app.state.rt.ctx.launcher.media = media
    with c.websocket_connect("/twilio/ws/abc"):
        pass
    assert seen == ["abc"]

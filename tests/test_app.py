from fastapi.testclient import TestClient

from voiceops.app import create_app
from voiceops.config import load_config

from .fakes import FakeLLM


def client():
    cfg = load_config()
    cfg.voice.transport = "simulated"
    cfg.app.require_call_approval = True
    cfg.app.call_window = ("00:00", "23:59")  # tests use the real clock
    llm = FakeLLM()
    app = create_app(cfg, database_url="sqlite://", llm=llm, start_background=False)
    return TestClient(app), app, llm


def test_healthz():
    c, _, _ = client()
    assert c.get("/healthz").json() == {"ok": True, "orchestrator": "local", "crm": "mock"}


def test_dashboard_and_mock_crm_pages_render():
    c, _, _ = client()
    assert c.get("/").status_code == 200
    r = c.get("/mock-crm")
    assert r.status_code == 200 and "Mock CRM" in r.text


def test_sample_leads_then_intake_creates_reviews():
    c, app, _ = client()
    c.post("/mock-crm/sample", follow_redirects=False)
    rt = app.state.rt
    assert len(rt.crm.all_leads()) == 5
    r = c.post("/run/intake", follow_redirects=False)
    assert r.status_code == 303
    import asyncio
    asyncio.run(rt.orch.run_until_idle())
    reviews = asyncio.run(rt.orch.pending_reviews())
    assert len(reviews) == 5
    page = c.get("/")
    assert "Approve" in page.text


def test_add_lead_form():
    c, app, _ = client()
    c.post("/mock-crm/add", data={"name": "Asha Rao", "phone": "9845011111",
                                  "project_type": "renovation"}, follow_redirects=False)
    (lead, _, _), = app.state.rt.crm.all_leads()
    assert lead.name == "Asha Rao" and lead.project_type == "renovation"


def test_wake_unknown_agent_404():
    c, _, _ = client()
    r = c.post("/agents/nobody/wake", json={"runId": "r", "agentId": "a", "context": {}})
    assert r.status_code == 404


def test_wake_routine_agent_without_task_runs_it():
    c, app, _ = client()
    app.state.rt.crm.add_lead(name="Ravi", phone="9845012345")
    r = c.post("/agents/intake/wake", json={"runId": "r", "agentId": "a", "context": {}})
    assert r.status_code == 202
    assert len(app.state.rt.orch.tasks) == 1


def test_wake_url_answers_probe():
    c, _, _ = client()
    assert c.head("/agents/intake/wake").status_code == 200
    assert c.get("/agents/intake/wake").status_code == 200

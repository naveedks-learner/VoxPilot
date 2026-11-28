"""HTTP entry point: Paperclip wake endpoints + small ops pages."""
from __future__ import annotations

import logging
import os
import random
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .agents import AGENTS, ROSTER
from .config import AppConfig, load_config
from .runtime import Runtime, build_runtime

log = logging.getLogger("voiceops")
TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "web" / "templates"))
ROUTINE_AGENTS = {"intake", "followup", "manager"}

SAMPLE_NAMES = ["Ravi Kumar", "Priya Sharma", "Mohammed Irfan", "Lakshmi Iyer", "Arjun Reddy",
                "Sneha Patil", "Vikram Singh", "Divya Nair"]
SAMPLE_PROJECTS = ["independent house", "villa", "commercial building", "renovation", "duplex"]
SAMPLE_AREAS = ["Whitefield", "Sarjapur Road", "Hebbal", "JP Nagar", "Electronic City"]


def create_app(cfg: AppConfig | None = None, database_url: str | None = None, llm=None,
               start_background: bool = True, orchestrator: str | None = None) -> FastAPI:
    cfg = cfg or load_config()
    rt: Runtime = build_runtime(cfg, database_url=database_url, llm=llm, orchestrator=orchestrator)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_background:
            await rt.start()
        yield
        await rt.stop()

    app = FastAPI(title="voiceops", lifespan=lifespan)
    app.state.rt = rt

    launcher = rt.ctx.launcher
    if hasattr(launcher, "register_routes"):
        launcher.register_routes(app, rt)

    def render(request: Request, name: str, **kw):
        return TEMPLATES.TemplateResponse(request, name, {"cfg": cfg, "rt": rt, **kw})

    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "orchestrator": rt.orchestrator_kind, "crm": cfg.crm.adapter}

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        reviews = await rt.orch.pending_reviews()
        tasks = rt.orch.list_tasks(40) if hasattr(rt.orch, "list_tasks") else []
        return render(request, "dashboard.html", reviews=reviews, tasks=tasks,
                      calls=rt.store.recent_calls(30), followups=rt.store.list_followups(),
                      spent=rt.store.month_cost_cents(), roster=ROSTER)

    @app.get("/calls/{call_id}", response_class=HTMLResponse)
    async def call_detail(request: Request, call_id: str):
        rec = rt.store.get_call(call_id)
        if not rec:
            raise HTTPException(404)
        return render(request, "call.html", rec=rec, analysis=rt.store.get_analysis(call_id))

    @app.post("/run/{agent}")
    async def run_now(agent: str, background: BackgroundTasks):
        if agent not in ROUTINE_AGENTS:
            raise HTTPException(404)
        background.add_task(rt.run_agent, agent)
        return RedirectResponse("/", status_code=303)

    @app.post("/reviews/{task_id}/{decision}")
    async def decide(task_id: str, decision: str, note: str = Form("")):
        if decision == "approve":
            await rt.orch.approve(task_id, note)
        elif decision == "reject":
            await rt.orch.reject(task_id, note)
        else:
            raise HTTPException(404)
        return RedirectResponse("/", status_code=303)

    # ---- Mock CRM (only meaningful with crm.adapter = mock)
    @app.get("/mock-crm", response_class=HTMLResponse)
    async def mock_crm(request: Request):
        leads = rt.crm.all_leads() if hasattr(rt.crm, "all_leads") else []
        return render(request, "mock_crm.html", leads=leads)

    @app.post("/mock-crm/add")
    async def mock_add(name: str = Form(...), phone: str = Form(...), project_type: str = Form(""),
                       location: str = Form(""), budget_range: str = Form("")):
        if not hasattr(rt.crm, "add_lead"):
            raise HTTPException(400, "not using the mock CRM")
        rt.crm.add_lead(name=name, phone=phone, project_type=project_type or None,
                        location=location or None, budget_range=budget_range or None,
                        source="website")
        return RedirectResponse("/mock-crm", status_code=303)

    @app.post("/mock-crm/sample")
    async def mock_sample():
        if not hasattr(rt.crm, "add_lead"):
            raise HTTPException(400, "not using the mock CRM")
        for name in random.sample(SAMPLE_NAMES, 5):
            rt.crm.add_lead(name=name, phone=f"98{random.randint(10000000, 99999999)}",
                            project_type=random.choice(SAMPLE_PROJECTS),
                            location=random.choice(SAMPLE_AREAS), source="99acres")
        return RedirectResponse("/mock-crm", status_code=303)

    # ---- Paperclip HTTP adapter
    @app.api_route("/agents/{name}/wake", methods=["GET", "HEAD"])
    async def wake_probe(name: str):
        if name not in AGENTS:
            raise HTTPException(404, f"unknown agent {name}")
        return {"ok": True, "agent": name}

    @app.post("/agents/{name}/wake", status_code=202)
    async def wake(name: str, request: Request):
        if name not in AGENTS:
            raise HTTPException(404, f"unknown agent {name}")
        body = await request.json()
        context = body.get("context") or {}
        task_id = context.get("taskId") or context.get("issueId")
        if hasattr(rt.orch, "bind_run"):
            rt.orch.bind_run(name, body.get("runId"))

        async def work():
            task = None
            if task_id:
                claim = getattr(rt.orch, "claim_for", None)
                task = await (claim(name, task_id) if claim else rt.orch.get_task(task_id))
                if task is None:
                    return
                if name not in ROUTINE_AGENTS and "lead_ref" not in task.payload:
                    return  # not a call task (e.g. a human note); nothing to do
            elif name not in ROUTINE_AGENTS:
                return
            await rt.run_agent(name, task)

        # Do the work inside the request: Paperclip keeps the heartbeat run (and the
        # issue ownership tied to it) open only until this request returns.
        try:
            await work()
        finally:
            if hasattr(rt.orch, "unbind_run"):
                rt.orch.unbind_run(name)
        return JSONResponse({"accepted": True, "agent": name, "taskId": task_id}, status_code=202)

    return app


def main() -> None:
    import uvicorn
    logging.basicConfig(level=logging.INFO)
    _load_dotenv()
    uvicorn.run(create_app(), host=os.environ.get("HOST", "127.0.0.1"),
                port=int(os.environ.get("PORT", "8000")))


def _load_dotenv(path: str = ".env") -> None:
    p = Path(path)
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                v = v[1:-1]
            else:
                v = v.split(" #")[0].strip()
            os.environ.setdefault(k.strip(), v)

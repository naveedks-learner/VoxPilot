"""Wires config + store + CRM + LLM + orchestrator + launcher into one runtime."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .agents import dispatch
from .agents.context import AgentContext
from .config import AppConfig
from .crm import make_crm
from .llm import LLMClient
from .orchestrator.local import LocalOrchestrator
from .store import Store

log = logging.getLogger(__name__)


@dataclass
class Runtime:
    cfg: AppConfig
    store: Store
    ctx: AgentContext
    orchestrator_kind: str
    background: list[asyncio.Task] = field(default_factory=list)
    crm_error: str | None = None

    @property
    def crm(self):
        return self.ctx.crm

    @property
    def orch(self):
        return self.ctx.orch

    async def run_agent(self, agent: str, task=None) -> None:
        await dispatch(agent, task, self.ctx)

    async def prepare_crm(self) -> None:
        """Create any missing CRM fields. A CRM problem is reported, not fatal."""
        try:
            created = await self.crm.ensure_schema()
            self.crm_error = None
            if created:
                log.info("created CRM fields: %s", ", ".join(created))
        except Exception as e:
            self.crm_error = f"{type(e).__name__}: {e}"
            log.error("CRM is not ready: %s", self.crm_error)

    async def start(self) -> None:
        await self.prepare_crm()
        if isinstance(self.orch, LocalOrchestrator):
            from .agents.recovery import recover_local
            n = await recover_local(self.ctx)
            if n:
                log.info("re-queued %d leads left over from the previous run", n)
            self.background.append(asyncio.create_task(self.orch.serve()))
            self.background.append(asyncio.create_task(self._scheduler()))

    async def stop(self) -> None:
        for t in self.background:
            t.cancel()

    async def _scheduler(self) -> None:
        """Local stand-in for Paperclip routines."""
        a = self.cfg.app
        last = {"intake": 0.0, "followup": 0.0}
        digest_day = None
        loop = asyncio.get_running_loop()
        while True:
            now = loop.time()
            for agent, every in (("intake", a.intake_interval_minutes),
                                 ("followup", a.followup_interval_minutes)):
                if now - last[agent] >= every * 60:
                    last[agent] = now
                    try:
                        await self.run_agent(agent)
                    except Exception:
                        log.exception("scheduled %s failed", agent)
            local = datetime.now(ZoneInfo(a.timezone))
            if local.hour == 19 and digest_day != local.date():
                digest_day = local.date()
                await self.run_agent("manager")
            await asyncio.sleep(20)


def make_launcher(cfg: AppConfig, llm, store: Store):
    t = cfg.voice.transport
    if t == "simulated":
        from .launchers.simulated import SimulatedLauncher
        return SimulatedLauncher(cfg, llm)
    if t == "browser":
        from .launchers.browser import BrowserLauncher
        return BrowserLauncher(cfg)
    if t == "twilio":
        from .launchers.twilio import TwilioLauncher
        return TwilioLauncher(cfg)
    raise ValueError(f"unknown transport {t}")


def build_runtime(cfg: AppConfig, database_url: str | None = None, llm=None,
                  orchestrator: str | None = None) -> Runtime:
    store = Store(database_url or os.environ.get("DATABASE_URL", "sqlite:///voiceops.db"))
    store.init()
    crm = make_crm(cfg, store)
    llm = llm or LLMClient(cfg.llm, os.environ.get("OPENROUTER_API_KEY", ""))
    kind = orchestrator or os.environ.get("ORCHESTRATOR", "local")
    holder: dict = {}

    if kind == "paperclip":
        from .orchestrator.paperclip import PaperclipOrchestrator
        orch = PaperclipOrchestrator(
            base_url=os.environ.get("PAPERCLIP_API_URL", "http://localhost:3100/api"),
            company_id=os.environ["PAPERCLIP_COMPANY_ID"],
            agents=json.loads(os.environ.get("PAPERCLIP_AGENTS_JSON") or "{}"),
            project_id=os.environ.get("PAPERCLIP_PROJECT_ID") or None,
        )
    else:
        async def _dispatch(agent, task):
            await dispatch(agent, task, holder["ctx"])
        orch = LocalOrchestrator(_dispatch)

    launcher = make_launcher(cfg, llm, store)
    ctx = AgentContext(cfg=cfg, store=store, crm=crm, orch=orch, llm=llm, launcher=launcher,
                       clock=lambda: datetime.now(timezone.utc))
    holder["ctx"] = ctx
    return Runtime(cfg=cfg, store=store, ctx=ctx, orchestrator_kind=kind)

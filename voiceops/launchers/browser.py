"""Browser "softphone": instead of dialling, the call rings on /softphone and a tester
answers in the browser (WebRTC) and plays the lead. Same agents, zero telephony cost,
and no real phone is ever reached (TRAI-safe for a POC)."""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

# Module-level on purpose: FastAPI must resolve these annotations (local imports give 422s).
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

from ..config import AppConfig
from ..conversation.tools import CallSession
from ..models import CallRecord, Lead
from .base import OnFinished, guard_allowlist

log = logging.getLogger(__name__)
ICE_SERVERS = ["stun:stun.l.google.com:19302"]


@dataclass
class Ringing:
    call_id: str
    task_id: str
    lead: Lead
    attempt: int
    on_finished: OnFinished
    state: str = "ringing"  # ringing | active | done
    created: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    answered: datetime | None = None
    timer: asyncio.Task | None = None


class BrowserLauncher:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.calls: dict[str, Ringing] = {}
        self._bg: set[asyncio.Task] = set()

    async def start_call(self, task_id: str, lead: Lead, phone: str, attempt: int,
                         on_finished: OnFinished) -> str:
        guard_allowlist(self.cfg, phone)
        call_id = uuid.uuid4().hex[:12]
        r = Ringing(call_id, task_id, lead, attempt, on_finished)
        r.timer = asyncio.create_task(self._ring_timeout(r))
        self.calls[call_id] = r
        return call_id

    async def _ring_timeout(self, r: Ringing) -> None:
        await asyncio.sleep(self.cfg.voice.ring_timeout_s)
        if r.state == "ringing":
            await self._finish(r, "no_answer", [], [])

    async def decline(self, call_id: str) -> None:
        r = self.calls[call_id]
        if r.state == "ringing":
            await self._finish(r, "busy", [], [])

    async def _finish(self, r: Ringing, status: str, transcript, events) -> None:
        if r.state == "done":
            return
        r.state = "done"
        if r.timer and r.timer is not asyncio.current_task():
            r.timer.cancel()
        now = datetime.now(timezone.utc)
        rec = CallRecord(call_id=r.call_id, task_id=r.task_id, lead_ref=r.lead.ref,
                         attempt=r.attempt, transport="browser", status=status,
                         transcript=transcript, tool_events=events, started_at=r.created,
                         ended_at=now,
                         duration_s=(now - r.answered).total_seconds() if r.answered else 0.0)
        try:
            await r.on_finished(rec)
        except Exception:
            log.exception("on_finished failed for call %s", r.call_id)

    def ringing(self) -> list[dict]:
        return [{"call_id": r.call_id, "lead": r.lead.name, "lead_ref": r.lead.ref,
                 "project_type": r.lead.project_type, "attempt": r.attempt, "state": r.state}
                for r in self.calls.values() if r.state in ("ringing", "active")]

    async def answer(self, call_id: str, sdp: str, type_: str) -> dict:
        """Accept a browser WebRTC offer, start the voice pipeline, return the SDP answer."""
        from pipecat.transports.base_transport import TransportParams
        from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
        from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

        from ..voice.pipeline import run_voice_call

        r = self.calls[call_id]
        if r.state != "ringing":
            raise ValueError("call is not ringing")
        r.state, r.answered = "active", datetime.now(timezone.utc)
        if r.timer:
            r.timer.cancel()
        conn = SmallWebRTCConnection(ice_servers=ICE_SERVERS)
        await conn.initialize(sdp=sdp, type=type_)
        transport = SmallWebRTCTransport(
            webrtc_connection=conn,
            params=TransportParams(audio_in_enabled=True, audio_out_enabled=True))
        session = CallSession(self.cfg)

        async def run() -> None:
            transcript, status = [], "completed"
            try:
                transcript = await run_voice_call(transport, self.cfg, r.lead, session)
            except Exception:
                log.exception("voice call %s failed", call_id)
                status = "failed"
            await self._finish(r, status, transcript, session.events)

        t = asyncio.create_task(run())
        self._bg.add(t)
        t.add_done_callback(self._bg.discard)
        return conn.get_answer()

    # ---- HTTP routes (mounted by the app)
    def register_routes(self, app, rt) -> None:
        page = (Path(__file__).resolve().parent.parent / "web" / "softphone.html").read_text(
            encoding="utf-8")

        @app.get("/softphone", response_class=HTMLResponse)
        async def softphone():
            return page

        @app.get("/softphone/calls")
        async def calls():
            return self.ringing()

        @app.post("/softphone/{call_id}/decline")
        async def decline(call_id: str):
            if call_id not in self.calls:
                raise HTTPException(404)
            await self.decline(call_id)
            return {"ok": True}

        @app.post("/softphone/{call_id}/offer")
        async def offer(call_id: str, request: Request):
            if call_id not in self.calls:
                raise HTTPException(404)
            body = await request.json()
            try:
                return await self.answer(call_id, body["sdp"], body["type"])
            except ValueError as e:
                raise HTTPException(409, str(e))

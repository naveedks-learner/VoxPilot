"""Real phone calls through Twilio (trial: only verified numbers; calls to India must come
from a non-Indian Twilio number). Audio flows over Twilio Media Streams into the same
Pipecat pipeline as the browser softphone.

Twilio needs to reach this service: set PUBLIC_BASE_URL to a public https URL
(Railway domain, or a tunnel such as `cloudflared tunnel --url http://localhost:8000`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from xml.sax.saxutils import quoteattr

import httpx
# Module-level on purpose: FastAPI must resolve these annotations (local imports give 422s).
from fastapi import HTTPException, Request, WebSocket
from fastapi.responses import Response

from ..config import AppConfig
from ..conversation.tools import CallSession
from ..models import CallRecord, Lead
from ..security import valid_twilio_signature
from .base import NotAllowed, OnFinished, guard_allowlist

log = logging.getLogger(__name__)
TWILIO_API = "https://api.twilio.com/2010-04-01"

# Twilio final call statuses -> our CallRecord.status
STATUS_MAP = {"no-answer": "no_answer", "busy": "busy", "failed": "failed",
              "canceled": "failed", "completed": "completed"}


def map_status(twilio_status: str, conversation_happened: bool) -> str:
    s = STATUS_MAP.get(twilio_status, "failed")
    if s == "completed" and not conversation_happened:
        return "no_answer"  # e.g. picked up by voicemail / trial prompt not accepted
    return s


@dataclass
class Live:
    call_id: str
    task_id: str
    lead: Lead
    attempt: int
    on_finished: OnFinished
    started: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    answered: datetime | None = None
    transcript: list = field(default_factory=list)
    events: list = field(default_factory=list)
    done: bool = False


class TwilioLauncher:
    def __init__(self, cfg: AppConfig, client: httpx.AsyncClient | None = None):
        self.cfg = cfg
        self.sid = os.environ.get("TWILIO_ACCOUNT_SID", "")
        self.token = os.environ.get("TWILIO_AUTH_TOKEN", "")
        self.from_number = os.environ.get("TWILIO_FROM_NUMBER", "")
        self.base = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
        self.client = client or httpx.AsyncClient(timeout=20)
        self.calls: dict[str, Live] = {}

    async def start_call(self, task_id: str, lead: Lead, phone: str, attempt: int,
                         on_finished: OnFinished) -> str:
        guard_allowlist(self.cfg, phone)
        if not (self.sid and self.token and self.from_number and self.base.startswith("https://")):
            raise NotAllowed("Twilio not configured (TWILIO_* and an https PUBLIC_BASE_URL needed)")
        call_id = uuid.uuid4().hex[:12]
        self.calls[call_id] = Live(call_id, task_id, lead, attempt, on_finished)
        r = await self.client.post(
            f"{TWILIO_API}/Accounts/{self.sid}/Calls.json", auth=(self.sid, self.token),
            data={"To": phone, "From": self.from_number,
                  "Url": f"{self.base}/twilio/twiml/{call_id}",
                  "StatusCallback": f"{self.base}/twilio/status/{call_id}",
                  "StatusCallbackEvent": "completed",
                  "Timeout": str(self.cfg.voice.ring_timeout_s),
                  "TimeLimit": str(self.cfg.voice.max_call_seconds + 30)})
        if r.status_code >= 300:
            self.calls.pop(call_id, None)
            raise NotAllowed(f"Twilio refused the call: {r.status_code} {r.text[:200]}")
        return call_id

    def twiml(self, call_id: str) -> str:
        ws = self.base.replace("https://", "wss://") + f"/twilio/ws/{call_id}"
        return (f'<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
                f"<Stream url={quoteattr(ws)} /></Connect></Response>")

    async def on_status(self, call_id: str, twilio_status: str) -> None:
        live = self.calls.get(call_id)
        if not live or live.done:
            return
        await asyncio.sleep(1.0)  # let the media-stream side finish first
        await self._finish(live, map_status(twilio_status, bool(live.transcript)))

    async def _finish(self, live: Live, status: str) -> None:
        if live.done:
            return
        live.done = True
        now = datetime.now(timezone.utc)
        rec = CallRecord(call_id=live.call_id, task_id=live.task_id, lead_ref=live.lead.ref,
                         attempt=live.attempt, transport="twilio", status=status,
                         transcript=live.transcript, tool_events=live.events,
                         started_at=live.started, ended_at=now,
                         duration_s=(now - live.answered).total_seconds() if live.answered else 0)
        try:
            await live.on_finished(rec)
        except Exception:
            log.exception("on_finished failed for %s", live.call_id)

    async def media(self, call_id: str, websocket) -> None:
        from pipecat.runner.utils import parse_telephony_websocket
        from pipecat.serializers.twilio import TwilioFrameSerializer
        from pipecat.transports.websocket.fastapi import (FastAPIWebsocketParams,
                                                          FastAPIWebsocketTransport)

        from ..voice.pipeline import run_voice_call

        live = self.calls.get(call_id)
        if live is None:
            await websocket.close()
            return
        _, data = await parse_telephony_websocket(websocket)
        serializer = TwilioFrameSerializer(stream_sid=data["stream_id"], call_sid=data["call_id"],
                                           account_sid=self.sid, auth_token=self.token)
        transport = FastAPIWebsocketTransport(websocket=websocket, params=FastAPIWebsocketParams(
            audio_in_enabled=True, audio_out_enabled=True, add_wav_header=False,
            serializer=serializer))
        live.answered = datetime.now(timezone.utc)
        session = CallSession(self.cfg)
        try:
            live.transcript = await run_voice_call(transport, self.cfg, live.lead, session)
        except Exception:
            log.exception("twilio voice call %s failed", call_id)
        live.events = session.events
        await self._finish(live, "completed" if len(live.transcript) > 1 else "no_answer")

    def register_routes(self, app, rt) -> None:
        async def verified_form(request: Request):
            form = await request.form()
            params = [(k, str(v)) for k, v in form.multi_items()]
            if not valid_twilio_signature(self.base + request.url.path, params,
                                          request.headers.get("x-twilio-signature", ""), self.token):
                raise HTTPException(403, "invalid Twilio signature")
            return form

        @app.post("/twilio/twiml/{call_id}")
        async def twiml(call_id: str, request: Request):
            await verified_form(request)
            return Response(self.twiml(call_id), media_type="application/xml")

        @app.post("/twilio/status/{call_id}")
        async def status(call_id: str, request: Request):
            form = await verified_form(request)
            asyncio.create_task(self.on_status(call_id, str(form.get("CallStatus", ""))))
            return Response(status_code=204)

        @app.websocket("/twilio/ws/{call_id}")
        async def ws(websocket: WebSocket, call_id: str):
            await websocket.accept()
            await self.media(call_id, websocket)

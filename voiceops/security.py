"""Access control for the web app.

- /healthz is always open (hosting health checks).
- /agents/*/wake needs X-Voiceops-Token = VOICEOPS_WAKE_TOKEN (Paperclip).
- /twilio/* HTTP webhooks need a valid Twilio signature (checked in the launcher).
- Everything else needs HTTP Basic auth with VOICEOPS_PASSWORD (any username).

With no password set, a local run stays open; a hosted run (Railway) refuses to serve.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _basic_password(header: str) -> str | None:
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic":
        return None
    try:
        decoded = base64.b64decode(value, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    return decoded.partition(":")[2]


def valid_twilio_signature(url: str, params: list[tuple[str, str]], signature: str,
                           auth_token: str) -> bool:
    if not auth_token or not signature:
        return False
    payload = url + "".join(k + v for k, v in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode("utf-8"), hashlib.sha1).digest()
    return _same(base64.b64encode(digest).decode(), signature)


def install(app: FastAPI) -> None:
    password = os.environ.get("VOICEOPS_PASSWORD", "")
    wake_token = os.environ.get("VOICEOPS_WAKE_TOKEN", "")
    hosted = bool(os.environ.get("RAILWAY_PROJECT_ID"))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path == "/healthz":
            return await call_next(request)
        if not password:
            if hosted:
                return PlainTextResponse("Locked: set the VOICEOPS_PASSWORD variable and redeploy.",
                                         status_code=503)
            return await call_next(request)
        if path.startswith("/twilio/"):
            return await call_next(request)  # signature checked by the route
        if path.startswith("/agents/"):
            if wake_token and _same(request.headers.get("x-voiceops-token", ""), wake_token):
                return await call_next(request)
            return PlainTextResponse("Unauthorized", status_code=401)

        supplied = _basic_password(request.headers.get("authorization", ""))
        if supplied is None or not _same(supplied, password):
            return PlainTextResponse("Password required", status_code=401,
                                     headers={"WWW-Authenticate": 'Basic realm="voiceops"'})
        # Browsers resend Basic credentials automatically, so block cross-site form posts.
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin \
                and urlsplit(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("Cross-site request refused", status_code=403)
        return await call_next(request)

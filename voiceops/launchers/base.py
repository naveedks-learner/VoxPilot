"""How a call gets placed. Implementations: simulated (text), browser softphone, Twilio."""
from __future__ import annotations

from typing import Awaitable, Callable, Protocol

from ..config import AppConfig
from ..models import CallRecord, Lead
from ..rules import dials_real_phone

OnFinished = Callable[[CallRecord], Awaitable[None]]


class NotAllowed(Exception):
    """The launcher refused to place this call (safety guard)."""


class CallLauncher(Protocol):
    async def start_call(self, task_id: str, lead: Lead, phone: str, attempt: int,
                         on_finished: OnFinished) -> str:
        """Start the call and return a call id. `on_finished` is awaited exactly once."""


def guard_allowlist(cfg: AppConfig, phone: str) -> None:
    """Second, independent safety net: in POC mode a real phone is dialled only if allow-listed."""
    if cfg.app.mode == "poc" and dials_real_phone(cfg) and phone not in cfg.app.allowlist:
        raise NotAllowed(f"{phone} is not in the POC allow-list")

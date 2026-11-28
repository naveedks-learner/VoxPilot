"""Deterministic rules: may we call this lead now? When is the next follow-up?

No LLM is involved here on purpose — legality must never depend on a model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from .config import AppConfig
from .models import CallRecord, CallStatus, Lead


@dataclass
class ComplianceResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    defer_until: datetime | None = None


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def next_window_open(now: datetime, cfg: AppConfig) -> datetime | None:
    """None if `now` is inside the calling window, else the next opening time."""
    tz = ZoneInfo(cfg.app.timezone)
    local = now.astimezone(tz)
    start, end = (_hm(x) for x in cfg.app.call_window)
    if start <= local.time() < end:
        return None
    day = local.date() if local.time() < start else local.date() + timedelta(days=1)
    return datetime.combine(day, start, tzinfo=tz)


def check_compliance(lead: Lead, cfg: AppConfig, now: datetime, history: list[CallRecord],
                     is_dnc: bool) -> ComplianceResult:
    a = cfg.app
    if not lead.phone:
        return ComplianceResult(False, ["invalid_phone"])
    if is_dnc or lead.ai_call_status == CallStatus.DO_NOT_CALL:
        return ComplianceResult(False, ["dnc"])
    if not lead.consent:
        return ComplianceResult(False, ["no_consent"])
    if a.mode == "poc" and dials_real_phone(cfg) and lead.phone not in a.allowlist:
        return ComplianceResult(False, ["not_allowlisted"])
    if lead.attempts >= a.max_attempts_total:
        return ComplianceResult(False, ["max_attempts"])

    ended = [c.ended_at or c.started_at for c in history if (c.ended_at or c.started_at)]
    if ended:
        last = max(e if e.tzinfo else e.replace(tzinfo=timezone.utc) for e in ended)
        earliest = last + timedelta(minutes=a.min_gap_minutes)
        if now < earliest:
            return ComplianceResult(False, ["min_gap"], earliest.astimezone(now.tzinfo))
    if (opens := next_window_open(now, cfg)) is not None:
        return ComplianceResult(False, ["outside_call_window"], opens)
    return ComplianceResult(True)


def dials_real_phone(cfg: AppConfig) -> bool:
    """Browser softphone and simulated calls never reach a real phone network."""
    return cfg.voice.transport not in ("browser", "simulated")


def next_followup(status: CallStatus, attempt: int, now: datetime, cfg: AppConfig,
                  requested_at: datetime | None = None) -> datetime | None:
    """`attempt` is the number of the call that just happened (1-based)."""
    rule = cfg.followups.rules.get(status)
    if rule is None or attempt < 1 or attempt > len(rule.delays_minutes):
        return None
    if requested_at is not None:
        if rule.before_slot_minutes is not None:
            t = requested_at - timedelta(minutes=rule.before_slot_minutes)
            return t if t > now else now + timedelta(minutes=60)
        if rule.use_requested_time and requested_at > now:
            return requested_at
    return now + timedelta(minutes=rule.delays_minutes[attempt - 1])

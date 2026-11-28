"""Persistence for calls, follow-ups, DNC list, lead claims, costs and audit.

SQLite locally, Postgres in the cloud (set DATABASE_URL). The CRM remains the
source of truth for lead data; this store only holds what the agents need.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (JSON, Column, DateTime, Float, Integer, MetaData, String, Table, Text,
                        create_engine, func, select)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from .models import Analysis, CallRecord

meta = MetaData()

calls = Table(
    "calls", meta,
    Column("call_id", String(64), primary_key=True),
    Column("task_id", String(64), index=True),
    Column("lead_ref", String(128), index=True),
    Column("record", JSON, nullable=False),
    Column("analysis", JSON),
    Column("created_at", DateTime(timezone=True)),
)

followups = Table(
    "followups", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("lead_ref", String(128), index=True),
    Column("due_at", DateTime(timezone=True), index=True),
    Column("reason", String(64)),
    Column("attempt", Integer),
    Column("state", String(16), default="pending"),
)

dnc = Table(
    "dnc", meta,
    Column("phone", String(32), primary_key=True),
    Column("reason", Text),
    Column("added_at", DateTime(timezone=True)),
)

open_tasks = Table(
    "open_tasks", meta,
    Column("lead_ref", String(128), primary_key=True),
    Column("task_id", String(64)),
)

costs = Table(
    "costs", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("agent", String(32)),
    Column("cents", Float),
    Column("at", DateTime(timezone=True)),
)

audit_log = Table(
    "audit", meta,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("ts", DateTime(timezone=True)),
    Column("actor", String(32)),
    Column("action", String(64)),
    Column("lead_ref", String(128)),
    Column("payload", JSON),
)

mock_leads = Table(
    "mock_leads", meta,
    Column("id", String(64), primary_key=True),
    Column("seq", Integer, index=True),
    Column("data", JSON, nullable=False),
    Column("notes", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True)),
)


@dataclass
class Followup:
    id: int
    lead_ref: str
    due_at: datetime
    reason: str
    attempt: int
    state: str


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Store:
    def __init__(self, url: str = "sqlite:///voiceops.db"):
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        kw: dict[str, Any] = {}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kw = {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool}
        elif url.startswith("sqlite"):
            kw = {"connect_args": {"check_same_thread": False}}
        self.engine = create_engine(url, **kw)

    def init(self) -> None:
        meta.create_all(self.engine)

    # ---- calls
    def save_call(self, rec: CallRecord, analysis: Analysis | None = None) -> None:
        row = {"task_id": rec.task_id, "lead_ref": rec.lead_ref,
               "record": rec.model_dump(mode="json")}
        if analysis is not None:
            row["analysis"] = analysis.model_dump(mode="json")
        with self.engine.begin() as c:
            exists = c.execute(select(calls.c.call_id).where(calls.c.call_id == rec.call_id)).first()
            if exists:
                c.execute(calls.update().where(calls.c.call_id == rec.call_id).values(**row))
            else:
                c.execute(calls.insert().values(call_id=rec.call_id, created_at=_now(), **row))

    def get_call(self, call_id: str) -> CallRecord | None:
        with self.engine.connect() as c:
            r = c.execute(select(calls.c.record).where(calls.c.call_id == call_id)).first()
        return CallRecord.model_validate(r[0]) if r else None

    def get_analysis(self, call_id: str) -> Analysis | None:
        with self.engine.connect() as c:
            r = c.execute(select(calls.c.analysis).where(calls.c.call_id == call_id)).first()
        return Analysis.model_validate(r[0]) if r and r[0] else None

    def calls_for_lead(self, lead_ref: str) -> list[CallRecord]:
        with self.engine.connect() as c:
            rows = c.execute(select(calls.c.record).where(calls.c.lead_ref == lead_ref)
                             .order_by(calls.c.created_at)).all()
        return [CallRecord.model_validate(r[0]) for r in rows]

    def call_for_task(self, task_id: str, attempt: int) -> CallRecord | None:
        with self.engine.connect() as c:
            rows = c.execute(select(calls.c.record).where(calls.c.task_id == task_id)
                             .order_by(calls.c.created_at.desc())).all()
        for r in rows:
            rec = CallRecord.model_validate(r[0])
            if rec.attempt == attempt:
                return rec
        return None

    def recent_calls(self, limit: int = 50) -> list[tuple[CallRecord, Analysis | None]]:
        with self.engine.connect() as c:
            rows = c.execute(select(calls.c.record, calls.c.analysis)
                             .order_by(calls.c.created_at.desc()).limit(limit)).all()
        return [(CallRecord.model_validate(r[0]), Analysis.model_validate(r[1]) if r[1] else None)
                for r in rows]

    # ---- follow-ups
    def add_followup(self, lead_ref: str, due_at: datetime, reason: str, attempt: int) -> int:
        with self.engine.begin() as c:
            res = c.execute(followups.insert().values(
                lead_ref=lead_ref, due_at=_utc(due_at), reason=reason, attempt=attempt,
                state="pending"))
            return int(res.inserted_primary_key[0])

    def _fu(self, r) -> Followup:
        return Followup(id=r.id, lead_ref=r.lead_ref, due_at=_utc(r.due_at), reason=r.reason,
                        attempt=r.attempt, state=r.state)

    def due_followups(self, now: datetime) -> list[Followup]:
        with self.engine.connect() as c:
            rows = c.execute(select(followups).where(followups.c.state == "pending",
                                                     followups.c.due_at <= _utc(now))
                             .order_by(followups.c.due_at)).all()
        return [self._fu(r) for r in rows]

    def pending_followup_for(self, lead_ref: str) -> Followup | None:
        with self.engine.connect() as c:
            r = c.execute(select(followups).where(followups.c.lead_ref == lead_ref,
                                                  followups.c.state == "pending")
                          .order_by(followups.c.due_at)).first()
        return self._fu(r) if r else None

    def list_followups(self, state: str = "pending") -> list[Followup]:
        with self.engine.connect() as c:
            rows = c.execute(select(followups).where(followups.c.state == state)
                             .order_by(followups.c.due_at)).all()
        return [self._fu(r) for r in rows]

    def mark_followup(self, fid: int, state: str) -> None:
        with self.engine.begin() as c:
            c.execute(followups.update().where(followups.c.id == fid).values(state=state))

    # ---- do-not-call
    def add_dnc(self, phone: str, reason: str) -> None:
        with self.engine.begin() as c:
            if not c.execute(select(dnc.c.phone).where(dnc.c.phone == phone)).first():
                c.execute(dnc.insert().values(phone=phone, reason=reason, added_at=_now()))

    def is_dnc(self, phone: str | None) -> bool:
        if not phone:
            return False
        with self.engine.connect() as c:
            return c.execute(select(dnc.c.phone).where(dnc.c.phone == phone)).first() is not None

    # ---- lead claims (one open call task per lead)
    def claim_lead(self, lead_ref: str, task_id: str) -> bool:
        try:
            with self.engine.begin() as c:
                c.execute(open_tasks.insert().values(lead_ref=lead_ref, task_id=task_id))
            return True
        except IntegrityError:
            return False

    def set_claim_task(self, lead_ref: str, task_id: str) -> None:
        with self.engine.begin() as c:
            c.execute(open_tasks.update().where(open_tasks.c.lead_ref == lead_ref)
                      .values(task_id=task_id))

    def release_lead(self, lead_ref: str) -> None:
        with self.engine.begin() as c:
            c.execute(open_tasks.delete().where(open_tasks.c.lead_ref == lead_ref))

    def open_task_for(self, lead_ref: str) -> str | None:
        with self.engine.connect() as c:
            r = c.execute(select(open_tasks.c.task_id)
                          .where(open_tasks.c.lead_ref == lead_ref)).first()
        return r[0] if r else None

    # ---- costs
    def add_cost(self, agent: str, cents: float, at: datetime | None = None) -> None:
        with self.engine.begin() as c:
            c.execute(costs.insert().values(agent=agent, cents=cents, at=_utc(at) or _now()))

    def month_cost_cents(self, now: datetime | None = None) -> float:
        now = _utc(now) or _now()
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        with self.engine.connect() as c:
            v = c.execute(select(func.coalesce(func.sum(costs.c.cents), 0.0))
                          .where(costs.c.at >= start)).scalar()
        return float(v or 0.0)

    # ---- audit
    def audit(self, actor: str, action: str, lead_ref: str | None, payload: dict | None = None) -> None:
        with self.engine.begin() as c:
            c.execute(audit_log.insert().values(ts=_now(), actor=actor, action=action,
                                                lead_ref=lead_ref, payload=payload or {}))

    def list_audit(self, limit: int = 100) -> list[dict]:
        with self.engine.connect() as c:
            rows = c.execute(select(audit_log).order_by(audit_log.c.id.desc()).limit(limit)).all()
        return [dict(r._mapping) for r in rows]

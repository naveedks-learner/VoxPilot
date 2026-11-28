"""A tiny CRM stored in the voiceops database, for demos and offline tests."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from sqlalchemy import func, select

from ..models import CallStatus, Lead
from ..store import Store, mock_leads
from .base import CRMError


def _jsonable(v: Any) -> Any:
    if isinstance(v, Enum):
        return v.value
    if isinstance(v, datetime):
        return v.isoformat()
    return v


class MockCRM:
    name = "mock"

    def __init__(self, store: Store):
        self.store = store

    # helpers for the demo page and tests
    def add_lead(self, **fields: Any) -> Lead:
        lead_id = fields.pop("id", None) or uuid.uuid4().hex[:8]
        data = {k: _jsonable(v) for k, v in fields.items()}
        with self.store.engine.begin() as c:
            seq = (c.execute(select(func.max(mock_leads.c.seq))).scalar() or 0) + 1
            c.execute(mock_leads.insert().values(id=lead_id, seq=seq, data=data, notes=[],
                                                 created_at=datetime.now(timezone.utc)))
        return self._lead(lead_id, data)

    def all_leads(self) -> list[tuple[Lead, list[str], dict]]:
        with self.store.engine.connect() as c:
            rows = c.execute(select(mock_leads).order_by(mock_leads.c.seq.desc())).all()
        return [(self._lead(r.id, r.data), r.notes, r.data) for r in rows]

    def notes(self, lead_id: str) -> list[str]:
        return list(self._row(lead_id).notes)

    def _row(self, lead_id: str):
        with self.store.engine.connect() as c:
            r = c.execute(select(mock_leads).where(mock_leads.c.id == lead_id)).first()
        if not r:
            raise CRMError(f"mock lead {lead_id} not found")
        return r

    def _lead(self, lead_id: str, data: dict) -> Lead:
        known = {k: v for k, v in data.items() if k in Lead.model_fields and k not in ("id", "crm")}
        return Lead(id=lead_id, crm=self.name, **known)

    # CRMAdapter
    async def list_new_leads(self, limit: int = 50) -> list[Lead]:
        out = []
        for lead, _, _ in reversed(self.all_leads()):
            if lead.ai_call_status in (None, CallStatus.NEW):
                out.append(lead)
            if len(out) >= limit:
                break
        return out

    async def get_lead(self, lead_id: str) -> Lead:
        return self._lead(lead_id, self._row(lead_id).data)

    async def update_lead(self, lead_id: str, fields: dict[str, Any]) -> None:
        r = self._row(lead_id)
        data = dict(r.data)
        data.update({k: _jsonable(v) for k, v in fields.items()})
        with self.store.engine.begin() as c:
            c.execute(mock_leads.update().where(mock_leads.c.id == lead_id).values(data=data))

    async def add_note(self, lead_id: str, text: str) -> None:
        r = self._row(lead_id)
        with self.store.engine.begin() as c:
            c.execute(mock_leads.update().where(mock_leads.c.id == lead_id)
                      .values(notes=list(r.notes) + [text]))

    async def ensure_schema(self) -> list[str]:
        return []

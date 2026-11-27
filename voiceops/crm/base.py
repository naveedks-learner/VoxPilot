"""The contract every CRM adapter implements. Agents only talk to this."""
from __future__ import annotations

from typing import Any, Protocol

from ..models import Lead


class CRMError(Exception):
    """A CRM call failed (not found, auth, rate limit after retries, ...)."""


class CRMAdapter(Protocol):
    name: str

    async def list_new_leads(self, limit: int = 50) -> list[Lead]:
        """Leads that have never been processed (ai_call_status empty or NEW)."""

    async def get_lead(self, lead_id: str) -> Lead: ...

    async def update_lead(self, lead_id: str, fields: dict[str, Any]) -> None:
        """Fields use canonical names (see Lead + 'summary'); adapters map them."""

    async def add_note(self, lead_id: str, text: str) -> None: ...

    async def ensure_schema(self) -> list[str]:
        """Create any custom fields the system needs. Returns names created."""

"""HubSpot (free CRM) adapter. Leads are Contacts; our fields are custom contact
properties created by ensure_schema(); call notes are Note engagements."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import httpx

from ..models import CallStatus, Lead
from .base import CRMError

API = "https://api.hubapi.com"
GROUP = "ai_calling"
NOTE_TO_CONTACT = 202

# canonical field -> (label, type, fieldType, options)
CUSTOM_PROPS: dict[str, tuple[str, str, str, list[str] | None]] = {
    "ai_call_status": ("AI call status", "enumeration", "select", [s.value for s in CallStatus]),
    "summary": ("AI call summary", "string", "textarea", None),
    "last_call_at": ("AI last call at", "datetime", "date", None),
    "attempts": ("AI call attempts", "number", "number", None),
    "project_type": ("Project type", "string", "text", None),
    "location": ("Site location", "string", "text", None),
    "budget_range": ("Budget range", "string", "text", None),
    "timeline": ("Construction timeline", "string", "text", None),
    "consent": ("Consent to be called", "enumeration", "booleancheckbox", ["true", "false"]),
}


def _val(v: Any) -> Any:
    if isinstance(v, Enum):
        return v.value
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc).isoformat()
    if isinstance(v, bool):
        return "true" if v else "false"
    return v


class HubSpotCRM:
    name = "hubspot"

    def __init__(self, token: str, field_map: dict[str, str], client: httpx.AsyncClient | None = None,
                 max_retries: int = 3, backoff_s: float = 1.0):
        self.token = token
        self.fm = field_map
        self.client = client or httpx.AsyncClient(base_url=API, timeout=20)
        self.max_retries, self.backoff_s = max_retries, backoff_s

    def p(self, canonical: str) -> str:
        return self.fm.get(canonical, canonical)

    async def _req(self, method: str, path: str, **kw) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.token}"}
        for attempt in range(self.max_retries + 1):
            r = await self.client.request(method, path, headers=headers, **kw)
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == self.max_retries:
                    break
                wait = float(r.headers.get("Retry-After") or self.backoff_s * 2 ** attempt)
                await asyncio.sleep(wait)
                continue
            return r
        raise CRMError(f"HubSpot {method} {path} failed after retries: {r.status_code}")

    def _props_list(self) -> list[str]:
        names = {"firstname", "lastname", "phone", "mobilephone", "email"}
        names |= {self.p(k) for k in ("name", "phone", "email", "source", "project_type", "location",
                                      "budget_range", "timeline", "consent", "ai_call_status",
                                      "attempts", "last_call_at")}
        return sorted(names)

    def _lead(self, obj: dict) -> Lead:
        pr = obj.get("properties") or {}
        g = lambda k: pr.get(self.p(k)) or None  # noqa: E731
        first, last = pr.get("firstname") or "", pr.get("lastname") or ""
        status = g("ai_call_status")
        try:
            status = CallStatus(status) if status else None
        except ValueError:
            status = None
        last_call = g("last_call_at")
        return Lead(
            id=str(obj["id"]), crm=self.name, name=f"{first} {last}".strip(),
            phone=g("phone") or pr.get("mobilephone"), email=g("email"), source=g("source"),
            project_type=g("project_type"), location=g("location"),
            budget_range=g("budget_range"), timeline=g("timeline"),
            consent=(str(g("consent")).lower() != "false"),  # enquiry implies consent unless unticked
            ai_call_status=status, attempts=int(float(g("attempts") or 0)),
            last_call_at=datetime.fromisoformat(last_call.replace("Z", "+00:00"))
            if last_call and not str(last_call).isdigit() else None)

    async def list_new_leads(self, limit: int = 50) -> list[Lead]:
        status = self.p("ai_call_status")
        body = {"filterGroups": [
                    {"filters": [{"propertyName": status, "operator": "NOT_HAS_PROPERTY"}]},
                    {"filters": [{"propertyName": status, "operator": "EQ", "value": "NEW"}]}],
                "properties": self._props_list(), "limit": min(limit, 100),
                "sorts": [{"propertyName": "createdate", "direction": "ASCENDING"}]}
        r = await self._req("POST", "/crm/v3/objects/contacts/search", json=body)
        if r.status_code != 200:
            raise CRMError(f"HubSpot search failed: {r.status_code} {r.text[:200]}")
        return [self._lead(o) for o in r.json().get("results", [])]

    async def get_lead(self, lead_id: str) -> Lead:
        r = await self._req("GET", f"/crm/v3/objects/contacts/{lead_id}",
                            params={"properties": ",".join(self._props_list())})
        if r.status_code == 404:
            raise CRMError(f"HubSpot contact {lead_id} not found")
        if r.status_code != 200:
            raise CRMError(f"HubSpot get failed: {r.status_code} {r.text[:200]}")
        return self._lead(r.json())

    async def update_lead(self, lead_id: str, fields: dict[str, Any]) -> None:
        props = {self.p(k): _val(v) for k, v in fields.items() if v is not None
                 and (k in CUSTOM_PROPS or k in self.fm)}
        if not props:
            return
        r = await self._req("PATCH", f"/crm/v3/objects/contacts/{lead_id}",
                            json={"properties": props})
        if r.status_code != 200:
            raise CRMError(f"HubSpot update failed: {r.status_code} {r.text[:200]}")

    async def add_note(self, lead_id: str, text: str) -> None:
        body = {"properties": {"hs_note_body": text.replace("\n", "<br>"),
                               "hs_timestamp": datetime.now(timezone.utc).isoformat()},
                "associations": [{"to": {"id": lead_id}, "types": [
                    {"associationCategory": "HUBSPOT_DEFINED",
                     "associationTypeId": NOTE_TO_CONTACT}]}]}
        r = await self._req("POST", "/crm/v3/objects/notes", json=body)
        if r.status_code not in (200, 201):
            raise CRMError(f"HubSpot note failed: {r.status_code} {r.text[:200]}")

    async def ensure_schema(self) -> list[str]:
        created = []
        g = await self._req("GET", f"/crm/v3/properties/contacts/groups/{GROUP}")
        if g.status_code == 404:
            await self._req("POST", "/crm/v3/properties/contacts/groups",
                            json={"name": GROUP, "label": "AI calling", "displayOrder": -1})
        for canonical, (label, type_, field_type, options) in CUSTOM_PROPS.items():
            name = self.p(canonical)
            r = await self._req("GET", f"/crm/v3/properties/contacts/{name}")
            if r.status_code == 200:
                continue
            body: dict[str, Any] = {"name": name, "label": label, "type": type_,
                                    "fieldType": field_type, "groupName": GROUP}
            if options:
                body["options"] = [{"label": o.replace("_", " ").title(), "value": o,
                                    "displayOrder": i} for i, o in enumerate(options)]
            c = await self._req("POST", "/crm/v3/properties/contacts", json=body)
            if c.status_code not in (200, 201):
                raise CRMError(f"create property {name} failed: {c.status_code} {c.text[:200]}")
            created.append(name)
        return created

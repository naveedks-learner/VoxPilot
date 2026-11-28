"""One open call task per lead and per phone number."""
from __future__ import annotations

from ..store import Store


def claim(store: Store, lead_ref: str, phone: str, task_id: str = "pending") -> str | None:
    """Claim the lead and its phone. Returns None on success, else the conflicting key."""
    if not store.claim_lead(lead_ref, task_id):
        return lead_ref
    if not store.claim_lead(f"phone:{phone}", task_id):
        store.release_lead(lead_ref)
        return f"phone:{phone}"
    return None


def set_task(store: Store, lead_ref: str, phone: str, task_id: str) -> None:
    store.set_claim_task(lead_ref, task_id)
    store.set_claim_task(f"phone:{phone}", task_id)


def release(store: Store, lead_ref: str, phone: str | None) -> None:
    store.release_lead(lead_ref)
    if phone:
        store.release_lead(f"phone:{phone}")

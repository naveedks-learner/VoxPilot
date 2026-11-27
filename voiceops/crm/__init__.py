"""CRM adapters. Add a new CRM by implementing CRMAdapter and registering it here."""
from __future__ import annotations

import os

from ..config import AppConfig
from ..store import Store
from .base import CRMAdapter, CRMError


def make_crm(cfg: AppConfig, store: Store) -> CRMAdapter:
    if cfg.crm.adapter == "mock":
        from .mock import MockCRM
        return MockCRM(store)
    if cfg.crm.adapter == "hubspot":
        from .hubspot import HubSpotCRM
        token = os.environ.get("HUBSPOT_TOKEN", "")
        if not token:
            raise CRMError("HUBSPOT_TOKEN is not set")
        return HubSpotCRM(token=token, field_map=cfg.crm.field_map)
    raise CRMError(f"unknown CRM adapter {cfg.crm.adapter!r}")


__all__ = ["CRMAdapter", "CRMError", "make_crm"]

"""Prepare a HubSpot (free CRM / developer test account) for testing.

    uv run python scripts/seed_hubspot.py --schema            # create the AI-calling properties
    uv run python scripts/seed_hubspot.py --leads 5           # also add 5 fictional test leads
    uv run python scripts/seed_hubspot.py --leads 1 --phone +9198XXXXXXXX   # a lead with YOUR number

Needs HUBSPOT_TOKEN (a HubSpot service key with crm.objects.contacts read/write and
crm.schemas.contacts read/write scopes) in the environment or .env.
"""
from __future__ import annotations

import argparse
import asyncio
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from voiceops.app import _load_dotenv  # noqa: E402
from voiceops.config import load_config  # noqa: E402
from voiceops.crm.hubspot import HubSpotCRM  # noqa: E402

NAMES = [("Ravi", "Kumar"), ("Priya", "Sharma"), ("Mohammed", "Irfan"), ("Lakshmi", "Iyer"),
         ("Arjun", "Reddy"), ("Sneha", "Patil")]
PROJECTS = ["independent house", "villa", "commercial building", "renovation"]
AREAS = ["Whitefield", "Sarjapur Road", "Hebbal", "JP Nagar"]


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--schema", action="store_true")
    ap.add_argument("--leads", type=int, default=0)
    ap.add_argument("--phone", help="use this phone for the created leads (e.g. your own)")
    args = ap.parse_args()
    _load_dotenv()
    import os
    token = os.environ.get("HUBSPOT_TOKEN")
    if not token:
        sys.exit("HUBSPOT_TOKEN is not set")
    cfg = load_config()
    crm = HubSpotCRM(token, cfg.crm.field_map)
    if args.schema or args.leads:
        print("created properties:", await crm.ensure_schema() or "none (already present)")
    for i in range(args.leads):
        first, last = random.choice(NAMES)
        props = {"firstname": first, "lastname": f"{last} (test)",
                 "phone": args.phone or f"+9198{random.randint(10000000, 99999999)}",
                 crm.p("project_type"): random.choice(PROJECTS),
                 crm.p("location"): random.choice(AREAS), crm.p("consent"): "true"}
        r = await crm._req("POST", "/crm/v3/objects/contacts", json={"properties": props})
        print("contact", r.status_code, r.json().get("id", r.text[:200]))


if __name__ == "__main__":
    asyncio.run(main())

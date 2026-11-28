"""Create the agent team inside a running Paperclip instance (run once).

Usage (Paperclip running in local_trusted mode on :3100, voiceops on :8000):
    uv run python scripts/bootstrap_paperclip.py --voiceops-url http://localhost:8000

Creates: company "BuildRight Sales Ops", project "Outbound Calls", 7 HTTP agents
(org chart rooted at the Sales Ops Manager), agent API keys, and 3 routines
(intake every 5 min, follow-ups every 15 min, daily digest 19:00 IST).
Writes the IDs/keys to .env.paperclip — merge it into .env.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from voiceops.agents import ROSTER  # noqa: E402

COMPANY = "BuildRight Sales Ops"
GOAL = ("Call every new construction lead within minutes, answer their questions, "
        "qualify them and book site visits — compliantly and within budget.")
ROUTINES = [("intake", "Poll CRM for new leads", "*/5 * * * *"),
            ("followup", "Queue due follow-up calls", "*/15 * * * *"),
            ("manager", "Daily calling digest", "0 19 * * *")]
BUDGET_CENTS = {"caller": 500, "analyst": 300, "manager": 100}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paperclip", default="http://localhost:3100/api")
    ap.add_argument("--voiceops-url", default="http://localhost:8000")
    ap.add_argument("--timezone", default="Asia/Kolkata")
    ap.add_argument("--out", default=".env.paperclip")
    args = ap.parse_args()
    c = httpx.Client(base_url=args.paperclip, timeout=30)

    def call(method: str, path: str, body=None):
        r = c.request(method, path, json=body)
        if r.status_code >= 400:
            sys.exit(f"{method} {path} failed: {r.status_code} {r.text[:400]}")
        return r.json() if r.content else {}

    companies = call("GET", "/companies")
    companies = companies if isinstance(companies, list) else companies.get("items", [])
    company = next((x for x in companies if x.get("name") == COMPANY), None)
    if company:
        sys.exit(f"Company {COMPANY!r} already exists ({company['id']}). Delete it in Paperclip "
                 f"or edit .env by hand.")
    company = call("POST", "/companies", {"name": COMPANY, "description": GOAL})
    cid = company["id"]
    project = call("POST", f"/companies/{cid}/projects",
                   {"name": "Outbound Calls", "description": "One issue per lead call attempt."})
    print(f"company {cid}  project {project['id']}")

    agents: dict[str, dict] = {}
    order = ["manager"] + [k for k in ROSTER if k != "manager"]
    for name in order:
        title, caps, boss = ROSTER[name]
        body = {"name": name, "title": title, "capabilities": caps,
                "role": "ceo" if name == "manager" else "general",
                "adapterType": "http",
                "adapterConfig": {"url": f"{args.voiceops_url.rstrip('/')}/agents/{name}/wake",
                                  "timeoutMs": 180000}}
        if boss:
            body["reportsTo"] = agents[boss]["id"]
        a = call("POST", f"/companies/{cid}/agents", body)
        if name in BUDGET_CENTS:
            # HTTP-adapter runs carry no priced usage receipt; with the default
            # unpricedUsagePolicy=block Paperclip would pause the agent on its first run.
            call("POST", f"/companies/{cid}/budgets/policies", {
                "scopeType": "agent", "scopeId": a["id"], "amount": BUDGET_CENTS[name],
                "unpricedUsagePolicy": "allow"})
        key = call("POST", f"/agents/{a['id']}/keys", {"name": "voiceops"})
        token = key.get("key") or key.get("token") or key.get("apiKey") or key.get("secret")
        if not token:
            sys.exit(f"could not find the API key in response: {list(key)}")
        agents[name] = {"id": a["id"], "key": token}
        print(f"agent {name:<11} {a['id']}")

    for name, title, cron in ROUTINES:
        r = call("POST", f"/companies/{cid}/routines", {
            "title": title, "assigneeAgentId": agents[name]["id"], "projectId": project["id"],
            "status": "active", "concurrencyPolicy": "skip_if_active",
            "catchUpPolicy": "skip_missed"})
        call("POST", f"/routines/{r['id']}/triggers",
             {"kind": "schedule", "cronExpression": cron, "timezone": args.timezone})
        print(f"routine {title} ({cron})")

    Path(args.out).write_text(
        "ORCHESTRATOR=paperclip\n"
        f"PAPERCLIP_API_URL={args.paperclip}\n"
        f"PAPERCLIP_COMPANY_ID={cid}\n"
        f"PAPERCLIP_PROJECT_ID={project['id']}\n"
        f"PAPERCLIP_AGENTS_JSON='{json.dumps(agents)}'\n", encoding="utf-8")
    print(f"\nWrote {args.out}. Merge it into .env and restart voiceops.\n"
          f"Paperclip must be allowed to call a local URL - start it with:\n"
          f"  PAPERCLIP_HTTP_ADAPTER_PRIVATE_ENDPOINT_ALLOWLIST={args.voiceops_url}")


if __name__ == "__main__":
    main()

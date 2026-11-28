"""Create the *development* team in Paperclip (separate company from the calling team).

    uv run python scripts/bootstrap_dev_team.py            # Paperclip on :3100, local_trusted

Roles run Claude Code (claude_local adapter) on your Claude subscription, inside this repo.
No role has a timer: each wakes only when you assign it an issue or click "Invoke".
The board (you) is the CEO. The CTO is the most senior agent and delegates.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

import httpx

REPO = str(Path(__file__).resolve().parent.parent)
COMPANY = "BuildRight Dev Team"
GOAL = ("Build and maintain voiceops — the multi-agent AI outbound calling system for "
        "construction CRMs — cheaply, safely and with tests.")
SONNET, HAIKU = "claude-sonnet-5-5", "claude-haiku-5-5"
# Shared, clean Claude config for the agents: no plugins, skills or MCP connectors (lean runs,
# no access to your Gmail/Drive), and a permission allow-list instead of skip-permissions.
AGENT_CONFIG_DIR = str(Path(REPO) / "tools" / "claude-agents")
SETTINGS_TEMPLATE = Path(REPO) / "deploy" / "claude-agents" / "settings.json"


def claude_exe() -> str:
    """Native claude.exe on Windows (npm shims confuse Paperclip's probes), else `claude`."""
    found = shutil.which("claude")
    if os.name == "nt" and found:
        exe = Path(found).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.exists():
            return str(exe)
    return "claude"


def adapter_config(model: str, turns: int) -> dict:
    return {"cwd": REPO, "model": model, "maxTurnsPerRun": turns, "timeoutSec": 1800,
            "engine": "cli", "command": claude_exe(), "dangerouslySkipPermissions": False,
            # claude.ai account connectors (Gmail, Drive, ...) follow the login, not the config
            # dir; strict MCP drops them: ~70k -> ~33k tokens of context per run.
            "extraArgs": ["--strict-mcp-config"],
            "env": {"CLAUDE_CONFIG_DIR": AGENT_CONFIG_DIR}}


def prepare_config_dir() -> None:
    Path(AGENT_CONFIG_DIR).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SETTINGS_TEMPLATE, Path(AGENT_CONFIG_DIR) / "settings.json")

TEAM_RULES = f"""# Team rules (all roles)

You work on the voiceops repository at {REPO}. Read README.md and
docs/superpowers/specs/2026-11-28-crm-voice-agent-design.md before changing anything.

- The board (a human) is the CEO. It decides scope and approves plans and releases.
- Our LLM budget is a shared Claude Pro subscription. Be brief: read only the files you need,
  do the task, write a short comment, stop. Never start work nobody assigned.
- Work only on the issue you were woken for. When done, comment a 3-5 line summary and hand
  the issue to the next role as stated in your instructions (or back to the CTO).
- Never push to a remote, deploy, spend money, place real phone calls, or edit .env files.
- Tests: `uv run pytest -q` must stay green. Commit on a branch named `dev/<issue-identifier>`.
- If the task is unclear, ask in a comment and set the issue to blocked instead of guessing.
"""

ROLES = {
    "cto": dict(
        title="CTO", role="cto", model=SONNET, turns=40, reports=None,
        caps="Turns board requests into small plans and delegates. Never writes code.",
        body="""# CTO
You receive requests from the board. For each request:
1. Write a short plan (goal, 3-7 steps, risks, which roles are needed) as an issue comment.
2. Ask the board to approve the plan and stop. Continue only after approval.
3. Create one child issue per step and assign it:
   - Developer for normal changes (the default).
   - Architect ONLY for big changes: a new subsystem, a new external integration, a data-model
     or interface change, or anything touching more than ~5 files.
   - Tester ONLY before a release, or when the board asks for a test pass.
   - Marketing Head ONLY for customer-facing wording (call script, FAQs, pitch material).
4. When child issues come back done, summarise for the board and close the parent.
Keep plans small. Prefer one Developer issue over many."""),
    "architect": dict(
        title="Architect", role="engineer", model=SONNET, turns=40, reports="cto",
        caps="Designs big changes only. Writes design notes, not product code.",
        body="""# Architect (rarely used)
You are only woken for big changes. Produce a design note in docs/design/<issue>.md:
context, the options considered (2-3) with trade-offs, the chosen approach, interfaces
(names, signatures, config keys), test strategy, and risks. Keep it under 2 pages.
Do not write product code. Hand the issue back to the CTO with a link to the note."""),
    "developer": dict(
        title="Developer", role="engineer", model=SONNET, turns=120, reports="cto",
        caps="Implements assigned changes with tests (TDD) and commits on a branch.",
        body="""# Developer
Implement exactly the assigned issue:
1. Create branch dev/<issue-identifier> from the current branch.
2. Write a failing test first, make it pass, keep the change small.
3. Run `uv run pytest -q`; all tests must pass.
4. Commit with a clear message. Comment what changed, which files, and test results.
5. Hand the issue back to the CTO (not to the Tester unless the issue says so)."""),
    "tester": dict(
        title="Tester", role="qa", model=HAIKU, turns=40, reports="cto",
        caps="Release testing: runs the suite, probes edge cases, reports. Rarely used.",
        body="""# Tester (used before releases)
1. Run `uv run pytest -q` and report the result.
2. Review the changes listed in the issue for edge cases: messy phone numbers, duplicate
   leads, calls outside 09:00-21:00 IST, LLM failures, CRM API errors, POC allow-list.
3. You may add tests under tests/; do not change product code.
4. Comment PASS or FAIL with specific findings, then hand the issue back to the CTO."""),
    "marketing": dict(
        title="Marketing Head", role="cmo", model=HAIKU, turns=30, reports="cto",
        caps="Customer-facing wording: call script, FAQs, pitch material. Manual use only.",
        body="""# Marketing Head (manual use only)
You own customer-facing words, never code:
- config/business.yaml (company facts, FAQs, qualification questions) — keep it accurate,
  never invent prices or promises; mark anything unconfirmed with "TO CONFIRM".
- The call's tone and opening line (propose changes to voiceops/conversation/prompt.py as
  text in a comment; the Developer applies them).
- Pitch material for the construction client in docs/marketing/.
Hand the issue back to the CTO when done."""),
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--paperclip", default="http://localhost:3100/api")
    ap.add_argument("--update-company", help="existing dev company id: refresh agent adapter "
                                              "config + settings instead of creating")
    args = ap.parse_args()
    c = httpx.Client(base_url=args.paperclip, timeout=30)
    prepare_config_dir()

    def call(method: str, path: str, body=None):
        r = c.request(method, path, json=body)
        if r.status_code >= 400:
            sys.exit(f"{method} {path} failed: {r.status_code} {r.text[:400]}")
        return r.json() if r.content else {}

    if args.update_company:
        agents = call("GET", f"/companies/{args.update_company}/agents")
        agents = agents if isinstance(agents, list) else agents.get("items", [])
        for a in agents:
            r = ROLES.get(a["name"])
            if r:
                call("PATCH", f"/agents/{a['id']}",
                     {"adapterConfig": adapter_config(r["model"], r["turns"])})
                print(f"updated {a['title']}")
        print(login_hint())
        return

    companies = call("GET", "/companies")
    companies = companies if isinstance(companies, list) else companies.get("items", [])
    if any(x.get("name") == COMPANY for x in companies):
        sys.exit(f"Company {COMPANY!r} already exists in Paperclip.")
    cid = call("POST", "/companies", {"name": COMPANY, "description": GOAL})["id"]
    pid = call("POST", f"/companies/{cid}/projects",
               {"name": "voiceops", "description": f"Codebase at {REPO}"})["id"]
    print(f"company {cid}\nproject {pid}")

    ids: dict[str, str] = {}
    for key, r in ROLES.items():
        body = {
            "name": key, "title": r["title"], "role": r["role"], "capabilities": r["caps"],
            "adapterType": "claude_local",
            "adapterConfig": adapter_config(r["model"], r["turns"]),
            # No timer heartbeats: wake only on assignment or a manual "Invoke".
            "runtimeConfig": {"heartbeat": {"enabled": False, "intervalSec": 0,
                                            "wakeOnAssignment": True, "wakeOnDemand": True,
                                            "maxConcurrentRuns": 1}},
            "instructionsBundle": {"entryFile": "AGENTS.md",
                                   "files": {"AGENTS.md": TEAM_RULES + "\n" + r["body"]}},
        }
        if r["reports"]:
            body["reportsTo"] = ids[r["reports"]]
        ids[key] = call("POST", f"/companies/{cid}/agents", body)["id"]
        print(f"agent {r['title']:<15} {r['model']:<18} max {r['turns']} turns/run  {ids[key]}")

    print(login_hint())
    print("\nDone. Nothing has run yet. Open http://localhost:3100, pick the "
          f"'{COMPANY}' company, create an issue and assign it to the CTO.")


def login_hint() -> str:
    return ("\nOne-time login for the agents' clean config (PowerShell):\n"
            f'  $env:CLAUDE_CONFIG_DIR = "{AGENT_CONFIG_DIR}"; claude\n'
            "  then type /login, choose your Claude subscription, and /exit.")


if __name__ == "__main__":
    main()

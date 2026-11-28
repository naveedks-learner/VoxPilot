"""Paperclip implementation of the Orchestrator.

Mapping:
  task           -> Paperclip issue (title, status, assignee agent)
  task payload   -> issue document "payload" (markdown with a JSON block)
  handoff        -> PATCH issue {assigneeAgentId, status: todo, comment}; Paperclip then wakes
                    the new assignee through its HTTP adapter (POST /agents/{name}/wake)
  human review   -> a human-only request_confirmation card + status in_review; the human
                    clicks Approve/Reject in Paperclip (or on the voiceops dashboard)
  costs          -> POST cost-events (shows in Paperclip budgets)
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx

from .base import HUMAN, Comment, Task

PAYLOAD_KEY = "payload"
_JSON_BLOCK = re.compile(r"```json\s*(\{.*\})\s*```", re.S)


class PaperclipError(Exception):
    pass


class PaperclipOrchestrator:
    def __init__(self, base_url: str, company_id: str, agents: dict[str, dict[str, str]],
                 project_id: str | None = None, client: httpx.AsyncClient | None = None):
        """`agents` maps agent name -> {"id": paperclip agent id, "key": agent API key}."""
        self.base = base_url.rstrip("/")
        self.company_id = company_id
        self.agents = agents
        self.by_id = {v["id"]: k for k, v in agents.items()}
        self.project_id = project_id
        self.client = client or httpx.AsyncClient(timeout=20)
        self.run_ids: dict[str, str] = {}

    # ---- plumbing
    def bind_run(self, agent: str, run_id: str | None) -> None:
        if run_id:
            self.run_ids[agent] = run_id

    def has_run(self, agent: str) -> bool:
        return agent in self.run_ids

    async def wake(self, agent: str, task_id: str, reason: str) -> None:
        """Ask Paperclip for a new heartbeat of `agent` on this issue."""
        body = {"source": "automation", "triggerDetail": "callback", "reason": reason,
                "payload": {"issueId": task_id, "taskId": task_id},
                "idempotencyKey": f"{reason}:{task_id}"}
        path = f"/agents/{self.agents[agent]['id']}/wakeup"
        try:
            await self._req(agent, "POST", path, body)
        except PaperclipError:
            await self._req(None, "POST", path, body)  # board fallback (local_trusted)

    def unbind_run(self, agent: str) -> None:
        """Called when a wake finishes; later callbacks (e.g. call ended) must not reuse it."""
        self.run_ids.pop(agent, None)

    def _headers(self, agent: str | None) -> dict[str, str]:
        if agent is None:
            return {}  # board operator (no auth in local_trusted mode)
        a = self.agents.get(agent) or self.agents.get("manager") or {}
        h = {"Authorization": f"Bearer {a.get('key', '')}"}
        # Paperclip ties issue ownership to the live heartbeat run: send its id while the
        # wake request is in flight; callbacks after the run (call ended) send none.
        if run := self.run_ids.get(agent):
            h["X-Paperclip-Run-Id"] = run
        return h

    async def _req(self, agent: str, method: str, path: str, json_body: Any = None,
                   ok=(200, 201, 202, 204)) -> Any:
        r = await self.client.request(method, f"{self.base}{path}", json=json_body,
                                      headers=self._headers(agent))
        if r.status_code not in ok:
            raise PaperclipError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    def _agent_id(self, name: str) -> str | None:
        if name == HUMAN:
            return None
        return self.agents[name]["id"]

    async def _read_doc(self, agent: str, issue_id: str) -> tuple[dict, str | None]:
        r = await self.client.get(f"{self.base}/issues/{issue_id}/documents/{PAYLOAD_KEY}",
                                  headers=self._headers(agent))
        if r.status_code == 404:
            return {}, None
        if r.status_code != 200:
            raise PaperclipError(f"read payload {issue_id}: {r.status_code}")
        data = r.json()
        m = _JSON_BLOCK.search(data.get("body", ""))
        return (json.loads(m.group(1)) if m else {}), data.get("latestRevisionId")

    async def _read_payload(self, agent: str, issue_id: str) -> dict:
        return (await self._read_doc(agent, issue_id))[0]

    async def _write_payload(self, agent: str, issue_id: str, payload: dict,
                             base_revision: str | None = None) -> None:
        body = ("Machine-readable state shared by the agents. Do not edit by hand.\n\n"
                f"```json\n{json.dumps(payload, indent=2, default=str)}\n```")
        req: dict[str, Any] = {"title": "Agent payload", "format": "markdown", "body": body}
        if base_revision:
            req["baseRevisionId"] = base_revision
        await self._req(agent, "PUT", f"/issues/{issue_id}/documents/{PAYLOAD_KEY}", req)

    async def _merge(self, agent: str, issue_id: str, data: dict | None, **extra) -> dict:
        payload, rev = await self._read_doc(agent, issue_id)
        payload.update(data or {})
        payload.update(extra)
        await self._write_payload(agent, issue_id, payload, rev)
        return payload

    def _to_task(self, issue: dict, payload: dict, comments: list[dict] | None = None) -> Task:
        assignee = self.by_id.get(issue.get("assigneeAgentId") or "", HUMAN)
        return Task(id=issue["id"], title=issue.get("title", ""), assignee=assignee,
                    status=issue.get("status", "todo"), payload=payload,
                    comments=[Comment(c.get("authorAgentId") and self.by_id.get(c["authorAgentId"], "?")
                                      or HUMAN, c.get("body", "")) for c in (comments or [])])

    # ---- Orchestrator protocol
    async def create_task(self, title: str, payload: dict, assignee: str, author: str) -> str:
        body: dict[str, Any] = {"title": title, "status": "todo", "priority": "medium",
                                "description": _describe(payload)}
        if aid := self._agent_id(assignee):
            body["assigneeAgentId"] = aid
        if self.project_id:
            body["projectId"] = self.project_id
        issue = await self._req(author, "POST", f"/companies/{self.company_id}/issues", body)
        await self._write_payload(author, issue["id"], payload)
        return issue["id"]

    async def get_task(self, task_id: str) -> Task:
        issue = await self._req("manager", "GET", f"/issues/{task_id}")
        return self._to_task(issue, await self._read_payload("manager", task_id))

    async def claim_for(self, agent: str, task_id: str) -> Task | None:
        """Atomic checkout for a woken agent. None if someone else owns it (409)."""
        r = await self.client.post(
            f"{self.base}/issues/{task_id}/checkout", headers=self._headers(agent),
            json={"agentId": self.agents[agent]["id"],
                  "expectedStatuses": ["todo", "backlog", "blocked", "in_review", "in_progress"]})
        if r.status_code == 409:
            return None
        if r.status_code not in (200, 201):
            raise PaperclipError(f"checkout {task_id}: {r.status_code} {r.text[:200]}")
        issue = r.json() if r.content else await self._req(agent, "GET", f"/issues/{task_id}")
        payload = await self._read_payload(agent, task_id)
        if payload.get("review_requested_by") == agent and "review_decision" not in payload:
            decision = await self._decision_from_interaction(agent, task_id,
                                                             payload.get("review_interaction_id"))
            if decision:
                payload = await self._merge(agent, task_id, {"review_decision": decision})
        return self._to_task(issue, payload)

    async def _interactions(self, agent: str | None, task_id: str) -> list[dict]:
        items = await self._req(agent, "GET", f"/issues/{task_id}/interactions") or []
        if isinstance(items, dict):
            items = items.get("items") or items.get("interactions") or []
        return items

    async def _decision_from_interaction(self, agent: str, task_id: str,
                                         interaction_id: str | None) -> str | None:
        """The human resolved our request_confirmation card in Paperclip's UI."""
        for it in reversed(await self._interactions(agent, task_id)):
            if interaction_id and it.get("id") != interaction_id:
                continue
            status = it.get("status")
            if status == "accepted":
                return "approved"
            if status in ("rejected", "cancelled", "expired"):
                return "rejected"
            return None
        return None

    async def handoff(self, task_id, from_agent, to_agent, message, data=None) -> None:
        await self._merge(from_agent, task_id, data)
        body: dict[str, Any] = {"status": "todo", "comment": message,
                                "assigneeAgentId": self._agent_id(to_agent)}
        await self._req(from_agent, "PATCH", f"/issues/{task_id}", body)

    async def request_review(self, task_id, from_agent, message, data=None) -> None:
        payload, rev = await self._read_doc(from_agent, task_id)
        payload.update(data or {})
        payload["review_requested_by"] = from_agent
        payload.pop("review_decision", None)
        # A request_confirmation card is Paperclip's native human review path: the human
        # clicks Approve/Reject in the issue thread; approval wakes this agent again.
        card = await self._req(from_agent, "POST", f"/issues/{task_id}/interactions", {
            "kind": "request_confirmation", "resolverPolicy": "human_only",
            "continuationPolicy": "wake_assignee", "idempotencyKey": str(uuid.uuid4()),
            "title": "Human approval needed", "summary": message[:500],
            "payload": {"version": 1, "prompt": message, "acceptLabel": "Approve",
                        "rejectLabel": "Reject", "rejectRequiresReason": False}})
        payload["review_interaction_id"] = (card or {}).get("id")
        await self._write_payload(from_agent, task_id, payload, rev)
        await self._req(from_agent, "PATCH", f"/issues/{task_id}", {
            "status": "in_review", "comment": f"🙋 Human approval needed: {message}"})

    async def complete(self, task_id, agent, message, data=None) -> None:
        if data:
            await self._merge(agent, task_id, data)
        await self._req(agent, "PATCH", f"/issues/{task_id}", {"status": "done", "comment": message})

    async def block(self, task_id, agent, reason) -> None:
        await self._req(agent, "PATCH", f"/issues/{task_id}",
                        {"status": "blocked", "comment": f"Blocked: {reason}",
                         "unblockDescriptor": {"owner": {"agentId": self.agents[agent]["id"]},
                                               "action": f"Review: {reason}"[:2000]}})

    async def pending_reviews(self) -> list[Task]:
        issues = await self._req("manager", "GET",
                                 f"/companies/{self.company_id}/issues?status=in_review")
        if isinstance(issues, dict):
            issues = issues.get("items") or issues.get("issues") or []
        out = []
        for i in issues:
            payload = await self._read_payload("manager", i["id"])
            if payload.get("review_requested_by"):
                out.append(self._to_task(i, payload, [{"body": f"Review requested by "
                                                               f"{payload['review_requested_by']}"}]))
        return out

    async def approve(self, task_id: str, note: str = "") -> None:
        await self._decide(task_id, "approved", note)

    async def reject(self, task_id: str, note: str = "") -> None:
        await self._decide(task_id, "rejected", note)

    async def _decide(self, task_id: str, decision: str, note: str) -> None:
        """Dashboard buttons resolve the Paperclip card as the board (local_trusted mode).
        Accept wakes the agent via the card's continuation; reject needs an explicit wake."""
        payload, rev = await self._read_doc("manager", task_id)
        requester, card = payload.get("review_requested_by"), payload.get("review_interaction_id")
        if not requester or not card:
            raise ValueError(f"task {task_id} is not awaiting review")
        action = "accept" if decision == "approved" else "reject"
        await self._req(None, "POST", f"/issues/{task_id}/interactions/{card}/{action}",
                        {"reason": note} if note else {})
        if decision == "rejected":
            await self._write_payload("manager", task_id,
                                      {**payload, "review_decision": "rejected",
                                       "review_note": note}, rev)
            await self._req(None, "POST", f"/agents/{self.agents[requester]['id']}/wakeup",
                            {"issueId": task_id, "reason": "review_rejected"})

    async def report_cost(self, agent, model, input_tokens, output_tokens, cost_cents) -> None:
        if agent not in self.agents:
            return
        await self._req(agent, "POST", f"/companies/{self.company_id}/cost-events", {
            "agentId": self.agents[agent]["id"], "provider": "openrouter", "model": model,
            "inputTokens": int(input_tokens), "outputTokens": int(output_tokens),
            "costCents": round(float(cost_cents), 6), "billingType": "metered_api",
            "occurredAt": datetime.now(timezone.utc).isoformat()})


def _describe(payload: dict) -> str:
    keys = ("lead_name", "lead_ref", "phone", "attempt")
    lines = [f"- **{k}**: {payload[k]}" for k in keys if k in payload]
    return "AI calling task.\n\n" + "\n".join(lines) if lines else "Routine run."

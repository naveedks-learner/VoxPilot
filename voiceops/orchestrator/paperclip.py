"""Paperclip implementation of the Orchestrator.

Mapping:
  task           -> Paperclip issue (title, status, assignee agent)
  task payload   -> issue document "payload" (markdown with a JSON block)
  handoff        -> PATCH issue {assigneeAgentId, status: todo, comment}; Paperclip then wakes
                    the new assignee through its HTTP adapter (POST /agents/{name}/wake)
  human review   -> status in_review, unassigned; a human approves/rejects either on the
                    voiceops dashboard or in Paperclip by assigning the issue back to the agent
                    with a comment containing "approve" or "reject"
  costs          -> POST cost-events (shows in Paperclip budgets)
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from .base import HUMAN, Comment, Task

PAYLOAD_KEY = "payload"
_JSON_BLOCK = re.compile(r"```json\s*(\{.*\})\s*```", re.S)
_REJECT = re.compile(r"\b(reject(ed)?|deny|denied|no|don'?t|stop)\b")
_APPROVE = re.compile(r"\b(approve(d)?|yes|ok(ay)?|go( ahead)?|lgtm)\b")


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

    def unbind_run(self, agent: str) -> None:
        """Called when a wake finishes; later callbacks (e.g. call ended) must not reuse it."""
        self.run_ids.pop(agent, None)

    def _headers(self, agent: str) -> dict[str, str]:
        a = self.agents.get(agent) or self.agents.get("manager") or {}
        h = {"Authorization": f"Bearer {a.get('key', '')}"}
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

    async def _read_payload(self, agent: str, issue_id: str) -> dict:
        r = await self.client.get(f"{self.base}/issues/{issue_id}/documents/{PAYLOAD_KEY}",
                                  headers=self._headers(agent))
        if r.status_code == 404:
            return {}
        if r.status_code != 200:
            raise PaperclipError(f"read payload {issue_id}: {r.status_code}")
        m = _JSON_BLOCK.search(r.json().get("body", ""))
        return json.loads(m.group(1)) if m else {}

    async def _write_payload(self, agent: str, issue_id: str, payload: dict) -> None:
        body = ("Machine-readable state shared by the agents. Do not edit by hand.\n\n"
                f"```json\n{json.dumps(payload, indent=2, default=str)}\n```")
        await self._req(agent, "PUT", f"/issues/{issue_id}/documents/{PAYLOAD_KEY}",
                        {"title": "Agent payload", "format": "markdown", "body": body})

    async def _merge(self, agent: str, issue_id: str, data: dict | None, **extra) -> dict:
        payload = await self._read_payload(agent, issue_id)
        payload.update(data or {})
        payload.update(extra)
        await self._write_payload(agent, issue_id, payload)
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
            decision = await self._decision_from_comments(agent, task_id)
            if decision:
                payload = await self._merge(agent, task_id, {"review_decision": decision})
        return self._to_task(issue, payload)

    async def _decision_from_comments(self, agent: str, task_id: str) -> str | None:
        """Human assigned the issue back in the Paperclip UI: read their latest comment."""
        comments = await self._req(agent, "GET", f"/issues/{task_id}/comments") or []
        if isinstance(comments, dict):
            comments = comments.get("items") or comments.get("comments") or []
        for c in reversed(comments):
            if c.get("authorAgentId"):
                continue
            text = (c.get("body") or "").lower()
            if _REJECT.search(text):
                return "rejected"
            if _APPROVE.search(text):
                return "approved"
        return "approved"  # reassigning back to the agent without a comment = approval

    async def handoff(self, task_id, from_agent, to_agent, message, data=None) -> None:
        await self._merge(from_agent, task_id, data)
        body: dict[str, Any] = {"status": "todo", "comment": message,
                                "assigneeAgentId": self._agent_id(to_agent)}
        await self._req(from_agent, "PATCH", f"/issues/{task_id}", body)

    async def request_review(self, task_id, from_agent, message, data=None) -> None:
        payload = await self._read_payload(from_agent, task_id)
        payload.update(data or {})
        payload["review_requested_by"] = from_agent
        payload.pop("review_decision", None)
        await self._write_payload(from_agent, task_id, payload)
        await self._req(from_agent, "PATCH", f"/issues/{task_id}", {
            "status": "in_review", "assigneeAgentId": None,
            "comment": f"🙋 Human approval needed: {message}\n\nApprove on the voiceops dashboard, or "
                       f"assign this issue back to **{from_agent}** with a comment "
                       f"'approve' or 'reject'."})

    async def complete(self, task_id, agent, message, data=None) -> None:
        if data:
            await self._merge(agent, task_id, data)
        await self._req(agent, "PATCH", f"/issues/{task_id}", {"status": "done", "comment": message})

    async def block(self, task_id, agent, reason) -> None:
        await self._req(agent, "PATCH", f"/issues/{task_id}",
                        {"status": "blocked", "comment": f"Blocked: {reason}"})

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
        payload = await self._read_payload("manager", task_id)
        requester = payload.get("review_requested_by")
        if not requester:
            raise ValueError(f"task {task_id} is not awaiting review")
        await self.handoff(task_id, "manager", requester,
                           f"Human {decision} on the voiceops dashboard. {note}".strip(),
                           {"review_decision": decision, "review_note": note})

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

import json

import httpx
import respx

from voiceops.orchestrator.paperclip import PaperclipOrchestrator

BASE = "http://pc.test/api"
AGENTS = {n: {"id": f"id-{n}", "key": f"key-{n}"} for n in
          ("manager", "intake", "compliance", "caller", "analyst", "crm_writer", "followup")}


def doc(payload):
    return {"body": f"x\n```json\n{json.dumps(payload)}\n```"}


def orch():
    return PaperclipOrchestrator(BASE, "co1", AGENTS, project_id="p1")


@respx.mock
async def test_create_task_posts_issue_and_payload():
    post = respx.post(f"{BASE}/companies/co1/issues").mock(
        return_value=httpx.Response(201, json={"id": "iss1"}))
    put = respx.put(f"{BASE}/issues/iss1/documents/payload").mock(
        return_value=httpx.Response(200, json={}))
    tid = await orch().create_task("Call lead: Ravi", {"lead_ref": "mock:1", "attempt": 1},
                                   "compliance", "intake")
    assert tid == "iss1"
    body = json.loads(post.calls[0].request.content)
    assert body["assigneeAgentId"] == "id-compliance" and body["projectId"] == "p1"
    assert post.calls[0].request.headers["Authorization"] == "Bearer key-intake"
    assert '"lead_ref": "mock:1"' in json.loads(put.calls[0].request.content)["body"]


@respx.mock
async def test_handoff_merges_payload_and_reassigns():
    respx.get(f"{BASE}/issues/iss1/documents/payload").mock(
        return_value=httpx.Response(200, json=doc({"lead_ref": "mock:1"})))
    put = respx.put(f"{BASE}/issues/iss1/documents/payload").mock(
        return_value=httpx.Response(200, json={}))
    patch = respx.patch(f"{BASE}/issues/iss1").mock(return_value=httpx.Response(200, json={}))
    o = orch()
    o.bind_run("compliance", "run-9")
    await o.handoff("iss1", "compliance", "caller", "Compliance passed", {"compliance": "passed"})
    saved = json.loads(put.calls[0].request.content)["body"]
    assert '"lead_ref": "mock:1"' in saved and '"compliance": "passed"' in saved
    body = json.loads(patch.calls[0].request.content)
    assert body == {"status": "todo", "comment": "Compliance passed",
                    "assigneeAgentId": "id-caller"}
    assert patch.calls[0].request.headers["X-Paperclip-Run-Id"] == "run-9"


@respx.mock
async def test_request_review_unassigns_and_marks_in_review():
    respx.get(f"{BASE}/issues/iss1/documents/payload").mock(
        return_value=httpx.Response(200, json=doc({"review_decision": "approved"})))
    put = respx.put(f"{BASE}/issues/iss1/documents/payload").mock(
        return_value=httpx.Response(200, json={}))
    patch = respx.patch(f"{BASE}/issues/iss1").mock(return_value=httpx.Response(200, json={}))
    await orch().request_review("iss1", "crm_writer", "Mark DNC?", {})
    saved = json.loads(put.calls[0].request.content)["body"]
    assert '"review_requested_by": "crm_writer"' in saved and "review_decision" not in saved
    body = json.loads(patch.calls[0].request.content)
    assert body["status"] == "in_review" and body["assigneeAgentId"] is None


@respx.mock
async def test_claim_conflict_returns_none():
    respx.post(f"{BASE}/issues/iss1/checkout").mock(return_value=httpx.Response(409, json={}))
    assert await orch().claim_for("caller", "iss1") is None


@respx.mock
async def test_claim_reads_human_decision_from_comment():
    respx.post(f"{BASE}/issues/iss1/checkout").mock(return_value=httpx.Response(200, json={
        "id": "iss1", "title": "Call", "status": "in_progress", "assigneeAgentId": "id-compliance"}))
    state = {"payload": {"lead_ref": "mock:1", "review_requested_by": "compliance"}}

    def get_doc(request):
        return httpx.Response(200, json=doc(state["payload"]))

    def put_doc(request):
        body = json.loads(request.content)["body"]
        state["payload"] = json.loads(body.split("```json")[1].split("```")[0])
        return httpx.Response(200, json={})
    respx.get(f"{BASE}/issues/iss1/documents/payload").mock(side_effect=get_doc)
    respx.put(f"{BASE}/issues/iss1/documents/payload").mock(side_effect=put_doc)
    respx.get(f"{BASE}/issues/iss1/comments").mock(return_value=httpx.Response(200, json=[
        {"body": "Please approve", "authorAgentId": "id-compliance"},
        {"body": "Reject - customer already called", "authorUserId": "u1"}]))
    t = await orch().claim_for("compliance", "iss1")
    assert t.assignee == "compliance" and t.payload["review_decision"] == "rejected"


@respx.mock
async def test_report_cost_event():
    route = respx.post(f"{BASE}/companies/co1/cost-events").mock(
        return_value=httpx.Response(201, json={}))
    await orch().report_cost("analyst", "openai/gpt-4o-mini", 100, 20, 0.0123)
    body = json.loads(route.calls[0].request.content)
    assert body["agentId"] == "id-analyst" and body["costCents"] == 0.0123
    assert body["billingType"] == "metered_api"


@respx.mock
async def test_unbind_run_drops_header():
    patch = respx.patch(f"{BASE}/issues/iss1").mock(return_value=httpx.Response(200, json={}))
    o = orch()
    o.bind_run("caller", "run-1")
    o.unbind_run("caller")
    await o.block("iss1", "caller", "x")
    assert "X-Paperclip-Run-Id" not in patch.calls[0].request.headers

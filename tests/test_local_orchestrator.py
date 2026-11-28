import httpx
import respx

from voiceops.config import load_config
from voiceops.llm import LLMClient
from voiceops.orchestrator.base import review_decision
from voiceops.orchestrator.local import LocalOrchestrator


def make():
    seen: list[tuple[str, dict]] = []

    async def dispatch(agent, task):
        seen.append((agent, dict(task.payload)))

    return LocalOrchestrator(dispatch), seen


async def test_create_dispatches_assignee():
    orch, seen = make()
    tid = await orch.create_task("Call lead", {"lead_ref": "mock:1"}, "compliance", "intake")
    await orch.run_until_idle()
    assert seen == [("compliance", {"lead_ref": "mock:1"})]
    assert (await orch.get_task(tid)).assignee == "compliance"


async def test_handoff_merges_payload_and_comments():
    orch, seen = make()
    tid = await orch.create_task("Call lead", {"lead_ref": "mock:1"}, "compliance", "intake")
    await orch.handoff(tid, "compliance", "caller", "Compliance passed", {"checked": True})
    await orch.run_until_idle()
    t = await orch.get_task(tid)
    assert t.payload == {"lead_ref": "mock:1", "checked": True}
    assert t.comments[-1].author == "compliance" and t.comments[-1].data == {"checked": True}
    assert seen[-1][0] == "caller" and t.status == "in_progress"


async def test_review_approve_returns_to_requester():
    orch, seen = make()
    tid = await orch.create_task("Call lead", {}, "compliance", "intake")
    await orch.run_until_idle()
    await orch.request_review(tid, "compliance", "Approve call?", {"x": 1})
    t = await orch.get_task(tid)
    assert t.status == "in_review" and t.assignee == "human"
    assert [r.id for r in await orch.pending_reviews()] == [tid]
    await orch.approve(tid, "ok")
    await orch.run_until_idle()
    t = await orch.get_task(tid)
    assert review_decision(t, "compliance") == "approved" and t.assignee == "compliance"
    assert review_decision(t, "crm_writer") is None
    assert seen[-1][0] == "compliance"


async def test_review_reject_returns_to_requester():
    orch, seen = make()
    tid = await orch.create_task("Call lead", {}, "compliance", "intake")
    await orch.request_review(tid, "compliance", "Approve?", {})
    await orch.reject(tid, "no")
    await orch.run_until_idle()
    t = await orch.get_task(tid)
    assert review_decision(t, "compliance") == "rejected" and seen[-1][0] == "compliance"


async def test_new_review_clears_old_decision():
    orch, _ = make()
    tid = await orch.create_task("Call lead", {}, "compliance", "intake")
    await orch.request_review(tid, "compliance", "Approve?", {})
    await orch.approve(tid)
    await orch.request_review(tid, "crm_writer", "Mark DNC?", {})
    assert review_decision(await orch.get_task(tid), "crm_writer") is None


async def test_human_assignment_is_not_dispatched():
    orch, seen = make()
    await orch.create_task("Call back Ravi", {}, "human", "crm_writer")
    await orch.run_until_idle()
    assert seen == []


@respx.mock
async def test_llm_client_parses_openrouter_response():
    route = respx.post("https://openrouter.ai/api/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={
            "choices": [{"message": {"content": "hi", "tool_calls": [
                {"id": "a", "type": "function",
                 "function": {"name": "end_call", "arguments": "{\"reason\": \"done\"}"}}]}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0002},
        }))
    client = LLMClient(load_config().llm, api_key="k")
    r = await client.chat("caller", [{"role": "user", "content": "x"}], tools=[{"type": "function"}])
    assert route.called
    body = route.calls[0].request.content
    assert b"openai/gpt-4o-mini" in body
    assert r.content == "hi"
    assert r.tool_calls == [{"id": "a", "name": "end_call", "arguments": {"reason": "done"}}]
    assert r.input_tokens == 10 and r.output_tokens == 5
    assert abs(r.cost_cents - 0.02) < 1e-9


async def test_llm_client_without_key_raises_clear_error():
    import pytest
    from voiceops.llm import LLMError
    client = LLMClient(load_config().llm, api_key="")
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        await client.chat("caller", [{"role": "user", "content": "x"}])

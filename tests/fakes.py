"""Test doubles: a scripted LLM."""
from __future__ import annotations

import json
from collections import deque
from typing import Any

from voiceops.llm import LLMResult


class FakeLLM:
    """Returns queued results in order. Queue str (text), dict (json text) or LLMResult."""

    def __init__(self, *responses: Any):
        self.queue: deque = deque(responses)
        self.calls: list[dict] = []

    def push(self, *responses: Any) -> None:
        self.queue.extend(responses)

    async def chat(self, agent: str, messages: list[dict], tools: list[dict] | None = None,
                   json_mode: bool = False) -> LLMResult:
        self.calls.append({"agent": agent, "messages": list(messages), "tools": tools,
                           "json_mode": json_mode})
        if not self.queue:
            return LLMResult(content="Thank you, goodbye.")
        r = self.queue.popleft()
        if isinstance(r, LLMResult):
            return r
        if isinstance(r, dict):
            return LLMResult(content=json.dumps(r), input_tokens=100, output_tokens=50,
                             cost_cents=0.01)
        return LLMResult(content=str(r), input_tokens=100, output_tokens=20, cost_cents=0.01)


def tool_call(name: str, args: dict, call_id: str = "tc1") -> LLMResult:
    return LLMResult(content="", tool_calls=[{"id": call_id, "name": name, "arguments": args}])

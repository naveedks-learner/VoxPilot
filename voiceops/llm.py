"""OpenRouter (OpenAI-compatible) chat client used by every LLM-backed agent."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from .config import LLMSettings


@dataclass
class LLMResult:
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    cost_cents: float = 0.0
    model: str = ""


class LLMError(Exception):
    pass


class LLMClient:
    def __init__(self, settings: LLMSettings, api_key: str, timeout: float = 30.0):
        self.settings = settings
        self.api_key = api_key
        self.timeout = timeout

    async def chat(self, agent: str, messages: list[dict], tools: list[dict] | None = None,
                   json_mode: bool = False) -> LLMResult:
        if not self.api_key:
            raise LLMError("OPENROUTER_API_KEY is not set")
        model = self.settings.model_for(agent)
        body: dict[str, Any] = {"model": model, "messages": messages,
                                "temperature": self.settings.temperature,
                                "usage": {"include": True}}
        if tools:
            body["tools"] = tools
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {self.api_key}", "X-Title": "voiceops"}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(f"{self.settings.base_url}/chat/completions",
                                     json=body, headers=headers)
        if resp.status_code >= 400:
            raise LLMError(f"LLM HTTP {resp.status_code}: {resp.text[:300]}")
        data = resp.json()
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append({"id": tc.get("id", ""), "name": fn.get("name", ""), "arguments": args})
        usage = data.get("usage") or {}
        return LLMResult(content=msg.get("content") or "", tool_calls=calls,
                         input_tokens=int(usage.get("prompt_tokens") or 0),
                         output_tokens=int(usage.get("completion_tokens") or 0),
                         cost_cents=float(usage.get("cost") or 0.0) * 100, model=model)

"""Text-mode conversation loop (used by simulated calls and tests).

The live voice pipeline (Pipecat) uses the same prompt, tools and CallSession.
"""
from __future__ import annotations

import json

from ..config import AppConfig
from ..models import Lead, Turn
from .prompt import build_system_prompt, opening_line
from .tools import TOOL_SCHEMAS, CallSession

MAX_TOOL_ROUNDS = 4


class ConversationEngine:
    def __init__(self, llm, cfg: AppConfig, lead: Lead, session: CallSession, agent: str = "caller"):
        self.llm, self.cfg, self.lead, self.session, self.agent = llm, cfg, lead, session, agent
        self.messages: list[dict] = [{"role": "system", "content": build_system_prompt(cfg, lead)}]
        self.transcript: list[Turn] = []
        self.cost_cents = 0.0
        self.tokens = [0, 0]

    def start(self) -> str:
        line = opening_line(self.cfg, self.lead)
        self.messages.append({"role": "assistant", "content": line})
        self.transcript.append(Turn(role="agent", text=line))
        return line

    async def respond(self, lead_text: str) -> str:
        self.messages.append({"role": "user", "content": lead_text})
        self.transcript.append(Turn(role="lead", text=lead_text))
        reply = ""
        for _ in range(MAX_TOOL_ROUNDS):
            r = await self.llm.chat(self.agent, self.messages, tools=TOOL_SCHEMAS)
            self.cost_cents += r.cost_cents
            self.tokens[0] += r.input_tokens
            self.tokens[1] += r.output_tokens
            if not r.tool_calls:
                reply = r.content.strip()
                break
            self.messages.append({"role": "assistant", "content": r.content or None,
                                  "tool_calls": [{"id": tc["id"], "type": "function",
                                                  "function": {"name": tc["name"],
                                                               "arguments": json.dumps(tc["arguments"])}}
                                                 for tc in r.tool_calls]})
            for tc in r.tool_calls:
                out = self.session.handle_tool(tc["name"], tc["arguments"])
                self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": out})
        if not reply:
            reply = "Sorry, could you say that again?"
        self.messages.append({"role": "assistant", "content": reply})
        self.transcript.append(Turn(role="agent", text=reply))
        return reply

"""Tools the live voice agent can call, and the per-call session that records them."""
from __future__ import annotations

import re
from typing import Any

from ..config import AppConfig
from ..models import ToolEvent


def _fn(name: str, description: str, props: dict | None = None, required: list | None = None):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


_S = {"type": "string"}
TOOL_SCHEMAS: list[dict] = [
    _fn("lookup_info", "Look up company information (pricing, timelines, approvals, payment, "
        "warranty, site visits) to answer the lead's question.", {"topic": _S}, ["topic"]),
    _fn("record_qualification", "Save details the lead shared about their project.",
        {"project_type": _S, "location": _S, "budget_range": _S, "timeline": _S, "plot_size": _S}),
    _fn("book_site_visit", "Record the lead's requested date/time for a free site visit.",
        {"preferred_date": {"type": "string", "description": "YYYY-MM-DD"},
         "preferred_time": {"type": "string", "description": "HH:MM 24h"}, "notes": _S},
        ["preferred_date"]),
    _fn("request_human_callback", "The lead wants a human, is upset, or asked something you "
        "cannot answer.", {"reason": _S}, ["reason"]),
    _fn("mark_do_not_call", "The lead asked not to be called again."),
    _fn("end_call", "End the call after saying goodbye.", {"reason": _S}),
]


def lookup_info(cfg: AppConfig, topic: str) -> str:
    words = set(re.findall(r"[a-z]+", topic.lower()))
    scored = []
    for f in cfg.business.faqs:
        keys = {f.topic.lower(), *[k.lower() for k in f.keywords]}
        score = sum(1 for k in keys if k in words or k in topic.lower())
        if score:
            scored.append((score, f.answer))
    if not scored:
        return ("No information available on that. Tell the lead a specialist will call them back "
                "with the details, and call request_human_callback.")
    scored.sort(key=lambda x: -x[0])
    return " ".join(a for _, a in scored[:2])


class CallSession:
    """Mutable state of one live call, shared by the text engine and the Pipecat pipeline."""

    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self.events: list[ToolEvent] = []
        self.ended = False
        self.do_not_call = False

    def handle_tool(self, name: str, args: dict[str, Any]) -> str:
        self.events.append(ToolEvent(name=name, args=dict(args or {})))
        if name == "lookup_info":
            return lookup_info(self.cfg, str(args.get("topic", "")))
        if name == "record_qualification":
            return "Saved."
        if name == "book_site_visit":
            return ("Site visit request noted. Tell the lead our team will confirm the slot "
                    "by phone.")
        if name == "request_human_callback":
            return "Noted. Tell the lead a member of our team will call them back soon."
        if name == "mark_do_not_call":
            self.do_not_call = True
            return "Marked. Apologise briefly, say goodbye and end the call."
        if name == "end_call":
            self.ended = True
            return "Call ending."
        return f"Unknown tool {name}."

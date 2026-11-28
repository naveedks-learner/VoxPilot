"""System prompt for the live voice agent, built from config/business.yaml."""
from __future__ import annotations

from ..config import AppConfig
from ..models import Lead

LANG_NAMES = {"en": "English", "hi": "Hindi", "ta": "Tamil", "te": "Telugu", "kn": "Kannada",
              "ml": "Malayalam", "mr": "Marathi", "bn": "Bengali", "gu": "Gujarati"}


def opening_line(cfg: AppConfig, lead: Lead) -> str:
    first = (lead.name or "").split(" ")[0]
    hello = f"Hello{', ' + first if first else ''}!"
    return (f"{hello} This is {cfg.voice.agent_name}, an AI assistant calling from "
            f"{cfg.business.company.name} about your enquiry for construction. "
            f"Is this a good time to talk for two minutes?")


def build_system_prompt(cfg: AppConfig, lead: Lead) -> str:
    b = cfg.business
    lang = LANG_NAMES.get(cfg.voice.language.split("-")[0], cfg.voice.language)
    faqs = "\n".join(f"- {f.topic}: {f.answer}" for f in b.faqs)
    known = {k: getattr(lead, k) for k in ("project_type", "location", "budget_range", "timeline")
             if getattr(lead, k)}
    return f"""You are {cfg.voice.agent_name}, an AI assistant making an outbound phone call on behalf of {b.company.name} ({b.company.tagline}, {b.company.city}).
You are speaking with {lead.name or 'a lead'} who enquired about construction. Already known about them: {known or 'nothing yet'}.
Speak {lang}. This is a phone call: keep every reply to 1-2 short sentences, no lists, no markdown, no emojis.

Goals, in order:
1. You already introduced yourself as an AI assistant. If they ask, confirm you are an AI.
2. If it is not a good time, ask when to call back, call request_human_callback only if they want a person, otherwise note the time and end politely.
3. Answer their questions using ONLY the company information below (call lookup_info if unsure). Never invent prices, timelines or promises. If you do not know, say a specialist will call back and call request_human_callback.
4. Qualify the lead naturally, one question at a time: {'; '.join(b.qualification_questions)}. Call record_qualification whenever you learn something.
5. Offer a free site visit ({b.site_visit_hours}). If they agree, ask for a date and time and call book_site_visit.
6. Finish politely and call end_call. Keep the whole call under {cfg.voice.max_call_seconds // 60} minutes.

Rules: never pressure the lead. If they say they are not interested, thank them and end. If they ask not to be called again, apologise, call mark_do_not_call, and end. If they are upset or ask for a human, call request_human_callback.

Company services: {'; '.join(b.services)}.
Company information:
{faqs}"""

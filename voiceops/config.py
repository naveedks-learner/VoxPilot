"""Load YAML configuration from config/ into typed objects.

Everything that might change between deployments (language, voices, models,
CRM field names, follow-up rules, the company's knowledge) lives in YAML, not
code. Secrets come only from environment variables.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from .models import CallStatus

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"


class AppSettings(BaseModel):
    mode: Literal["poc", "production"] = "poc"
    allowlist: list[str] = Field(default_factory=list)
    timezone: str = "Asia/Kolkata"
    call_window: tuple[str, str] = ("09:00", "21:00")
    require_call_approval: bool = True
    monthly_budget_cents: int = 1000
    max_attempts_total: int = 6
    min_gap_minutes: int = 120
    sensitive_statuses: list[CallStatus] = Field(
        default_factory=lambda: [CallStatus.DO_NOT_CALL, CallStatus.NOT_INTERESTED]
    )
    intake_interval_minutes: int = 5
    followup_interval_minutes: int = 15


class VoiceSettings(BaseModel):
    language: str = "en-IN"
    transport: Literal["simulated", "browser", "twilio"] = "browser"
    stt_provider: str = "deepgram"
    stt_model: str = "nova-3"
    tts_provider: str = "deepgram"
    tts_voice: str = "aura-2-thalia-en"
    max_call_seconds: int = 360
    ring_timeout_s: int = 60
    agent_name: str = "Asha"


class LLMSettings(BaseModel):
    base_url: str = "https://openrouter.ai/api/v1"
    default_model: str = "openai/gpt-4o-mini"
    agent_models: dict[str, str] = Field(default_factory=dict)
    temperature: float = 0.3

    def model_for(self, agent: str) -> str:
        return self.agent_models.get(agent, self.default_model)


class CRMSettings(BaseModel):
    adapter: Literal["mock", "hubspot"] = "mock"
    field_map: dict[str, str] = Field(default_factory=dict)


class FollowupRule(BaseModel):
    delays_minutes: list[int] = Field(default_factory=list)
    use_requested_time: bool = False
    before_slot_minutes: int | None = None


class FollowupSettings(BaseModel):
    rules: dict[CallStatus, FollowupRule] = Field(default_factory=dict)


class Company(BaseModel):
    name: str
    city: str = ""
    tagline: str = ""
    phone_for_humans: str = ""


class FAQ(BaseModel):
    topic: str
    keywords: list[str] = Field(default_factory=list)
    answer: str


class BusinessSettings(BaseModel):
    company: Company
    services: list[str] = Field(default_factory=list)
    faqs: list[FAQ] = Field(default_factory=list)
    site_visit_hours: str = ""
    qualification_questions: list[str] = Field(default_factory=list)


class AppConfig(BaseModel):
    app: AppSettings
    voice: VoiceSettings
    llm: LLMSettings
    crm: CRMSettings
    followups: FollowupSettings
    business: BusinessSettings


def _read(config_dir: Path, name: str) -> dict:
    path = config_dir / f"{name}.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_config(config_dir: Path | str | None = None) -> AppConfig:
    d = Path(config_dir or os.environ.get("VOICEOPS_CONFIG_DIR") or DEFAULT_CONFIG_DIR)
    cfg = AppConfig(
        app=AppSettings(**_read(d, "app")),
        voice=VoiceSettings(**_read(d, "voice")),
        llm=LLMSettings(**_read(d, "llm")),
        crm=CRMSettings(**_read(d, "crm")),
        followups=FollowupSettings(**_read(d, "followups")),
        business=BusinessSettings(**_read(d, "business")),
    )
    if mode := os.environ.get("VOICEOPS_MODE"):
        cfg.app.mode = mode  # type: ignore[assignment]
    if allow := os.environ.get("VOICEOPS_ALLOWLIST"):
        cfg.app.allowlist = [p.strip() for p in allow.split(",") if p.strip()]
    if adapter := os.environ.get("VOICEOPS_CRM"):
        cfg.crm.adapter = adapter  # type: ignore[assignment]
    if transport := os.environ.get("VOICEOPS_TRANSPORT"):
        cfg.voice.transport = transport  # type: ignore[assignment]
    return cfg

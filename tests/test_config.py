from pathlib import Path

from voiceops.config import load_config
from voiceops.models import CallStatus

CONFIG = Path(__file__).resolve().parent.parent / "config"


def test_load_default_config():
    cfg = load_config(CONFIG)
    assert cfg.app.mode == "poc"
    assert cfg.llm.default_model == "openai/gpt-4o-mini"
    assert cfg.voice.language == "en-IN"
    assert cfg.followups.rules[CallStatus.NO_ANSWER].delays_minutes == [240, 1440, 4320]
    assert cfg.business.company.name
    assert CallStatus.DO_NOT_CALL in cfg.app.sensitive_statuses


def test_model_override_per_agent():
    cfg = load_config(CONFIG)
    cfg.llm.agent_models["analyst"] = "openai/gpt-4.1-mini"
    assert cfg.llm.model_for("analyst") == "openai/gpt-4.1-mini"
    assert cfg.llm.model_for("caller") == "openai/gpt-4o-mini"


def test_env_overrides_mode(monkeypatch):
    monkeypatch.setenv("VOICEOPS_MODE", "production")
    assert load_config(CONFIG).app.mode == "production"

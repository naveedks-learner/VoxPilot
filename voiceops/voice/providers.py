"""Speech/LLM provider factory. To add a provider (e.g. Sarvam for Hindi), add a branch
here and set it in config/voice.yaml — nothing else changes."""
from __future__ import annotations

import os

from ..config import AppConfig


class ProviderError(Exception):
    pass


def _key(name: str) -> str:
    v = os.environ.get(name, "")
    if not v:
        raise ProviderError(f"{name} is not set")
    return v


def make_stt(cfg: AppConfig):
    v = cfg.voice
    if v.stt_provider == "deepgram":
        from pipecat.services.deepgram.stt import DeepgramSTTService
        from pipecat.transcriptions.language import Language
        return DeepgramSTTService(api_key=_key("DEEPGRAM_API_KEY"),
                                  settings=DeepgramSTTService.Settings(
                                      model=v.stt_model, language=Language(v.language)))
    raise ProviderError(f"unsupported stt_provider {v.stt_provider!r}")


def make_tts(cfg: AppConfig):
    v = cfg.voice
    if v.tts_provider == "deepgram":
        from pipecat.services.deepgram.tts import DeepgramTTSService
        return DeepgramTTSService(api_key=_key("DEEPGRAM_API_KEY"), voice=v.tts_voice)
    raise ProviderError(f"unsupported tts_provider {v.tts_provider!r}")


def make_llm(cfg: AppConfig, agent: str = "caller"):
    from pipecat.services.openai.llm import OpenAILLMService
    return OpenAILLMService(api_key=_key("OPENROUTER_API_KEY"), base_url=cfg.llm.base_url,
                            model=cfg.llm.model_for(agent))

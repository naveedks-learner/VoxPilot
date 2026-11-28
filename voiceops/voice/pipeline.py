"""Real-time voice conversation with Pipecat:

    transport.in → Deepgram STT → user aggregator (Silero VAD) → LLM (+tools)
                 → Deepgram TTS → transport.out → assistant aggregator

Uses the same system prompt, tools and CallSession as the text engine.
"""
from __future__ import annotations

import asyncio
import logging

from ..config import AppConfig
from ..conversation.prompt import build_system_prompt, opening_line
from ..conversation.tools import TOOL_SCHEMAS, CallSession
from ..models import Lead, Turn
from .providers import make_llm, make_stt, make_tts

log = logging.getLogger(__name__)
END_DELAY_S = 4.0  # let the goodbye finish playing before hanging up


def _tools_schema():
    from pipecat.adapters.schemas.function_schema import FunctionSchema
    from pipecat.adapters.schemas.tools_schema import ToolsSchema
    fns = []
    for t in TOOL_SCHEMAS:
        f = t["function"]
        fns.append(FunctionSchema(name=f["name"], description=f["description"],
                                  properties=f["parameters"]["properties"],
                                  required=f["parameters"]["required"]))
    return ToolsSchema(standard_tools=fns)


def _turns(messages) -> list[Turn]:
    out = []
    for m in messages:
        role = m.get("role") if isinstance(m, dict) else None
        content = m.get("content") if isinstance(m, dict) else None
        if role not in ("user", "assistant") or not content:
            continue
        if isinstance(content, list):
            content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
        if content.strip():
            out.append(Turn(role="lead" if role == "user" else "agent", text=content.strip()))
    return out


async def run_voice_call(transport, cfg: AppConfig, lead: Lead, session: CallSession) -> list[Turn]:
    """Run one call over `transport` until it ends; returns the transcript."""
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.frames.frames import EndFrame, TTSSpeakFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.runner import PipelineRunner
    from pipecat.pipeline.worker import PipelineParams, PipelineWorker
    from pipecat.processors.aggregators.llm_context import LLMContext
    from pipecat.processors.aggregators.llm_response_universal import (
        LLMContextAggregatorPair, LLMUserAggregatorParams)

    stt, tts, llm = make_stt(cfg), make_tts(cfg), make_llm(cfg)
    opening = opening_line(cfg, lead)
    context = LLMContext(messages=[{"role": "system", "content": build_system_prompt(cfg, lead)},
                                   {"role": "assistant", "content": opening}],
                         tools=_tools_schema())
    aggs = LLMContextAggregatorPair(
        context, user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer()))
    pipeline = Pipeline([transport.input(), stt, aggs.user(), llm, tts, transport.output(),
                         aggs.assistant()])
    task = PipelineWorker(pipeline, params=PipelineParams(enable_metrics=False))
    ending = {"scheduled": False}

    async def end_soon(delay: float) -> None:
        await asyncio.sleep(delay)
        await task.queue_frame(EndFrame())

    def schedule_end(delay: float) -> None:
        if not ending["scheduled"]:
            ending["scheduled"] = True
            asyncio.create_task(end_soon(delay))

    async def on_tool(params) -> None:
        result = session.handle_tool(params.function_name, dict(params.arguments or {}))
        await params.result_callback(result)
        if session.ended:
            schedule_end(END_DELAY_S)

    for t in TOOL_SCHEMAS:
        llm.register_function(t["function"]["name"], on_tool)

    @transport.event_handler("on_client_connected")
    async def _connected(_transport, _client):
        await task.queue_frames([TTSSpeakFrame(opening)])
        schedule_max = asyncio.create_task(end_soon(cfg.voice.max_call_seconds))
        task_refs.append(schedule_max)

    @transport.event_handler("on_client_disconnected")
    async def _disconnected(_transport, _client):
        await task.cancel()

    task_refs: list[asyncio.Task] = []
    try:
        await PipelineRunner(handle_sigint=False).run(task)
    finally:
        for t in task_refs:
            t.cancel()
    return _turns(context.get_messages())

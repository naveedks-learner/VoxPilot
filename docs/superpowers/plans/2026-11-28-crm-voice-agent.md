# CRM Outbound Voice Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A multi-agent system (orchestrated by Paperclip) that calls every new CRM lead with an AI voice agent, writes the outcome back to the CRM and runs status-based follow-ups.

**Architecture:** One Python service `voiceops` (FastAPI) holds all agent logic, written against an `Orchestrator` interface with a `LocalOrchestrator` (tests, no-Paperclip mode) and a `PaperclipOrchestrator` (REST). Live calls run in a Pipecat pipeline behind a `CallLauncher` interface (simulated text call, browser softphone, Twilio). CRMs sit behind a `CRMAdapter` interface (Mock, HubSpot).

**Tech Stack:** Python 3.11, uv, FastAPI, pydantic v2, SQLAlchemy 2 (SQLite local / Postgres cloud), httpx, PyYAML, pipecat-ai (deepgram, silero, webrtc extras), phonenumbers, pytest + pytest-asyncio + respx. Paperclip (Node, `npx paperclipai`).

**Spec:** `docs/superpowers/specs/2026-11-28-crm-voice-agent-design.md`

## Global Constraints

- Python `>=3.11`; package `voiceops/`, tests `tests/`, config `config/*.yaml`; secrets only from env vars (`OPENROUTER_API_KEY`, `DEEPGRAM_API_KEY`, `HUBSPOT_TOKEN`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`, `PAPERCLIP_API_URL`, `PAPERCLIP_COMPANY_ID`, `PAPERCLIP_API_KEYS_JSON`, `DATABASE_URL`, `PUBLIC_BASE_URL`).
- Default LLM `openai/gpt-4o-mini` via `https://openrouter.ai/api/v1`; language `en-IN`; STT `deepgram/nova-3`; TTS `deepgram/aura-2-thalia-en`.
- Statuses exactly: `NEW, CALL_QUEUED, CALLING, NO_ANSWER, BUSY, CALLBACK_REQUESTED, INTERESTED, SITE_VISIT_REQUESTED, NOT_INTERESTED, WRONG_NUMBER, DO_NOT_CALL, NEEDS_HUMAN, BLOCKED_COMPLIANCE`.
- Calling window 09:00–21:00 in `Asia/Kolkata` by default; POC mode dials only allow-listed numbers — enforced in Compliance AND again in every CallLauncher.
- Compliance contains no LLM calls. Sensitive status changes (`DO_NOT_CALL`, `NOT_INTERESTED`) need human review before the CRM write.
- All tests run offline with no API keys.

## Review Focus

1. Phone numbers in messy formats (`098450 12345`, `+91-98450-12345`, `9845012345`, `abc`) → normalised to E.164 with default region IN, or the lead is marked `WRONG_NUMBER` without dialing. Test: `test_normalize_phone_variants` (Task 2), `test_intake_invalid_phone_marks_wrong_number` (Task 6).
2. The same lead picked up twice (intake runs twice before CRM status updates, or duplicate contacts with same phone) → exactly one call task. Test: `test_intake_idempotent` (Task 6).
3. Lead outside allow-list in POC mode, even after a human approves → never dialed. Test: `test_launcher_refuses_non_allowlisted` (Task 7).
4. LLM returns malformed JSON or unknown status → outcome `NEEDS_HUMAN`, task continues, nothing junk written. Test: `test_analyst_malformed_llm_output` (Task 8).
5. Lead arrives at 22:30 IST → not blocked forever; deferred to next window opening via follow-up. Test: `test_compliance_outside_window_defers` (Task 5).

---

### Task 1: Project skeleton, config loading, domain models

**Files:** Create `pyproject.toml`, `voiceops/__init__.py`, `voiceops/config.py`, `voiceops/models.py`, `config/app.yaml`, `config/voice.yaml`, `config/llm.yaml`, `config/crm.yaml`, `config/followups.yaml`, `config/business.yaml`, `.env.example`, `tests/test_config.py`.

**Interfaces — Produces:**
- `load_config(config_dir: Path = Path("config")) -> AppConfig` with attributes `app, voice, llm, crm, followups, business` (pydantic models). `app.mode: Literal["poc","production"]`, `app.allowlist: list[str]`, `app.timezone: str`, `app.call_window: tuple[str,str]`, `app.require_call_approval: bool`, `app.monthly_budget_cents: int`, `app.max_attempts_total: int`, `app.min_gap_minutes: int`, `app.sensitive_statuses: list[CallStatus]`. `llm.model_for(agent: str) -> str`.
- `models.CallStatus(str, Enum)`; `Lead` (fields per spec §9, `phone: str|None`, `consent: bool = True`, `attempts: int = 0`, `ai_call_status: CallStatus|None`); `Turn(role: Literal["agent","lead"], text: str)`; `ToolEvent(name: str, args: dict)`; `CallRecord` (call_id, task_id, lead_ref, attempt, transport, status: Literal["completed","no_answer","busy","failed"], transcript: list[Turn], tool_events: list[ToolEvent], duration_s: float); `Analysis` (summary, outcome: CallStatus, sentiment, qualification: dict, objections: list[str], follow_up_at: datetime|None, needs_human: bool).
- Env-var override: `VOICEOPS_MODE` overrides `app.mode`.

- [ ] Write `test_load_default_config` (asserts mode == "poc", llm default model == "openai/gpt-4o-mini", voice.language == "en-IN", followups has rule for `NO_ANSWER` with delays `[240, 1440, 4320]` minutes, business.company.name non-empty) and `test_model_override_per_agent`.
- [ ] Run `uv run pytest tests/test_config.py -v` → FAIL.
- [ ] Implement; `uv sync` with deps from Tech Stack (pipecat added in Task 10).
- [ ] Run → PASS. Commit `feat: project skeleton, config and models`.

### Task 2: Phone normalisation + store

**Files:** Create `voiceops/phone.py`, `voiceops/store.py`, `tests/test_phone.py`, `tests/test_store.py`.

**Produces:**
- `normalize_phone(raw: str|None, default_region="IN") -> str|None` (E.164 or None).
- `Store(url: str)` with `init()`, `save_call(rec: CallRecord, analysis: Analysis|None=None)`, `get_call(call_id) -> CallRecord|None`, `calls_for_lead(lead_ref) -> list[CallRecord]`, `add_followup(lead_ref, due_at, reason, attempt) -> int`, `due_followups(now) -> list[Followup]`, `mark_followup(id, state)`, `pending_followup_for(lead_ref) -> Followup|None`, `add_dnc(phone, reason)`, `is_dnc(phone) -> bool`, `audit(actor, action, lead_ref, payload)`, `list_audit(limit)`, `month_cost_cents() -> int`, `add_cost(agent, cents)`, `claim_lead(lead_ref, task_id) -> bool` (False if an open task already exists; unique constraint), `release_lead(lead_ref)`, `open_task_for(lead_ref) -> str|None`. Mock CRM table `mock_leads` lives here too (used by Task 3).
- `test_normalize_phone_variants`: the four inputs in Review Focus #1 → `+919845012345` ×3 and None.
- [ ] Tests → FAIL → implement (SQLAlchemy Core tables, JSON columns) → PASS (use `sqlite:///:memory:` via StaticPool). Commit.

### Task 3: CRM adapter interface + Mock adapter

**Files:** Create `voiceops/crm/__init__.py` (`make_crm(cfg, store) -> CRMAdapter`), `voiceops/crm/base.py`, `voiceops/crm/mock.py`, `tests/test_crm_mock.py`.

**Produces:** `CRMAdapter` Protocol: `async list_new_leads(limit:int=50) -> list[Lead]` (leads whose `ai_call_status` is None or NEW), `async get_lead(id) -> Lead`, `async update_lead(id, fields: dict) -> None` (canonical names), `async add_note(id, text) -> None`, `async ensure_schema() -> list[str]`. `lead.ref` property = `f"{crm_name}:{id}"`. `MockCRM.add_lead(**fields) -> Lead`, `MockCRM.notes(id) -> list[str]`.
- [ ] Contract tests: add → list_new → update status CALL_QUEUED → not in list_new; notes stored. FAIL → implement → PASS. Commit.

### Task 4: Orchestrator interface + LocalOrchestrator + LLM client

**Files:** Create `voiceops/orchestrator/base.py`, `voiceops/orchestrator/local.py`, `voiceops/llm.py`, `tests/test_local_orchestrator.py`, `tests/fakes.py` (FakeLLM).

**Produces:**
- `Task` dataclass: `id, title, assignee: str, status: Literal["todo","in_progress","in_review","blocked","done","cancelled"], payload: dict, comments: list[Comment]`; `Comment(author, text, data: dict)`.
- `Orchestrator` Protocol: `async create_task(title, payload, assignee, author) -> str`, `async get_task(id) -> Task`, `async handoff(id, from_agent, to_agent, message, data) -> None` (merges `data` into payload, comment, reassign, status todo), `async request_review(id, from_agent, message, data)` (status in_review, assignee "human", payload["review_requested_by"]=from_agent), `async complete(id, agent, message, data)`, `async block(id, agent, reason)`, `async report_cost(agent, model, input_tokens, output_tokens, cost_cents)`.
- `LocalOrchestrator(dispatch: Callable[[str, Task], Awaitable])`: assignment to an agent name enqueues; `async run_until_idle()` drains the queue calling `dispatch(agent, task)`; `async approve(id, note)` / `reject(id, note)` (approve: payload["approved"]=True, hand back to `review_requested_by`; reject: cancelled).
- `LLMClient(cfg, api_key)`: `async chat(agent: str, messages: list[dict], tools: list[dict]|None=None, json_mode=False) -> LLMResult(content: str, tool_calls: list[dict], input_tokens, output_tokens, cost_cents: float)` via httpx to OpenRouter `/chat/completions` (with `usage: {include: true}` to get cost). `FakeLLM` in tests returns queued responses.
- [ ] Tests: handoff merges payload and dispatches next agent; review → approve returns to requester with approved flag; reject cancels. FAIL → implement → PASS. Commit.

### Task 5: Compliance rules + Follow-up rules (pure functions)

**Files:** Create `voiceops/rules.py`, `tests/test_rules.py`.

**Produces:**
- `check_compliance(lead: Lead, cfg: AppConfig, now: datetime, history: list[CallRecord], is_dnc: bool) -> ComplianceResult(ok: bool, reasons: list[str], defer_until: datetime|None)`. Order: no phone → reason `invalid_phone`; dnc/`DO_NOT_CALL` → `dnc`; `consent False` → `no_consent`; POC and phone not in allowlist → `not_allowlisted`; attempts ≥ `max_attempts_total` → `max_attempts`; last call < `min_gap_minutes` ago → defer to last+gap; outside window → defer to next window opening (ok False, defer_until set).
- `next_followup(status: CallStatus, attempt: int, now: datetime, cfg: AppConfig, requested_at: datetime|None=None) -> datetime|None` per spec §7.
- Tests include `test_compliance_outside_window_defers` (22:30 IST → defer_until next day 09:00 IST), allowlist, consent, dnc, gap; follow-ups: NO_ANSWER attempt 1/2/3 → +4h/+24h/+72h, attempt 4 → None; CALLBACK_REQUESTED uses requested_at; NOT_INTERESTED → None.
- [ ] FAIL → implement → PASS. Commit.

### Task 6: Agents — intake, compliance, crm_writer, followup, manager + registry

**Files:** Create `voiceops/agents/__init__.py` (`AGENTS: dict[str, handler]`, `async dispatch(agent, task, ctx)`), `voiceops/agents/context.py` (`AgentContext(cfg, store, crm, orch, llm, launcher, clock: Callable[[], datetime])`), `intake.py`, `compliance.py`, `crm_writer.py`, `followup.py`, `manager.py`, `tests/test_agents_flow.py`.

Each handler: `async def run(task: Task|None, ctx: AgentContext) -> None` (routine-woken agents get `task=None`).
- **intake**: for each `list_new_leads`: normalise phone (invalid → CRM `WRONG_NUMBER` + note, skip); skip if `store.claim_lead(ref, ...)` returns False (claim before creating the task, then record the task id); set CRM `CALL_QUEUED`; `create_task(title=f"Call lead: {name} ({ref})", payload={lead_ref, lead_id, phone, attempt: attempts+1}, assignee="compliance")`.
- **compliance**: `check_compliance`; defer → store followup at `defer_until` + complete task "deferred"; fail → CRM `BLOCKED_COMPLIANCE` (except dnc → keep), block task; pass → if `require_call_approval` and not payload.approved → `request_review`; else handoff → `caller`.
- **crm_writer**: reads payload["analysis"]; if outcome in sensitive and not approved → request_review; else update CRM fields (`ai_call_status`, `ai_call_summary`, `ai_last_call_at`, `ai_call_attempts`, qualification fields), add note with summary, DO_NOT_CALL → store.add_dnc; `needs_human` → create task assigned "human"; `next_followup(...)` → store.add_followup; complete; release open_task.
- **followup**: `due_followups(now)` → for each, create call task (attempt) → compliance; mark queued.
- **manager**: builds digest text from store (calls today by outcome, cost this month) and completes/creates a "Daily digest" task.
- Tests (Mock CRM, LocalOrchestrator, SimulatedLauncher from Task 7 stubbed by a fake launcher that immediately finishes with a given CallRecord): full flow new lead → done with CRM status INTERESTED and note; `test_intake_idempotent`; `test_intake_invalid_phone_marks_wrong_number`; approval-required flow pauses at in_review; DO_NOT_CALL requires review then writes dnc.
- [ ] FAIL → implement → PASS. Commit.

### Task 7: Conversation engine, caller agent, simulated launcher

**Files:** Create `voiceops/conversation/prompt.py` (`build_system_prompt(cfg, lead) -> str`), `voiceops/conversation/tools.py` (`TOOL_SCHEMAS: list[dict]`, `CallSession` with `handle_tool(name, args) -> str`, `lookup_info(topic) -> str`), `voiceops/conversation/engine.py` (`ConversationEngine(llm, cfg, lead, session)`, `async respond(lead_text: str|None) -> str` — runs LLM with tools until a text reply; `ended: bool`), `voiceops/launchers/base.py` (`CallLauncher` Protocol: `async start_call(task_id, lead_ref, phone, attempt, on_finished: Callable[[CallRecord], Awaitable]) -> str`; `guard_allowlist(cfg, phone)` raising `NotAllowed`), `voiceops/launchers/simulated.py` (`SimulatedLauncher(script: list[str]|None, lead_llm: bool)` — text-mode call), `voiceops/agents/caller.py`, `tests/test_conversation.py`.
- **caller** agent: get lead, CRM `CALLING`, `launcher.start_call(...)`; `on_finished` stores CallRecord and hands off to `analyst` with `call_id`. Launcher refusal → block task.
- System prompt: AI disclosure first line, company facts from business.yaml, max length, guardrails (spec §6.1).
- Tests: `test_launcher_refuses_non_allowlisted`; tool `mark_do_not_call` sets session flag; engine with FakeLLM producing a tool call then text; simulated call produces transcript turns in order.
- [ ] FAIL → implement → PASS. Commit.

### Task 8: Post-call analyst

**Files:** Create `voiceops/agents/analyst.py`, `tests/test_analyst.py`.
- `async analyze(call: CallRecord, lead: Lead, llm, cfg, now) -> Analysis`. Deterministic first: `no_answer`→NO_ANSWER, `busy`→BUSY, `failed`→NO_ANSWER; tool events take precedence over LLM: `mark_do_not_call`→DO_NOT_CALL, `book_site_visit`→SITE_VISIT_REQUESTED, `request_human_callback`→NEEDS_HUMAN with needs_human. Otherwise LLM json_mode with schema; invalid → NEEDS_HUMAN, summary "Automatic analysis failed; please review transcript."
- Agent handler: load call, analyze, save, report cost, handoff → `crm_writer` with `analysis` (model_dump json).
- Tests: `test_analyst_malformed_llm_output`, tool precedence, no-answer path w/o LLM call.
- [ ] FAIL → implement → PASS. Commit.

### Task 9: FastAPI app, wake endpoints, ops pages, local runner

**Files:** Create `voiceops/app.py` (`create_app(cfg, deps=None) -> FastAPI`), `voiceops/web/templates/*.html`, `voiceops/runner.py` (local scheduler loop: intake every 5 min, followup every 15 min, when `ORCHESTRATOR=local`), `tests/test_app.py`.
- Routes: `POST /agents/{name}/wake` (Paperclip HTTP adapter payload `{runId, agentId, companyId, context:{taskId, wakeReason}}` → loads task via orchestrator → dispatch in background → 202); `GET /` dashboard (recent calls, pending reviews, cost); `GET /calls/{id}` transcript; `GET/POST /mock-crm` (list/add fake leads, "dump 5 sample leads"); `POST /reviews/{task_id}/approve|reject` (local orchestrator); `GET /healthz`.
- Tests with TestClient: healthz; mock-crm dump creates leads; wake for unknown agent → 404.
- [ ] FAIL → implement → PASS. Run `uv run voiceops` locally and open `/`. Commit.

### Task 10: Pipecat voice pipeline + browser softphone

**Files:** Create `voiceops/voice/pipeline.py` (`build_pipeline(transport, cfg, engine_ctx) -> PipelineTask`), `voiceops/voice/providers.py` (`make_stt(cfg)`, `make_tts(cfg)`, `make_llm(cfg)` — factory keyed by provider name), `voiceops/launchers/browser.py` (`BrowserLauncher`: registers ringing session; `/softphone` page lists ringing calls; answer → WebRTC offer to `POST /softphone/{call_id}/offer` → SmallWebRTCTransport → pipeline; ring timeout → no_answer; decline → busy), `voiceops/web/templates/softphone.html`, `tests/test_browser_launcher.py` (ring timeout and decline paths without audio).
- Add deps `pipecat-ai[deepgram,silero,webrtc,openai]`. LLM service = Pipecat OpenAI-compatible LLM pointed at OpenRouter; register tools from `TOOL_SCHEMAS` with handlers delegating to `CallSession`; transcript captured from context aggregator at end.
- [ ] Tests FAIL → implement → PASS. Manual: with keys set, dump a lead with allow-listed phone, answer in `/softphone`, talk. Commit.

### Task 11: Paperclip integration

**Files:** Create `voiceops/orchestrator/paperclip.py` (`PaperclipOrchestrator(base_url, company_id, agent_keys: dict[str,str], human_user_id)`), `scripts/bootstrap_paperclip.py`, `tests/test_paperclip_orchestrator.py` (respx-mocked).
- Mapping: task = issue; payload = issue document key `payload` (PUT `/api/issues/{id}/documents/payload`); handoff = PATCH issue `{assigneeAgentId, status:"todo", comment}`; request_review = PATCH `{status:"in_review", assigneeUserId?, comment}` (verify field against instance; fallback: assign to Sales Ops Manager with comment "@board approval needed"); approval = human sets status back to `todo` and assigns to requesting agent in dashboard — wake handler sees `payload.review_requested_by` and status todo ⇒ sets `approved=True`; complete = PATCH status done; costs = POST cost-events.
- Bootstrap script (board, local_trusted): create company "BuildRight Sales Ops", project "Outbound Calls", agents (manager CEO, intake, compliance, caller, analyst, crm_writer, followup) with `adapterType:"http"`, `adapterConfig:{url: f"{VOICEOPS_URL}/agents/{name}/wake", timeoutSec: 30}`, budgets; API keys per agent; routines intake `*/5 * * * *`, followup `*/15 * * * *`, manager `0 19 * * *` tz Asia/Kolkata; writes `.env.paperclip`.
- [ ] Tests FAIL → implement → PASS. Manual: `npx paperclipai onboard --yes`, run bootstrap, verify agents appear and a dumped lead flows through the board. Commit.

### Task 12: HubSpot adapter

**Files:** Create `voiceops/crm/hubspot.py`, `scripts/seed_hubspot.py`, `tests/test_crm_hubspot.py` (respx).
- Contacts search API filter `ai_call_status NOT_HAS_PROPERTY` OR `EQ NEW`; property mapping from `config/crm.yaml`; `ensure_schema` creates the custom contact properties (group `ai_calling`) if missing; notes via `POST /crm/v3/objects/notes` with association to contact (type id 202); 429 → retry with backoff (3 tries) then raise `CRMError`.
- [ ] Tests FAIL → implement → PASS. Commit.

### Task 13: Twilio transport

**Files:** Create `voiceops/launchers/twilio.py`, route `POST /twilio/twiml/{call_id}`, websocket `/twilio/ws/{call_id}`, `tests/test_twilio_launcher.py`.
- Create call via Twilio REST (`Calls.json` with `Url` to TwiML returning `<Connect><Stream url=wss://.../twilio/ws/{id}>`), status callback maps `no-answer/busy/failed/completed`; Pipecat `FastAPIWebsocketTransport` + `TwilioFrameSerializer`. Allow-list guard before REST call.
- [ ] Tests (allow-list, status mapping) FAIL → implement → PASS. Commit.

### Task 14: Railway deployment + README

**Files:** Create `Dockerfile`, `railway.toml`, `deploy/paperclip/Dockerfile` (or Railway template notes), `README.md` (setup, accounts, TRAI notes, cost, runbook).
- Docker image `python:3.11-slim` + uv; start `uvicorn voiceops.app:app --host 0.0.0.0 --port $PORT`; healthcheck `/healthz`.
- [ ] `docker build` not available locally → validate by Railway build when the owner deploys. Commit.

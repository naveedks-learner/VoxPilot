# CRM Outbound Voice Agent — Design

Date: 2026-11-28 · Status: approved (user gave blanket approval)

## 1. Intent

A construction company's leads (from website, portals, ads) get dumped into its CRM. Every new lead should receive an outbound AI phone call that introduces the company, answers questions from the company's own information, qualifies the lead, and offers a site visit or a human callback. The call summary, outcome and next status are written back to the CRM, and follow-ups are scheduled according to status.

Why: (a) a learning project for the owner (multi-agent systems, Paperclip, Railway, voice AI), and (b) a possible — not yet confirmed — business requirement. Cost must stay near zero until the business case is confirmed.

The product itself is **multi-agent**: independent agents with defined roles talk to each other through a shared task board; some are fully autonomous, some stop for a human.

## 2. Goals / non-goals / anti-goals

**Goals**
- Works with *any* CRM through an adapter interface; ships with HubSpot (free CRM) and a Mock adapter.
- English first; language, voice, STT/TTS providers and LLM model are configuration, not code.
- Clear autonomous vs human-in-the-loop (HITL) boundaries, visible in the Paperclip dashboard.
- Runs fully locally for $0; deploys to Railway (Singapore) for ~$5–8/month.
- Every piece of the voice stack is swappable (Pipecat now, Vapi adapter possible later).

**Non-goals (POC)**
- Inbound calls, SMS/WhatsApp, multi-tenant SaaS, Indian-language voice, payments, a full custom UI.
- Production telephony in India (140-series number, DLT, A2P declaration) — documented, not built.

**Anti-goals (failure even if it "works")**
- Calling a real, non-consenting person during the POC. POC mode must make this impossible by construction.
- An LLM deciding whether a call is legal to make. Compliance is deterministic code.
- Silent CRM corruption: every CRM write is logged, and destructive status changes need a human.
- Costs that surprise the owner: per-agent budgets and a hard monthly cap.

## 3. Constraints

- **TRAI (India)**: AI calls are "A2P calls" under the TCCCPR Third Amendment (notified 18 Sep 2026; A2P declaration duty from ~17 Nov 2026). Promotional calls need a 140-series number, DLT registration, consent/DND checks; 3–5 complaints in 10 days can bar the number. DPDP Act applies to recordings and summaries. ⇒ POC calls only browser sessions or allow-listed test numbers.
- **Twilio**: trial can only call verified numbers; calls to India must originate from a non-Indian number. Used only for test calls to the owner's own phone.
- **Latency**: a live call needs sub-second turn-taking; Paperclip heartbeats are not real-time. ⇒ the live conversation runs in a dedicated voice runtime, not inside a heartbeat.
- **Local machine**: Windows 11, Python 3.11, Node 24, uv, no Docker, no local Postgres.

## 4. Approaches considered

| Decision | Options | Picked | Why |
|---|---|---|---|
| Orchestrator | Paperclip · custom (LangGraph) | **Paperclip** | Owner's learning goal; provides org chart, task board, routines, approvals, budgets. |
| Voice | Pipecat self-built · Vapi/Retell/Bland hosted | **Pipecat** | ~$0 on free credits, full control, more learning. Voice layer is behind an interface so a Vapi adapter can be added. |
| First CRM | Mock only · HubSpot free · Zoho | **HubSpot + Mock** | HubSpot free tier allows custom properties and private-app API tokens; Mock keeps tests offline. |
| Hosting | Railway · local only | **Local first, then Railway** | $0 while building. |

## 5. Architecture

```
                ┌───────────────────── Paperclip (Node, :3100) ─────────────────────┐
                │  Company "BuildRight Sales Ops"  · org chart · task board        │
                │  routines (cron) · approvals/review · budgets · audit trail       │
                └───────┬───────────────────────────────────────────▲──────────────┘
          HTTP adapter  │ POST /agents/{name}/wake  (runId, taskId)  │ REST API (issues,
          (wakes agent) ▼                                            │ comments, costs)
┌──────────────────────── voiceops service (Python, FastAPI, :8000) ───────────────────────┐
│ agents/      intake · compliance · caller · analyst · crm_writer · followup · manager     │
│ orchestrator/ PaperclipOrchestrator | LocalOrchestrator (in-process, for tests/no-Paperclip)│
│ voice/       Pipecat pipeline: VAD → Deepgram STT → LLM(+tools) → Deepgram Aura TTS       │
│              transports: browser WebRTC (SmallWebRTC) · Twilio Media Streams (later)      │
│ crm/         CRMAdapter: HubSpotAdapter · MockAdapter                                     │
│ llm/         OpenRouter client (OpenAI-compatible), model per agent from config           │
│ store/       SQLAlchemy: SQLite locally, Postgres on Railway                              │
│ web/         ops pages: call log, transcripts, "test call" page, mock-CRM page            │
└───────────────────────────────────────────────────────────────────────────────────────────┘
        │                         │                          │
   HubSpot API              Deepgram / OpenRouter        Twilio (later)
```

Two deployable services (`paperclip`, `voiceops`) plus a database. Locally Paperclip uses its embedded Postgres; voiceops uses SQLite.

### 5.1 How agents talk to each other
The **Paperclip task board is the message bus**. One lead-call attempt is one Paperclip issue ("Call lead: Ravi Kumar (#hubspot:123)"). Agents hand work to each other by re-assigning that issue and adding a comment containing a machine-readable JSON block plus a human-readable line. Each agent, when woken, checks out the issue (atomic), does its step, writes its result as a comment, and assigns the issue to the next agent (or to a human). This makes every conversation between agents visible and auditable in the dashboard.

The `Orchestrator` interface (`create_task`, `assign`, `comment`, `request_review`, `complete`, `report_cost`) has two implementations: `PaperclipOrchestrator` (REST API) and `LocalOrchestrator` (in-process queue + scheduler). All agent logic is written against the interface, so the whole pipeline is unit/E2E testable without Paperclip, and Paperclip can be swapped out later.

## 6. The agents

| # | Agent (Paperclip title) | Autonomy | Wakes on | Does | Hands to |
|---|---|---|---|---|---|
| 0 | **Sales Ops Manager** (CEO) | Autonomous | Daily routine; escalations | Posts a daily digest (calls, outcomes, cost); receives agent errors; root of the org tree | Human (board) |
| 1 | **Lead Intake** | Autonomous | Routine every 5 min | Polls CRM for new leads (no `ai_call_status`), normalises phone to E.164, de-duplicates, sets CRM status `CALL_QUEUED`, creates one call task per lead | Compliance Guard |
| 2 | **Compliance Guard** | Autonomous, deterministic (no LLM) | Assignment | Checks: POC allow-list, consent flag, internal DND list, calling window (09:00–21:00 lead TZ, default IST), max attempts, min gap between attempts. Fail → task `blocked` + reason. Pass → next | Human approval if `require_call_approval`, else Caller |
| 3 | **Call Approval** | **HITL** (configurable, default ON in POC) | — | Task goes to `in_review` for the human; approve → Caller, reject → cancelled | Caller |
| 4 | **Caller** | Autonomous | Assignment | Starts the call through the voice service (browser room or Twilio). Live conversation runs in the voice runtime with tools (below). On call end, attaches transcript + metadata | Post-call Analyst |
| 5 | **Post-call Analyst** | Autonomous | Assignment | LLM structured output: summary, outcome, qualification fields, sentiment, objections, proposed next status, follow-up time, `needs_human` flag | CRM Writer |
| 6 | **CRM Writer** | Autonomous for safe fields; **HITL** for sensitive status changes | Assignment | Writes summary note, qualification fields, status. Sensitive changes (`DO_NOT_CALL`, `NOT_INTERESTED`→closed/lost, any delete) go to human review first. Writes a follow-up record if needed | Follow-up Scheduler / done |
| 7 | **Follow-up Scheduler** | Autonomous | Routine every 15 min | Finds due follow-ups per rules, creates new call task (re-enters at Compliance) | Compliance Guard |
| 8 | **Human Sales Rep** | Human | Assigned by Analyst/Writer | Gets tasks when lead asked for a human, was upset, or analyst flagged `needs_human` | — |

**Knowledge** is not a heartbeat agent: answering during a live call must be instant, so it is a tool inside the voice runtime reading `config/business.yaml` (company profile, services, project types, price ranges, timelines, FAQs, site-visit slots). If the answer is not in the knowledge base the agent says a specialist will call back and flags it.

**Browser transport ("softphone")**: in POC mode the Caller does not dial a number. It creates a call session for the lead and the ops page `/softphone` shows it ringing ("Incoming call for lead Ravi Kumar — Answer / Decline"). The human tester answers in the browser and plays the lead. If not answered within `ring_timeout_s` (default 60) the outcome is `NO_ANSWER`; Decline = `BUSY`. This exercises the exact same agent and follow-up logic as a phone call.

### 6.1 Voice agent tools (live call)
- `lookup_info(topic)` → searches the business knowledge (keyword match over FAQ entries; whole file fits in the prompt for the POC).
- `record_qualification(project_type, location, budget_range, timeline, plot_size?)`
- `book_site_visit(preferred_date, preferred_time)` → stores a *requested* slot (no calendar integration in POC).
- `request_human_callback(reason)`
- `mark_do_not_call()` → when the lead asks not to be called again.
- `end_call(reason)`

Call script guardrails (system prompt): identify as an AI assistant of the company at the start (disclosure), confirm it's a good time, ≤ 6 minutes, never invent prices outside the knowledge base, never pressure, honour "don't call me" immediately.

## 7. Lead / call statuses (the `ai_call_status` CRM field)

`NEW → CALL_QUEUED → CALLING → {NO_ANSWER | BUSY | CALLBACK_REQUESTED | INTERESTED | SITE_VISIT_REQUESTED | NOT_INTERESTED | WRONG_NUMBER | DO_NOT_CALL | NEEDS_HUMAN | BLOCKED_COMPLIANCE}`

Follow-up rules (`config/followups.yaml`, defaults):

| Status | Next action | Max attempts |
|---|---|---|
| NO_ANSWER / BUSY | retry after 4h, then 24h, then 72h | 3 |
| CALLBACK_REQUESTED | call at requested time (else +24h) | 2 |
| INTERESTED | reminder call after 2 days | 2 |
| SITE_VISIT_REQUESTED | confirmation call 1 day before slot; human task to confirm | 1 |
| NOT_INTERESTED, WRONG_NUMBER, DO_NOT_CALL, NEEDS_HUMAN | none | — |

## 8. Configuration (no code changes to switch)

- `config/app.yaml` — mode (`poc`/`production`), test-number allow-list, timezone, calling window, `require_call_approval`, monthly budget cap.
- `config/voice.yaml` — `language: en-IN`, STT provider/model (`deepgram/nova-3`), TTS provider/voice (`deepgram/aura-2-*`), transport (`browser`/`twilio`), max call length.
- `config/llm.yaml` — base URL (OpenRouter), default model `openai/gpt-4o-mini`, per-agent override.
- `config/crm.yaml` — adapter (`hubspot`/`mock`), field mapping from canonical fields to CRM property names.
- `config/business.yaml` — company knowledge base.
- Secrets only via env vars (`OPENROUTER_API_KEY`, `DEEPGRAM_API_KEY`, `HUBSPOT_TOKEN`, `TWILIO_*`, `PAPERCLIP_*`).

Switching to Hindi later = change `language`, STT/TTS provider (e.g. Sarvam) via a new provider class registered in the provider factory, and business.yaml content.

## 9. CRM adapter contract

Canonical `Lead`: `id, name, phone, email, source, project_type, location, budget_range, timeline, consent, ai_call_status, attempts, last_call_at, owner`.

```
class CRMAdapter:
    list_new_leads(limit) -> list[Lead]
    get_lead(id) -> Lead
    update_lead(id, fields: dict) -> None        # canonical names, mapped by config
    add_note(id, text) -> None
    ensure_schema() -> list[str]                 # creates custom properties if missing (HubSpot)
```
HubSpot: private-app token; leads are Contacts; custom properties created by `ensure_schema` (`ai_call_status`, `ai_call_summary`, `ai_last_call_at`, `ai_call_attempts`, `project_type`, `budget_range`, `site_location`, `timeline`, `call_consent`); notes via the Notes engagement API. Mock: rows in the voiceops DB, with a page to "dump" fake leads.

## 10. Data model (voiceops DB)

- `calls` — id, task_id, lead_ref, attempt, transport, started_at, ended_at, duration_s, transcript (JSON turns), tool_events (JSON), analysis (JSON), cost_cents, status.
- `followups` — id, lead_ref, due_at, reason, attempt, state (`pending/queued/done/cancelled`).
- `dnc` — phone, reason, added_at.
- `audit` — ts, actor (agent/human), action, lead_ref, payload.
- `mock_leads` — the Mock CRM table.

The CRM stays the source of truth for lead data.

## 11. Cost control

- Every LLM call records tokens & cost (from OpenRouter usage) and reports a Paperclip cost event for the agent; Paperclip budgets enforce per-agent monthly caps.
- App-level hard cap (`config/app.yaml`) checked before each call starts.
- Expected POC cost: Deepgram covered by $200 credit; gpt-4o-mini ≈ $0.001–0.003 per call; Railway trial then ~$5–8/month.

## 12. Testing

- Unit: compliance rules, follow-up rules, phone normalisation, field mapping, analyst output parsing.
- Contract tests for adapters (Mock fully; HubSpot with recorded HTTP fixtures).
- Agent pipeline E2E with `LocalOrchestrator` + Mock CRM + **text-mode simulated call** (a scripted or LLM-played "lead" talks to the agent's conversation logic without audio) and a stubbed LLM — runs offline, free.
- Manual: browser test call page; later a Twilio call to the owner's verified phone.

## 13. Delivery milestones

1. **Core pipeline (text mode)**: config, store, Mock CRM, LocalOrchestrator, all agents, simulated call, tests.
2. **Voice**: Pipecat pipeline + browser call page + tools.
3. **Paperclip**: HTTP wake endpoints, PaperclipOrchestrator, bootstrap script that creates company/agents/routines/keys.
4. **HubSpot adapter** + `ensure_schema` + seed script for test contacts.
5. **Twilio transport** (trial, verified numbers only).
6. **Railway deployment** (Dockerfiles/railway.toml, Singapore region).

## 14. Decisions made by the builder (owner can override)

- SQLite locally / Postgres in cloud for voiceops (no Docker available locally).
- Polling CRM instead of webhooks.
- Call approval HITL default ON in POC mode, OFF option for auto-calling.
- One combined Python service (agents + voice + ops pages) to save Railway cost.
- Knowledge base is a YAML file in the prompt, no vector DB.
- HITL steps use Paperclip's issue review (`in_review` assigned to the board user) rather than custom approval types; the ops page also lists pending reviews as a fallback.

## 15. Left to the builder

Exact Paperclip payload handling and review mechanics (verify against the running instance), Pipecat version pinning, prompt wording, ops page layout.

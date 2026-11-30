# voiceops — multi-agent AI outbound calling for any CRM

A team of AI agents, orchestrated by **Paperclip**, that calls every new CRM lead with a voice agent, answers their questions from the company's own information, qualifies them, writes the outcome back to the CRM, and runs status-based follow-ups. Built for a construction business (fictional sample: *BuildRight Constructions*), English first, with everything configurable.

Design: [docs/superpowers/specs/2026-11-28-crm-voice-agent-design.md](docs/superpowers/specs/2026-11-28-crm-voice-agent-design.md) · Plan: [docs/superpowers/plans/2026-11-28-crm-voice-agent.md](docs/superpowers/plans/2026-11-28-crm-voice-agent.md)

## The agent team

| Agent | Autonomy | What it does |
|---|---|---|
| Sales Ops Manager (CEO) | autonomous | Daily digest; root of the org chart |
| Lead Intake | autonomous, every 5 min | Finds new CRM leads, validates phones, de-duplicates, opens one call task per lead |
| Compliance Guard | autonomous, **no LLM** | Consent, DND, 09:00–21:00 window, attempt limits, POC allow-list; defers or blocks |
| *Call approval* | **human** (on by default) | You approve each call before it is placed |
| Voice Caller | autonomous | Places the call; the live conversation runs in the Pipecat voice runtime |
| Post-call Analyst | autonomous | Summary, outcome, qualification, follow-up time |
| CRM Writer | autonomous; **human** for DO_NOT_CALL / NOT_INTERESTED | Writes status, summary and notes to the CRM |
| Follow-up Scheduler | autonomous, every 15 min | Re-queues leads per [config/followups.yaml](config/followups.yaml) |
| Human sales rep | human | Gets a task when a lead asks for a person or analysis is unsure |

Agents talk to each other through tasks (Paperclip issues). Each one hands the task to the next with a comment, and the data builds up in the task's `payload` document, so every conversation between agents is visible on the Paperclip board. Without Paperclip, the same agents run on a built-in local orchestrator (`ORCHESTRATOR=local`).

## Quick start (local, $0, no keys needed)

```bash
uv sync --extra voice
VOICEOPS_TRANSPORT=simulated uv run voiceops      # http://localhost:8000
```
1. **Mock CRM** → *Dump 5 sample leads*.
2. **Dashboard** → *Run Lead Intake now* → approve the calls under "Waiting for a human".
3. With `simulated`, a scripted "lead" talks to the agent in text. It needs `OPENROUTER_API_KEY` for real answers; without it, the analyst marks calls NEEDS_HUMAN.
4. Open a call to see its transcript, outcome and the agents' handoffs.

Outside 09:00–21:00 IST, calls are deferred to the next morning. That's the Compliance Guard working as intended.

## Talk to it (browser softphone, still TRAI-safe)

Copy `.env.example` to `.env` and set `OPENROUTER_API_KEY` and `DEEPGRAM_API_KEY` (Deepgram gives $200 free credit). Then:
```bash
uv run voiceops        # transport: browser (default in config/voice.yaml)
```
Approve a call on the dashboard and open **/softphone**. It rings: click *Answer*, allow the microphone, and play the lead. Use Chrome or Edge on `localhost`, because the microphone needs a secure origin.

## Paperclip (the orchestrator)

```bash
mkdir -p tools/paperclip && cd tools/paperclip && npm init -y && npm i paperclipai drizzle-orm
# Paperclip must be allowed to call a localhost URL:
PAPERCLIP_HTTP_ADAPTER_PRIVATE_ENDPOINT_ALLOWLIST=http://localhost:8000 npx paperclipai run
cd ../.. && uv run python scripts/bootstrap_paperclip.py      # creates company, 7 agents, routines
cat .env.paperclip >> .env && uv run voiceops
```
Open Paperclip at http://localhost:3100. The org chart, the issues for each call, budgets and routines all appear there. **Approvals:** each call that needs you shows an *Approve / Reject* card in its issue thread (a human-only `request_confirmation`). Approving wakes the agent again. The voiceops dashboard buttons resolve the same card (local_trusted mode).

Verified end to end on Paperclip 2026.1117.0: Intake → Compliance → approval card → Caller → Analyst → CRM Writer → follow-up scheduled.

If port 8000 is taken, run voiceops with `PORT=8010` and pass `--voiceops-url http://localhost:8010` to the bootstrap, with the same URL in the allow-list variable.

`npx paperclipai onboard` currently fails with "Cannot find package 'drizzle-orm'". Installing `drizzle-orm` alongside it, as above, works around that.

## Real CRM: HubSpot (free)

1. Create a free HubSpot account or a developer test account. Create a **service key** (Development → Keys → Service Keys; it replaced private apps on 26 Oct 2026) with scopes `crm.objects.contacts.read`, `crm.objects.contacts.write`, `crm.schemas.contacts.read` and `crm.schemas.contacts.write`. Put the key in `HUBSPOT_TOKEN`. **Use an account without real customers:** intake picks up every contact whose AI status is empty and writes to it.
2. `uv run python scripts/seed_hubspot.py --schema --leads 3` creates the AI-calling properties and fictional test contacts.
3. Set `VOICEOPS_CRM=hubspot` (or `adapter: hubspot` in [config/crm.yaml](config/crm.yaml)). Field names are mapped in `field_map`.

**Another CRM:** implement the 5 methods of [voiceops/crm/base.py](voiceops/crm/base.py) and register the adapter in [voiceops/crm/__init__.py](voiceops/crm/__init__.py).

## Real phone calls: Twilio trial (test numbers only)

- On a trial account you can only call **numbers you have verified**. The callee hears a trial message and must press a key.
- Calls to India must come from a **non-Indian** Twilio number (a US trial number works). Twilio can't give you a 140-series number.
- Set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_FROM_NUMBER`. Set `PUBLIC_BASE_URL` to a public https URL: your Railway domain, or a tunnel such as `cloudflared tunnel --url http://localhost:8000`.
- Add your own number to `allowlist` in [config/app.yaml](config/app.yaml), or to `VOICEOPS_ALLOWLIST`, then set `VOICEOPS_TRANSPORT=twilio`. In POC mode, **numbers that aren't on the allow-list are never dialled**. Both the Compliance Guard and the launcher enforce this.

## TRAI / legal notes (India). Not legal advice.

- AI calls are **A2P calls** under the TCCCPR Third Amendment (notified 18 Sep 2026). Production needs a registered entity, DLT registration, a **140-series** number for promotional calls (1600/1601 for service calls in eligible sectors), consent and DND checks, and an **advance A2P declaration** to your telecom operator. Undeclared A2P calls are treated as spam. 3–5 complaints in 10 days can get the number barred.
- For production, use an Indian provider that offers 140-series numbers with DLT (Exotel, Vobiz, Plivo India). You'd add a launcher next to [voiceops/launchers/twilio.py](voiceops/launchers/twilio.py).
- The DPDP Act covers call recordings and summaries. Keep consent records and tell callers the call is with an AI. The agent's opening line does this.

## Configuration

| File | What |
|---|---|
| [config/app.yaml](config/app.yaml) | mode (`poc`/`production`), allow-list, timezone, call window, approval on/off, monthly LLM budget cap |
| [config/voice.yaml](config/voice.yaml) | language (`en-IN`), STT/TTS provider, model and voice, transport, call limits |
| [config/llm.yaml](config/llm.yaml) | OpenRouter base URL, default model `openai/gpt-4o-mini`, per-agent overrides |
| [config/crm.yaml](config/crm.yaml) | adapter and field mapping |
| [config/followups.yaml](config/followups.yaml) | retry and follow-up rules per status |
| [config/business.yaml](config/business.yaml) | the company's knowledge: services, prices, FAQs, qualification questions |

To change the language later, set `language` in `voice.yaml`. For Indian languages, add the provider to [voiceops/voice/providers.py](voiceops/voice/providers.py) (e.g. Sarvam) and translate `business.yaml`.

## Deploy to Railway (Singapore region)

1. Push this repo to GitHub and create a Railway project from it in the **Singapore** region. [railway.toml](railway.toml) and the [Dockerfile](Dockerfile) build the `voiceops` service.
2. Add Postgres: Railway's, or Neon's free tier to save about $1.50/month. Set `DATABASE_URL`.
3. Set the variables from `.env.example`. `PUBLIC_BASE_URL` is the Railway domain. **`VOICEOPS_PASSWORD` is required:** without it, a hosted app serves only `/healthz`, which also reports `database` and `crm_ready`.
4. **Paperclip on Railway (optional):** deploy it as a second service from the `paperclipai/paperclip` GitHub repo (its Dockerfile) in `authenticated` + `public` mode, using the same Postgres. Set `PAPERCLIP_HTTP_ADAPTER_PRIVATE_ENDPOINT_ALLOWLIST=http://voiceops.railway.internal:8000`, run the bootstrap with `--voiceops-url` set to that internal URL, and set `PAPERCLIP_API_URL` on voiceops. Paperclip's image is large (it bundles agent CLIs). If its memory pushes you past the Hobby plan's $5, run voiceops alone with `ORCHESTRATOR=local`: same agents, roughly $3–5/month.

## Costs (POC)

Deepgram is covered by the $200 credit. gpt-4o-mini costs about $0.001–0.003 per call. Railway: trial $5 credit, then Hobby at $5/month including $5 of usage. Paperclip's budgets and the `monthly_budget_cents` cap stop LLM spend.

## Tests

```bash
uv run pytest            # 126 offline tests, no keys or network needed
```

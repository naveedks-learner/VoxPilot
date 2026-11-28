# voiceops: working agreement

Multi-agent AI outbound calling for construction CRMs. See README.md and
docs/superpowers/specs/2026-11-28-crm-voice-agent-design.md.

## Dev team (Claude Code subagents in .claude/agents/)
The user is the CEO. Usage is a shared Claude Pro quota, so call roles sparingly:
- **developer** (Sonnet): the default for any approved code change.
- **cto** (Sonnet): only for a new feature request, to produce a small plan. Wait for the
  CEO's approval before running the plan.
- **architect** (Sonnet): only for steps the CTO tagged architect (big changes).
- **tester** (Haiku): only before a release or when asked.
- **marketing** (Haiku): only when asked (call script, FAQs, pitch).
Never chain roles automatically. Small fixes go straight to developer, or are done inline.

## Rules
- `uv run pytest -q` stays green; commit, never push without asking.
- Secrets only via env vars; never read `.env*`.
- Compliance logic stays deterministic (no LLM). POC mode dials real phones only if allow-listed.
- The Paperclip phase is archived in backup/ (tag `paperclip-snapshot`).

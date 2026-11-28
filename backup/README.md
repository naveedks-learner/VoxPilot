# Paperclip backup (2026-11-28)

Everything built with Paperclip during the learning phase is kept here. Nothing was deleted.

| Path | What | In git? |
|---|---|---|
| `paperclip/calling-team/` | Portable export of **BuildRight Sales Ops**: 7 HTTP agents (org chart), the project, routines, and all call tasks with their agent-to-agent handoff comments. `images/org-chart.png` is the org chart. | ✅ Yes. No secrets: Paperclip never exports keys. |
| `paperclip/dev-team/` | Portable export of **BuildRight Dev Team**: CTO, Architect, Developer, Tester and Marketing Head (Claude Code agents) with their role instructions. | ✅ Yes |
| `paperclip-instance/` | Full copy of the local Paperclip instance (embedded Postgres, config, secrets), plus `env.paperclip` with the calling team's agent API keys. | ❌ No (git-ignored, local only) |

Code that stays in the main repo and still works:
- [voiceops/orchestrator/paperclip.py](../voiceops/orchestrator/paperclip.py): Paperclip orchestrator, selected with `ORCHESTRATOR=paperclip`.
- [scripts/bootstrap_paperclip.py](../scripts/bootstrap_paperclip.py) and [scripts/bootstrap_dev_team.py](../scripts/bootstrap_dev_team.py): recreate both companies.
- [deploy/claude-agents/settings.json](../deploy/claude-agents/settings.json): the dev agents' permission allow-list.
- Git tag `paperclip-snapshot` marks the repo state at the end of the Paperclip phase.

## Restore

- **Portable import** (any machine, new IDs):
  `npx paperclipai company import ./backup/paperclip/calling-team`. Then recreate agent API keys, or re-run `scripts/bootstrap_paperclip.py` instead.
- **Exact local restore:** stop Paperclip and copy `paperclip-instance/` back to `%USERPROFILE%\.paperclip\instances\default`.

## Why it was parked

The calling team ran end to end on Paperclip 2026.1117.0. The dev team could not start on Windows: Paperclip's agent verification probe launches Claude Code with `SYSTEMROOT`/`WINDIR`/`COMSPEC` stripped, so `claude.exe` exits 1 and every `claude_local` agent stays paused. Running Paperclip under WSL or Linux should avoid this. The dev roles now live as Claude Code subagents in `.claude/agents/`.

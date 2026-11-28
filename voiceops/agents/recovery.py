"""Startup recovery for the in-memory LocalOrchestrator.

Local tasks live in memory, but lead claims live in the database. After a restart,
claimed leads would be stuck forever, so we put them back to NEW for Lead Intake.
(With Paperclip, tasks are durable and this is not needed.)
"""
from __future__ import annotations

import logging

from sqlalchemy import select

from ..crm.base import CRMError
from ..models import CallStatus
from ..store import open_tasks
from .context import AgentContext, lead_id_from_ref

log = logging.getLogger(__name__)


async def recover_local(ctx: AgentContext) -> int:
    with ctx.store.engine.connect() as c:
        refs = [r[0] for r in c.execute(select(open_tasks.c.lead_ref)).all()]
    n = 0
    for ref in refs:
        if not ref.startswith(("phone:", "call:")):
            try:
                await ctx.crm.update_lead(lead_id_from_ref(ref), {"ai_call_status": CallStatus.NEW})
                n += 1
            except CRMError:
                log.warning("could not reset %s during recovery", ref)
        ctx.store.release_lead(ref)
    if n:
        ctx.store.audit("system", "recovered_after_restart", None, {"leads": n})
    return n

from voiceops.agents import dispatch
from voiceops.models import CallStatus

INTERESTED = {"summary": "Wants a 30x40 villa in Whitefield, budget 80L, start in March.",
              "outcome": "INTERESTED", "sentiment": "positive",
              "qualification": {"project_type": "villa", "location": "Whitefield",
                                "budget_range": "80L", "timeline": "March"},
              "objections": [], "follow_up_at": None, "needs_human": False}


async def run(ctx, agent="intake"):
    await dispatch(agent, None, ctx)
    await ctx.orch.run_until_idle()


async def test_full_flow_interested(env):
    lead = env.crm.add_lead(name="Ravi Kumar", phone="98450 12345")
    env.llm.push(INTERESTED)
    await run(env)
    got = await env.crm.get_lead(lead.id)
    assert got.ai_call_status == CallStatus.INTERESTED
    assert got.attempts == 1 and got.project_type == "villa"
    assert "Whitefield" in env.crm.notes(lead.id)[-1]
    assert env.launcher.started[0]["phone"] == "+919845012345"
    (task,) = env.orch.tasks.values()
    assert task.status == "done"
    authors = [c.author for c in task.comments]
    assert authors == ["intake", "compliance", "caller", "analyst", "crm_writer"]
    fu = env.store.pending_followup_for(lead.ref)
    assert fu and fu.attempt == 2 and fu.reason == "INTERESTED"
    assert env.store.open_task_for(lead.ref) is None
    assert env.store.month_cost_cents() > 0


async def test_intake_idempotent(env):
    env.crm.add_lead(name="Ravi", phone="9845012345")
    env.crm.add_lead(name="Ravi duplicate", phone="+91 98450 12345")

    async def noop(*a, **k):  # CRM write lost: lead still looks NEW on the next poll
        return None
    real_update = env.crm.update_lead
    env.crm.update_lead = noop
    await dispatch("intake", None, env)
    await dispatch("intake", None, env)
    env.crm.update_lead = real_update
    assert len(env.orch.tasks) == 1


async def test_duplicate_phone_flagged_for_human(env):
    env.crm.add_lead(name="Ravi", phone="9845012345")
    dup = env.crm.add_lead(name="Ravi again", phone="+91 98450 12345")
    await dispatch("intake", None, env)
    assert len(env.orch.tasks) == 1
    got = await env.crm.get_lead(dup.id)
    assert got.ai_call_status == CallStatus.NEEDS_HUMAN
    assert "Duplicate" in env.crm.notes(dup.id)[-1]


async def test_intake_invalid_phone_marks_wrong_number(env):
    lead = env.crm.add_lead(name="Bad", phone="abc")
    await run(env)
    assert (await env.crm.get_lead(lead.id)).ai_call_status == CallStatus.WRONG_NUMBER
    assert env.orch.tasks == {} and env.launcher.started == []


async def test_call_approval_pauses_then_proceeds(env):
    env.cfg.app.require_call_approval = True
    env.crm.add_lead(name="Ravi", phone="9845012345")
    env.llm.push(INTERESTED)
    await run(env)
    (review,) = await env.orch.pending_reviews()
    assert env.launcher.started == []
    await env.orch.approve(review.id, "go")
    await env.orch.run_until_idle()
    assert len(env.launcher.started) == 1


async def test_call_rejected_by_human(env):
    env.cfg.app.require_call_approval = True
    lead = env.crm.add_lead(name="Ravi", phone="9845012345")
    await run(env)
    (review,) = await env.orch.pending_reviews()
    await env.orch.reject(review.id, "not now")
    await env.orch.run_until_idle()
    assert env.launcher.started == []
    assert (await env.crm.get_lead(lead.id)).ai_call_status == CallStatus.NEEDS_HUMAN
    assert env.store.open_task_for(lead.ref) is None


async def test_do_not_call_needs_review_then_writes_dnc(env):
    lead = env.crm.add_lead(name="Ravi", phone="9845012345")
    env.launcher.script.append({"tools": [{"name": "mark_do_not_call", "args": {}}]})
    env.llm.push({**INTERESTED, "summary": "Asked not to be called again.",
                  "outcome": "NOT_INTERESTED"})
    await run(env)
    (review,) = await env.orch.pending_reviews()
    assert review.payload["review_requested_by"] == "crm_writer"
    assert not env.store.is_dnc("+919845012345")
    await env.orch.approve(review.id)
    await env.orch.run_until_idle()
    assert env.store.is_dnc("+919845012345")
    assert (await env.crm.get_lead(lead.id)).ai_call_status == CallStatus.DO_NOT_CALL


async def test_no_answer_schedules_retry_and_followup_requeues(env):
    lead = env.crm.add_lead(name="Ravi", phone="9845012345")
    env.launcher.script.append({"status": "no_answer", "transcript": []})
    await run(env)
    assert (await env.crm.get_lead(lead.id)).ai_call_status == CallStatus.NO_ANSWER
    fu = env.store.pending_followup_for(lead.ref)
    assert fu.attempt == 2
    assert env.llm.calls == []  # no LLM needed for no-answer

    env.clock.advance(hours=4, minutes=1)
    env.llm.push(INTERESTED)
    await run(env, "followup")
    assert len(env.launcher.started) == 2 and env.launcher.started[1]["attempt"] == 2
    assert (await env.crm.get_lead(lead.id)).attempts == 2


async def test_outside_window_defers(env):
    lead = env.crm.add_lead(name="Ravi", phone="9845012345")
    env.clock.advance(hours=11, minutes=30)  # 22:30 IST
    await run(env)
    assert env.launcher.started == []
    fu = env.store.pending_followup_for(lead.ref)
    assert fu is not None and fu.attempt == 1
    assert env.store.open_task_for(lead.ref) is None


async def test_needs_human_creates_human_task(env):
    env.crm.add_lead(name="Ravi", phone="9845012345")
    env.launcher.script.append({"tools": [{"name": "request_human_callback",
                                           "args": {"reason": "wants to talk to engineer"}}]})
    env.llm.push(INTERESTED)
    await run(env)
    human = [t for t in env.orch.tasks.values() if t.assignee == "human"]
    assert len(human) == 1 and "Ravi" in human[0].title


async def test_budget_cap_blocks_call(env):
    env.cfg.app.monthly_budget_cents = 1
    env.store.add_cost("analyst", 5.0, env.clock())
    env.crm.add_lead(name="Ravi", phone="9845012345")
    await run(env)
    assert env.launcher.started == []
    (task,) = env.orch.tasks.values()
    assert task.status == "blocked"


async def test_manager_digest(env):
    env.crm.add_lead(name="Ravi", phone="9845012345")
    env.llm.push(INTERESTED)
    await run(env)
    await run(env, "manager")
    digest = [t for t in env.orch.tasks.values() if t.title.startswith("Daily digest")]
    assert digest and "INTERESTED: 1" in digest[0].comments[-1].text


async def test_budget_cap_schedules_retry_tomorrow(env):
    env.cfg.app.monthly_budget_cents = 1
    env.store.add_cost("analyst", 5.0, env.clock())
    lead = env.crm.add_lead(name="Ravi", phone="9845012345")
    await run(env)
    fu = env.store.pending_followup_for(lead.ref)
    assert fu is not None and fu.reason == "deferred:budget"
    assert env.store.open_task_for(lead.ref) is None


async def test_agent_crash_releases_lead(env):
    lead = env.crm.add_lead(name="Ravi", phone="9845012345")

    async def boom(*a, **k):
        raise RuntimeError("launcher exploded")
    env.launcher.start_call = boom
    await run(env)
    (task,) = env.orch.tasks.values()
    assert task.status == "blocked"
    assert env.store.open_task_for(lead.ref) is None
    assert (await env.crm.get_lead(lead.id)).ai_call_status == CallStatus.NEEDS_HUMAN


async def test_recover_after_restart_requeues_claimed_leads(env):
    from voiceops.agents.recovery import recover_local
    env.cfg.app.require_call_approval = True
    lead = env.crm.add_lead(name="Ravi", phone="9845012345")
    await run(env)  # now waiting for approval, claimed, status CALL_QUEUED
    assert env.store.open_task_for(lead.ref)
    n = await recover_local(env)  # simulate restart: in-memory tasks gone
    assert n == 1 and env.store.open_task_for(lead.ref) is None
    assert (await env.crm.get_lead(lead.id)).ai_call_status == CallStatus.NEW


async def test_call_finishing_after_run_requests_new_wake(env):
    """Paperclip: a call that ends after the caller's run closed must not write directly;
    the caller is re-woken and hands off from the stored call record."""
    lead = env.crm.add_lead(name="Ravi", phone="9845012345")
    env.llm.push(INTERESTED)
    wakes = []
    env.orch.has_run = lambda agent: False

    async def wake(agent, task_id, reason):
        wakes.append((agent, task_id, reason))
    env.orch.wake = wake
    await run(env)
    (task,) = env.orch.tasks.values()
    assert wakes == [("caller", task.id, "call_finished")]
    assert task.assignee == "caller"  # not yet handed off

    env.orch.has_run = lambda agent: True
    task.status = "todo"
    await dispatch("caller", task, env)
    await env.orch.run_until_idle()
    assert (await env.crm.get_lead(lead.id)).ai_call_status == CallStatus.INTERESTED
    assert len(env.launcher.started) == 1  # no second call placed


async def test_duplicate_caller_wake_places_one_call(env):
    env.cfg.app.require_call_approval = False
    env.crm.add_lead(name="Ravi", phone="9845012345")
    started = []

    async def slow_start(task_id, lead, phone, attempt, on_finished):
        started.append(task_id)  # never finishes (ringing)
        return "c1"
    env.launcher.start_call = slow_start
    await run(env)
    (task,) = env.orch.tasks.values()
    task.status = "todo"
    await dispatch("caller", task, env)  # Paperclip woke the caller a second time
    assert len(started) == 1

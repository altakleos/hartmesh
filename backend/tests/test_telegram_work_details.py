"""Complete detail facts retain current owner and request authority."""

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.authority import AuthorityUnavailable
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow
from deerflow.persistence.agent_instances.work import AgentWorkRow


def reader(e):
    from app.telegram_bots.work_details import WorkDetailsReader

    return WorkDetailsReader(work=e.human.work, authority=e.live.authority, links=e.db.links)


@pytest.mark.asyncio
async def test_detail_contains_complete_current_work_question_and_capabilities(work_pages):
    e = work_pages
    source = await reader(e).detail(e.link, e.work["id"])
    assert source.record["objective"] == e.work["objective"]
    assert source.record["success_criteria"] == e.work["success_criteria"]
    assert source.request["id"] == e.request["id"] and source.request["can_answer"]
    assert source.permissions == "in-hand/owner" and "agents:read" in source.held
    assert not source.lifecycle_pending
    assert len(source.signature) == 64


@pytest.mark.asyncio
@pytest.mark.parametrize("withdraw", ["inspect", "assignment", "request", "definition"])
async def test_final_detail_facts_reject_mutation_at_actual_provider_wait(work_pages, monkeypatch, withdraw):
    from app.gateway import authz
    from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow

    e = work_pages
    host = reader(e)
    real = authz.resolve_route_permissions
    changed, calls = [], []

    async def revoke(*args, **kwargs):
        held = await real(*args, **kwargs)
        calls.append(True)
        if "prepared_provider" in kwargs and len(calls) == 2 and not changed:
            changed.append(True)
            async with e.db.sessions.begin() as writer:
                if withdraw == "inspect":
                    await e.db.hold(writer, e.instance.id, e.actor.subject_id, None)
                elif withdraw == "assignment":
                    (await writer.get(AgentWorkRow, e.work["id"])).objective = "Changed while provider awaited"
                elif withdraw == "definition":
                    from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow

                    row = await writer.get(AgentDefinitionRevisionRow, e.instance.definition_revision)
                    row.config = {**row.config, "work_policy": {"enabled": False}}
                else:
                    (await writer.get(HumanInputRequestRow, e.request["id"])).question = "Changed while provider awaited"
        return held

    monkeypatch.setattr(authz, "resolve_route_permissions", revoke)
    with pytest.raises((AuthorityUnavailable, AgentDenied)):
        await host.detail(e.link, e.work["id"])
    assert changed


@pytest.mark.asyncio
async def test_detail_reads_an_attempt_in_the_assignments_conversation_which_nobody_is_in(work_pages):
    from test_telegram_activation import seeded_attempt

    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow
    from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow

    e = work_pages
    attempt, _captured, _manager = await seeded_attempt(e)
    conversation = await e.http_app.state.agent_conversations.assignment(actor=e.actor, instance_id=e.instance.id, work_id=e.work["id"])
    async with e.db.sessions.begin() as writer:
        row = await writer.get(AgentWorkAttemptRow, attempt if isinstance(attempt, str) else attempt.id)
        row.thread_id = conversation["thread_id"]
    source = await reader(e).detail(e.link, row.work_id)
    assert source.record["attempt"]["thread_id"] == conversation["thread_id"]
    async with e.db.sessions() as session:
        assert await session.scalar(select(AgentConversationParticipantRow)) is None


@pytest.mark.asyncio
async def test_a_question_waits_for_whoever_reads_the_task_whoever_it_names(work_pages):
    from _telegram_repository_test_support import given_by_somebody_gone
    from sqlalchemy import update

    from app.gateway.auth.models import User
    from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow

    e = work_pages
    person = await e.live.users.create_user(User(email="detail-recipient@example.com", display_name="Casey"))
    before = await reader(e).detail(e.link, e.work["id"])
    assert before.request["can_answer"] and before.request["can_decide"]
    async with e.db.sessions.begin() as writer:
        writer.add(AgentInstanceGrantRow(instance_id=e.instance.id, user_id=str(person.id)))
        (await writer.get(HumanInputRequestRow, e.request["id"])).recipient_id = str(person.id)
    assert await reader(e).detail(e.link, e.work["id"]) == before
    async with e.db.sessions.begin() as writer:
        (await writer.get(HumanInputRequestRow, e.request["id"])).recipient_id = None
    assert await reader(e).detail(e.link, e.work["id"]) == before
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.instance.id, e.actor.subject_id, "shared", next_owner=str(person.id))
    # They gave the task and keep it, without the synth.
    kept = await reader(e).detail(e.link, e.work["id"])
    assert kept.permissions == "in-hand/shared" and kept.request["can_answer"] and kept.request["can_decide"]
    async with e.db.sessions.begin() as writer:
        await given_by_somebody_gone(writer, e.instance.id)
    others = await reader(e).detail(e.link, e.work["id"])
    assert others.permissions == "reads/shared" and others.request["can_answer"] and others.recipient == "Casey"
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(AgentWorkRow).values(open_to_everyone=False))
    with pytest.raises(AgentDenied):
        await reader(e).detail(e.link, e.work["id"])


@pytest.mark.asyncio
async def test_prepared_detail_borrows_the_writer_and_refuses_source_drift(work_pages):
    from sqlalchemy import event

    e = work_pages
    host = reader(e)
    source = await host.detail(e.link, e.work["id"])
    check = await host.prepare_detail(e.link, source)
    active, maximum = [0], [0]

    def checkout(*args):
        active[0] += 1
        maximum[0] = max(maximum[0], active[0])

    def checkin(*args):
        active[0] -= 1

    engine = e.db.engine.sync_engine
    event.listen(engine, "checkout", checkout)
    event.listen(engine, "checkin", checkin)
    try:
        async with e.db.sessions.begin() as writer:
            await check(session=writer)
            (await writer.get(AgentWorkRow, e.work["id"])).objective = "A later assignment"
            await writer.flush()
            with pytest.raises(AuthorityUnavailable):
                await check(session=writer)
        assert maximum[0] == 1 and active[0] == 0
    finally:
        event.remove(engine, "checkout", checkout)
        event.remove(engine, "checkin", checkin)

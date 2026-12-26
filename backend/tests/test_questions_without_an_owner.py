"""A synth that nobody owns has nobody who stands in for whoever gave its tasks: no list says otherwise."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from _telegram_repository_test_support import db as db
from test_work_attention_pages import work_pages as work_pages

from deerflow.agent_instances import task_access
from deerflow.agent_instances.attention import Attention
from deerflow.agent_instances.contract import NotGiver
from deerflow.agent_instances.human_input_contract import RequestCommand
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
NOW = datetime(2025, 1, 1, tzinfo=UTC)


async def scene(e, gave, owned):
    """An open task whose question waits, and somebody who only uses the synth."""
    reader = PrincipalRef("human", str(uuid4()))
    async with e.db.sessions.begin() as writer:
        writer.add(UserRow(id=reader.subject_id, email="casey@example.com", password_hash="x", system_role="user"))
        (await writer.get(AgentInstanceRow, e.instance.id)).sharing = "shared"
        await writer.flush()
        await e.db.hold(writer, e.instance.id, reader.subject_id, "shared")
        work = await writer.get(AgentWorkRow, e.work["id"])
        work.open_to_everyone = True
        if gave == "reader":
            work.creator_id = reader.subject_id
        elif gave == "account off":
            writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=e.actor.subject_id, disabled_at=NOW))
        elif gave == "account deleted":
            (await writer.get(UserRow, e.actor.subject_id)).released_at = NOW
        elif gave == "a set time":
            task_id, time_id = uuid4().hex, uuid4().hex
            values = {"thread_id": None, "context_mode": "agent_work", "title": "Report", "prompt": "Write", "schedule_type": "cron", "schedule_spec": {}, "timezone": "UTC", "status": "enabled"}
            writer.add(ScheduledTaskRow(id=task_id, user_id=e.actor.subject_id, **values))
            await writer.flush()
            writer.add(ScheduledTaskDetailsRow(task_id=task_id, instance_id=e.instance.id, own_name=False, sources=[], given_at=NOW, results_from=NOW, open_to_everyone=True))
            writer.add(ScheduledTaskRunRow(id=time_id, task_id=task_id, thread_id="", scheduled_for=NOW, trigger="schedule", status="success"))
            await writer.flush()
            writer.add(ScheduledTaskPieceRow(occurrence_id=time_id, task_id=task_id, work_id=e.work["id"], repeats=True, due_at=NOW, starts=0, skipped=0))
        if not owned:
            await e.db.hold(writer, e.instance.id, e.actor.subject_id, None)
    return reader


@pytest.mark.parametrize("owned", [True, False], ids=["owned", "nobody's"])
@pytest.mark.parametrize("gave", ["reader", "owner", "account off", "account deleted", "a set time"])
async def test_only_whoever_has_the_task_is_told_that_it_is_theirs_to_decide(work_pages, gave, owned):
    e = work_pages
    reader = await scene(e, gave, owned)
    theirs = gave == "reader"
    async with e.db.sessions() as session:
        whose = (await task_access.whose(session, [e.work["id"]], reader.subject_id))[e.work["id"]]
        assert await task_access.held_by(session, [e.work["id"]], reader.subject_id) == ({e.work["id"]} if theirs else set())
    assert whose["mine"] == ("giver" if theirs else None)
    (entry,) = (await Attention(e.human.work).page(actor=reader))["entries"]
    alone = await e.human.get(actor=reader, request_id=e.request["id"])
    for shown in (entry["request"], alone):
        # A question for information is everybody's who reads the task, and to withdraw it is not.
        assert (shown["can_answer"], shown["can_decide"], shown["can_recover_management"], shown["mine"]) == (True, theirs, theirs, "giver" if theirs else None)
    if not theirs:
        withdraw = RequestCommand(operation_id=uuid4().hex, action="withdraw", note="Not needed", expected_revision=1, expected_request_revision=1)
        with pytest.raises(NotGiver):
            await e.human.command(actor=reader, request_id=e.request["id"], request=withdraw)

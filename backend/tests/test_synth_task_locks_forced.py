"""A synth's tasks are locked before what stands beside them, forced on PostgreSQL.

A deletion touches tasks of other people's synths too, where these name the
person. Whoever gives such a synth away at that moment holds the same rows.
"""

import asyncio
from datetime import UTC, datetime
from itertools import count
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import operation
from sqlalchemy import update
from sqlalchemy.exc import DBAPIError
from test_account_lock_forced import _in_order, _Path, _TakenBack, _waits_or_ends
from test_account_lock_forced import account_storage as account_storage
from test_account_lock_forced import seated_accounts as seated_accounts
from test_account_lock_forced import world as world

from deerflow.agent_instances import company
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.scheduled_task_details.model import NewTaskDetails, ScheduledTaskActRow, ScheduledTaskDetailsRow
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE, ScheduledTaskRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def tasks(world, account_storage):  # noqa: F811 (shared fixture)
    """The person who leaves has a shared synth and is named by the tasks of a colleague's."""
    app, repo, sf, _files, _catalog, _ = account_storage
    agents, leaver = app.state.agent_instances, world.shared.owner_id
    colleague, deputy = [str((await repo.get_user_by_email(f"{name}@example.com")).id) for name in ("colleague", "deputy")]
    theirs = await agents.create(actor=PrincipalRef("human", colleague), creation_id=operation(), name="Planner", sharing="shared", brief="Plan.", settings={"skills": []})
    given, times = ScheduledTaskRepository(sf), ScheduledTaskRunRepository(sf)
    # Ids and names alternate: whoever goes through the names meets the rows in another order than by their ids.
    for number, synth, owner, by in ((1, theirs, colleague, colleague), (2, world.shared, leaver, leaver), (3, theirs, colleague, leaver), (4, world.shared, leaver, colleague)):
        name = f"task-{number}"
        await given.create(
            task_id=name,
            user_id=owner,
            thread_id=None,
            context_mode=SYNTH_CONTEXT_MODE,
            assistant_id=None,
            title=name,
            prompt="Write the report",
            schedule_type="cron",
            schedule_spec={"cron": "0 9 * * 1"},
            timezone="UTC",
            next_run_at=datetime(2030, 1, 1, tzinfo=UTC),
            details=NewTaskDetails(given_by=by, instance_id=synth.id, own_name=False),
        )
        await times.create(run_record_id="time-" + name, task_id=name, thread_id="piece-" + name, scheduled_for=datetime(2030, 1, 1, tzinfo=UTC), trigger="manual", status="queued")
    async with sf.begin() as session:
        await session.execute(update(ScheduledTaskDetailsRow).where(ScheduledTaskDetailsRow.task_id == "task-1").values(previous_owner=leaver))
        session.add(ScheduledTaskActRow(instance_id=theirs.id, operation_id="1", task_id="task-1", actor_id=colleague, action="resume", request={}, result={"previous": leaver}))

    async def as_before():
        """The deletion is taken back; the synth that was given away comes back here."""
        async with sf.begin() as session:
            await session.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == theirs.id).values(owner_id=colleague, previous_owner_id=None))
            await session.execute(update(ScheduledTaskRow).where(ScheduledTaskRow.id.in_(("task-1", "task-3"))).values(user_id=colleague, status="enabled"))
            await session.execute(update(ScheduledTaskDetailsRow).where(ScheduledTaskDetailsRow.task_id == "task-1").values(previous_owner=leaver))
            await session.execute(update(ScheduledTaskDetailsRow).where(ScheduledTaskDetailsRow.task_id == "task-3").values(given_by=leaver, previous_owner=None))

    async def give_away():
        assert await company.give_owner(agents, PrincipalRef("human", deputy), instance_id=theirs.id, owner_id=deputy, operation_id=operation()) is None

    return SimpleNamespace(world=world, as_before=as_before, paths={**world.paths, "give a synth away": give_away, "delete a synth": lambda: agents.host_delete(world.shared.id, host_id="fixture-host")})


@pytest.mark.parametrize("one", ["delete, taken back", "give a synth away"])
async def test_a_deletion_and_a_new_owner_stopped_after_every_lock_both_finish(tasks, one):
    (other,) = {"delete, taken back", "give a synth away"} - {one}
    await tasks.world.turn_off()
    for stop in count(1):  # Ends once the path is through before its next stop.
        await tasks.as_before()
        first, second = _Path(one, tasks.paths[one], stop), _Path(other, tasks.paths[other])
        running = [asyncio.create_task(first.run())]
        try:
            await asyncio.wait_for(first.stopped.wait(), 20)
            running.append(asyncio.create_task(second.run()))
            if not running[0].done():
                await _waits_or_ends(tasks.world, running[1:], 1)
        finally:
            first.go_on.set()
            outcomes = await asyncio.wait_for(asyncio.gather(*running, return_exceptions=True), 30)
        assert [outcome for outcome in outcomes if isinstance(outcome, DBAPIError)] == [], (stop, first.locks, second.locks)
        assert sorted(type(outcome) for outcome in outcomes if outcome is not None) == [_TakenBack], outcomes
        if len(first.locks) < stop:
            assert {"schedules", "beside schedules"} <= {*first.locks} & {*second.locks}
            _in_order(first)
            _in_order(second)
            return


@pytest.mark.parametrize("path", ["turn off", "turn on", "delete, taken back", "delete the account", "give a synth away", "delete a synth"])
async def test_whoever_changes_a_synth_locks_its_tasks_in_the_order_of_everybody(tasks, path):
    if path != "turn off":
        await tasks.world.turn_off()
    alone = _Path(path, tasks.paths[path])
    outcome = await alone.run()
    assert not isinstance(outcome, Exception) or isinstance(outcome, _TakenBack), repr(outcome)
    assert "schedules" in alone.locks
    _in_order(alone)

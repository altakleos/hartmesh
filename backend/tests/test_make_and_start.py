"""One request makes an assignment and starts it: never two of either, and never one that is left without a word."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from fastapi import HTTPException
from sqlalchemy import delete, select
from test_agent_instances import instances as instances
from test_agent_instances import set_access
from test_agent_work_records import work as work
from test_work_execution import execution as execution
from test_work_internal_caller import app_for, install_launcher

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import AgentConflict, ResidentWorkLimit
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_events.model import ScheduledTaskEventRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

WORDS = "Read the guide. Then list the gaps."


class Door:
    """The person's form, before the Gateway."""

    def __init__(self, execution, app, launches):
        self.service, admitted, self.other, self.sf = execution
        self.app, self.launches, self.instance = app, launches, admitted.instance
        self.path = f"/api/agent-instances/{self.instance.id}/work"

    @asynccontextmanager
    async def client(self):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app, raise_app_exceptions=False), base_url="http://test") as client:
            yield client

    async def press(self, body, *, path="/start"):
        async with self.client() as client:
            return await client.post(self.path + path, json=body)

    async def rows(self, table, *where):
        async with self.sf() as session:
            return list(await session.scalars(select(table).where(*where)))

    async def made(self):
        return await self.rows(AgentWorkRow, AgentWorkRow.id != self.other["id"])

    async def attempts(self):
        return await self.rows(AgentWorkAttemptRow)


def given(**changes):
    return {"operation_id": operation(), "objective": WORDS, "success_criteria": "", **changes}


@pytest_asyncio.fixture
async def door(execution, monkeypatch):
    from app.gateway.routers.synth_tasks import lists

    async with execution[3].kw["bind"].begin() as connection:
        for model in (ScheduledTaskRow, ScheduledTaskRunRow, ScheduledTaskDetailsRow, ScheduledTaskPieceRow, ScheduledTaskEventRow, RunRow, RunChangeClockRow):
            await connection.run_sync(lambda sync, table=model.__table__: table.create(sync, checkfirst=True))
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    app = app_for(execution, monkeypatch)
    app.include_router(lists)
    _manager, launches = install_launcher(monkeypatch)
    return Door(execution, app, launches)


async def once(door, answer):
    """One assignment, one attempt, one run; and this answer says so."""
    (row,), (attempt,) = await door.made(), await door.attempts()
    assert answer.status_code == 201, answer.text
    said = answer.json()
    assert said["refused"] is None
    assert (said["work"]["id"], said["work"]["attempt"]["id"]) == (row.id, attempt.id)
    assert attempt.work_id == row.id and attempt.run_id is not None
    assert {attempt_id for _key, attempt_id in door.launches} == {attempt.id}


@pytest.mark.asyncio
async def test_one_press_makes_it_and_starts_it(door):
    answer = await door.press(given())
    await once(door, answer)
    assert answer.json()["work"]["name"] == "Read the guide"


@pytest.mark.asyncio
async def test_a_nul_in_its_words_is_dropped_and_in_an_id_refused(door):
    for field in ({"operation_id": "\x00" + operation()[1:]}, {"responsibility": "bil\x00ling"}, {"objective": "\x00"}):
        assert (await door.press(given(**field))).status_code == 422
    assert await door.made() == []
    body = given(objective="Read the\x00 guide", success_criteria="One\x00 page")
    await door.press(body)
    await once(door, await door.press(body))
    (row,) = await door.made()
    assert (row.objective, row.success_criteria) == ("Read the guide", "One page")


@pytest.mark.asyncio
async def test_the_answer_was_lost_and_it_is_pressed_again(door):
    body = given()
    await door.press(body)
    await once(door, await door.press(body))


@pytest.mark.asyncio
async def test_the_process_ended_between_making_and_starting(door):
    """What was made without a start is started by the next press; no second one is made."""
    body = given()
    made = await door.press(body, path="")
    assert made.status_code == 201 and await door.attempts() == []
    answer = await door.press(body)
    await once(door, answer)
    assert answer.json()["work"]["id"] == made.json()["id"]


@pytest.mark.asyncio
async def test_two_presses_at_the_same_moment(door):
    body = given()
    for answer in await asyncio.gather(*(door.press(body) for _ in range(4))):
        await once(door, answer)


@pytest.mark.asyncio
async def test_the_other_press_started_it_while_this_one_was_looking(door, monkeypatch):
    """The start is not there at the first look, and the assignment has moved on at the second."""
    from deerflow.agent_instances.work_execution import WorkExecution

    body, whole, looks = given(), WorkExecution.activation_exists, []

    async def seen(self, work_id, activation_id):
        found = await whole(self, work_id, activation_id)
        if not looks:
            looks.append(found)
            await once(door, await door.press(body))
        return found

    monkeypatch.setattr(WorkExecution, "activation_exists", seen)
    await once(door, await door.press(body))
    assert looks == [False]


@pytest.mark.asyncio
async def test_a_person_who_leaves_does_not_stop_it_halfway(door, monkeypatch):
    from app.gateway import work_execution
    from app.telegram_bots.authority import internal_request
    from deerflow.agent_instances.timed_task_contract import MakeAndStart
    from deerflow.agent_instances.work import AgentWork

    reached, go = asyncio.Event(), asyncio.Event()
    whole = AgentWork.delegate

    async def slowly(self, **kwargs):
        result = await whole(self, **kwargs)
        reached.set()
        await go.wait()
        return result

    monkeypatch.setattr(AgentWork, "delegate", slowly)
    body = given()
    pressing = asyncio.create_task(work_execution.make_and_start(internal_request(door.app, ALICE.subject_id), instance_id=door.instance.id, body=MakeAndStart(**body)))
    await reached.wait()
    pressing.cancel()
    go.set()
    with pytest.raises(asyncio.CancelledError):
        await pressing
    monkeypatch.setattr(AgentWork, "delegate", whole)
    assert len(await door.attempts()) == 1
    await once(door, await door.press(body))


REFUSED = {
    "no place": (lambda: ResidentWorkLimit("Maya"), 409, "work-limit"),
    "a conflict": (lambda: AgentConflict("Reconcile the prior attempt before activating", reason="attempt-unsettled"), 409, "attempt-unsettled"),
    "the run's own refusal": (lambda: HTTPException(503, "Runs are not accepted now"), 503, None),
    "a file that cannot be read": (lambda: OSError("disk"), None, None),
    "a fault nobody foresaw": (lambda: RuntimeError("connection lost"), 500, "start-failed"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("case", REFUSED)
async def test_a_refused_start_answers_with_what_was_made_and_the_reason(door, monkeypatch, case):
    from app.gateway import work_execution

    fault, status, reason = REFUSED[case]
    body, whole = given(), work_execution.activate_work_run

    async def refuse(*_args, **_kwargs):
        raise fault()

    monkeypatch.setattr(work_execution, "activate_work_run", refuse)
    for _ in range(2):
        answer = await door.press(body)
        assert answer.status_code == 201, answer.text
        (row,) = await door.made()
        said = answer.json()
        assert (said["work"]["id"], said["work"]["attempt"]) == (row.id, None)
        assert said["refused"]["reason"] == reason and said["refused"]["detail"]
        assert status is None or said["refused"]["status"] == status
        assert "connection lost" not in answer.text and "disk" not in answer.text
    assert await door.attempts() == [] and door.launches == []
    # The same press can still start it, and starts that one.
    monkeypatch.setattr(work_execution, "activate_work_run", whole)
    await once(door, await door.press(body))


@pytest.mark.asyncio
async def test_a_run_refused_after_its_attempt_was_kept_is_told(door, monkeypatch):
    async def full(*_args, **_kwargs):
        raise HTTPException(429, "Too many runs")

    monkeypatch.setattr("app.gateway.services.start_run", full)
    body = given()
    said = (await door.press(body)).json()
    (attempt,) = await door.attempts()
    assert (said["refused"]["status"], said["refused"]["detail"]) == (429, "Too many runs")
    assert said["work"]["attempt"]["id"] == attempt.id
    # That answer was lost: the next one does not look as if it had been started.
    again = (await door.press(body)).json()
    assert again["refused"] == said["refused"] and len(await door.attempts()) == 1
    # Nor once the attempt without a run was given up.
    async with door.sf() as session, session.begin():
        row = await session.get(AgentWorkAttemptRow, attempt.id)
        row.status, row.contained_reason, row.settled_at = "failed", "start-failed", datetime.now(UTC)
    late = (await door.press(body)).json()
    assert late["refused"]["reason"] == "start-failed" and late["refused"]["detail"]
    assert (late["work"]["id"], len(await door.made()), len(await door.attempts())) == (said["work"]["id"], 1, 1)


@pytest.mark.asyncio
async def test_pressed_again_after_somebody_changed_what_was_made(door, monkeypatch):
    """It is not started with words the press did not hold."""
    from app.gateway import work_execution

    async def refuse(*_args, **_kwargs):
        raise ResidentWorkLimit("Maya")

    body = given()
    with monkeypatch.context() as patched:
        patched.setattr(work_execution, "activate_work_run", refuse)
        made = (await door.press(body)).json()["work"]
    changed = {"operation_id": operation(), "action": "edit", "objective": "Something else", "expected_revision": 1, "expected_assignment_revision": 1}
    assert (await door.press(changed, path=f"/{made['id']}/commands")).status_code == 200
    said = (await door.press(body)).json()
    assert said["refused"]["reason"] == "work-changed" and said["work"]["objective"] == "Something else"
    assert await door.attempts() == [] and len(await door.made()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("its_run", ["exists", "was refused, too"])
async def test_pressed_again_after_somebody_started_what_was_made(door, monkeypatch, its_run):
    """The refusal was true once. Now the assignment is worked on, and nothing is refused any more."""
    from app.gateway import work_execution

    async def refuse(*_args, **_kwargs):
        raise ResidentWorkLimit("Maya")

    async def full(*_args, **_kwargs):
        raise HTTPException(429, "Too many runs")

    body = given()
    with monkeypatch.context() as patched:
        patched.setattr(work_execution, "activate_work_run", refuse)
        said = (await door.press(body)).json()
    assert said["refused"]["reason"] == "work-limit"
    if its_run != "exists":
        monkeypatch.setattr("app.gateway.services.start_run", full)
    begun = await door.press({"operation_id": operation(), "expected_revision": 1, "expected_assignment_revision": 1}, path=f"/{said['work']['id']}/activate")
    if its_run == "exists":
        assert begun.status_code == 200, begun.text
        await once(door, await door.press(body))
        return
    (attempt,) = await door.attempts()
    async with door.sf() as session, session.begin():
        row = await session.get(AgentWorkAttemptRow, attempt.id)
        row.status, row.contained_reason, row.settled_at = "failed", "start-failed", datetime.now(UTC)
    # Nothing ever ran, so it still says that it was not started.
    assert (await door.press(body)).json()["refused"]["reason"] == "work-changed"


@pytest.mark.asyncio
async def test_what_is_refused_before_it_is_made_leaves_nothing(door):
    async with door.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, door.instance.id)).status = "suspended"
    answer = await door.press(given())
    assert answer.status_code == 409 and "work" not in answer.json()
    assert await door.made() == [] == await door.attempts()


@pytest.mark.asyncio
async def test_whoever_started_it_for_a_giver_who_was_off_is_told_so_although_that_one_is_back_right_after(door, monkeypatch):
    from app.gateway import work_execution

    words = DelegateWork(operation_id=operation(), objective=WORDS, success_criteria="")
    task = await door.service.work.delegate(actor=BOB, instance_id=door.instance.id, request=words)
    async with door.sf() as session, session.begin():
        session.add(UserRow(id="bob", email="bob@example.com", password_hash="x", system_role="user"))
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="bob", disabled_at=datetime.now(UTC)))
    start = work_execution.activate_work_run

    async def closing(*args, **kwargs):
        scope = await start(*args, **kwargs)
        async with door.sf() as session, session.begin():
            await session.execute(delete(DisabledIdentityRow))
        return scope

    monkeypatch.setattr(work_execution, "activate_work_run", closing)
    answer = await door.press({"operation_id": operation(), "expected_revision": 1, "expected_assignment_revision": 1}, path=f"/{task['id']}/activate")
    (attempt,) = await door.attempts()
    assert attempt.requester_id == ALICE.subject_id and attempt.run_id is not None
    assert answer.status_code == 200, answer.text
    said = answer.json()
    assert (said["id"], said["objective"], said["attempt"]["id"]) == (task["id"], WORDS, attempt.id)
    # It is the answer to that one start. Asked for afterwards, the task is the giver's again.
    async with door.client() as client:
        assert (await client.get(f"{door.path}/{task['id']}")).status_code == 404


@pytest.mark.asyncio
async def test_the_same_press_with_other_words_is_refused(door):
    body = given()
    await door.press(body)
    answer = await door.press({**body, "objective": "Something else"})
    assert (answer.status_code, answer.json()["reason"]) == (409, "operation-mismatch")
    assert len(await door.made()) == len(await door.attempts()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ["shared", None])
async def test_a_colleague_can_start_work_and_a_stranger_cannot(door, held):
    await set_access(door.sf, door.instance.id, ALICE, held)
    answer = await door.press(given())
    if held is None:
        assert (answer.status_code, answer.json()["reason"], await door.made()) == (404, "unavailable", [])
    else:
        await once(door, answer)


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["agents:write", "agents:read", "runs:create"])
async def test_every_permission_is_asked_for_before_anything_is_made(execution, door, monkeypatch, missing):
    from app.gateway.routers.synth_tasks import lists

    app = app_for(execution, monkeypatch, permissions=tuple({"agents:read", "agents:write", "runs:create"} - {missing}))
    app.include_router(lists)
    door.app = app
    assert (await door.press(given())).status_code == 403
    assert await door.made() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("words", ["", "\u200b", "x" * 4097])
async def test_words_that_cannot_be_kept_or_seen_are_refused(door, words):
    assert (await door.press(given(objective=words))).status_code == 422
    assert await door.made() == []


@pytest.mark.asyncio
async def test_every_answer_names_an_assignment_only_once_tasks_are_open(door, monkeypatch):
    await door.press(given())
    async with door.client() as client:
        (path,) = [f"{door.path}/{row.id}" for row in await door.made()]
        for ready in (True, False):
            monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", ready)
            monkeypatch.setattr("app.gateway.deps.get_config", lambda: SimpleNamespace(sandbox=SimpleNamespace(replicas=3)))
            read, listed = (await client.get(path)).json(), (await client.get(door.path)).json()["work"]
            assert ("name" in read) is ready and all(("name" in row) is ready for row in listed)
        assert (await client.post(door.path + "/start", json=given())).status_code in {404, 405}
    assert len(await door.made()) == 1

"""Whoever has a task in hand opens it to everybody who can use the synth, and closes it again."""

from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_worker import company as company
from test_timed_task_acts import RIGHTS, STRANGER, TASKS, UNKNOWN, said
from test_timed_task_acts import ask as ask
from test_timed_task_acts import make as make
from test_work_execution import execution as execution

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.sharing import change_person
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.agent_instances.work_execution_contract import ReportWork
from deerflow.config.agents_config import WorkPolicy
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow

pytestmark = pytest.mark.asyncio


@pytest.fixture
def given(company):
    """Bob, who does not own the synth, gives it something."""

    async def made(by=BOB, instance=None, **values):
        request = DelegateWork(operation_id=operation(), objective="Compare", success_criteria="List the gaps")
        return (await company.service.work.delegate(actor=by, instance_id=(instance or company.instance).id, request=request, **values))["id"]

    return made


@pytest.fixture
def turn(company, ask):
    async def turned(work_id, opened, *, by=BOB, instance=None, **more):
        return await ask("PUT", f"/api/agent-instances/{(instance or company.instance).id}/work/{work_id}/open-to-everyone", by=by, open=opened, **more)

    return turned


@pytest.fixture
def seen(company, ask):
    async def by(person, work_id):
        return (await ask("GET", f"/api/agent-instances/{company.instance.id}/work/{work_id}", by=person)).status_code == 200

    return by


async def test_a_new_one_is_closed_until_whoever_gave_it_opens_it(company, given, turn, seen):
    work_id = await given()
    assert (await seen(BOB, work_id), await seen(ALICE, work_id)) == (True, False)
    for opened in (True, True, False, False):
        answered = await turn(work_id, opened)
        assert (answered.status_code, answered.json()) == (200, {"id": work_id, "instance_id": company.instance.id, "open_to_everyone": opened, "giver_id": "bob", "holder_id": "bob", "mine": "giver"})
        assert (await seen(BOB, work_id), await seen(ALICE, work_id)) == (True, opened)


async def test_it_is_no_change_of_the_task(company, given, turn, ask):
    work_id = await given()
    await turn(work_id, True)
    (row,) = await company.rows(AgentWorkRow, AgentWorkRow.id == work_id)
    assert (row.revision, len(await company.rows(AgentWorkEventRow, AgentWorkEventRow.work_id == work_id))) == (1, 1)
    history = await ask("GET", f"/api/agent-instances/{company.instance.id}/work/{work_id}/history")
    assert history.status_code == 200 and "open_to_everyone" not in history.text


async def test_who_reads_it_and_does_not_have_it_is_told_and_nobody_else(company, given, turn):
    work_id = await given()
    for person in (ALICE, STRANGER):
        assert (await turn(work_id, True, by=person)).json() == (await turn(operation(), True, by=person)).json()
        assert (await turn(work_id, True, by=person)).status_code == 404
    await turn(work_id, True)
    # The synth's owner reads it now, and still it is not theirs to close.
    assert said(await turn(work_id, False, by=ALICE)) == (403, "not-giver")
    (row,) = await company.rows(AgentWorkRow, AgentWorkRow.id == work_id)
    assert row.open_to_everyone is True


async def test_after_the_access_is_taken_the_giver_cannot_turn_it(company, given, turn):
    work_id = await given()
    await change_person(company.service.agents, actor=ALICE, instance_id=company.instance.id, user_id="bob", share=False)
    assert (await turn(work_id, True)).status_code == 404


async def test_only_a_plain_yes_or_no_is_taken(company, given, make, turn, ask):
    work_id, path = await given(), f"{TASKS}/{(await make()).json()['id']}/open-to-everyone"
    for wrong in ("true", "true\x00", 1, None):
        assert (await turn(work_id, wrong)).status_code == 422
        assert (await ask("PUT", path, open=wrong)).status_code == 422
    for more in ({"objective": "Other"}, {"objective": "Oth\x00er"}):
        assert (await turn(work_id, True, **more)).status_code == 422
        assert (await ask("PUT", path, open=True, **more)).status_code == 422
    (row,) = await company.rows(AgentWorkRow, AgentWorkRow.id == work_id)
    (details,) = await company.rows(ScheduledTaskDetailsRow)
    assert (row.open_to_everyone, details.open_to_everyone) == (False, False)


async def test_a_private_synths_task_has_no_switch(company, given, turn, ask):
    own = await create(company.service.agents, name="Private", sharing="private")
    work_id = await given(by=ALICE, instance=own, open_to_everyone=True)
    (row,) = await company.rows(AgentWorkRow, AgentWorkRow.id == work_id)
    assert row.open_to_everyone is None
    assert said(await turn(work_id, True, by=ALICE, instance=own)) == (409, "private-synth")
    shown = (await ask("GET", f"/api/agent-instances/{own.id}/work/{work_id}")).json()
    assert (shown["open_to_everyone"], shown["giver_id"], shown["mine"]) == (None, "alice", "giver")


async def test_a_private_synths_scheduled_task_and_what_it_made_have_none_either(company, turn, ask):
    own = await create(company.service.agents, name="Private", sharing="private")
    await company.give(instance=own, details={"open_to_everyone": True})
    await company.poll()
    (piece,) = await company.made()
    shown = (await ask("GET", f"{TASKS}/weekly")).json()
    assert (shown["open_to_everyone"], shown["mine"]) == (None, "giver")
    assert said(await ask("PUT", f"{TASKS}/weekly/open-to-everyone", open=True)) == (409, "private-synth")
    assert said(await turn(piece.id, True, by=ALICE, instance=own))[0] == 409
    for path in (f"{TASKS}/weekly", f"/api/agent-instances/{own.id}/work/{piece.id}"):
        assert [(await ask("GET", path, by=person)).status_code for person in (ALICE, BOB)] == [200, 404]


async def test_a_task_of_the_assistant_is_the_persons_own_and_has_no_switch(company, ask):
    await company.give("mine", context_mode="fresh_thread_per_run")
    refused, unknown = [await ask("PUT", f"{TASKS}/{task_id}/open-to-everyone", open=True) for task_id in ("mine", UNKNOWN)]
    assert (refused.status_code, refused.json()) == (404, unknown.json())
    (shown,) = (await ask("GET", "/api/tasks/scheduled")).json()["tasks"]
    assert shown["id"] == "mine" and not shown["shared"] and shown.get("open_to_everyone") is None
    assert (await ask("GET", "/api/tasks/scheduled", by=BOB)).json()["tasks"] == []


async def test_a_scheduled_task_is_opened_by_the_synths_owner(company, make, ask):
    task_id = (await make()).json()["id"]
    assert (await ask("GET", f"{TASKS}/{task_id}", by=BOB)).status_code == 404
    path = f"{TASKS}/{task_id}/open-to-everyone"
    unknown = await ask("PUT", f"{TASKS}/{UNKNOWN}/open-to-everyone", by=BOB, open=True)
    assert ((await ask("PUT", path, by=BOB, open=True)).json(), unknown.status_code) == (unknown.json(), 404)

    answered = await ask("PUT", path, open=True)
    assert (answered.status_code, answered.json()) == (200, {"id": task_id, "instance_id": company.instance.id, "open_to_everyone": True, "giver_id": "alice", "holder_id": "alice", "mine": "giver"})
    seen = await ask("GET", f"{TASKS}/{task_id}", by=BOB)
    assert (seen.status_code, seen.json()["mine"], seen.json()["revision"]) == (200, None, 1)
    assert said(await ask("PUT", path, by=BOB, open=False)) == (403, "not-giver")

    await ask("PUT", path, open=False)
    assert (await ask("GET", f"{TASKS}/{task_id}", by=BOB)).status_code == 404


async def test_what_was_made_at_a_time_goes_with_its_task(company, turn, seen, ask):
    await company.give()
    await company.poll()
    (piece,) = await company.made()
    assert piece.open_to_everyone is None
    refused = await turn(piece.id, True, by=ALICE)
    assert said(refused) == (409, "timed-task") and refused.json()["task_id"] == "weekly"
    await ask("PUT", f"{TASKS}/weekly/open-to-everyone", open=False)
    assert (await seen(ALICE, piece.id), await seen(BOB, piece.id)) == (True, False)
    await ask("PUT", f"{TASKS}/weekly/open-to-everyone", open=True)
    assert await seen(BOB, piece.id)


async def test_each_kind_can_be_made_open_at_once(company, make, ask):
    task_id = (await make(open_to_everyone=True)).json()["id"]
    (details,) = await company.rows(ScheduledTaskDetailsRow, ScheduledTaskDetailsRow.task_id == task_id)
    assert details.open_to_everyone is True
    path = f"/api/agent-instances/{company.instance.id}/work/start"
    for wanted, sent in ((False, {}), (True, {"open_to_everyone": True})):
        made = await ask("POST", path, by=BOB, operation_id=operation(), objective="Compare", success_criteria="List the gaps", **sent)
        assert made.status_code == 201, made.text
        assert made.json()["work"]["open_to_everyone"] is wanted
    assert (await make(open_to_everyone="yes")).status_code == 422


async def test_while_there_are_no_scheduled_tasks_all_is_as_before(company, given, turn, seen, ask, monkeypatch):
    closed = await given()
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    work_id = await given()
    # A new one is everybody's and has no switch; one that was closed before stays closed.
    assert (await seen(ALICE, work_id), await seen(ALICE, closed)) == (True, False)
    assert (await turn(work_id, False)).json() == {"detail": "Not Found"}
    shown = (await ask("GET", f"/api/agent-instances/{company.instance.id}/work/{work_id}", by=BOB)).json()
    assert not {"open_to_everyone", "giver_id", "holder_id", "mine"} & set(shown)


async def test_what_a_synth_derives_goes_to_the_same_person_and_is_as_open(company, given, turn, monkeypatch):
    async def policy(*_asked):
        return WorkPolicy(allow_derived=True)

    monkeypatch.setattr(company.service.work, "_policy", policy)
    for opened in (False, True):
        work_id = await given()
        await turn(work_id, opened)
        async with company.sf() as session, session.begin():
            parent, row = await session.get(AgentInstanceRow, company.instance.id), await session.get(AgentWorkRow, work_id)
            wanted = ReportWork(operation_id=operation(), expected_revision=1, action="derive", statement=f"The rest of {work_id}", success_criteria="List the gaps")
            await company.service._followup(session, SimpleNamespace(thread_id="its-conversation"), parent, row, SimpleNamespace(id="an-attempt"), wanted)
        (child,) = await company.rows(AgentWorkRow, AgentWorkRow.objective == f"The rest of {work_id}")
        assert (child.giver_id, child.open_to_everyone, child.creator_id) == ("bob", opened, company.instance.principal.subject_id)


async def test_turning_it_takes_the_right_to_change_tasks(given, ask, company):
    work_id = await given()
    path = f"/api/agent-instances/{company.instance.id}/work/{work_id}/open-to-everyone"
    assert (await ask("PUT", path, by=BOB, rights=tuple(right for right in RIGHTS if right != "agents:write"), open=True)).status_code == 403

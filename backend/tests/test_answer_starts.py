"""An answer by somebody who does not have the task in hand lets the work go on: once, and as the work of whoever has it."""

from contextvars import ContextVar, copy_context
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_instances import instances as instances
from test_agent_instances import request_app
from test_agent_work_records import work as work
from test_synth_worker import company as company
from test_task_in_hand import CASEY, turn_off
from test_task_in_hand import opened as opened
from test_task_in_hand import task as task
from test_task_switch import given as given
from test_task_switch import turn as turn
from test_timed_task_acts import RIGHTS
from test_timed_task_acts import ask as ask
from test_work_execution import execution as execution

from app.gateway import answer_starts
from app.gateway.routers.agent_work import router as assignments
from app.gateway.routers.human_input import router as questions
from app.gateway.routers.spaces import _actor
from app.telegram_bots.authority import AccessOff
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.sharing import change_person
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.runtime.customer_administration import (
    CustomerAdministrationPolicy,
    CustomerManagementActor,
    bind_customer_administration_policy,
    bind_customer_management_actor,
    bind_customer_management_actor_role,
)
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.runtime.user_context import bind_authenticated_user, get_authenticated_user_id, get_effective_user_id, reset_current_user, set_current_user
from deerflow.spaces.facade import storage_credential_scope
from deerflow.trace_context import request_trace_context

pytestmark = pytest.mark.asyncio


class Room:
    """Everybody at their browser, before one Gateway."""

    def __init__(self, task):
        self.task, self.company, self.launched, self.contexts = task, task.company, [], []

    async def send(self, person, path, body):
        app = request_app(self.company.service.agents, actor=person, permissions=RIGHTS)
        app.include_router(assignments)
        app.include_router(questions)
        app.state.agent_conversations = self.company.app.state.agent_conversations
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            answered = await client.post(path, json=body)
        assert answered.status_code == 200, answered.text
        return answered.json()

    async def answer(self, person, *, operation_id=None):
        (question,) = await self.company.rows(HumanInputRequestRow)
        body = {"operation_id": operation_id or operation(), "expected_request_revision": 1, "expected_assignment_revision": question.assignment_revision, "text": "The second"}
        return await self.send(person, f"/api/human-input/{question.id}/responses", body)

    async def command(self, person, action, **values):
        row = await self.task.row()
        body = {"operation_id": operation(), "expected_revision": row.revision, "expected_assignment_revision": row.assignment_revision, "action": action, **values}
        return await self.send(person, f"/api/agent-instances/{row.instance_id}/work/{row.id}/commands", body)

    async def began(self):
        """Whose each piece of work is, and that each has one run."""
        attempts = await self.company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.work_id == self.task.id)
        assert sorted(self.launched) == sorted(attempt.id for attempt in attempts if attempt.run_id is not None)
        return [attempt.requester_id for attempt in attempts]


@pytest_asyncio.fixture
async def room(opened, monkeypatch):
    found, manager = Room(opened), RunManager(store=MemoryRunStore())

    async def launch(body, thread_id, request, *, idempotency_key, require_existing_thread, work_attempt):
        found.launched.append(work_attempt.attempt_id)
        found.contexts.append(copy_context())
        metadata = {"agent_work_id": work_attempt.work_id, "agent_work_attempt_id": work_attempt.attempt_id}
        return await manager.create_or_reject(thread_id, body.assistant_id, user_id=(await _actor(request)).subject_id, idempotency_key=idempotency_key, metadata=metadata)

    async def allowed(*_needed, **_config):
        return frozenset()

    monkeypatch.setattr("app.gateway.services.start_run", launch)
    monkeypatch.setattr(answer_starts, "require", allowed)
    monkeypatch.setattr(answer_starts, "PATIENCE", ())
    return found


def told(answered):
    return {key: answered[key] for key in ("started", "waits_for") if key in answered}


async def test_the_work_goes_on_as_the_givers(room):
    await room.task.asks()
    answered = await room.answer(CASEY)
    assert (told(answered), answered["state"]) == ({"started": True}, "answered")
    assert await room.began() == ["bob"]


async def test_the_work_inherits_nothing_from_the_request_that_answered(room):
    """Neither what a request binds today nor what one may bind some day."""
    await room.task.asks()
    before, someday = copy_context(), ContextVar("bound_by_a_request_some_day", default=None)
    policy = CustomerAdministrationPolicy(plugin_management=True)
    actor = CustomerManagementActor(owner_id="casey", administrator=True)
    with bind_authenticated_user("casey"), storage_credential_scope(False), request_trace_context("a" * 32), bind_customer_administration_policy(policy):
        with bind_customer_management_actor(actor), bind_customer_management_actor_role("admin"):
            user, other = set_current_user(SimpleNamespace(id="casey")), someday.set("casey")
            try:
                bound = {variable: value for variable, value in copy_context().items() if variable not in before or before[variable] is not value}
                assert told(await room.answer(CASEY)) == {"started": True}
            finally:
                someday.reset(other)
                reset_current_user(user)
    (seen,) = room.contexts
    assert len(bound) == 8
    assert [variable.name for variable, value in bound.items() if variable in seen and seen[variable] == value] == []
    assert (seen.run(get_effective_user_id), seen.run(get_authenticated_user_id)) == ("bob", None)


async def test_the_givers_own_answer_starts_nothing(room):
    await room.task.asks()
    assert told(await room.answer(BOB)) == {}
    assert await room.began() == []


async def test_what_cannot_start_keeps_the_answer_and_waits_for_the_giver(room):
    await room.task.asks()
    await room.company.write(AgentInstanceRow, AgentInstanceRow.id == room.company.instance.id, status="suspended")
    assert told(await room.answer(CASEY)) == {"started": False, "waits_for": "bob"}
    (kept,) = await room.company.rows(HumanInputResponseRow)
    assert (kept.actor_id, await room.began()) == ("casey", [])
    assert await room.task.to_resume(BOB) == [(room.task.id, "casey", "answered")]
    assert not await room.task.waits(BOB, "answered")


async def test_the_giver_who_may_not_start_work_is_asked_first(room, monkeypatch):
    asked = []

    async def refuses(person, *needed):
        asked.append((person, needed))
        raise AccessOff

    monkeypatch.setattr(answer_starts, "require", refuses)
    await room.task.asks()
    assert told(await room.answer(CASEY)) == {"started": False, "waits_for": "bob"}
    assert asked == [("bob", ("agents:read", "agents:write", "runs:create"))] and await room.began() == []


async def test_while_the_givers_account_is_off_it_goes_on_as_the_owners(room):
    await room.task.asks()
    await turn_off(room.company, "bob")
    assert told(await room.answer(CASEY)) == {"started": True}
    assert await room.began() == ["alice"]


async def test_without_the_givers_access_nobody_can_go_on(room):
    await room.task.asks()
    await change_person(room.company.service.agents, actor=ALICE, instance_id=room.company.instance.id, user_id="bob", share=False)
    assert told(await room.answer(CASEY)) == {"started": False, "waits_for": None}
    assert len(await room.company.rows(HumanInputResponseRow)) == 1 and await room.began() == []


async def test_a_decision_lets_it_go_on_as_well(room):
    await room.task.asks("decision")
    basis = await room.task.decision()
    basis["request_basis"] = basis["request_basis"].model_dump()
    assert told(await room.command(ALICE, "decide", **basis)) == {"started": True}
    assert await room.began() == ["bob"]


@pytest.mark.parametrize(("kind", "action"), [("information", "input"), ("decision", "decide")])
async def test_so_does_the_owners_answer_to_a_question_from_before_requests(room, kind, action):
    row = await room.task.row()
    blocker = {"id": operation(), "revision": 1, "assignment_revision": row.assignment_revision, "kind": kind, "question": "Which list counts?", "sources": [], "resolution": None}
    await room.company.write(AgentWorkRow, AgentWorkRow.id == room.task.id, status="blocked", blocker=blocker)
    answered = await room.command(ALICE, action, blocker_id=blocker["id"], blocker_revision=1, note="The second")
    assert told(answered) == {"started": True}
    assert await room.began() == ["bob"]


async def test_what_the_giver_does_with_the_task_starts_nothing(room):
    assert told(await room.command(BOB, "edit", objective="Compare three")) == {}
    assert await room.began() == []


async def test_until_tasks_are_ready_an_answer_starts_nothing(room, monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    await room.task.asks(by=ALICE)
    assert told(await room.answer(ALICE)) == {}
    assert await room.began() == []

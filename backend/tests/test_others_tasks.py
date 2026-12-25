"""What a synth's owner sees of the closed tasks of others, and how they stop one: whose it is and how it stands, nothing it says.

Bob gives the synth of Alice something. Casey can use the synth, too.
"""

import base64
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import delete, event, select
from test_agent_instances import instances as instances
from test_agent_work_records import submit_fixture
from test_agent_work_records import work as work
from test_synth_worker import company as company
from test_task_in_hand import CASEY, Task, turn_off
from test_task_in_hand import task as task
from test_task_switch import given as given
from test_task_switch import turn as turn
from test_timed_task_acts import RIGHTS, said
from test_timed_task_acts import ask as ask
from test_work_execution import execution as execution

from deerflow.agent_instances import timed_tasks
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.store.memory import MemoryRunStore

pytestmark = pytest.mark.asyncio
MAY_STOP = (*RIGHTS, "runs:cancel")
FIELDS = {"id", "giver_id", "given_at", "state", "at", "attempt"}
STRANGER = type(ALICE)("human", "stranger")


class Owner:
    """Alice at the page of her synth."""

    def __init__(self, task, ask):
        self.task, self.company, self.ask = task, task.company, ask
        self.path = f"/api/agent-instances/{self.company.instance.id}/others-tasks"

    async def asks(self, *, by=ALICE):
        return await self.ask("GET", self.path, by=by)

    async def told(self):
        """What the list says of Bob's task, or None."""
        answered = await self.asks()
        assert answered.status_code == 200, answered.text
        found = answered.json()["tasks"]
        assert all(set(one) == FIELDS for one in found)
        return next((one for one in found if one["id"] == self.task.id), None)

    async def sees(self):
        one = await self.told()
        return one and (one["state"], one["at"])

    async def stops(self, key, *, by=ALICE, rights=MAY_STOP, operation_id=None):
        return await self.ask("POST", f"{self.path}/{self.task.id}/stop", by=by, rights=rights, operation_id=operation_id or operation(), attempt=key)

    async def work(self, status, **values):
        """The task's newest work, which stands like this."""
        row = await self.task.row()
        stands = {"assignment_revision": row.assignment_revision, "definition_revision": row.definition_revision}
        attempt = AgentWorkAttemptRow(id=operation(), work_id=row.id, activation_id=operation(), requester_id="bob", instance_generation=1, status=status, request={}, **stands, **values)
        async with self.company.sf() as session, session.begin():
            session.add(attempt)
        return attempt

    async def ends(self, attempt, status="cancelled"):
        await self.company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.id == attempt.id, status=status, settled_at=datetime.now(UTC))

    async def stands(self, attempt):
        return (await self.company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.id == attempt.id))[0].status

    async def stops_kept(self):
        """Who stopped the task, for each time it is written down."""
        return [event.actor_id for event in await self.company.rows(AgentWorkEventRow, AgentWorkEventRow.work_id == self.task.id, AgentWorkEventRow.action == "stop")]


@pytest_asyncio.fixture
async def owner(task, ask):
    return Owner(task, ask)


# ── The list ──────────────────────────────────────────────────────────────


async def test_it_says_whose_it_is_and_nothing_it_says(owner):
    answered, one, row = await owner.asks(), await owner.told(), await owner.task.row()
    assert one == {"id": row.id, "giver_id": "bob", "given_at": one["given_at"], "state": "not-started", "at": None, "attempt": None}
    assert datetime.fromisoformat(one["given_at"]).replace(tzinfo=None) == row.created_at.replace(tzinfo=None)
    assert "Compare" not in answered.text and "List the gaps" not in answered.text


async def test_nobody_but_the_owner_hears_that_there_is_a_list(owner, monkeypatch):
    attempt = await owner.work("running")
    key = (await owner.told())["attempt"]
    unknown = said(await owner.ask("GET", f"/api/agent-instances/{operation()}/others-tasks", by=ALICE))
    assert unknown[0] == 404
    for person in (BOB, CASEY, STRANGER):
        assert said(await owner.asks(by=person)) == said(await owner.stops(key, by=person)) == unknown
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    assert (await owner.asks()).status_code == (await owner.stops(key)).status_code == 404
    assert await owner.stands(attempt) == "running"


async def test_what_the_owner_reads_is_not_in_it(owner, given, turn, company):
    own = await given(by=ALICE)
    await turn(owner.task.id, True)
    assert (await owner.asks()).json() == {"tasks": [], "next_cursor": None} and own
    await turn(owner.task.id, False)
    assert await owner.sees() == ("not-started", None)
    await turn_off(company, "bob")
    assert await owner.sees() is None, "it has come to the owner"


async def test_the_newest_is_first(owner, given):
    second = await given()
    await owner.company.write(AgentWorkRow, AgentWorkRow.id == second, created_at=datetime.now(UTC) + timedelta(minutes=1))
    assert [one["id"] for one in (await owner.asks()).json()["tasks"]] == [second, owner.task.id]


async def test_it_comes_in_pages_with_the_same_few_queries(owner, given):
    row = await owner.task.row()
    same = {column.name: getattr(row, column.name) for column in row.__table__.columns}
    made = [operation() for _number in range(7)]
    async with owner.company.sf() as session, session.begin():
        session.add_all([AgentWorkRow(**same | {"id": work_id, "created_at": row.created_at - timedelta(minutes=number + 1)}) for number, work_id in enumerate(made)])
    asked, engine = [], owner.company.sf.kw["bind"].sync_engine

    def count(_connection, _cursor, statement, *_rest):
        asked.append(statement)

    async def page(path):
        asked.clear()
        event.listen(engine, "before_cursor_execute", count)
        try:
            answered = await owner.ask("GET", path, by=ALICE)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return answered.json(), len(asked)

    seen, path, queries = [], owner.path + "?limit=3", set()
    while path is not None:
        shown, took = await page(path)
        seen += [one["id"] for one in shown["tasks"]]
        queries.add(took)
        path = f"{owner.path}?limit=3&cursor={quote(shown['next_cursor'])}" if shown["next_cursor"] else None
    assert seen == [row.id, *made] and len(queries) == 1
    whole, took = await page(owner.path)
    assert (len(whole["tasks"]), whole["next_cursor"], {took}) == (8, None, queries)
    for wrong in ("?limit=0", "?limit=101", "?cursor=nothing", "?cursor=%C3%A4", "?cursor="):
        assert (await owner.ask("GET", owner.path + wrong, by=ALICE)).status_code == 422


@pytest.mark.parametrize("over", ["stopped", "done", "withdrawn"])
async def test_the_position_of_a_page_tells_nothing_of_a_task_the_list_leaves_out(owner, ask, given, monkeypatch, over):
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: SimpleNamespace(sandbox=SimpleNamespace(replicas=3)))
    hidden = Owner(Task(owner.company, await given()), ask)
    if over == "stopped":
        await hidden.work("cancelled", settled_at=datetime.now(UTC))
    elif over == "withdrawn":
        await hidden.task.command(BOB, "cancel")
    else:
        outcome_id = await submit_fixture(owner.company.sf, {"id": hidden.task.id, "sources": []})
        await hidden.task.command(BOB, "accept", outcome_id=outcome_id, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True)
    # The page ends with the one that is over.
    newest, moment, oldest = await given(), datetime(2026, 11, 3, 4, 5, 6, tzinfo=UTC), owner.task.id
    for work_id, at in ((newest, moment + timedelta(days=1)), (hidden.task.id, moment), (oldest, moment - timedelta(days=1))):
        await owner.company.write(AgentWorkRow, AgentWorkRow.id == work_id, created_at=at)
    seen, path = [], owner.path + "?limit=2"
    while path is not None:
        answered = await owner.ask("GET", path, by=ALICE)
        assert answered.status_code == 200, answered.text
        shown = answered.json()
        seen += [one["id"] for one in shown["tasks"]]
        position = shown["next_cursor"] or ""
        inside = base64.urlsafe_b64decode(position + "=" * (-len(position) % 4)).decode("latin-1")
        for said_there in (answered.text, inside):
            assert hidden.task.id not in said_there and "2026-11-03" not in said_there
        path = f"{owner.path}?limit=2&cursor={quote(position)}" if position else None
    assert seen == [newest, oldest]


@pytest.mark.parametrize(
    ("status", "state", "since", "can_end"),
    [("starting", "starting", False, True), ("running", "working", True, True), ("uncertain", "working", True, False), ("stopping", "stopping", False, True), ("failed", "did-not-finish", True, False)],
)
async def test_how_it_stands_while_and_after_somebody_works_on_it(owner, status, state, since, can_end):
    moment = datetime(2026, 12, 24, 9, tzinfo=UTC)
    attempt = await owner.work(status, created_at=moment, settled_at=moment if status == "failed" else None)
    one = await owner.told()
    assert (one["state"], one["at"] is not None and datetime.fromisoformat(one["at"]).replace(tzinfo=UTC) == moment) == (state, since)
    assert (one["attempt"] is not None) == can_end and one["attempt"] != attempt.id


async def test_how_it_stands_while_it_waits_for_the_giver(owner):
    await owner.work("succeeded", settled_at=datetime.now(UTC))
    assert (await owner.sees())[0] == "did-not-finish", "it ended without a word"
    await owner.task.asks()
    state, asked = await owner.sees()
    assert (state, bool(asked)) == ("waiting", True)
    await owner.task.answer(BOB)
    state, answered = await owner.sees()
    assert state == "not-resumed" and answered >= asked


async def test_a_question_from_before_requests_waits_as_well(owner):
    await owner.work("succeeded", settled_at=datetime.now(UTC))
    row = await owner.task.row()
    blocker = {"id": operation(), "revision": 1, "assignment_revision": row.assignment_revision, "kind": "information", "question": "Which?", "sources": [], "resolution": None}
    await owner.company.write(AgentWorkRow, AgentWorkRow.id == row.id, status="blocked", blocker=blocker)
    state, at = await owner.sees()
    assert (state, bool(at)) == ("waiting", True)


async def test_a_result_waits_for_a_review_and_what_is_over_is_left_out(owner):
    row = await owner.task.row()
    await submit_fixture(owner.company.sf, {"id": row.id, "sources": []})
    state, at = await owner.sees()
    assert (state, bool(at)) == ("waiting", True)
    await owner.task.command(BOB, "cancel")
    assert await owner.sees() is None


async def test_what_was_stopped_is_left_out(owner):
    await owner.work("cancelled", settled_at=datetime.now(UTC))
    assert await owner.sees() is None


async def test_a_finished_task_that_was_closed_is_in_no_later_page_either(owner, given, turn, monkeypatch):
    """Somebody has the first page of what is done before them while the giver closes the rest."""
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: SimpleNamespace(sandbox=SimpleNamespace(replicas=3)))
    made = [owner.task.id, await given(), await given()]
    start = datetime.now(UTC)
    for number, work_id in enumerate(made):
        outcome_id = await submit_fixture(owner.company.sf, {"id": work_id, "sources": []})
        await Task(owner.company, work_id).command(BOB, "accept", outcome_id=outcome_id, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True)
        await owner.company.write(AgentWorkRow, AgentWorkRow.id == work_id, objective=f"Compare list {number}", updated_at=start + timedelta(minutes=number))
        await turn(work_id, True)
    path = f"/api/agent-instances/{owner.company.instance.id}/tasks?state=finished&limit=1"
    for person in (ALICE, CASEY):
        answered = await owner.ask("GET", path, by=person)
        assert answered.status_code == 200, answered.text
        first = answered.json()
        assert [one["id"] for one in first["work"]] == [made[2]] and first["next_cursor"]
        await turn(made[1], False)
        second = await owner.ask("GET", f"{path}&cursor={quote(first['next_cursor'])}", by=person)
        assert second.status_code == 200 and "Compare list 1" not in second.text and [one["id"] for one in second.json()["work"]] == [made[0]]
        await turn(made[2], False)
        for again in (path, f"/api/agent-instances/{owner.company.instance.id}/work"):
            answered = await owner.ask("GET", again, by=person)
            assert "Compare list 0" in answered.text and "Compare list 1" not in answered.text and "Compare list 2" not in answered.text
        assert (await owner.asks()).json() == {"tasks": [], "next_cursor": None}
        await turn(made[1], True)
        await turn(made[2], True)


# ── Stop ──────────────────────────────────────────────────────────────────


async def test_the_owner_stops_what_they_were_shown_unread(owner, monkeypatch):
    manager = owner.company.app.state.run_manager = RunManager(store=MemoryRunStore())
    row, attempt = await owner.task.row(), await owner.work("running")
    run = await manager.create_or_reject("thread-of-it", None, user_id="bob", metadata={"agent_work_id": row.id, "agent_work_attempt_id": attempt.id})
    await owner.company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.id == attempt.id, run_id=run.run_id, thread_id="thread-of-it")
    cancelled, whole = [], manager.cancel

    async def cancel(run_id, **options):
        cancelled.append(run_id)
        return await whole(run_id, **options)

    monkeypatch.setattr(manager, "cancel", cancel)
    key, same = (await owner.told())["attempt"], operation()
    answered = await owner.stops(key, operation_id=same)
    assert answered.status_code == 200, answered.text
    assert answered.json() == await owner.told() and (await owner.sees()) == ("stopping", None)
    assert cancelled == [run.run_id] and answered.json()["attempt"] == key, "it can be sent again when it got stuck"
    # Pressed again, by the same press or by another.
    assert (await owner.stops(key, operation_id=same)).json() == (await owner.stops(key)).json() == answered.json()
    assert await owner.stops_kept() == ["alice"]
    assert (await owner.task.row()).status == "open", "the giver can resume it"


async def test_a_stop_is_sent_on_although_the_synth_changes_hands_just_then(owner, monkeypatch):
    from app.gateway.routers import synth_tasks

    sent, whole = [], synth_tasks.dispatch_work_stop

    async def handed_over(*args, actor, **options):
        if not sent:
            async with owner.company.sf() as session, session.begin():
                synth = await session.get(AgentInstanceRow, owner.company.instance.id)
                synth.owner_id = "casey"
                await session.execute(delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == "casey"))
        sent.append(actor.subject_id)
        return await whole(*args, actor=actor, **options)

    attempt = await owner.work("running")
    monkeypatch.setattr(synth_tasks, "dispatch_work_stop", handed_over)
    answered = await owner.stops((await owner.told())["attempt"])
    assert (answered.status_code, answered.json()["state"]) == (200, "stopping")
    assert sent == ["alice", "casey"] and await owner.stands(attempt) == "stopping"


async def test_a_late_stop_never_reaches_newer_work(owner):
    first, same = await owner.work("running"), operation()
    key = (await owner.told())["attempt"]
    assert (await owner.stops(key, operation_id=same)).json()["state"] == "stopping"
    await owner.ends(first)
    assert said(await owner.stops(key, operation_id=same)) == said(await owner.stops(key)) == (409, "already-ended")
    second = await owner.work("running")
    newer = (await owner.told())["attempt"]
    assert said(await owner.stops(key, operation_id=same)) == said(await owner.stops(key)) == (409, "newer-work")
    assert newer != key and said(await owner.stops(newer, operation_id=same)) == (409, "operation-mismatch")
    assert await owner.stands(second) == "running" and await owner.stops_kept() == ["alice"]
    assert (await owner.stops(newer)).json()["state"] == "stopping"


async def test_why_nothing_is_stopped(owner, turn, company):
    attempt = await owner.work("running")
    key = (await owner.told())["attempt"]
    assert (await owner.stops(operation())).status_code == 404, "a key nobody was given"
    assert (await owner.stops(attempt.id)).status_code == 404, "and the attempt's own id is none"
    assert said(await owner.stops(key, rights=RIGHTS)) == (403, "stop-not-allowed")
    await turn(owner.task.id, True)
    assert said(await owner.stops(key)) == (409, "task-open")
    await turn(owner.task.id, False)
    await turn_off(company, "bob")
    assert said(await owner.stops(key)) == (409, "task-open"), "it has come to the owner"
    assert await owner.stands(attempt) == "running" and await owner.stops_kept() == []


async def test_no_refusal_names_the_task(owner, turn):
    attempt = await owner.work("running")
    key = (await owner.told())["attempt"]
    answers = [await owner.stops(key, rights=RIGHTS)]
    await owner.ends(attempt)
    answers.append(await owner.stops(key))
    await owner.work("running")
    answers.append(await owner.stops(key))
    await turn(owner.task.id, True)
    answers.append(await owner.stops(key))
    assert [said(answer)[1] for answer in answers] == ["stop-not-allowed", "already-ended", "newer-work", "task-open"]
    async with owner.company.sf() as session:
        words = await session.scalar(select(AgentWorkRow.objective).where(AgentWorkRow.id == owner.task.id))
    for answer in answers:
        assert set(answer.json()) == {"detail", "reason"} and words not in answer.text and "bob" not in answer.text

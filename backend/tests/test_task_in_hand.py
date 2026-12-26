"""Who may do what to a task: whoever has it in hand everything, the others who read it only answer its question.

Bob gives the synth of Alice something. Casey can use the synth, too.
"""

import asyncio
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import delete, update
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_worker import company as company
from test_task_switch import given as given
from test_task_switch import turn as turn
from test_timed_task_acts import STRANGER as CASEY
from test_timed_task_acts import ask as ask
from test_work_execution import execution as execution

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.attention import Attention
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, Refusal
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.human_input_contract import CreateRequest, RequestCommand, Respond
from deerflow.agent_instances.sharing import change_person
from deerflow.agent_instances.work import WorkRevisionConflict
from deerflow.agent_instances.work_contract import RequestBasis, WorkCommand
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import ResolvedPrincipal

pytestmark = pytest.mark.asyncio


class Task:
    """One of Bob's, with what each person sees and does of it."""

    def __init__(self, company, work_id):
        self.company, self.id, self.work = company, work_id, company.service.work
        self.questions = HumanInput(self.work)

    async def row(self):
        return (await self.company.rows(AgentWorkRow, AgentWorkRow.id == self.id))[0]

    async def asks(self, purpose="information", by=BOB, **values):
        row = await self.row()
        body = CreateRequest(
            operation_id=operation(),
            expected_work_revision=row.revision,
            expected_assignment_revision=row.assignment_revision,
            purpose=purpose,
            question="Which list counts?",
            reason="There are two.",
            expected_response="One of them",
            **values,
        )
        return await self.questions.create(actor=by, instance_id=row.instance_id, work_id=self.id, request=body)

    async def seen(self, person):
        (row,) = await self.company.rows(HumanInputRequestRow, HumanInputRequestRow.work_id == self.id)
        value = await self.questions.get(actor=person, request_id=row.id)
        return value["can_answer"], value["can_decide"]

    async def answer(self, person, **values):
        (row,) = await self.company.rows(HumanInputRequestRow, HumanInputRequestRow.work_id == self.id)
        body = Respond(**{"operation_id": operation(), "expected_request_revision": row.request_revision, "expected_assignment_revision": row.assignment_revision, "text": "The second", **values})
        return await self.questions.respond(actor=person, request_id=row.id, request=body)

    async def command(self, person, action, **values):
        row = await self.row()
        body = {"operation_id": operation(), "expected_revision": row.revision, "expected_assignment_revision": row.assignment_revision, "action": action, **values}
        return await self.work.command(actor=person, instance_id=row.instance_id, work_id=self.id, request=WorkCommand(**body), can_stop=True)

    async def decision(self):
        """What a decision on the question as it stands names."""
        (question,) = await self.company.rows(HumanInputRequestRow, HumanInputRequestRow.work_id == self.id)
        row, answers = await self.row(), await self.company.rows(HumanInputResponseRow, HumanInputResponseRow.request_id == question.id)
        return {
            "expected_revision": row.revision,
            "note": "The second",
            "blocker_id": row.blocker["id"],
            "blocker_revision": row.blocker["revision"],
            "request_basis": RequestBasis(id=question.id, revision=question.revision, request_revision=question.request_revision, response_ids=[answer.id for answer in answers]),
        }

    async def waits(self, person, view="pending"):
        """Whether it waits for this person: as the page says it, and as the synth's own list does."""
        page = await Attention(self.work).page(actor=person, view=view)
        listed = await self.questions.list(actor=person, view=view)
        assert page["counts"][view] == len(page["entries"]) and listed["counts"][view] == len(listed["requests"])
        # What somebody else has answered already waits on the page alone for being resumed.
        resumed = {work_id for work_id, *_rest in await self.to_resume(person)}
        told = [entry["request"]["work_id"] for entry in page["entries"] if entry["kind"] == "request" and "to_resume" not in entry]
        assert told == [one["work_id"] for one in listed["requests"] if one["work_id"] not in resumed]
        return self.id in told

    async def to_resume(self, person, view="pending"):
        """What this person finds of tasks that somebody else's answer lets go on: which, who answered and how the question stands."""
        page = await Attention(self.work).page(actor=person, view=view)
        return [(entry["request"]["work_id"], entry["answered_by"], entry["request"]["state"]) for entry in page["entries"] if entry.get("to_resume")]


@pytest_asyncio.fixture
async def task(company, given, monkeypatch):
    directory = company.service.agents.directory
    known = directory.human

    async def human(person):
        return ResolvedPrincipal(CASEY) if person == CASEY else await known(person)

    monkeypatch.setattr(directory, "human", human)
    async with company.sf() as session, session.begin():
        session.add_all([UserRow(id=person.subject_id, email=f"{person.subject_id}@example.com", password_hash="x", system_role="user") for person in (ALICE, BOB, CASEY)])
    await change_person(company.service.agents, actor=ALICE, instance_id=company.instance.id, user_id="casey", share=True)
    return Task(company, await given())


@pytest_asyncio.fixture
async def opened(task, turn):
    assert (await turn(task.id, True)).status_code == 200
    return task


async def refused(call):
    with pytest.raises(Refusal) as caught:
        await call
    return caught.value.status, caught.value.reason, caught.value.extra


NOT_THEIRS = (403, "not-giver", {})


async def turn_off(company, person):
    async with company.sf() as session, session.begin():
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=person, disabled_at=datetime.now(UTC)))


# ── Whom a question waits for ─────────────────────────────────────────────


async def test_while_it_is_closed_only_the_giver_is_asked(task):
    await task.asks()
    assert (await task.waits(BOB), await task.waits(ALICE), await task.waits(CASEY)) == (True, False, False)
    assert await task.seen(BOB) == (True, True)
    for person in (ALICE, CASEY):
        with pytest.raises(AgentDenied):
            await task.answer(person)


async def test_a_question_of_an_open_task_waits_for_everyone(opened):
    await opened.asks()
    assert [await opened.waits(person) for person in (BOB, ALICE, CASEY)] == [True, True, True]
    assert [await opened.seen(person) for person in (BOB, ALICE, CASEY)] == [(True, True), (True, False), (True, False)]


async def answered_by_casey(opened, purpose):
    await opened.asks(purpose)
    if purpose == "decision":
        await opened.command(CASEY, "decide", **await opened.decision())
    else:
        await opened.answer(CASEY)
    return [(opened.id, "casey", "closed" if purpose == "decision" else "answered")]


@pytest.mark.parametrize("purpose", ["information", "decision"])
async def test_after_the_first_answer_it_waits_only_for_whoever_goes_on_with_it(opened, purpose):
    found = await answered_by_casey(opened, purpose)
    assert [await opened.to_resume(person) for person in (BOB, ALICE, CASEY)] == [found, [], []]
    assert await opened.to_resume(BOB, "all") == found and await opened.to_resume(CASEY, "all") == []
    for view in ("pending", "answered"):
        assert [await opened.waits(person, view) for person in (BOB, ALICE, CASEY)] == [False, False, False]
    assert [await opened.seen(person) for person in (BOB, ALICE, CASEY)] == [(False, False)] * 3
    # It is whoever has the task in hand who goes on with it.
    await turn_off(opened.company, "bob")
    assert [await opened.to_resume(person) for person in (ALICE, CASEY)] == [found, []]


@pytest.mark.parametrize("purpose", ["information", "decision"])
@pytest.mark.parametrize("since", ["working", "begun", "edit", "cancel", "closed gate"])
async def test_what_goes_on_or_was_changed_since_is_not_to_be_resumed(opened, monkeypatch, purpose, since):
    await answered_by_casey(opened, purpose)
    if since == "closed gate":
        monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    elif since in {"edit", "cancel"}:
        await opened.command(BOB, since, **({"objective": "Compare three"} if since == "edit" else {}))
    else:
        row = await opened.row()
        stands = {"assignment_revision": row.assignment_revision, "definition_revision": row.definition_revision}
        stands |= {"status": "running"} if since == "working" else {"status": "failed", "settled_at": datetime.now(UTC)}
        attempt = AgentWorkAttemptRow(id=operation(), work_id=row.id, activation_id=operation(), requester_id="bob", instance_generation=1, request={}, **stands)
        async with opened.company.sf() as session, session.begin():
            session.add(attempt)
            if since == "begun":
                said = {"actor_id": "bob", "actor_kind": "human", "operation_id": attempt.activation_id, "action": "activate", "request": {}, "result": {}}
                session.add(AgentWorkEventRow(id=operation(), instance_id=row.instance_id, work_id=row.id, revision=row.revision + 1, assignment_revision=row.assignment_revision, **said))
    assert await opened.to_resume(ALICE) == await opened.to_resume(BOB) == []


async def test_what_the_giver_answered_themselves_stays_under_answered(opened):
    await opened.asks()
    await opened.answer(BOB)
    assert (await opened.to_resume(BOB), await opened.waits(BOB, "answered")) == ([], True)


async def test_whoever_answered_and_has_the_task_in_hand_since_finds_that_it_stands_still(opened):
    await opened.asks()
    await opened.answer(ALICE)
    assert await opened.to_resume(ALICE) == []
    await turn_off(opened.company, "bob")
    assert await opened.to_resume(ALICE) == [(opened.id, "alice", "answered")]


async def test_a_question_waits_for_the_owner_while_the_givers_account_is_off(task):
    await task.asks()
    await turn_off(task.company, "bob")
    assert (await task.waits(ALICE), await task.waits(CASEY)) == (True, False)
    assert (await task.answer(ALICE))["state"] == "answered"


async def test_without_the_givers_access_a_closed_task_waits_for_nobody(task):
    await task.asks()
    await change_person(task.company.service.agents, actor=ALICE, instance_id=task.company.instance.id, user_id="bob", share=False)
    assert [await task.waits(person) for person in (BOB, ALICE, CASEY)] == [False, False, False]


async def test_a_question_of_a_private_synth_waits_for_its_owner_only(company, given):
    from test_agent_instances import create

    own = await create(company.service.agents, name="Private", sharing="private")
    task = Task(company, await given(by=ALICE, instance=own))
    await task.asks(by=ALICE)
    assert (await task.waits(ALICE), await task.waits(BOB)) == (True, False)


async def test_everyone_who_reads_it_is_told_who_has_it_in_hand(opened):
    async def shown():
        read = await opened.work.get(actor=CASEY, instance_id=opened.company.instance.id, work_id=opened.id)
        return read["giver_id"], read["holder_id"], read["mine"]

    assert await shown() == ("bob", "bob", None)
    await turn_off(opened.company, "bob")
    assert await shown() == ("bob", "alice", None)
    async with opened.company.sf() as session, session.begin():
        await session.execute(delete(DisabledIdentityRow))
    await change_person(opened.company.service.agents, actor=ALICE, instance_id=opened.company.instance.id, user_id="bob", share=False)
    assert await shown() == ("bob", None, None)


# ── The first answer counts ───────────────────────────────────────────────


async def test_whoever_is_slower_reads_who_was_faster(opened):
    await opened.asks()
    first = operation()
    saved = await opened.answer(CASEY, operation_id=first)
    for person in (ALICE, BOB, CASEY):
        assert await refused(opened.answer(person)) == (409, "already-answered", {"answered_by": "casey"})
    # The very same answer again is no second one.
    assert (await opened.answer(CASEY, operation_id=first))["receipt"] == saved["receipt"]


async def test_two_answers_at_once_leave_one(opened):
    await opened.asks()
    answers = await asyncio.gather(opened.answer(ALICE), opened.answer(CASEY), return_exceptions=True)
    (late,) = [found for found in answers if isinstance(found, Refusal)]
    (kept,) = await opened.company.rows(HumanInputResponseRow)
    assert (late.reason, late.extra) == ("already-answered", {"answered_by": kept.actor_id})


async def test_the_giver_adds_to_their_own_answer_and_a_colleague_does_not(opened):
    await opened.asks()
    await opened.answer(BOB)
    assert await opened.seen(BOB) == (True, True)
    await opened.answer(BOB, text="And the third")
    assert await refused(opened.answer(CASEY)) == (409, "already-answered", {"answered_by": "bob"})


async def test_that_somebody_cannot_answer_is_the_givers_to_say_and_no_answer(opened):
    await opened.asks()
    assert await refused(opened.answer(CASEY, disposition="cannot_provide")) == NOT_THEIRS
    await opened.answer(BOB, disposition="cannot_provide")
    assert (await opened.waits(CASEY), await opened.seen(CASEY)) == (True, (True, False))
    assert (await opened.answer(CASEY))["state"] == "answered"


async def test_a_question_that_changed_without_an_answer_says_so(opened):
    await opened.asks()
    with pytest.raises(AgentConflict) as caught:
        await opened.answer(CASEY, expected_request_revision=2)
    assert caught.value.reason != "already-answered"


# ── Decisions ─────────────────────────────────────────────────────────────


async def test_everyone_decides_on_an_open_task_and_the_first_counts(opened):
    await opened.asks("decision")
    assert [await opened.seen(person) for person in (BOB, ALICE, CASEY)] == [(True, True), (False, True), (False, True)]
    assert [await opened.waits(person) for person in (BOB, ALICE, CASEY)] == [True, True, True]
    assert await refused(opened.answer(CASEY)) == NOT_THEIRS
    stale = await opened.decision()
    assert (await opened.command(CASEY, "decide", **stale))["status"] == "open"
    for person in (ALICE, BOB):
        assert await refused(opened.command(person, "decide", **stale)) == (409, "already-answered", {"answered_by": "casey"})


async def test_nobody_decides_on_a_task_they_do_not_read(task):
    await task.asks("decision")
    stale = await task.decision()
    for person in (ALICE, CASEY):
        with pytest.raises(AgentDenied):
            await task.command(person, "decide", **stale)
    assert (await task.command(BOB, "decide", **stale))["status"] == "open"


@pytest.mark.parametrize(("kind", "action"), [("information", "input"), ("decision", "decide")])
async def test_a_question_from_before_requests_is_answered_by_the_giver_or_the_synths_owner(opened, turn, kind, action):
    async def ask_as_before():
        row = await opened.row()
        blocker = {"id": operation(), "revision": 1, "assignment_revision": row.assignment_revision, "kind": kind, "question": "Which list counts?", "sources": [], "resolution": None}
        await opened.company.write(AgentWorkRow, AgentWorkRow.id == opened.id, status="blocked", blocker=blocker)
        return {"blocker_id": blocker["id"], "blocker_revision": 1, "note": "The second"}

    for person in (ALICE, BOB):
        answer = await ask_as_before()
        assert await refused(opened.command(CASEY, action, **answer)) == NOT_THEIRS
        await opened.command(person, action, **answer)
    answer = await ask_as_before()
    await turn(opened.id, False)
    with pytest.raises(AgentDenied):
        await opened.command(ALICE, action, **answer)


# ── Everything else ───────────────────────────────────────────────────────


async def test_only_whoever_has_it_in_hand_changes_an_open_task(opened):
    acts = (("edit", {"objective": "Compare three"}), ("cancel", {}), ("reopen", {"note": "Again"}))
    for action, values in acts:
        for person in (ALICE, CASEY):
            assert await refused(opened.command(person, action, **values)) == NOT_THEIRS
        await opened.command(BOB, action, **values)
    assert await refused(opened.asks(by=ALICE)) == NOT_THEIRS
    question = await opened.asks()
    withdraw = RequestCommand(operation_id=operation(), expected_revision=question["revision"], expected_request_revision=question["request_revision"], action="withdraw", note="Not needed")
    assert await refused(opened.questions.command(actor=ALICE, request_id=question["id"], request=withdraw)) == NOT_THEIRS
    assert (await opened.questions.command(actor=BOB, request_id=question["id"], request=withdraw))["state"] == "closed"


async def test_what_the_synths_owner_alone_sets_stays_theirs(opened):
    due, later = datetime(2030, 1, 1, 18, tzinfo=UTC), datetime(2030, 1, 2, 18, tzinfo=UTC)

    async def owner_sets(date):
        async with opened.company.sf() as session, session.begin():
            await session.execute(update(AgentWorkRow).where(AgentWorkRow.id == opened.id).values(due_at=date))

    await owner_sets(due)
    row = await opened.row()
    for values in ({"priority": "high"}, {"review_required": not row.review_required}, {"due_at": None}, {"due_at": later}):
        assert (await refused(opened.command(BOB, "edit", **values)))[:2] == (403, "not-owner")
    # Whoever changes the words may send the rest back as it is.
    sent = {"operation_id": operation(), "expected_revision": row.revision, "expected_assignment_revision": row.assignment_revision, "objective": "Compare three"}
    sent |= {"priority": row.priority, "review_required": row.review_required, "due_at": due}
    changed = await opened.command(BOB, "edit", **sent)
    assert (changed["objective"], changed["due_at"]) == ("Compare three", due.isoformat())
    # With another date since, what was done is still answered as done, and a change of the older task as one that is too late.
    await owner_sets(later)
    assert (await opened.command(BOB, "edit", **sent))["revision"] == changed["revision"]
    with pytest.raises(WorkRevisionConflict):
        await opened.command(BOB, "edit", **{**sent, "operation_id": operation()})


async def test_the_owner_changes_a_task_while_the_givers_account_is_off(opened):
    await turn_off(opened.company, "bob")
    assert (await opened.command(ALICE, "edit", objective="Compare three"))["objective"] == "Compare three"
    assert await refused(opened.command(CASEY, "cancel")) == NOT_THEIRS


async def test_only_whoever_has_it_in_hand_starts_it(opened):
    row = await opened.row()
    start = ActivateWork(operation_id=operation(), expected_revision=row.revision, expected_assignment_revision=row.assignment_revision)
    asked = {"instance_id": row.instance_id, "work_id": opened.id, "request": start}
    for person in (ALICE, CASEY):
        assert await refused(WorkExecution(opened.work).require_startable(actor=person, **asked)) == NOT_THEIRS
    await WorkExecution(opened.work).require_startable(actor=BOB, **asked)


async def test_it_is_stopped_by_whoever_has_it_in_hand_and_by_the_synths_owner(opened):
    row = await opened.row()

    async def at_work(requester):
        attempt, stands = operation(), {"assignment_revision": row.assignment_revision, "definition_revision": row.definition_revision}
        async with opened.company.sf() as session, session.begin():
            await session.execute(update(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == opened.id).values(status="cancelled", settled_at=datetime.now(UTC)))
            session.add(AgentWorkAttemptRow(id=attempt, work_id=opened.id, activation_id=operation(), requester_id=requester, instance_generation=1, status="running", request={}, **stands))
        return attempt

    for person in (BOB, ALICE):
        # Also what a colleague started before is not theirs to stop.
        attempt = await at_work("casey")
        assert await refused(opened.command(CASEY, "stop", attempt_id=attempt)) == NOT_THEIRS
        assert (await opened.command(person, "stop", attempt_id=attempt))["attempt"]["status"] == "stopping"


async def test_until_tasks_are_ready_everything_waits_for_the_synths_owner(opened, monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    await opened.asks(by=ALICE)
    assert [await opened.waits(person) for person in (BOB, ALICE, CASEY)] == [False, True, False]
    assert [await opened.seen(person) for person in (BOB, ALICE, CASEY)] == [(False, False), (True, True), (False, False)]
    assert (await refused(opened.answer(BOB)))[:2] == (403, "not-owner")
    assert (await refused(opened.command(BOB, "cancel")))[:2] == (403, "not-owner")
    assert (await opened.answer(ALICE))["state"] == "answered"
    row = await opened.row()
    start = ActivateWork(operation_id=operation(), expected_revision=row.revision, expected_assignment_revision=row.assignment_revision)
    await WorkExecution(opened.work).require_startable(actor=CASEY, instance_id=row.instance_id, work_id=opened.id, request=start)

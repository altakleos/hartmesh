"""A list says of every task what reading it alone says, in a number of queries that its length does not change."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession
from test_agent_work_records import submit_fixture
from test_work_attention_pages import work_pages as work_pages

from deerflow.agent_instances.contract import AgentDenied, HumanIdentityUnavailable
from deerflow.agent_instances.human_input_contract import CreateRequest
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio
NOW = datetime(2025, 1, 1, tzinfo=UTC)
# Whoever connected the chat owns the synth. Ana, bo and those who are gone gave it tasks, casey never had it.
PEOPLE = ("ana", "bo", "off", "deleted", "left", "casey", "admin")


async def question(e, person, work, purpose="information"):
    return await e.human.create(
        actor=person,
        instance_id=e.instance.id,
        work_id=work["id"],
        request=CreateRequest(operation_id=uuid4().hex, expected_work_revision=1, expected_assignment_revision=1, purpose=purpose, question="Which guide?", reason="The source is missing", expected_response="A reference"),
    )


async def scene(e):
    """A task for every way that its people and its switch can be. Each has a question or a review that waits."""
    tables = [row.__table__ for row in (RunRow, SpaceRow, SpaceGrantRow)]
    async with e.db.engine.begin() as connection:
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    people = {name: PrincipalRef("human", str(uuid4())) for name in PEOPLE} | {"owner": e.actor}
    async with e.db.sessions.begin() as writer:
        writer.add_all([UserRow(id=people[name].subject_id, email=f"{name}@example.com", password_hash="x", system_role="admin" if name == "admin" else "user") for name in PEOPLE])
        (await writer.get(AgentInstanceRow, e.instance.id)).sharing = "shared"
        await writer.flush()
        for name in ("ana", "bo", "off", "deleted", "left"):
            await e.db.hold(writer, e.instance.id, people[name].subject_id, "shared")
    names = {}

    async def task(name, giver, *, opened, purpose="information", files=()):
        work = await e.human.work.delegate(actor=people[giver], instance_id=e.instance.id, request=DelegateWork(operation_id=uuid4().hex, objective=name, success_criteria="Done"))
        if purpose == "review":
            await submit_fixture(e.db.sessions, work)
        asked = await question(e, people[giver], work, purpose)
        names[work["id"]], names[asked["id"]] = name, "question of " + name
        async with e.db.sessions.begin() as writer:
            row = await writer.get(AgentWorkRow, work["id"])
            row.open_to_everyone, row.sources, row.created_at = opened, list(files), NOW + timedelta(minutes=len(names))
            request = await writer.get(HumanInputRequestRow, asked["id"])
            request.created_at, request.sources = row.created_at, list(files)
        return work["id"]

    for giver in ("owner", "ana", "off", "deleted", "left"):
        for opened in (False, True):
            await task(f"{giver}, {'open' if opened else 'closed'}", giver, opened=opened)
    await task("ana, open review", "ana", opened=True, purpose="review")
    await task("owner, review", "owner", opened=False, purpose="review")
    closed = next(key for key, name in names.items() if name == "ana, closed")
    async with e.db.sessions.begin() as writer:
        writer.add(SpaceRow(id="f" * 32, backing_handle="f" * 32, name="Elsewhere", custody_kind="personal", custodian_kind="human", custodian_id=people["bo"].subject_id, mode="native", generation=1, status="active"))
    home = e.instance.home_id
    files = [{"kind": "space_file", "space_id": space, "path": path} for space, path in ((home, "library/plan.txt"), (home, f"assignments/{closed}/note.txt"), ("f" * 32, "shared/secret.txt"))]
    await task("ana, open with files", "ana", opened=True, files=files)
    for opened in (False, True):
        name = f"at a set time, {'open' if opened else 'closed'}"
        work_id, task_id, time_id = await task(name, "owner", opened=None), uuid4().hex, uuid4().hex
        async with e.db.sessions.begin() as writer:
            writer.add(ScheduledTaskRow(id=task_id, user_id=e.actor.subject_id, thread_id=None, context_mode="agent_work", title=name, prompt="Write", schedule_type="cron", schedule_spec={}, timezone="UTC", status="enabled"))
            await writer.flush()
            writer.add(ScheduledTaskDetailsRow(task_id=task_id, instance_id=e.instance.id, own_name=False, sources=[], given_at=NOW, results_from=NOW, open_to_everyone=opened))
            writer.add(ScheduledTaskRunRow(id=time_id, task_id=task_id, thread_id="", scheduled_for=NOW, trigger="schedule", status="success"))
            await writer.flush()
            writer.add(ScheduledTaskPieceRow(occurrence_id=time_id, task_id=task_id, work_id=work_id, repeats=True, due_at=NOW, starts=0, skipped=0))
    ran_out = await task("bo, open and its steps ran out", "bo", opened=True)
    async with e.db.sessions.begin() as writer:
        work = await writer.get(AgentWorkRow, ran_out)
        writer.add(RunRow(run_id="a-run", thread_id="a-thread", stop_reason="recursion_capped"))
        writer.add(
            AgentWorkAttemptRow(
                id=uuid4().hex,
                work_id=ran_out,
                activation_id=uuid4().hex,
                requester_id=people["bo"].subject_id,
                assignment_revision=1,
                instance_generation=1,
                definition_revision=work.definition_revision,
                status="failed",
                run_id="a-run",
                thread_id="a-thread",
                request={"thread_id": "a-thread"},
                candidate={"files": files},
                settled_at=NOW,
            )
        )
        writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=people["off"].subject_id, disabled_at=NOW))
        (await writer.get(UserRow, people["deleted"].subject_id)).released_at = NOW
        await e.db.hold(writer, e.instance.id, people["left"].subject_id, None)
    names[e.work["id"]], names[e.request["id"]] = "the first", "question of the first"
    return people, names


async def pages(e, person):
    """Everything a list says to this person."""
    found = {}
    for key, service, kwargs in (("work", e.human.work, {}), ("requests", e.human, {"view": "all"})):
        found[key], cursor = [], None
        while True:
            page = await service.list_page(actor=person, instance_id=e.instance.id, limit=7, cursor=cursor, **kwargs)
            found[key] += page["items"]
            cursor = page["next_cursor"]
            if cursor is None:
                break
    return found


# Which tasks a person has in hand, and which others they read: their questions but no reviews wait for them.
OWNERS_HAND = {"the first", "owner, closed", "owner, open", "owner, review", "off, closed", "off, open", "deleted, closed", "deleted, open", "at a set time, closed", "at a set time, open"}
OPEN = {"owner, open", "ana, open", "off, open", "deleted, open", "left, open", "ana, open review", "ana, open with files", "at a set time, open", "bo, open and its steps ran out"}
HELD = {
    "owner": OWNERS_HAND,
    "ana": {"ana, closed", "ana, open", "ana, open review", "ana, open with files"},
    "bo": {"bo, open and its steps ran out"},
}


@pytest.mark.parametrize("ready,owned", [(True, True), (False, True), (True, False)])
async def test_a_list_says_of_every_relation_what_reading_one_task_says(work_pages, monkeypatch, ready, owned):
    from deerflow.agent_instances import timed_tasks

    e = work_pages
    people, names = await scene(e)
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", ready)
    for person in ("left", "casey", "admin", "off", "deleted"):
        with pytest.raises(AgentDenied):
            await pages(e, people[person])
    everybody = dict(HELD)
    if not owned:
        # Then nobody stands in for whoever is gone, and what is closed of theirs is read by nobody.
        async with e.db.sessions.begin() as writer:
            await e.db.hold(writer, e.instance.id, e.actor.subject_id, None)
        with pytest.raises(AgentDenied):
            await pages(e, e.actor)
        del everybody["owner"]
    for person, held in everybody.items():
        actor, found = people[person], await pages(e, people[person])
        work, asked = {names[one["id"]]: one for one in found["work"]}, {names[one["work_id"]]: one for one in found["requests"]}
        assert set(asked) == held | OPEN, person
        # Once they are ready, the list has the tasks at set times themselves, and not what was made for one time.
        assert set(work) == {name for name in asked if not (ready and name.startswith("at a set time"))}, person
        states = [await e.human.work.list_state(actor=actor, instance_id=e.instance.id, state=state) for state in ("unfinished", "finished")]
        listed = {one["id"]: one for one in await e.human.work.list(actor=actor, instance_id=e.instance.id)}
        assert [one["id"] for one in states[0]["work"]] == list(listed) and not states[1]["work"] and set(listed) == {one["id"] for one in work.values()}
        for one in states[0]["work"]:
            # Its page of tasks says a little more of each.
            alone = listed[one["id"]]
            assert {key: one[key] for key in alone if key != "attempt"} == {key: value for key, value in alone.items() if key != "attempt"}
            assert all(one["attempt"][key] == value for key, value in (alone["attempt"] or {}).items())
        for name, one in work.items():
            assert one == listed[one["id"]] == await e.human.work.get(actor=actor, instance_id=e.instance.id, work_id=one["id"]), (person, name)
            assert one["human_input_request_id"] == asked[name]["id"]
        for name, one in asked.items():
            assert one == await e.human.get(actor=actor, request_id=one["id"]), (person, name)
            review = one["purpose"] == "review"
            assert one["can_answer"] is (name in held or not review if ready else person == "owner"), (person, name)
        for closed in set(names.values()) - set(asked):
            if closed.startswith("question of "):
                continue
            with pytest.raises(AgentDenied):
                await e.human.work.get(actor=actor, instance_id=e.instance.id, work_id=next(key for key, name in names.items() if name == closed))
        if ready and owned:
            assert {name for name, one in asked.items() if one["mine"]} == held
        if ready:
            assert {name for name, one in work.items() if one["mine"]} == held & set(work)
            assert work["left, open"]["holder_id"] is None and work["off, open"]["holder_id"] == work["deleted, open"]["holder_id"] == (e.actor.subject_id if owned else None)
            assert (work["off, open"]["mine"], work["deleted, open"]["mine"]) == (("account-off", "account-deleted") if person == "owner" else (None, None))
        seen = [one["kind"] for one in work["ana, open with files"]["sources"]]
        # Only whoever reads the closed task reads its files, and nobody here those of the other Space.
        assert seen == ["space_file", "space_file" if person == "ana" else "unavailable", "unavailable"] == [one["kind"] for one in asked["ana, open with files"]["sources"]]
        attempt = work["bo, open and its steps ran out"]["attempt"]
        assert attempt["stop_reason"] == "recursion_capped" and attempt["thread_id"] is None and "thread_id" not in attempt["activation_request"]
        assert [one["kind"] for one in attempt["candidate"]["files"]] == seen


@pytest.mark.parametrize("ready,owned", [(True, True), (False, True), (True, False)])
async def test_every_view_of_the_questions_says_what_reading_one_says(work_pages, monkeypatch, ready, owned):
    from deerflow.agent_instances import timed_tasks

    e = work_pages
    people, names = await scene(e)
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", ready)
    async with e.db.sessions.begin() as writer:
        # Some were answered, and some are over.
        for index, (key, name) in enumerate(sorted(names.items(), key=lambda one: one[1])):
            if name.startswith("question of ") and index % 3:
                row = await writer.get(HumanInputRequestRow, key)
                if index % 3 == 2:
                    row.state, row.closed_reason = "closed", "resolved"
                elif row.purpose == "information":
                    row.state = "answered"
        if not owned:
            await e.db.hold(writer, e.instance.id, e.actor.subject_id, None)
    waited = set()
    for name, actor in people.items():
        for can_write in (True, False):
            of = {"actor": actor, "can_write": can_write}
            if name in ("off", "deleted"):
                with pytest.raises(HumanIdentityUnavailable):
                    await e.human.list(**of)
                continue
            everything = await e.human.list(**of, view="all", limit=100)
            assert everything["requests"] == [await e.human.get(**of, request_id=one["id"]) for one in everything["requests"]], name
            assert everything["requests"] == sorted(everything["requests"], key=lambda one: (one["updated_at"], one["id"]), reverse=True)
            assert bool(everything["requests"]) is (name in HELD and (owned or name != "owner")), name
            waits = {view: [one for one in everything["requests"] if one["waits"] and one["state"] == view] for view in ("pending", "answered")}
            for view, expected in ("all", everything["requests"]), *waits.items():
                shown = []
                for offset in range(0, 100, 4):
                    page = await e.human.list(**of, view=view, limit=4, offset=offset)
                    shown += page["requests"]
                    if view != "all":
                        assert page["counts"] == {key: len(found) for key, found in waits.items()}, (name, view)
                    assert page["has_more"] is (len(expected) > offset + 4)
                    if not page["has_more"]:
                        break
                assert shown == expected, (name, view)
                waited |= {(view, name)} if expected else set()
            for one in everything["requests"]:
                assert (await e.human.list(**of, view="all", work_id=one["work_id"]))["requests"] == [one]
    whoever = "ana" if ready else "owner"
    assert {("pending", whoever), ("answered", whoever), ("all", "bo")} <= waited


@pytest.mark.parametrize("change", ["closed", "account off", "access gone"])
async def test_the_next_read_of_the_questions_sees_what_changed(work_pages, change):
    e = work_pages
    people, names = await scene(e)
    task = next(key for key, name in names.items() if name == "ana, open")

    async def read(actor):
        return {one["work_id"] for one in (await e.human.list(actor=actor, view="all", limit=100))["requests"]}

    assert task in await read(e.actor)
    async with e.db.sessions.begin() as writer:
        if change == "closed":
            (await writer.get(AgentWorkRow, task)).open_to_everyone = False
        elif change == "account off":
            writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=people["ana"].subject_id, disabled_at=NOW))
        else:
            await e.db.hold(writer, e.instance.id, e.actor.subject_id, None, next_owner=people["bo"].subject_id)
    if change == "account off":
        # Then the owner stands in for ana, and what she closed comes to them too.
        assert next(key for key, name in names.items() if name == "ana, closed") in await read(e.actor)
    else:
        assert task not in await read(e.actor)


@contextmanager
def queries(e, into, name):
    count = []

    def executed(*_args):
        count.append(1)

    event.listen(e.db.engine.sync_engine, "before_cursor_execute", executed)
    try:
        yield
    finally:
        event.remove(e.db.engine.sync_engine, "before_cursor_execute", executed)
        into.setdefault(name, []).append(len(count))


def like(row, **values):
    return type(row)(**{column.key: getattr(row, column.key) for column in type(row).__table__.columns} | values)


async def full_items(e, first, last):
    """Items with all that a list looks up: a live question or a result, a suggestion, an attempt that is over, files and a conversation."""
    async with e.db.sessions.begin() as writer:
        work, asked = await writer.get(AgentWorkRow, e.work["id"]), await writer.get(HumanInputRequestRow, e.request["id"])
        for index in range(first, last):
            work_id, attempt_id, basis = uuid4().hex, uuid4().hex, uuid4().hex
            finished, when = index % 2 == 0, NOW + timedelta(minutes=index)
            files = [{"kind": "space_file", "space_id": space, "path": path} for space, path in ((e.instance.home_id, f"library/{index}.txt"), (e.instance.home_id, f"assignments/{work_id}/{index}.txt"), (uuid4().hex, "shared/x"))]
            outcome = {"id": basis, "attempt_id": attempt_id, "assignment_revision": 1, "statement": "Checked", "evidence_revision": 1, "sources": files}
            ends = {"status": "completed", "review_state": "reported", "blocker": None, "outcome_id": basis, "outcome_assignment_revision": 1, "outcome": outcome} if finished else {"blocker": {**work.blocker, "id": basis}}
            writer.add(like(work, id=work_id, sources=files, created_at=when, updated_at=when, news_from=NOW, review_required=False, **ends))
            await writer.flush()
            run_id = "" if finished else uuid4().hex
            values = {"work_id": work_id, "activation_id": uuid4().hex, "requester_id": e.actor.subject_id, "assignment_revision": 1, "instance_generation": 1, "definition_revision": work.definition_revision, "request": {}}
            writer.add(AgentWorkAttemptRow(id=attempt_id, status="succeeded" if finished else "failed", run_id=run_id or None, thread_id=run_id or None, candidate={"files": files}, created_at=when, settled_at=when, **values))
            writer.add(
                AgentWorkEventRow(
                    id=uuid4().hex,
                    instance_id=e.instance.id,
                    work_id=work_id,
                    actor_id="agent:one",
                    actor_kind="nonhuman",
                    operation_id=uuid4().hex,
                    action="suggest",
                    revision=9,
                    assignment_revision=1,
                    request={"statement": "Next"},
                    result={},
                )
            )
            if not finished:
                writer.add(RunRow(run_id=run_id, thread_id=run_id, stop_reason="recursion_capped"))
                writer.add(like(asked, id=uuid4().hex, work_id=work_id, basis_id=basis, created_at=when))


async def test_the_number_of_items_adds_no_query_to_a_list(work_pages):
    """One query more for each item would be a wait for whoever has many, and the web asks again every few seconds."""
    e = work_pages
    async with e.db.engine.begin() as connection:
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[row.__table__ for row in (RunRow, SpaceRow, SpaceGrantRow)]))
    of = {"actor": e.actor, "instance_id": e.instance.id}
    lists = {
        "unfinished": lambda: e.human.work.list_state(**of, state="unfinished", timed=False),
        "finished": lambda: e.human.work.list_state(**of, state="finished", timed=False),
        "all": lambda: e.human.work.list(**of),
        "a page of all": lambda: e.human.work.list_page(**of),
        "questions": lambda: e.human.list_page(**of, view="all"),
        "every question": lambda: e.human.list(**of, view="all", limit=100),
        "questions that wait": lambda: e.human.list(**of, limit=1),
    }
    taken, found = {}, {}
    await full_items(e, 0, 2)
    for turn in range(2):
        for name, read in lists.items():
            with queries(e, taken, name):
                found[name] = await read()
        if turn == 0:
            await full_items(e, 2, 100)
    assert [len(found[name]["work"]) for name in ("unfinished", "finished")] == [50, 50] and len(found["questions"]["items"]) == len(found["every question"]["requests"]) == found["questions that wait"]["counts"]["pending"] == 51
    news = [one for one in found["finished"]["work"] if one["news_key"] == one["outcome_id"]]
    assert len(news) == 50, "each result is new to whoever has the task"
    ran_out = [one for one in found["unfinished"]["work"] if one["attempt"] and one["attempt"].get("stop_reason") == "recursion_capped" and one["suggestion"]]
    assert len(ran_out) >= 49 and all([file["kind"] for file in one["sources"]] == ["space_file", "space_file", "unavailable"] for one in [*news, *ran_out])
    assert all(few == many for few, many in taken.values()), str(taken)
    # The unfinished ones ask for the files of the results in statements of their own, after the conversations.
    most = {"unfinished": 26, "finished": 25, "all": 25, "a page of all": 25, "questions": 15, "every question": 15, "questions that wait": 15}
    assert all(few <= most[name] for name, (few, _many) in taken.items()), str(taken)


async def answers_around(monkeypatch, read, change, undo):
    """What ``read`` answers when ``change`` is committed before each of its queries in turn. A refusal is no answer."""
    asked, state = [], {"at": None, "inside": False}

    def counted(original):
        async def call(session, *args, **kwargs):
            if state["inside"] or state["at"] is None:
                return await original(session, *args, **kwargs)
            state["inside"] = True
            try:
                asked.append(True)
                if len(asked) == state["at"]:
                    await change()
                return await original(session, *args, **kwargs)
            finally:
                state["inside"] = False

        return call

    answers = []
    with monkeypatch.context() as patch:
        for name in ("execute", "scalars", "scalar", "get"):
            patch.setattr(AsyncSession, name, counted(getattr(AsyncSession, name)))
        for at in range(1, 200):
            asked.clear()
            state["at"] = at
            try:
                answers.append(await read())
            except AgentDenied:
                pass
            state["at"] = None
            if len(asked) < at:
                return answers
            await undo()
    raise AssertionError("The read never ended")


@pytest.mark.parametrize("read", ["get", "list", "unfinished", "page"])
async def test_the_files_of_a_result_are_not_named_once_the_conversation_is_closed_to_the_reader(work_pages, monkeypatch, read):
    e = work_pages
    people, names = await scene(e)
    work_id = next(work_id for work_id, name in names.items() if name == "bo, open and its steps ran out")
    tables = [row.__table__ for row in (ThreadMetaRow, AgentConversationRow, AgentConversationParticipantRow)]
    async with e.db.engine.begin() as connection:
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    async with e.db.sessions.begin() as writer:
        attempt = await writer.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == work_id))
        attempt.candidate = {"files": [{"kind": "space_file", "space_id": e.instance.home_id, "path": f"assignments/{work_id}/result.txt"}]}
        writer.add(ThreadMetaRow(thread_id=attempt.thread_id, user_id=people["bo"].subject_id))
        await writer.flush()
        writer.add(AgentConversationRow(thread_id=attempt.thread_id, instance_id=e.instance.id, requester_id=people["bo"].subject_id, creation_id=uuid4().hex, kind="assignment", work_id=work_id))

    def opened(everyone):
        async def write():
            async with e.db.sessions.begin() as writer:
                (await writer.get(AgentWorkRow, work_id)).open_to_everyone = everyone

        return write

    async def shown():
        of, work = {"actor": people["owner"], "instance_id": e.instance.id}, e.human.work
        if read == "get":
            return await work.get(**of, work_id=work_id)
        if read == "list":
            items = await work.list(**of)
        elif read == "unfinished":
            items = (await work.list_state(**of, state="unfinished"))["work"]
        else:
            items = (await work.list_page(**of))["items"]
        return next((item for item in items if item["id"] == work_id), None)

    seen = set()
    for value in await answers_around(monkeypatch, shown, opened(False), opened(True)):
        if value is not None:
            seen.add((value["attempt"]["conversation_readable"], value["attempt"]["candidate"]["files"][0]["kind"]))
    assert (True, "space_file") in seen
    assert (False, "space_file") not in seen


@pytest.mark.parametrize("read", ["get", "list", "page"])
async def test_a_question_that_is_the_readers_own_is_in_their_hands(work_pages, monkeypatch, read):
    """Access that ends during the read never leaves a question that says it is theirs and is not in their hands."""
    e = work_pages
    people, names = await scene(e)
    bo, name = people["bo"], "question of bo, open and its steps ran out"
    request_id = next(identity for identity, one in names.items() if one == name)

    def access(held):
        async def write():
            async with e.db.sessions.begin() as writer:
                await e.db.hold(writer, e.instance.id, bo.subject_id, held)

        return write

    async def shown():
        if read == "get":
            return await e.human.get(actor=bo, request_id=request_id)
        if read == "list":
            items = (await e.human.list(actor=bo, view="all", limit=100))["requests"]
        else:
            items = (await e.human.list_page(actor=bo, view="all", instance_id=e.instance.id))["items"]
        return next((item for item in items if item["id"] == request_id), None)

    seen = {(value["mine"], value["can_recover_response"]) for value in await answers_around(monkeypatch, shown, access(None), access("shared")) if value is not None}
    assert ("giver", True) in seen
    assert ("giver", False) not in seen

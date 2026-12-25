"""Assignments of a synth: who sees, gives and starts them, where they run, and which files they name."""

import asyncio
import hashlib
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import func, select
from test_agent_conversation_http import app_for
from test_agent_instances import create, request_app, set_access
from test_agent_instances import instances as instances
from test_agent_work_records import command, delegate, in_hand_of
from test_agent_work_records import work as work
from test_work_execution import activation, run_record
from test_work_execution import execution as execution
from test_work_human_input import leave_ownerless

from app.gateway.refusals import refusal_handler
from app.gateway.routers import synth_files
from deerflow.agent_instances.contract import AgentDenied, NotGiver, Refusal, ResidentFilesBusy, WorkRefused
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.human_input_contract import CreateRequest
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import ConversationFiles, DelegateWork, WorkSource
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.agent_instances.work_execution_contract import ReportWork
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.persistence.user.model import UserRow
from deerflow.spaces import upgrade_record
from deerflow.spaces.contract import Custody, MutationMode, PrincipalRef
from deerflow.spaces.filesystem import FileConflict

CAROL = PrincipalRef("human", "carol")


@pytest_asyncio.fixture
async def synth(work):
    """A shared synth of alice's, shared with bob, with the tables of its conversations."""
    service, instance, sf = work
    async with sf.kw["bind"].begin() as connection:
        for model in (UserRow, ThreadMetaRow, RunRow, AgentConversationRow, AgentConversationParticipantRow):
            await connection.run_sync(lambda c, table=model.__table__: table.create(c, checkfirst=True))
    return SimpleNamespace(work=service, instance=instance, sf=sf, agents=service.agents, authority=AgentConversations(service.agents))


async def reserve(synth, actor, row):
    chat = await synth.authority.assignment(actor=actor, instance_id=synth.instance.id, work_id=row["id"])
    admitted = await synth.authority.execution(actor=actor, thread_id=chat["thread_id"])
    scope = await WorkExecution(synth.work).reserve(execution=admitted, work_id=row["id"], request=activation(admitted, row))
    return chat["thread_id"], replace(admitted, work=scope)


async def running(synth, actor, row):
    thread_id, admitted = await reserve(synth, actor, row)
    record = run_record(admitted, admitted.work)
    record.user_id = actor.subject_id
    await admitted.work.bind(admitted, record, admitted.thread_incarnation)
    return thread_id, admitted, record


@pytest.mark.asyncio
async def test_an_assignment_has_one_conversation_started_by_whoever_first_starts_work_on_it(synth):
    row = await delegate(synth.work, synth.instance, actor=BOB)
    thread_id, admitted, record = await running(synth, BOB, row)
    await admitted.work.finish(admitted, record, settled=True)
    await in_hand_of(synth.sf, row, ALICE)
    current = await synth.work.get(actor=ALICE, instance_id=synth.instance.id, work_id=row["id"])
    again, resumed = await reserve(synth, ALICE, current)
    assert again == thread_id and resumed.requester == ALICE
    async with synth.sf() as session:
        [bound] = (await session.scalars(select(AgentConversationRow).where(AgentConversationRow.work_id == row["id"]))).all()
        assert (bound.kind, bound.requester_id, bound.thread_id) == ("assignment", "bob", thread_id)
        assert bound.creation_id == hashlib.sha256(("synth-assignment-conversation-v1:" + row["id"]).encode()).hexdigest()[:32]
        assert await session.scalar(select(func.count()).select_from(AgentConversationParticipantRow)) == 0
        assert set(await session.scalars(select(AgentWorkAttemptRow.thread_id))) == {thread_id}
    other = await delegate(synth.work, synth.instance)
    assert (await synth.authority.assignment(actor=ALICE, instance_id=synth.instance.id, work_id=other["id"]))["thread_id"] != thread_id


@pytest.mark.asyncio
async def test_two_people_who_start_work_at_the_same_moment_find_the_same_conversation(synth):
    row = await delegate(synth.work, synth.instance)
    found = await asyncio.gather(*(synth.authority.assignment(actor=actor, instance_id=synth.instance.id, work_id=row["id"]) for actor in (ALICE, BOB, ALICE, BOB)))
    assert len({chat["thread_id"] for chat in found}) == 1


@pytest.mark.asyncio
async def test_a_conversation_is_an_assignments_only_for_an_assignment_of_that_synth(synth):
    row = await delegate(synth.work, synth.instance)
    other = await create(synth.agents, custody="company")
    for refused in (
        synth.authority.assignment(actor=ALICE, instance_id=other.id, work_id=row["id"]),
        synth.authority.assignment(actor=ALICE, instance_id=synth.instance.id, work_id=operation()),
        synth.authority.assignment(actor=CAROL, instance_id=synth.instance.id, work_id=row["id"]),
    ):
        with pytest.raises(AgentDenied):
            await refused
    for kind, work_id in (("assignment", None), ("conversation", row["id"])):
        with pytest.raises(ValueError):
            await synth.authority.create(actor=ALICE, instance_id=synth.instance.id, kind=kind, work_id=work_id)


@pytest.mark.asyncio
async def test_everyone_with_access_reads_an_assignments_conversation_and_no_list_shows_it(synth):
    """Search finds it by its title, because it is readable; the lists of a person's conversations leave it out."""
    row = await delegate(synth.work, synth.instance, actor=BOB)
    thread_id, _admitted = await reserve(synth, BOB, row)
    own = await synth.authority.create(actor=ALICE, instance_id=synth.instance.id, display_name="Own conversation")
    threads = ThreadMetaRepository(synth.sf, instance_authority=synth.authority)
    async with synth.sf() as session, session.begin():
        (await session.get(ThreadMetaRow, thread_id)).display_name = "Deployment guide"
    for person in (ALICE, BOB):
        assert await synth.authority.allowed(actor=person, thread_id=thread_id)
        assert [found["thread_id"] for found in await threads.search(user_id=person.subject_id, query="deployment")] == [thread_id]
    assert [found["thread_id"] for found in await threads.search(user_id="alice")] == [own["thread_id"]]
    assert await threads.search(user_id="bob") == []
    from app.gateway.agent_discovery import conversations

    app = SimpleNamespace(state=SimpleNamespace(agent_conversations=synth.authority, run_manager=SimpleNamespace(has_inflight=AsyncMock(return_value=False))))
    assert [item["thread_id"] for item in await conversations(app, synth.agents, synth.instance, actor=ALICE, limit=10, offset=0)] == [own["thread_id"]]
    await set_access(synth.sf, synth.instance.id, BOB, None)
    assert not await synth.authority.allowed(actor=BOB, thread_id=thread_id)
    assert await threads.search(user_id="bob", query="deployment") == []


@pytest.mark.asyncio
async def test_nobody_types_renames_or_deletes_in_an_assignments_conversation(synth, monkeypatch):
    row = await delegate(synth.work, synth.instance)
    thread_id, _admitted = await reserve(synth, ALICE, row)
    threads = ThreadMetaRepository(synth.sf, instance_authority=synth.authority)
    expected = {"detail": "This conversation belongs to a task. Use the task's actions on the Tasks tab instead.", "reason": "assignment-conversation", "work_id": row["id"]}
    path = f"/api/threads/{thread_id}"
    writes = [
        ("POST", path + "/runs", {"input": {"messages": []}}),
        ("POST", path + "/runs/stream", {"input": {"messages": []}}),
        ("POST", path + "/runs/wait", {"input": {"messages": []}}),
        ("POST", path + "/runs/regenerate/prepare", {}),
        ("POST", path + "/runs/r/inputs", {}),
        ("POST", path + "/state", {"values": {}}),
        ("POST", path + "/compact", {}),
        ("POST", path + "/branches", {}),
        ("PATCH", path, {"metadata": {}}),
        ("DELETE", path, None),
    ]
    # Nor does anyone add a file to its folder, or take one away.
    files = f"/api/agent-instances/{synth.instance.id}/conversations/{thread_id}/files"
    writes += [(method, files + "/" + name, {"operation_id": operation(), "path": "uploads/notes.md"}) for method, name in (("POST", "remove"), ("POST", "from-library"))]
    for person in (ALICE, BOB):
        app = app_for(synth.agents, synth.authority, threads, monkeypatch, actor=person)
        app.include_router(synth_files.router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            for method, url, body in writes:
                answer = await client.request(method, url, json=body)
                assert (url, method, answer.status_code, answer.json()) == (url, method, 409, expected)
            assert (await client.get(path + "/runs")).status_code == 200
            # Reading its history is a POST, and passes the gate.
            assert (await client.post(path + "/history", json={"limit": 1})).json() == {"detail": "Checkpointer not available"}
    async with synth.sf() as session:
        assert await session.get(ThreadMetaRow, thread_id) is not None


@pytest.mark.asyncio
async def test_a_run_in_an_assignments_conversation_is_cancelled_by_its_requester_or_the_owner(synth, monkeypatch):
    row = await delegate(synth.work, synth.instance)
    thread_id, _admitted = await reserve(synth, ALICE, row)
    threads = ThreadMetaRepository(synth.sf, instance_authority=synth.authority)
    answers = {}
    for name, person, started_by in (("requester", BOB, "bob"), ("owner", ALICE, "bob"), ("colleague", BOB, "alice")):
        await in_hand_of(synth.sf, row, PrincipalRef("human", started_by))
        app = app_for(synth.agents, synth.authority, threads, monkeypatch, actor=person)
        app.add_exception_handler(Refusal, refusal_handler)
        run = await app.state.run_manager.create_or_reject(thread_id, "lead_agent", user_id=started_by)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            answer = await client.post(f"/api/threads/{thread_id}/runs/{run.run_id}/cancel")
            answers[name] = (answer.status_code, answer.json()["reason"] if answer.status_code >= 400 else None)
    assert answers == {"requester": (202, None), "owner": (202, None), "colleague": (403, "not-owner")}


@pytest.mark.asyncio
async def test_everyone_with_access_sees_gives_and_starts_assignments_and_nobody_else_does(synth, monkeypatch):
    """The owner alone changes, accepts and decides; whoever started an attempt, and the owner, stop it."""
    from app.gateway.routers import agent_instances as routes
    from app.gateway.routers import agent_work, human_input

    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr(agent_work, "_work_capacity", AsyncMock(return_value={}))
    launched = []

    async def launch(_body, thread_id, _request, *, work_attempt, **_kwargs):
        launched.append((thread_id, work_attempt.work_id))
        return SimpleNamespace(
            run_id=operation(),
            thread_id=thread_id,
            user_id="bob",
            status="running",
            idempotency_key="agent-work:" + work_attempt.attempt_id,
            metadata={"agent_work_id": work_attempt.work_id, "agent_work_attempt_id": work_attempt.attempt_id},
        )

    monkeypatch.setattr("app.gateway.services.start_run", launch)

    def client_for(person):
        app = request_app(synth.agents, actor=person, permissions=("agents:read", "agents:write", "runs:create"))
        app.state.agent_conversations = synth.authority
        app.add_exception_handler(Refusal, refusal_handler)
        app.include_router(agent_work.router)
        app.include_router(human_input.router)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    path = f"/api/agent-instances/{synth.instance.id}/work"
    async with client_for(BOB) as bob:
        given = (await bob.post(path, json={"operation_id": operation(), "objective": "Review", "success_criteria": "Explain"})).json()
        started = await bob.post(f"{path}/{given['id']}/activate", json={"operation_id": operation(), "expected_revision": 1, "expected_assignment_revision": 1})
        assert started.status_code == 200, started.text
        assert started.json()["thread_id"] == started.json()["attempt"]["thread_id"] and launched == [(started.json()["thread_id"], given["id"])]
        assert started.json()["attempt"]["conversation_readable"] is True
        named = await bob.post(f"{path}/{given['id']}/activate", json={"operation_id": operation(), "expected_revision": 1, "expected_assignment_revision": 1, "thread_id": "thread"})
        assert named.status_code == 422
        await in_hand_of(synth.sf, given, ALICE)
        for action in ({"action": "edit", "objective": "Other"}, {"action": "cancel"}, {"action": "reopen", "note": "n"}, {"action": "changes_requested", "note": "n"}, {"action": "reconcile_mandate", "note": "n"}):
            refused = await bob.post(f"{path}/{given['id']}/commands", json={"operation_id": operation(), "expected_revision": 2, "expected_assignment_revision": 1, **action})
            assert (refused.status_code, refused.json()["reason"], "owner_id" in refused.json()) == (403, "not-giver", False)
        priority = await bob.post(path, json={"operation_id": operation(), "objective": "Review", "success_criteria": "Explain", "priority": "urgent"})
        assert (priority.status_code, priority.json()["reason"]) == (403, "not-owner")
    for person in (ALICE, BOB):
        async with client_for(person) as client:
            assert [item["id"] for item in (await client.get(path)).json()["work"]] == [given["id"]]
            assert (await client.get(f"{path}/{given['id']}")).json()["objective"] == "Review"
            assert len((await client.get(f"{path}/{given['id']}/history")).json()["events"]) == 2
    async with client_for(CAROL) as carol:
        for method, url, body in (
            ("GET", path, None),
            ("GET", f"{path}/{given['id']}", None),
            ("GET", f"{path}/{given['id']}/history", None),
            ("POST", path, {"operation_id": operation(), "objective": "Review", "success_criteria": "Explain"}),
            ("POST", f"{path}/{given['id']}/activate", {"operation_id": operation(), "expected_revision": 2, "expected_assignment_revision": 1}),
        ):
            answer = await carol.request(method, url, json=body)
            assert (answer.status_code, answer.json()) == (404, {"detail": "This synth is not available.", "reason": "unavailable"})


@pytest.mark.asyncio
async def test_a_paused_synth_starts_nothing_and_says_who_resumes_it(synth):
    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    row = await delegate(synth.work, synth.instance, actor=BOB)
    async with synth.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, synth.instance.id)).status = "suspended"
    service = WorkExecution(synth.work)
    request = activation(None, row)
    for named in (request, None):
        with pytest.raises(WorkRefused) as refused:
            await service.require_startable(actor=BOB, instance_id=synth.instance.id, work_id=row["id"], request=named)
        assert (refused.value.reason, refused.value.status) == ("agent-not-active", 409)
        assert refused.value.detail == "Analyst is paused, so its tasks cannot start or change until alice resumes it."
    await leave_ownerless(synth.sf, synth.instance.id)
    with pytest.raises(WorkRefused) as refused:
        await delegate_as(synth, BOB)
    assert refused.value.detail == "Analyst is paused and has no owner, so its tasks cannot start or change until an administrator assigns an owner who resumes it."
    # Nothing of a refused start is left behind.
    async with synth.sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentConversationRow)) == 0


async def delegate_as(synth, actor, **fields):
    return await synth.work.delegate(actor=actor, instance_id=synth.instance.id, request=DelegateWork(operation_id=operation(), objective="Review", success_criteria="Explain", **fields))


@pytest.mark.asyncio
async def test_every_question_of_an_assignment_is_created_for_nobody_by_name(synth):
    """From the synth's tool, from the host's review request and from the owner: whoever has the task in hand is asked."""
    human, requests = HumanInput(synth.work), []
    asked = await delegate(synth.work, synth.instance, actor=BOB)
    _thread, admitted, record = await running(synth, BOB, asked)
    current = (await admitted.work.context(admitted))["work"]
    blocked = await admitted.work.report(
        admitted, ReportWork(operation_id=operation(), expected_revision=current["revision"], action="request_input", statement="Which guide?", purpose="information", reason="Unknown", expected_response="A name")
    )
    requests.append(blocked["human_input_request_id"])
    await admitted.work.finish(admitted, record, settled=True)
    reviewed = await delegate(synth.work, synth.instance, actor=BOB)
    _thread, admitted, record = await running(synth, BOB, reviewed)
    current = (await admitted.work.context(admitted))["work"]
    await admitted.work.report(admitted, ReportWork(operation_id=operation(), expected_revision=current["revision"], action="outcome", statement="Done"))
    await admitted.work.finish(admitted, record, settled=True)
    submitted = await synth.work.get(actor=BOB, instance_id=synth.instance.id, work_id=reviewed["id"])
    requests.append(submitted["human_input_request_id"])
    for task in (asked, reviewed):
        await in_hand_of(synth.sf, task, ALICE)
    own = await delegate(synth.work, synth.instance)
    body = CreateRequest(operation_id=operation(), expected_work_revision=1, expected_assignment_revision=1, purpose="decision", question="Which?", reason="Scope", expected_response="A choice")
    requests.append((await human.create(actor=ALICE, instance_id=synth.instance.id, work_id=own["id"], request=body))["id"])
    with pytest.raises(NotGiver):
        await human.create(actor=BOB, instance_id=synth.instance.id, work_id=own["id"], request=body.model_copy(update={"operation_id": operation()}))
    async with synth.sf() as session:
        assert set(await session.scalars(select(HumanInputRequestRow.stored_recipient_id))) == {None}
    # Whoever reads the task may answer or comment; its result waits for whoever has it in hand alone.
    question, _review, decision = requests
    assert {item["id"] for item in (await human.list(actor=ALICE))["requests"]} == set(requests)
    assert {item["id"] for item in (await human.list(actor=BOB))["requests"]} == {question, decision}
    assert {item["id"] for item in (await human.list(actor=BOB, view="all"))["requests"]} == set(requests)
    await leave_ownerless(synth.sf, synth.instance.id)
    with pytest.raises(NotGiver):
        await synth.work.command(actor=BOB, instance_id=synth.instance.id, work_id=own["id"], request=command(own, "cancel"))
    async with synth.sf() as session, session.begin():
        from deerflow.persistence.agent_instances.model import AgentInstanceRow

        row = await session.get(AgentInstanceRow, synth.instance.id)
        row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = "bob", None, None, None
    await set_access(synth.sf, synth.instance.id, BOB, "owner")
    for task in (asked, reviewed, own):
        await in_hand_of(synth.sf, task, BOB)
    assert {item["id"] for item in (await human.list(actor=BOB))["requests"]} == set(requests)


def test_no_telegram_act_passes_a_question_on():
    from app.telegram_bots.work_actions import request_for

    with pytest.raises(ValueError):
        request_for("route", {"operation_id": operation(), "action": "route", "expected_revision": 1, "expected_request_revision": 1, "recipient_id": "bob"})


@pytest.mark.asyncio
async def test_an_attempt_that_ran_in_someones_own_conversation_is_opened_only_by_its_people(synth):
    row, other = await delegate(synth.work, synth.instance), await delegate(synth.work, synth.instance)
    await reserve(synth, ALICE, other)
    own = await synth.authority.create(actor=ALICE, instance_id=synth.instance.id)
    admitted = await synth.authority.execution(actor=ALICE, thread_id=own["thread_id"])
    async with synth.sf() as session, session.begin():
        # An attempt from before assignments had their own conversation.
        session.add(
            AgentWorkAttemptRow(
                id=operation(),
                work_id=row["id"],
                activation_id=operation(),
                requester_id="alice",
                assignment_revision=1,
                instance_generation=1,
                definition_revision=row["definition_revision"],
                status="failed",
                thread_id=own["thread_id"],
                incarnation=admitted.thread_incarnation,
                request={"thread_id": own["thread_id"]},
            )
        )
    for person, readable in ((ALICE, True), (BOB, False)):
        attempts = {item["id"]: item["attempt"] for item in await synth.work.list(actor=person, instance_id=synth.instance.id)}
        assert {work_id: attempt["conversation_readable"] for work_id, attempt in attempts.items()} == {row["id"]: readable, other["id"]: True}
        fetched = (await synth.work.get(actor=person, instance_id=synth.instance.id, work_id=row["id"]))["attempt"]
        assert fetched["conversation_readable"] is readable
        # Whoever may not open a conversation is not told which it is, in a list or in one answer.
        shown = own["thread_id"] if readable else None
        assert (attempts[row["id"]]["thread_id"], fetched["thread_id"]) == (shown, shown)
        # An old attempt kept the conversation it was asked for in its request; that is no way round.
        assert [item["activation_request"] for item in (attempts[row["id"]], fetched)] == [{"thread_id": own["thread_id"]} if readable else {}] * 2
        assert readable or own["thread_id"] not in str(attempts) + str(fetched)
        assert attempts[other["id"]]["thread_id"] is not None


@pytest.mark.asyncio
async def test_a_source_is_given_from_the_library_the_assignments_or_company_shared_and_from_nowhere_else(synth):
    """A conversation's file is saved to the library first. Nothing else of the Home can be given either."""
    files = synth.agents.files
    other = await create(synth.agents, custody="company", shared_with=BOB)
    foreign = await delegate(AgentWork(synth.agents), other)
    earlier = await delegate(synth.work, synth.instance)
    shared = await files.create(actor=ALICE, name="Company shared", custody=Custody.company(), mode=MutationMode.NATIVE)
    private = await files.create(actor=ALICE, name="My files", custody=Custody.personal(ALICE), mode=MutationMode.NATIVE)
    home = synth.instance.home_id
    refused = [
        (home, "conversations/" + "c" * 32 + "/outputs/report.md"),
        (home, "before-upgrade/outputs/report.md"),
        (home, "outputs/report.md"),
        (home, "library"),
        (home, "assignments/" + earlier["id"]),
        (home, f"assignments/{foreign['id']}/outputs/report.md"),
        (other.home_id, "library/report.md"),
        (private.id, "report.md"),
        # Not everyone with access reads this company Space.
        (shared.id, "report.md"),
    ]
    for space_id, path in refused:
        with pytest.raises(WorkRefused) as raised:
            await delegate_as(synth, ALICE, sources=[WorkSource(space_id=space_id, path=path)])
        assert (path, raised.value.reason, raised.value.status) == (path, "source-not-shared", 409)
        assert raised.value.detail == "Only files from Analyst's library, from its tasks or from Company shared can be given to a task. Save the file to the library first."
    given = [WorkSource(space_id=home, path="library/guides/report.md"), WorkSource(space_id=home, path=f"assignments/{earlier['id']}/outputs/report.md")]
    record = await delegate_as(synth, BOB, sources=given)
    assert [source["path"] for source in record["sources"]] == [source.path for source in given]
    from deerflow.spaces.contract import Permission

    await files.registry.set_grant(actor=ALICE, space_id=shared.id, expected_generation=shared.generation, subject=BOB, permissions=Permission.READ, acknowledge_existing_data=True)
    from deerflow.features.resources import StorageFeatureLinkRow

    source = WorkSource(space_id=shared.id, path="shared/report.md")
    with pytest.raises(WorkRefused, match="Company shared"):
        await delegate_as(synth, BOB, sources=[source])
    async with synth.sf.begin() as session:
        session.add(StorageFeatureLinkRow(namespace="hm.company-space", key="company", space_id=shared.id))
    with pytest.raises(WorkRefused, match="Company shared"):
        await delegate_as(synth, BOB, sources=[WorkSource(space_id=shared.id, path="report.md")])
    assert (await delegate_as(synth, BOB, sources=[source]))["sources"][0]["space_id"] == shared.id


@pytest.mark.asyncio
async def test_the_synths_own_report_names_files_by_the_same_rule(synth):
    row = await delegate(synth.work, synth.instance)
    _thread, admitted, _record = await running(synth, ALICE, row)
    current = (await admitted.work.context(admitted))["work"]

    async def report(path):
        return await admitted.work.report(admitted, ReportWork(operation_id=operation(), expected_revision=current["revision"], action="outcome", statement="Done", sources=[WorkSource(space_id=synth.instance.home_id, path=path)]))

    with pytest.raises(WorkRefused) as raised:
        await report("conversations/" + "c" * 32 + "/report.md")
    assert raised.value.reason == "source-not-shared"
    assert (await report(f"assignments/{row['id']}/outputs/report.md"))["attempt"]["candidate"]["sources"][0]["kind"] == "space_file"


async def stored_before(synth, sources, **values):
    row = await delegate(synth.work, synth.instance)
    async with synth.sf() as session, session.begin():
        stored = await session.get(AgentWorkRow, row["id"])
        stored.sources = [source.model_dump() for source in sources]
        for key, value in values.items():
            setattr(stored, key, value)
    return await synth.work.get(actor=ALICE, instance_id=synth.instance.id, work_id=row["id"])


@pytest.mark.asyncio
async def test_sources_an_assignment_already_holds_stop_neither_its_start_nor_its_edit(synth):
    """The rule for a source tests what is given now; what is stored may name a place that is closed since."""
    private = await synth.agents.files.create(actor=ALICE, name="My files", custody=Custody.personal(ALICE), mode=MutationMode.NATIVE)
    held = [WorkSource(space_id=synth.instance.home_id, path="outputs/report.md"), WorkSource(space_id=private.id, path="report.md")]
    row = await stored_before(synth, held)
    added = WorkSource(space_id=synth.instance.home_id, path="library/guide.md")
    edited = await synth.work.command(actor=ALICE, instance_id=synth.instance.id, work_id=row["id"], request=command(row, "edit", sources=[*held, added]))
    assert edited["sources"][1] == {"kind": "unavailable", "current_contents": "not_checked"}
    assert [source["path"] for source in edited["sources"] if source["kind"] == "space_file"] == ["outputs/report.md", "library/guide.md"]
    async with synth.sf() as session:
        saved = await session.get(AgentWorkRow, row["id"])
        assert saved.sources == [source.model_dump() for source in (*held, added)]
    for moved in (WorkSource(space_id=synth.instance.home_id, path="outputs/other.md"), WorkSource(space_id=synth.instance.home_id, path="report.md")):
        with pytest.raises(WorkRefused) as raised:
            await synth.work.command(actor=ALICE, instance_id=synth.instance.id, work_id=row["id"], request=command(edited, "edit", sources=[*held, moved]))
        assert raised.value.reason == "source-not-shared"
    # Bob cannot read alice's own Space: he sees it as unavailable, and starts the work all the same.
    await in_hand_of(synth.sf, row, BOB)
    shown = await synth.work.get(actor=BOB, instance_id=synth.instance.id, work_id=row["id"])
    assert [source["kind"] for source in shown["sources"]] == ["space_file", "unavailable", "space_file"]
    _thread, admitted, record = await running(synth, BOB, shown)
    await admitted.work.validate(admitted)
    assert await admitted.work.finish(admitted, record, settled=True) == "succeeded"


@pytest.mark.asyncio
async def test_a_decision_does_not_wait_for_a_file_on_a_persons_own_space(synth):
    private = await synth.agents.files.create(actor=BOB, name="My files", custody=Custody.personal(BOB), mode=MutationMode.NATIVE)
    blocker = {"id": operation(), "revision": 1, "assignment_revision": 1, "kind": "decision", "question": "Which?", "sources": [{"kind": "space_file", "space_id": private.id, "path": "notes.md"}], "resolution": None}
    row = await stored_before(synth, [], blocker=blocker, status="blocked")
    decided = await synth.work.command(actor=ALICE, instance_id=synth.instance.id, work_id=row["id"], request=command(row, "decide", blocker_id=blocker["id"], blocker_revision=1, note="The second"))
    assert decided["status"] == "open" and decided["blocker"]["sources"] == [{"kind": "unavailable", "current_contents": "not_checked"}]


@pytest_asyncio.fixture
async def folder(synth, monkeypatch):
    """Alice's conversation with two files in its folder, on a Home with room."""
    files = synth.agents.files
    monkeypatch.setattr(files, "quota", AsyncMock(return_value={"available_bytes": 128 << 20, "available_inodes": 100}))
    chat = await synth.authority.create(actor=ALICE, instance_id=synth.instance.id)
    home = await files.registry.get(actor=synth.instance.principal, space_id=synth.instance.home_id)

    async def put(path, content):
        await files.write(actor=synth.instance.principal, space_id=home.id, expected_generation=home.generation, operation_id=operation(), path=path, content=content, create=True)

    root = "conversations/" + chat["thread_id"]
    for path in ("conversations", root, root + "/outputs", root + "/uploads"):
        try:
            await files.mkdir(actor=synth.instance.principal, space_id=home.id, expected_generation=home.generation, operation_id=operation(), path=path)
        except FileConflict:
            pass  # The Home's own layout made it already.
    await put(root + "/outputs/report.md", b"report")
    await put(root + "/uploads/report.md", b"notes")

    async def read(path):
        return await files.read(actor=synth.instance.principal, space_id=home.id, path=path, max_bytes=1 << 20)

    return SimpleNamespace(**vars(synth), thread_id=chat["thread_id"], read=read, put=put)


def giving(folder, *paths, **fields):
    return DelegateWork(operation_id=operation(), objective="Review", success_criteria="Explain", conversation_files=ConversationFiles(thread_id=folder.thread_id, paths=list(paths)), **fields)


@pytest.mark.asyncio
async def test_the_files_named_on_the_card_are_copied_to_the_assignment_once(folder):
    """The copies are the assignment's own: sources everyone with access opens, whatever becomes of the conversation."""
    request = giving(folder, "outputs/report.md", "uploads/report.md", sources=[WorkSource(space_id=folder.instance.home_id, path="library/guide.md")])
    record = await folder.work.delegate(actor=ALICE, instance_id=folder.instance.id, request=request, open_to_everyone=True)
    place = "assignments/" + record["id"]
    assert [source["path"] for source in record["sources"]] == ["library/guide.md", place + "/report.md", place + "/report (2).md"]
    assert [await folder.read(place + "/report.md"), await folder.read(place + "/report (2).md")] == [b"report", b"notes"]
    assert await folder.read(f"conversations/{folder.thread_id}/outputs/report.md") == b"report"
    async with folder.sf() as session:
        written = await session.scalar(select(func.count()).select_from(SpaceFileOperationRow))
        puts = [row for row in (await session.scalars(select(SpaceFileOperationRow))).all() if row.request["path"].startswith(place + "/") and row.request["action"] == "put"]
        assert len(puts) == 2 and {row.request["on_behalf_of"] for row in puts} == {"alice"} and {row.actor_id for row in puts} == {folder.instance.principal.subject_id}
    again = await folder.work.delegate(actor=ALICE, instance_id=folder.instance.id, request=request, open_to_everyone=True)
    assert again["id"] == record["id"] and again["sources"] == record["sources"]
    async with folder.sf() as session:
        assert await session.scalar(select(func.count()).select_from(SpaceFileOperationRow)) == written
        assert await session.scalar(select(func.count()).select_from(AgentWorkRow)) == 1
    assert (await folder.work.get(actor=BOB, instance_id=folder.instance.id, work_id=record["id"]))["sources"] == record["sources"]


@pytest.mark.asyncio
async def test_a_request_interrupted_after_its_files_were_copied_finishes_with_the_same_files(folder, monkeypatch):
    request, original = giving(folder, "outputs/report.md"), AgentWork._event

    async def lost(*_args, **_kwargs):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(AgentWork, "_event", lost)
    with pytest.raises(RuntimeError):
        await folder.work.delegate(actor=ALICE, instance_id=folder.instance.id, request=request)
    monkeypatch.setattr(AgentWork, "_event", original)
    record = await folder.work.delegate(actor=ALICE, instance_id=folder.instance.id, request=request)
    assert [source["path"] for source in record["sources"]] == [f"assignments/{record['id']}/report.md"]
    async with folder.sf() as session:
        written = [row for row in await session.scalars(select(SpaceFileOperationRow)) if row.request["path"].startswith("assignments")]
        assert len(written) == 1  # the file, whose arrival made the assignment's folder


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["another-person", "another-synth", "no-conversation", "missing", "a-folder", "refused-first"])
async def test_files_are_copied_only_from_a_conversation_the_person_reads_and_nothing_is_left_of_a_refusal(folder, case):
    actor, instance_id, request = ALICE, folder.instance.id, giving(folder, "outputs/report.md")
    expected, reason = AgentDenied, None
    if case == "another-person":
        actor = BOB
    elif case == "another-synth":
        instance_id = (await create(folder.agents, custody="company")).id
    elif case == "no-conversation":
        request = request.model_copy(update={"conversation_files": ConversationFiles(thread_id="t" * 32, paths=["outputs/report.md"])})
    elif case == "refused-first":
        request = giving(folder, "outputs/report.md", responsibility="unknown")
        expected, reason = Exception, "responsibility-unknown"
    else:
        request = giving(folder, "outputs/other.md" if case == "missing" else "outputs")
        expected, reason = Refusal, "not-found" if case == "missing" else "invalid-name"
    async with folder.sf() as session:
        before = await session.scalar(select(func.count()).select_from(SpaceFileOperationRow))
    with pytest.raises(expected) as raised:
        await folder.work.delegate(actor=actor, instance_id=instance_id, request=request)
    if reason is not None:
        assert raised.value.reason == reason
    async with folder.sf() as session:
        assert await session.scalar(select(func.count()).select_from(SpaceFileOperationRow)) == before
        assert await session.scalar(select(func.count()).select_from(AgentWorkRow)) == 0


async def record_move(folder, record):
    """Write the Home's record of the move of its earlier files, as the move itself does."""
    from deerflow.agent_instances import upgrade_move

    volume = await upgrade_move._volume(folder.agents.files, folder.instance.home_id)

    def write():
        with volume.filesystem() as filesystem:
            upgrade_record.write(filesystem, record)

    await asyncio.to_thread(write)
    folder.agents.files.moved_homes.clear()


@pytest.mark.asyncio
async def test_while_a_synths_earlier_files_are_being_moved_no_conversation_file_is_given(folder):
    """An assignment without one is given as ever, and the refusal leaves nothing."""
    await record_move(folder, upgrade_record.new(["outputs"]))
    with pytest.raises(ResidentFilesBusy) as raised:
        await folder.work.delegate(actor=ALICE, instance_id=folder.instance.id, request=giving(folder, "outputs/report.md"))
    assert (raised.value.reason, raised.value.status) == ("storage-busy", 409)
    async with folder.sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentWorkRow)) == 0
    assert (await delegate_as(folder, ALICE))["sources"] == []
    await record_move(folder, upgrade_record.complete())
    assert len((await folder.work.delegate(actor=ALICE, instance_id=folder.instance.id, request=giving(folder, "outputs/report.md")))["sources"]) == 1


CARD = {"objective": "Check the guide", "success_criteria": "Report verified gaps", "due_text": None, "due_at": None}


def test_a_card_names_files_of_the_runs_own_folder_and_is_refused_any_other():
    from langchain_core.messages import HumanMessage, ToolMessage
    from test_assignment_proposal import invoke

    from deerflow.agent_instances.chat_tools import ProposeAssignment

    messages = [HumanMessage(content="Review", additional_kwargs={"shows_cards": ["assignment_card"]})]
    named = ["/mnt/spaces/home/conversations/chat/outputs/report.md"]
    [card] = invoke(messages, files=named).update["messages"]
    assert card.artifact["assignment_card"]["draft"] == {**CARD, "files": named} | {"objective": "Check <the> guide"}
    assert named[0] in card.content
    refused = invoke(messages, files=["/mnt/user-data/shared/report.md"])
    assert isinstance(refused, ToolMessage) and refused.status == "error" and refused.artifact is None
    for files in (["report.md"], ["/mnt/spaces/home/../x"], ["/mnt/spaces/home/a", "/mnt/spaces/home/a"], [f"/mnt/spaces/home/{n}" for n in range(17)]):
        with pytest.raises(ValueError):
            ProposeAssignment.model_validate({**CARD, "files": files})
    # A card without files is stored as it always was, so that earlier ones still compare equal.
    assert ProposeAssignment.model_validate({**CARD, "files": []}).model_dump(mode="json") == CARD


@pytest.mark.parametrize("paths", [[], ["../secret"], ["/etc/passwd"], ["outputs//a"], ["a", "a"], [f"f{n}" for n in range(17)]])
def test_the_paths_of_conversation_files_are_bounded_and_canonical(paths):
    with pytest.raises(ValueError):
        ConversationFiles(thread_id="t" * 32, paths=paths)


def test_an_assignment_names_at_most_sixteen_files_however_they_are_given():
    sources = [WorkSource(space_id="a" * 32, path=f"library/{n}") for n in range(10)]
    files = ConversationFiles(thread_id="t" * 32, paths=[f"f{n}" for n in range(7)])
    with pytest.raises(ValueError):
        DelegateWork(operation_id=operation(), objective="o", success_criteria="s", sources=sources, conversation_files=files)
    assert DelegateWork(operation_id=operation(), objective="o", success_criteria="s", sources=sources[:9], conversation_files=files)


@pytest.mark.asyncio
async def test_no_route_lists_decides_or_shows_a_configuration_proposal(synth, monkeypatch):
    from app.gateway.routers import agent_instances as routes

    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    path = f"/api/agent-instances/{synth.instance.id}/proposals"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request_app(synth.agents)), base_url="http://test") as client:
        for method, url in (("GET", path), ("GET", f"{path}/p"), ("POST", f"{path}/p/decline"), ("POST", f"{path}/p/adopt")):
            assert (await client.request(method, url, json={} if method == "POST" else None)).json() == {"detail": "Not Found"}


@pytest.mark.parametrize("declared", ["version", "tool"])
def test_an_extension_that_declares_a_configuration_proposal_is_refused(declared):
    from deerflow_extension_api.plugins import ModelTool, PluginContribution

    from deerflow.extensions.registry import ExtensionRegistry

    async def handler(payload, context):
        return {}

    tool = ModelTool("propose", "Propose", {"type": "object"}, handler)
    fields = {"proposal_api_version": 1} if declared == "version" else {"proposal_tool": tool}
    registry = ExtensionRegistry()
    with registry.attributed_to("test"), pytest.raises(ValueError, match="no longer issues proposal tools"):
        registry.plugin(PluginContribution(namespace="example.proposals", title="Proposals", api_version=5, tools=(tool,), **fields))


@pytest.mark.asyncio
async def test_a_job_started_in_a_conversation_is_followed_up_for_the_person_who_asked_in_that_conversation(synth):
    """Its folder is that conversation's: it is the same thread, with no assignment."""
    chat = await synth.authority.create(actor=BOB, instance_id=synth.instance.id)
    asked = await synth.authority.execution(actor=BOB, thread_id=chat["thread_id"])
    follow_up = await synth.authority.execution(actor=BOB, thread_id=chat["thread_id"])
    assert follow_up.requester == BOB and follow_up.thread_id == asked.thread_id and follow_up.work is None
    assert follow_up.thread_paths == replace(asked, batch_mode="submit").thread_paths == replace(asked, batch_mode="submit").for_helper().thread_paths

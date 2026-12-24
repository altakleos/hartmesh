"""Sharing a synth with people and removing them: plain rows that restart nothing."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import func, select
from test_agent_instances import create, pending_creation, share
from test_agent_instances import instances as instances
from test_agent_kind_release import agents as release_agents
from test_agent_lifecycle import lifecycle_fixture
from test_bound_batch_lifecycle import admit, claim, mark, seed_source, submit
from test_bound_batch_lifecycle import repo as repo
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_synth_ownership import CAROL, client_for, make, no_owner, people, room, stored, utc, waits_for  # noqa: F401

from app.gateway.account_data import delete
from app.gateway.agent_sharing import stop_work_of
from app.gateway.auth.accounts import AccountsCommand
from app.gateway.auth.models import User
from deerflow.agent_instances.contract import AgentDenied, IsOwner, NotOwner, Ownerless, PersonUnavailable, SynthPrivate
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.ownership import hand_over
from deerflow.agent_instances.sharing import change_many, change_people, change_person, people_of
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.spaces.model import SpaceEventRow, SpaceGrantRow
from deerflow.persistence.subagent_batches.model import SubagentBatchRow
from deerflow.runtime.runs.manager import RunManager
from deerflow.runtime.runs.schemas import RunStatus
from deerflow.spaces.attachments import ResourceMount
from deerflow.spaces.contract import PrincipalRef


async def give(agents, agent, person, *, owner=ALICE):
    return await change_person(agents, actor=owner, instance_id=agent.id, user_id=person, share=True)


async def take(agents, agent, person, *, owner=ALICE):
    return await change_person(agents, actor=owner, instance_id=agent.id, user_id=person, share=False)


@pytest.mark.asyncio
async def test_a_share_records_who_shared_it_unseen_and_an_unshare_leaves_nothing(instances):
    agents, _files, sf, _catalog = instances
    agent, before = await create(agents), datetime.now(UTC)
    assert await give(agents, agent, "bob") == "done"
    _row, rows, _operations, _home = await stored(sf, agent)
    assert set(rows) == {"bob"}
    assert (rows["bob"].shared_by, rows["bob"].seen_at) == ("alice", None) and utc(rows["bob"].shared_at) >= before
    written = rows["bob"].shared_at
    assert await give(agents, agent, "bob") == "unchanged"
    assert (await stored(sf, agent))[1]["bob"].shared_at == written
    assert await take(agents, agent, "bob") == "done"
    assert await take(agents, agent, "bob") == "unchanged"
    assert (await stored(sf, agent))[1] == {}


@pytest.mark.asyncio
async def test_sharing_and_removing_leave_the_workspace_and_everybody_elses_work_alone(instances):
    agents, authority, sf, _lifecycle, attachments, provider, _memory = await lifecycle_fixture(instances)
    people(agents)
    agent = await create(agents, shared_with=BOB)
    home = await agents.files.registry.get(actor=agent.principal, space_id=agent.home_id)
    workspace = await attachments.attach(actor=agent.principal, incarnation=operation(), resources=[ResourceMount(home.id, home.generation, "home", writable=True)])
    chats = {person: await authority.create(actor=person, instance_id=agent.id) for person in (ALICE, BOB)}
    running = {person: await authority.execution(actor=person, thread_id=chat["thread_id"]) for person, chat in chats.items()}
    async with sf() as session:
        events = await session.scalar(select(func.count()).select_from(SpaceEventRow))
    await give(agents, agent, "carol")
    for execution in running.values():
        await execution.validate()
    await take(agents, agent, "carol")
    await take(agents, agent, "bob")
    await running[ALICE].validate()
    row, rows, operations, after = await stored(sf, agent)
    assert (row.generation, row.status, after.generation, rows, operations) == (agent.generation, "active", home.generation, {}, [])
    assert workspace.container_id in provider.containers
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(SpaceEventRow)) == events
        assert [held.subject_id for held in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == agent.home_id))] == [agent.principal.subject_id]
        assert await session.scalar(select(func.count()).select_from(AgentLifecycleRow)) == 0


@pytest.mark.asyncio
async def test_a_removed_person_opens_nothing_and_everything_of_theirs_comes_back_with_access(instances):
    agents, authority, _sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents, shared_with=BOB)
    chat = (await authority.create(actor=BOB, instance_id=agent.id))["thread_id"]
    running = await authority.execution(actor=BOB, thread_id=chat)
    await running.validate()
    await take(agents, agent, "bob")
    with pytest.raises(AgentDenied):
        await agents.get(actor=BOB, instance_id=agent.id)
    assert not await authority.allowed(actor=BOB, thread_id=chat)
    # A reply that escaped the cancel, at its next call, and one that starts now.
    with pytest.raises(AgentDenied):
        await running.validate()
    with pytest.raises(AgentDenied):
        await authority.execution(actor=BOB, thread_id=chat)
    with pytest.raises(AgentDenied):
        await authority.create(actor=BOB, instance_id=agent.id)
    assert await give(agents, agent, "bob") == "done"
    assert await authority.allowed(actor=BOB, thread_id=chat)
    await (await authority.execution(actor=BOB, thread_id=chat)).validate()


@pytest.mark.asyncio
async def test_a_run_whose_admission_waited_for_an_unshare_is_refused(instances, monkeypatch):
    """The admission rechecks the person's access under the row the unshare holds."""
    from deerflow.agent_instances import sharing

    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    if sf.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite has one writer")
    agent = await create(agents, shared_with=BOB)
    execution = await authority.execution(actor=BOB, thread_id=(await authority.create(actor=BOB, instance_id=agent.id))["thread_id"])
    held, proceed = asyncio.Event(), asyncio.Event()
    owned = agents.owned

    async def hold(*args):
        result = await owned(*args)
        held.set()
        await proceed.wait()
        return result

    monkeypatch.setattr(agents, "owned", hold)
    removing = asyncio.create_task(sharing.change_person(agents, actor=ALICE, instance_id=agent.id, user_id="bob", share=False))
    await asyncio.wait_for(held.wait(), 10)
    admitting = asyncio.create_task(authority.context_admission(execution))
    await asyncio.sleep(0.5)
    waited = not admitting.done()
    proceed.set()
    removed, admitted = await asyncio.gather(removing, admitting, return_exceptions=True)
    assert waited and removed == "done" and isinstance(admitted, AgentDenied)


@pytest.mark.asyncio
async def test_the_owner_is_neither_added_nor_removed_and_has_access_without_a_row(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents, shared_with=BOB)
    for share_it in (True, False):
        with pytest.raises(IsOwner) as refused:
            await change_person(agents, actor=ALICE, instance_id=agent.id, user_id="alice", share=share_it)
        assert (refused.value.status, refused.value.extra) == (409, {"user_id": "alice"})
    assert set((await stored(sf, agent))[1]) == {"bob"}
    assert (await agents.get(actor=ALICE, instance_id=agent.id)).access == "owner"
    assert await people_of(agents, actor=BOB, instance_id=agent.id) == {"owner_id": "alice", "people": [{"user_id": "bob"}]}


@pytest.mark.asyncio
async def test_only_a_person_whose_account_is_on_is_added_and_anybody_is_removed(instances):
    agents, _files, sf, _catalog = instances
    people(agents, off={"carol"})
    agent = await create(agents)
    for person in ("carol", "nobody", "not a person", "\x00"):
        with pytest.raises(PersonUnavailable) as refused:
            await give(agents, agent, person)
        assert refused.value.extra == {"user_id": person}
        assert await take(agents, agent, person) == "unchanged"
    await share(agents, agent, CAROL)
    assert await take(agents, agent, "carol") == "done"
    assert (await stored(sf, agent))[1] == {}


@pytest.mark.asyncio
async def test_sharing_is_the_owners_and_stops_without_one(instances, monkeypatch):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    people(agents)
    agent = await create(agents, shared_with=BOB)
    for share_it in (True, False):
        with pytest.raises(NotOwner):
            await change_person(agents, actor=BOB, instance_id=agent.id, user_id="carol", share=share_it)
        with pytest.raises(AgentDenied):
            await change_person(agents, actor=CAROL, instance_id=agent.id, user_id="carol", share=share_it)
    pending = await pending_creation(agents)
    with pytest.raises(AgentDenied):
        await give(agents, pending, "bob")
    await no_owner(sf, agent)
    with pytest.raises(Ownerless):
        await take(agents, agent, "bob", owner=BOB)
    async with client_for(agents, authority, sf, monkeypatch, BOB) as client:
        # Nobody leaves a synth by themselves either, but everyone sees who is on its list.
        answer = await client.delete(f"/api/agent-instances/{agent.id}/sharing/bob")
        assert (answer.status_code, answer.json()["reason"]) == (409, "ownerless")
        assert (await client.get(f"/api/agent-instances/{agent.id}/sharing")).json() == {"owner_id": None, "people": [{"user_id": "bob"}]}
        assert (await client.get(f"/api/agent-instances/{agent.id}/grants")).status_code in {404, 405}
    assert set((await stored(sf, agent))[1]) == {"bob"}


@pytest.mark.asyncio
async def test_the_first_share_and_the_last_unshare_change_nothing_else_about_a_shared_synth(instances, monkeypatch):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        path = f"/api/agent-instances/{agent.id}"
        seen = []
        for change in (None, "PUT", "DELETE"):
            if change is not None:
                assert (await client.request(change, path + "/sharing/bob")).json() == {"outcome": "done"}
            document = (await client.get(path)).json()
            listed = (await client.get("/api/agent-instances")).json()["instances"]
            assert [row["shared_count"] for row in listed] == [document["shared_count"]]
            seen.append((document.pop("shared_count"), [row["user_id"] for row in (await client.get(path + "/sharing")).json()["people"]], document))
    assert [(count, listed) for count, listed, _document in seen] == [(0, []), (1, ["bob"]), (0, [])]
    assert seen[0][2] == seen[1][2] == seen[2][2] and seen[0][2]["sharing"] == "shared"


@pytest.mark.asyncio
async def test_a_synth_is_new_to_a_person_until_they_saw_it_and_says_who_shared_it(instances, monkeypatch):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    await give(agents, agent, "bob")

    async def seen_by(person):
        async with client_for(agents, authority, sf, monkeypatch, person) as client:
            [row] = (await client.get("/api/agent-instances")).json()["instances"]
            detail = (await client.get(f"/api/agent-instances/{agent.id}")).json()
        assert {name: detail[name] for name in row} == row
        return row["access"], row["shared_by"], row["shared_at"] is not None, row["is_new"], row["shared_count"]

    assert await seen_by(ALICE) == ("owner", None, False, False, 1)
    assert await seen_by(BOB) == ("shared", "alice", True, True, 1)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceGrantRow, (agent.id, "bob"))).seen_at = datetime.now(UTC)
    assert await seen_by(BOB) == ("shared", "alice", True, False, 1)
    await hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob")
    assert await seen_by(BOB) == ("owner", None, False, True, 1)
    assert await seen_by(ALICE) == ("shared", "alice", True, False, 1)


@pytest.mark.asyncio
async def test_a_private_synth_is_not_shared_and_only_its_owner_is_told_why(instances, monkeypatch):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent, shared = await create(agents), await create(agents)
    await make(sf, agent, sharing="private")
    for share_it in (True, False):
        with pytest.raises(SynthPrivate):
            await change_person(agents, actor=ALICE, instance_id=agent.id, user_id="bob", share=share_it)
    bulk = {"instance_ids": [agent.id, shared.id], "add": ["bob"]}
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        answer = await client.put(f"/api/agent-instances/{agent.id}/sharing/bob")
        assert (answer.status_code, answer.json()) == (409, {"detail": "A private synth cannot be shared or handed to another person.", "reason": "synth-private"})
        results = (await client.post("/api/agent-instances/sharing", json=bulk)).json()["results"]
        assert results == [
            {"instance_id": agent.id, "outcome": "refused", "reason": "synth-private"},
            {"instance_id": shared.id, "outcome": "done", "people": [{"user_id": "bob", "change": "add", "outcome": "done"}]},
        ]
        assert (await client.get(f"/api/agent-instances/{agent.id}")).json()["shared_count"] == 0
    async with client_for(agents, authority, sf, monkeypatch, BOB) as client:
        for method in ("PUT", "DELETE"):
            answer, unknown = [await client.request(method, f"/api/agent-instances/{identifier}/sharing/bob") for identifier in (agent.id, "f" * 32)]
            assert (answer.status_code, answer.content) == (unknown.status_code, unknown.content) == (404, b'{"detail":"This synth is not available.","reason":"unavailable"}')
        results = (await client.post("/api/agent-instances/sharing", json={**bulk, "instance_ids": [agent.id, "f" * 32]})).json()["results"]
        assert results == [{"instance_id": identifier, "outcome": "refused", "reason": "unavailable"} for identifier in (agent.id, "f" * 32)]
    assert (await stored(sf, agent))[1] == {}


@pytest.mark.asyncio
async def test_a_bulk_change_answers_each_synth_in_order_and_one_refusal_undoes_nothing_elsewhere(instances, monkeypatch):
    """A synth of somebody else answers as an unknown one, even when it is shared with the caller."""
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    people(agents, off={"carol"})
    first, second, others = await create(agents, shared_with=BOB), await create(agents), await create(agents, actor=BOB, shared_with=ALICE)
    agents.directory.human = agents.directory.human
    ids = [second.id, others.id, "f" * 32, first.id]
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        answer = await client.post("/api/agent-instances/sharing", json={"instance_ids": ids, "add": ["bob", "carol", "alice"], "remove": ["dana"]})
    assert answer.status_code == 200
    changes = [
        {"user_id": "bob", "change": "add", "outcome": "done"},
        {"user_id": "carol", "change": "add", "outcome": "refused", "reason": "person-unavailable"},
        {"user_id": "alice", "change": "add", "outcome": "refused", "reason": "is-owner"},
        {"user_id": "dana", "change": "remove", "outcome": "unchanged"},
    ]
    assert answer.json() == {
        "results": [
            {"instance_id": second.id, "outcome": "done", "people": changes},
            {"instance_id": others.id, "outcome": "refused", "reason": "unavailable"},
            {"instance_id": "f" * 32, "outcome": "refused", "reason": "unavailable"},
            {"instance_id": first.id, "outcome": "unchanged", "people": [{**changes[0], "outcome": "unchanged"}, *changes[1:]]},
        ]
    }
    assert "Analyst" not in answer.text
    assert [set((await stored(sf, agent))[1]) for agent in (first, second, others)] == [{"bob"}, {"bob"}, {"alice"}]
    results = await change_many(agents, actor=ALICE, instance_ids=[first.id, second.id], remove=["bob"])
    assert [entry["outcome"] for entry in results] == ["done", "done"]
    assert [set((await stored(sf, agent))[1]) for agent in (first, second)] == [set(), set()]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"instance_ids": [], "add": ["bob"]},
        {"instance_ids": [f"{n:032x}" for n in range(101)], "add": ["bob"]},
        {"instance_ids": ["f" * 32, "f" * 32], "add": ["bob"]},
        {"instance_ids": ["f" * 32]},
        {"instance_ids": ["f" * 32], "add": ["bob", "bob"]},
        {"instance_ids": ["f" * 32], "add": ["bob"], "remove": ["bob"]},
        {"instance_ids": ["f" * 32], "add": [f"person-{n}" for n in range(51)]},
        {"instance_ids": ["f" * 32], "remove": [f"person-{n}" for n in range(51)]},
        {"instance_ids": ["f" * 32], "add": ["bob"], "permissions": 1},
        {"add": ["bob"]},
    ],
)
async def test_a_bulk_request_outside_its_bounds_is_refused_whole(instances, monkeypatch, body):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    body = {**body, "instance_ids": [agent.id if identifier == "f" * 32 else identifier for identifier in body["instance_ids"]]} if "instance_ids" in body else body
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        assert (await client.post("/api/agent-instances/sharing", json=body)).status_code == 422
    assert (await stored(sf, agent))[1] == {}


@pytest.mark.asyncio
async def test_the_largest_bulk_request_is_answered(instances, monkeypatch):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    body = {"instance_ids": [agent.id, *(f"{n:032x}" for n in range(99))], "add": ["bob", *(f"person-{n}" for n in range(49))], "remove": [f"other-{n}" for n in range(50)]}
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        answer = await client.post("/api/agent-instances/sharing", json=body)
    assert answer.status_code == 200 and len(answer.json()["results"]) == 100 and len(answer.json()["results"][0]["people"]) == 100


@pytest.mark.asyncio
async def test_the_lifecycle_has_no_sharing_action(instances, monkeypatch):
    agents, authority, sf, lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    request = {"generation": agent.generation, "operation_id": operation(), "action": "grant", "member_id": "bob", "permissions": 1}
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        assert (await client.post(f"/api/agent-instances/{agent.id}/lifecycle", json=request)).status_code == 422
    with pytest.raises(ValueError):
        await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action="grant")
    _row, rows, operations, _home = await stored(sf, agent)
    assert (rows, operations) == ({}, [])


@pytest.mark.asyncio
async def test_a_hand_over_never_gives_a_private_synth_a_row(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    await make(sf, agent, sharing="private")
    for call in (
        hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob"),
        give(agents, agent, "bob"),
        change_people(agents, actor=ALICE, instance_id=agent.id, add=["bob"]),
    ):
        with pytest.raises(SynthPrivate):
            await call
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentInstanceGrantRow)) == 0


@pytest.mark.asyncio
async def test_a_removed_persons_reply_stops_and_nobody_elses(instances, monkeypatch):
    """The person's own runs on this synth alone: not another person's, not theirs elsewhere."""
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    people(agents)
    agent, other = await create(agents), await create(agents)
    await share(agents, agent, BOB, CAROL)
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:
        manager = client._transport.app.state.run_manager
        runs = {}
        for name, person, instance in (("theirs", "bob", agent), ("in-bulk", "carol", agent), ("owners", "alice", agent), ("elsewhere", "bob", other)):
            record = await manager.create(f"thread-{name}", user_id=person, metadata={"agent_instance_id": instance.id})
            record.status, record.task = type(record.status).running, asyncio.create_task(asyncio.sleep(60))
            runs[name] = record
        try:
            assert (await client.delete(f"/api/agent-instances/{agent.id}/sharing/bob")).json() == {"outcome": "done"}
            await asyncio.sleep(0)
            assert {name: record.abort_event.is_set() for name, record in runs.items()} == {"theirs": True, "in-bulk": False, "owners": False, "elsewhere": False}
            answer = await client.post("/api/agent-instances/sharing", json={"instance_ids": [agent.id, other.id], "remove": ["carol"]})
            assert [entry["outcome"] for entry in answer.json()["results"]] == ["done", "unchanged"]
            await asyncio.sleep(0)
            assert {name: record.task.cancelled() for name, record in runs.items()} == {"theirs": True, "in-bulk": True, "owners": False, "elsewhere": False}
        finally:
            for record in runs.values():
                record.task.cancel()
            await asyncio.gather(*(record.task for record in runs.values()), return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("bulk", [False, True])
async def test_an_unshare_sent_again_stops_a_reply_the_first_one_did_not(instances, monkeypatch, bulk):
    agents, authority, sf, _lifecycle, _attachments, _provider, _memory = await lifecycle_fixture(instances)
    people(agents)
    agent = await create(agents)
    await share(agents, agent, BOB)
    async with client_for(agents, authority, sf, monkeypatch, ALICE) as client:

        async def unshare():
            if bulk:
                return (await client.post("/api/agent-instances/sharing", json={"instance_ids": [agent.id], "remove": ["bob"]})).json()["results"][0]["people"][0]["outcome"]
            return (await client.delete(f"/api/agent-instances/{agent.id}/sharing/bob")).json()["outcome"]

        assert await unshare() == "done"
        # A reply that escaped the first cancel, as when a cancel request failed.
        manager = client._transport.app.state.run_manager
        record = await manager.create("thread-escaped", user_id="bob", metadata={"agent_instance_id": agent.id})
        record.status, record.task = type(record.status).running, asyncio.create_task(asyncio.sleep(60))
        try:
            assert await unshare() == "unchanged"
            await asyncio.sleep(0)
            assert record.abort_event.is_set()
        finally:
            record.task.cancel()
            await asyncio.gather(record.task, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_removed_persons_runs_of_another_process_and_their_large_jobs_are_asked_to_stop(repo):  # noqa: F811
    await seed_source(repo)
    await submit(repo)
    runs = RunRepository(repo._sf)
    async with repo._sf.begin() as session:
        session.add(RunRow(run_id="attempt", thread_id="work", user_id="owner", status="running", metadata_json={"agent_instance_id": "agent-1", "agent_work_attempt_id": "a"}))
        session.add(RunRow(run_id="other-person", thread_id="thread-2", user_id="colleague", status="running", metadata_json={"agent_instance_id": "agent-1"}))
        session.add(RunRow(run_id="other-synth", thread_id="thread-3", user_id="owner", status="running", metadata_json={"agent_instance_id": "agent-2"}))
        session.add(RunRow(run_id="ordinary", thread_id="thread-4", user_id="owner", status="running", metadata_json={}))
    state = SimpleNamespace(run_manager=RunManager(store=runs), run_store=runs, subagent_batch_repo=repo, agent_conversations=AgentConversations(None, session_factory=repo._sf))
    await stop_work_of(SimpleNamespace(state=state), "agent-1", ["owner"])
    async with repo._sf() as session:
        asked = {row.run_id for row in await session.scalars(select(RunRow)) if row.cancel_action == "interrupt"}
        job = await session.get(SubagentBatchRow, "batch")
    assert asked == {"run", "attempt"}
    assert (job.status, job.continuation_status) == ("cancelled", "cancelled")


@pytest.mark.asyncio
async def test_a_reply_this_process_runs_stops_at_once_over_the_stored_runs(repo):  # noqa: F811
    runs = RunRepository(repo._sf)
    manager = RunManager(store=runs)
    records = {}
    for person in ("owner", "colleague"):
        records[person] = await manager.create(f"thread-{person}", user_id=person, metadata={"agent_instance_id": "agent-1"})
        await manager.set_status(records[person].run_id, RunStatus.running)
        records[person].task = asyncio.create_task(asyncio.sleep(60))
    state = SimpleNamespace(run_manager=manager, run_store=runs, subagent_batch_repo=None, agent_conversations=None)
    try:
        await stop_work_of(SimpleNamespace(state=state), "agent-1", ["owner"])
        await asyncio.sleep(0)
        assert {person: record.task.cancelled() for person, record in records.items()} == {"owner": True, "colleague": False}
        async with repo._sf() as session:
            assert {row.user_id: row.cancel_action for row in await session.scalars(select(RunRow).where(RunRow.run_id.in_([record.run_id for record in records.values()])))} == {"owner": "interrupt", "colleague": None}
    finally:
        for record in records.values():
            record.task.cancel()
        await asyncio.gather(*(record.task for record in records.values()), return_exceptions=True)


@pytest.mark.asyncio
async def test_a_removed_persons_follow_up_reply_stops_with_its_job(repo):  # noqa: F811
    await seed_source(repo)
    await submit(repo)
    await mark(repo, "run", "success")
    await admit(repo, await claim(repo), "follow-up")
    runs = RunRepository(repo._sf)
    state = SimpleNamespace(run_manager=RunManager(store=runs), run_store=runs, subagent_batch_repo=repo, agent_conversations=AgentConversations(None, session_factory=repo._sf))
    await stop_work_of(SimpleNamespace(state=state), "agent-1", ["owner"])
    async with repo._sf() as session:
        assert (await session.get(RunRow, "follow-up")).cancel_action == "interrupt"
        assert (await session.get(SubagentBatchRow, "batch")).continuation_status == "cancelled"


@pytest.mark.asyncio
async def test_a_share_waits_for_the_person_it_adds_and_an_unshare_for_nobody(instances):
    """The person's key is what a seat release of theirs holds; removing them takes none."""
    agents, _files, sf, _catalog = instances
    if sf.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite has one writer")
    agent = await create(agents)
    lock = ("SELECT pg_advisory_xact_lock(hashtext(:key))", {"key": "agent-personal:bob"})
    assert await waits_for(sf, *lock, lambda: change_many(agents, actor=ALICE, instance_ids=[agent.id], add=["bob"])) == (
        True,
        [{"instance_id": agent.id, "outcome": "done", "people": [{"user_id": "bob", "change": "add", "outcome": "done"}]}],
    )
    assert await waits_for(sf, *lock, lambda: take(agents, agent, "bob")) == (False, "done")


@pytest.mark.asyncio
@pytest.mark.parametrize("bulk", [False, True])
@pytest.mark.parametrize("first", ["share", "release"])
async def test_a_share_that_races_the_seat_release_of_the_person_leaves_them_no_row(account_storage, monkeypatch, first, bulk):  # noqa: F811
    app, accounts, sf, _files, _catalog, _company = account_storage
    if sf.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite has one writer")
    owner, create_agent = await release_agents(account_storage, monkeypatch)
    agents, actor = app.state.agent_instances, PrincipalRef("human", str(owner.id))
    agent = await create_agent("company")
    person = await accounts.create_user(User(email="leaving@example.com", password_hash="fixture"))
    subject = str(person.id)
    command = AccountsCommand(accounts, tokens=None, schedules=None)

    async def share_with():
        if bulk:
            [result] = await change_many(agents, actor=actor, instance_ids=[agent.id], add=[subject])
            [changed] = result["people"]
            return changed["outcome"], changed.get("reason")
        try:
            return await change_person(agents, actor=actor, instance_id=agent.id, user_id=subject, share=True), None
        except PersonUnavailable as exc:
            return "refused", exc.reason

    async def release():
        result = await command.run("release-seat", account_id=subject)
        assert result["released"] == subject
        return "released"

    held, proceed = asyncio.Event(), asyncio.Event()
    if first == "share":
        owned = agents.owned

        async def hold(*args):
            # The person's account is off from here, and the share has read them as on.
            result = await owned(*args)
            held.set()
            await proceed.wait()
            return result

        monkeypatch.setattr(agents, "owned", hold)
        on = agents.directory.account_on

        async def still_on(user_id, session=None):
            return True if user_id == subject else await on(user_id, session)

        monkeypatch.setattr(agents.directory, "account_on", still_on)
        await command.run("disable", account_id=subject)
        tasks = [asyncio.create_task(share_with())]
        await asyncio.wait_for(held.wait(), 10)
        tasks.append(asyncio.create_task(release()))
    else:
        await command.run("disable", account_id=subject)
        purge = delete._purge_search_rows

        async def hold(*args):
            held.set()
            await proceed.wait()
            return await purge(*args)

        monkeypatch.setattr(delete, "_purge_search_rows", hold)
        tasks = [asyncio.create_task(release())]
        await asyncio.wait_for(held.wait(), 10)
        tasks.append(asyncio.create_task(share_with()))
    await asyncio.sleep(0.5)
    waited = not tasks[1].done()
    proceed.set()
    outcomes = await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), 30)
    assert waited and outcomes == ([("done", None), "released"] if first == "share" else ["released", ("refused", "person-unavailable")])
    async with sf() as session:
        assert list(await session.scalars(select(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == subject))) == []
        assert (await session.get(AgentInstanceRow, agent.id)).status == "active"


@pytest.mark.asyncio
async def test_a_share_and_a_hand_over_of_one_synth_end_in_one_consistent_state(instances):
    agents, _files, sf, _catalog = instances
    people(agents)
    agent = await create(agents)
    results = await asyncio.gather(
        hand_over(agents, actor=ALICE, instance_id=agent.id, operation_id=operation(), owner_id="bob"),
        give(agents, agent, "bob"),
        give(agents, agent, "carol"),
        return_exceptions=True,
    )
    assert results[0].owner_id == "bob"
    assert all(result == "done" or isinstance(result, NotOwner) for result in results[1:])
    row, rows, _operations, _home = await stored(sf, agent)
    assert row.owner_id == "bob" and set(rows) == {"alice"} | ({"carol"} if results[2] == "done" else set())

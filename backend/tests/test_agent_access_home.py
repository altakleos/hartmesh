"""People reach a synth's Home by the host: no person has a Space grant on it."""

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import select
from test_agent_access_answers import surface as surface
from test_agent_instances import create, definition, set_access
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture

from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.work import AgentWork
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow
from deerflow.persistence.spaces.model import SpaceEventRow, SpaceGrantRow, SpaceRow
from deerflow.spaces.attachments import HUMAN_FENCE_REASONS, ResourceMount, SpaceAttachments
from deerflow.spaces.contract import Permission, SpaceConflict, SpaceDenied

PATH = "/api/agent-instances/"


async def _grants(sf, agent):
    async with sf() as session:
        return {(row.principal_kind, row.subject_id): row.permissions for row in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == agent.home_id))}


def _principal_alone(agent):
    return {("nonhuman", agent.principal.subject_id): 19}


@pytest.mark.asyncio
@pytest.mark.parametrize("custody", ["personal", "company"])
async def test_creating_a_synth_gives_only_its_own_principal_a_grant_on_its_home(instances, custody):
    agents, _files, sf, _catalog = instances
    agent = await create(agents, custody=custody)
    assert await _grants(sf, agent) == _principal_alone(agent)
    async with sf() as session:
        home = await session.get(SpaceRow, agent.home_id)
        assert (home.custody_kind, home.custodian_kind, home.custodian_id) == ("company", None, None)
        events = [(event.action, event.actor_kind, event.actor_id, event.details) for event in await session.scalars(select(SpaceEventRow).where(SpaceEventRow.space_id == agent.home_id).order_by(SpaceEventRow.generation))]
        assert events == [("grant", "human", "alice", {"subject_kind": "nonhuman", "subject_id": agent.principal.subject_id, "permissions": 19})]
        assert (await session.get(AgentInstanceRow, agent.id)).status == "active"


@pytest.mark.asyncio
async def test_the_owner_saves_reads_and_removes_files_with_no_space_grant(surface):
    await set_access(surface.sf, surface.agent.id, BOB, "owner")
    home, browser = f"{PATH}{surface.agent.id}/home", f"/api/file-browser/v1/agents/{surface.agent.id}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        key = operation()
        saved = await client.put(home + "/operations/content", params={"path": "plan.txt", "operation_id": key}, content=b"plan")
        assert saved.status_code == 200, saved.text
        assert (await client.get(f"{home}/operations/{key}")).json()["status"] == "complete"
        assert (await client.get(browser + "/content", params={"path": "plan.txt", "download": True})).content == b"plan"
        assert (await client.get(browser + "/text", params={"path": "plan.txt"})).json()["text"] == "plan"
        assert "plan.txt" in {entry["path"] for entry in (await client.get(browser + "/folder")).json()["files"]}
        fact = await client.post(f"{PATH}{surface.agent.id}/memory/facts", json={"content": "Kept"})
        assert fact.status_code == 201, fact.text
        assert [row["content"] for row in (await client.get(f"{PATH}{surface.agent.id}/memory")).json()["facts"]] == ["Kept"]
        removed = await client.post(home + "/files", json={"operation_id": operation(), "action": "remove", "path": "plan.txt"})
        assert removed.status_code == 200, removed.text
    async with surface.sf() as session:
        rows = (await session.scalars(select(SpaceFileOperationRow).where(SpaceFileOperationRow.space_id == surface.agent.home_id, SpaceFileOperationRow.actor_kind == "nonhuman"))).all()
        mine = [row for row in rows if row.request.get("on_behalf_of")]
        assert len(mine) == 2 and {(row.actor_id, row.request["on_behalf_of"]) for row in mine} == {(surface.agent.principal.subject_id, "bob")}
    assert await _grants(surface.sf, surface.agent) == _principal_alone(surface.agent)


@pytest.mark.asyncio
@pytest.mark.parametrize("held,status,detail", [(None, 404, "This synth is not available."), ("shared", 403, "Only alice, who owns Analyst, can do this.")])
async def test_a_space_grant_to_write_saves_nothing_for_a_person_who_is_not_the_owner(surface, held, status, detail):
    await set_access(surface.sf, surface.agent.id, BOB, held)
    async with surface.sf() as session, session.begin():
        session.add(SpaceGrantRow(space_id=surface.agent.home_id, principal_kind="human", subject_id="bob", permissions=27))
    home = f"{PATH}{surface.agent.id}/home"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for answer in (
            await client.put(home + "/content", params={"path": "stray.txt", "operation_id": operation()}, content=b"stray"),
            await client.post(home + "/files", json={"operation_id": operation(), "action": "mkdir", "path": "stray"}),
        ):
            assert (answer.status_code, answer.json()["detail"]) == (status, detail)
    with pytest.raises(FileNotFoundError):
        await surface.agents.files.read(actor=surface.agent.principal, space_id=surface.agent.home_id, path="library/stray.txt", max_bytes=10)


@pytest.mark.asyncio
async def test_a_person_without_access_reads_nothing_through_a_space_grant_left_on_a_home(surface):
    """What an older version stored gives nobody a way round the access that decides now."""
    async with surface.sf() as session, session.begin():
        session.add(SpaceGrantRow(space_id=surface.agent.home_id, principal_kind="human", subject_id="bob", permissions=27))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for path in ("folder", "selection?path=note.txt", "text?path=note.txt", "content?path=note.txt"):
            answer = await client.get(f"/api/file-browser/v1/agents/{surface.agent.id}/{path}")
            assert (answer.status_code, answer.json()) == (404, {"detail": "This synth is not available.", "reason": "unavailable"})


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["suspend", "delete"])
async def test_the_owner_pauses_and_deletes_over_http_with_no_space_grant(surface, action):
    await set_access(surface.sf, surface.agent.id, BOB, "owner")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        body = {"operation_id": operation(), "generation": surface.agent.generation, "action": action}
        answer = await client.post(f"{PATH}{surface.agent.id}/lifecycle", json=body)
        assert answer.status_code == 200 and answer.json()["complete"], answer.text
        again = await client.post(f"{PATH}{surface.agent.id}/lifecycle", json=body)
        assert again.status_code == 200 and again.json()["instance"]["status"] == ("suspended" if action == "suspend" else "deleted")


async def _with_workspace(agents, attachments, agent):
    home = await agents.files.registry.get(actor=agent.principal, space_id=agent.home_id)
    return await attachments.attach(actor=agent.principal, incarnation=operation(), resources=[ResourceMount(home.id, home.generation, "home", writable=True)])


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["suspend", "delete", "adopt", "share", "unshare"])
async def test_each_action_stores_the_fence_event_and_operation_it_always_stored(instances, action):
    agents, _authority, sf, lifecycle, attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents, custody="company", shared_with=BOB if action == "unshare" else None)
    writer = await _with_workspace(agents, attachments, agent)
    async with sf() as session:
        home_generation = (await session.get(SpaceRow, agent.home_id)).generation
    key = operation()
    fields = {"adopt": {"definition": definition(soul="Revised.")}, "share": {"member": BOB, "permissions": 3}, "unshare": {"member": BOB, "permissions": 0}}.get(action, {})
    name = "grant" if action in {"share", "unshare"} else action
    done = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=key, action=name, **fields)
    assert done["complete"], done
    async with sf() as session:
        attachment = await session.get(SpaceAttachmentRow, writer.id)
        assert (attachment.phase, attachment.fenced_by_kind, attachment.fenced_by_id, attachment.fence_reason) == ("fenced", "human", "alice", "lifecycle")
        assert attachment.fence_reason in HUMAN_FENCE_REASONS and SpaceAttachments._closure_reason(attachment, None) == "lifecycle"
        row = await session.get(AgentLifecycleRow, (agent.id, key))
        assert (row.actor_id, row.resolved_by, row.phase, row.generation, row.home_id, row.attachment_ids) == ("alice", "alice", "complete", agent.generation, agent.home_id, [writer.id])
        events = (await session.scalars(select(SpaceEventRow).where(SpaceEventRow.space_id == agent.home_id, SpaceEventRow.generation > home_generation).order_by(SpaceEventRow.generation))).all()
        assert {(event.actor_kind, event.actor_id) for event in events} <= {("human", "alice")}
        stored = {(event.action, tuple(sorted(event.details.items()))) for event in events}
        # Sharing writes no file half: what a person reaches is read from the row itself.
        assert stored == ({("delete", (("cause", "agent-deleted"), ("retained_backups", False), ("retained_binding", True)))} if action == "delete" else set())
        if name == "grant":
            assert (await session.get(AgentInstanceGrantRow, (agent.id, "bob")) is not None) is (action == "share")
    assert await _grants(sf, agent) == _principal_alone(agent)


@pytest.mark.asyncio
async def test_resume_and_abandon_need_no_space_grant_and_name_the_person(instances, monkeypatch):
    agents, _authority, sf, lifecycle, attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    paused = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action="suspend")
    key = operation()
    resumed = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=paused["instance"].generation, operation_id=key, action="restore")
    assert resumed["instance"].status == "active"
    async with sf() as session:
        assert (await session.get(AgentLifecycleRow, (agent.id, key))).resolved_by == "alice"
    stuck = operation()
    ready, calls = lifecycle._grant_ready, []

    async def refuse_last(session, *args):
        calls.append(True)
        if len(calls) > 1:
            raise SpaceConflict("held before completion")
        await ready(session, *args)

    monkeypatch.setattr(lifecycle, "_grant_ready", refuse_last)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).sharing = "shared"
    held = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=resumed["instance"].generation, operation_id=stuck, action="grant", member=BOB, permissions=3)
    assert held["complete"] is False
    monkeypatch.setattr(lifecycle, "_grant_ready", ready)
    answer = await lifecycle.abandon(actor=ALICE, instance_id=agent.id, expected_generation=held["instance"].generation, operation_id=stuck)
    assert answer["abandoned"]
    async with sf() as session:
        row = await session.get(AgentLifecycleRow, (agent.id, stuck))
        assert (row.phase, row.actor_id, row.resolved_by) == ("abandoned", "alice", "alice")
        assert await session.get(AgentInstanceGrantRow, (agent.id, "bob")) is None
    assert attachments.uncontained == {}


@pytest.mark.asyncio
async def test_a_person_with_access_cannot_use_the_generic_file_grants_of_a_home(instances):
    agents, files, sf, _catalog = instances
    agent = await create(agents, shared_with=BOB)
    for person in (ALICE, BOB):
        with pytest.raises(SpaceDenied):
            await files.registry.set_grant(actor=person, space_id=agent.home_id, expected_generation=1, subject=BOB, permissions=Permission.READ, acknowledge_existing_data=True)
    assert await _grants(sf, agent) == _principal_alone(agent)


@pytest.mark.asyncio
async def test_a_denied_assignment_keeps_the_reasons_that_are_stored(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    work = AgentWork(agents)
    async with sf() as session:
        with pytest.raises(AgentDenied) as unseen:
            await work._parent(session, BOB, agent.id)
        with pytest.raises(AgentDenied) as unknown:
            await work._parent(session, BOB, "f" * 32)
    await set_access(sf, agent.id, BOB, "shared")
    async with sf() as session:
        with pytest.raises(AgentDenied) as shared:
            await work._parent(session, BOB, agent.id, owner=True)
    assert [(caught.value.reason, str(caught.value)) for caught in (unseen, unknown, shared)] == [
        ("not-visible", "Work requires current instance visibility"),
        ("not-visible", "Work requires current instance visibility"),
        ("grant-required", "This Work action is the owner's"),
    ]

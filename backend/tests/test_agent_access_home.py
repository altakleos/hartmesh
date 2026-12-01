"""People reach an agent's Home by the host: without a Space grant, and recording what was always recorded."""

import httpx
import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import delete, select
from test_agent_access_answers import ROUTES, STATES, TARGETS, _expected, _let, answers
from test_agent_access_answers import surface as surface
from test_agent_instances import create, definition
from test_agent_instances import instances as instances
from test_agent_lifecycle import lifecycle_fixture

from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.work import INSPECT, MANAGE, AgentWork
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow
from deerflow.persistence.spaces.files import SpaceFileOperationRow
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow
from deerflow.persistence.spaces.model import SpaceEventRow, SpaceGrantRow, SpaceRow
from deerflow.spaces.attachments import HUMAN_FENCE_REASONS, ResourceMount, SpaceAttachments
from deerflow.spaces.contract import SpaceConflict

PATH = "/api/agent-instances/"


async def _withdraw(sf):
    async with sf() as session, session.begin():
        await session.execute(delete(SpaceGrantRow).where(SpaceGrantRow.principal_kind == "human"))


async def _people_with_a_grant(sf):
    async with sf() as session:
        return set(await session.scalars(select(SpaceGrantRow.subject_id).where(SpaceGrantRow.principal_kind == "human")))


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [*TARGETS, *STATES])
async def test_every_route_gives_the_same_answer_with_no_space_grant_of_any_person(surface, monkeypatch, target):
    import test_agent_access_answers

    monkeypatch.setattr(test_agent_access_answers, "FILE_RIGHTS", (0,) * 8)
    await _withdraw(surface.sf)
    found = await answers(surface, target)
    thread = surface.removed_chat if target.startswith("deleted") else surface.chat
    assert found == {name: _expected(name, target, thread) for name in ROUTES}
    assert await _people_with_a_grant(surface.sf) == set()


@pytest.mark.asyncio
async def test_a_manager_saves_reads_and_removes_files_with_no_space_grant(surface):
    async with surface.sf() as session, session.begin():
        session.add(AgentInstanceGrantRow(instance_id=surface.agent.id, user_id="bob", permissions=7))
    await _withdraw(surface.sf)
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
        assert len(rows) == 2 and {(row.actor_id, row.request["on_behalf_of"]) for row in rows} == {(surface.agent.principal.subject_id, "bob")}


@pytest.mark.asyncio
@pytest.mark.parametrize("level,status,detail", [(None, 404, "Resource or file is unavailable"), (1, 404, "Resource or file is unavailable"), (3, 403, "You do not have permission to change these files.")])
async def test_a_space_grant_to_write_saves_nothing_for_a_person_whose_level_does_not(surface, level, status, detail):
    await _let(surface.sf, surface.agent, level)
    async with surface.sf() as session, session.begin():
        row = await session.get(SpaceGrantRow, (surface.agent.home_id, "human", "bob"))
        if row is not None:
            await session.delete(row)
            await session.flush()
        session.add(SpaceGrantRow(space_id=surface.agent.home_id, principal_kind="human", subject_id="bob", permissions=27))
    home = f"{PATH}{surface.agent.id}/home"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=surface.app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        for answer in (
            await client.put(home + "/content", params={"path": "stray.txt", "operation_id": operation()}, content=b"stray"),
            await client.post(home + "/files", json={"operation_id": operation(), "action": "mkdir", "path": "stray"}),
        ):
            assert (answer.status_code, answer.json()) == (status, {"detail": detail})
    with pytest.raises(FileNotFoundError):
        await surface.agents.files.read(actor=ALICE, space_id=surface.agent.home_id, path="stray.txt", max_bytes=10)


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["suspend", "delete"])
async def test_a_manager_pauses_and_deletes_over_http_with_no_space_grant(surface, action):
    async with surface.sf() as session, session.begin():
        session.add(AgentInstanceGrantRow(instance_id=surface.agent.id, user_id="bob", permissions=7))
    await _withdraw(surface.sf)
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
@pytest.mark.parametrize("grants", ["kept", "none"])
@pytest.mark.parametrize("action", ["suspend", "archive", "delete", "adopt", "supervise", "share", "unshare"])
async def test_each_action_stores_the_fence_event_and_operation_it_always_stored(instances, action, grants):
    agents, _authority, sf, lifecycle, attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents, custody="company", supervisor=BOB)
    if grants == "none":
        await _withdraw(sf)
    writer = await _with_workspace(agents, attachments, agent)
    async with sf() as session:
        home_generation = (await session.get(SpaceRow, agent.home_id)).generation
    key = operation()
    fields = {"adopt": {"definition": definition(soul="Revised.")}, "supervise": {"supervisor": ALICE}, "share": {"member": BOB, "permissions": 3}, "unshare": {"member": BOB, "permissions": 0}}.get(action, {})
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
        rights = {"share": 17, "unshare": 0}
        if action == "delete":
            assert stored == {("delete", (("cause", "agent-deleted"), ("retained_backups", False), ("retained_binding", True)))}
        elif action == "share" or (action == "unshare" and grants == "kept"):
            assert stored == {("grant" if rights[action] else "revoke", (("permissions", rights[action]), ("subject_id", "bob"), ("subject_kind", "human")))}
        else:
            assert stored == set()
        if action in rights:
            member = await session.get(SpaceGrantRow, (agent.home_id, "human", "bob"))
            assert (member.permissions if member else 0) == rights[action]
            held = await session.get(AgentInstanceGrantRow, (agent.id, "bob"))
            assert (held.permissions if held else 0) == fields["permissions"]
        principal = await session.get(SpaceGrantRow, (agent.home_id, agent.principal.kind, agent.principal.subject_id))
        assert principal.permissions == 19


@pytest.mark.asyncio
async def test_resume_and_abandon_need_no_space_grant_and_name_the_person(instances, monkeypatch):
    agents, _authority, sf, lifecycle, attachments, _provider, _memory = await lifecycle_fixture(instances)
    agent = await create(agents)
    await _withdraw(sf)
    paused = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, operation_id=operation(), action="suspend")
    key = operation()
    resumed = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=paused["instance"].generation, operation_id=key, action="restore")
    assert resumed["instance"].status == "active"
    async with sf() as session:
        assert (await session.get(AgentLifecycleRow, (agent.id, key))).resolved_by == "alice"
    stuck = operation()
    ready = lifecycle._grant_ready

    async def refuse_last(session, *args):
        if await session.get(SpaceGrantRow, (agent.home_id, "human", "bob")) is not None:
            raise SpaceConflict("held before completion")
        await ready(session, *args)

    monkeypatch.setattr(lifecycle, "_grant_ready", refuse_last)
    held = await lifecycle.change(actor=ALICE, instance_id=agent.id, expected_generation=resumed["instance"].generation, operation_id=stuck, action="grant", member=BOB, permissions=3)
    assert held["complete"] is False
    monkeypatch.setattr(lifecycle, "_grant_ready", ready)
    answer = await lifecycle.abandon(actor=ALICE, instance_id=agent.id, expected_generation=held["instance"].generation, operation_id=stuck)
    assert answer["abandoned"]
    async with sf() as session:
        row = await session.get(AgentLifecycleRow, (agent.id, stuck))
        assert (row.phase, row.actor_id, row.resolved_by) == ("abandoned", "alice", "alice")
        assert await session.get(SpaceGrantRow, (agent.home_id, "human", "bob")) is None
    assert attachments.uncontained == {}


@pytest.mark.asyncio
async def test_a_denied_assignment_keeps_the_reasons_that_are_stored(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents)
    work = AgentWork(agents)
    async with sf() as session:
        with pytest.raises(AgentDenied) as unseen:
            await work._parent(session, BOB, agent.id, INSPECT)
        with pytest.raises(AgentDenied) as unknown:
            await work._parent(session, BOB, "f" * 32, INSPECT)
    async with sf() as session, session.begin():
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id="bob", permissions=1))
    async with sf() as session:
        with pytest.raises(AgentDenied) as low:
            await work._parent(session, BOB, agent.id, MANAGE)
    assert [(caught.value.reason, str(caught.value)) for caught in (unseen, unknown, low)] == [
        ("not-visible", "Work requires current instance visibility"),
        ("not-visible", "Work requires current instance visibility"),
        ("grant-required", "Work requires Inspect and the relevant Use or Manage grant"),
    ]


@pytest.mark.asyncio
async def test_creating_an_agent_still_gives_its_people_the_same_space_grants(instances):
    agents, _files, sf, _catalog = instances
    agent = await create(agents, custody="company", supervisor=BOB)
    async with sf() as session:
        grants = {(row.principal_kind, row.subject_id): row.permissions for row in await session.scalars(select(SpaceGrantRow).where(SpaceGrantRow.space_id == agent.home_id))}
        assert grants == {("human", "alice"): 27, ("human", "bob"): 27, ("nonhuman", agent.principal.subject_id): 19}
        events = [(event.action, event.actor_kind, event.actor_id, event.details) for event in await session.scalars(select(SpaceEventRow).where(SpaceEventRow.space_id == agent.home_id).order_by(SpaceEventRow.generation))]
        assert events == [
            ("create", "human", "alice", {"mode": "native", "custody": "company"}),
            ("grant", "human", "alice", {"subject_kind": "nonhuman", "subject_id": agent.principal.subject_id, "permissions": 19}),
            ("grant", "human", "alice", {"subject_kind": "human", "subject_id": "bob", "permissions": 27}),
        ]
        assert (await session.get(AgentInstanceRow, agent.id)).status == "active"

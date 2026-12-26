"""Persistent agent binding on real SQL/storage APIs; no native quota claims."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, make_storage_fixture, operation, task_tables
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from test_service_connection_runtime import installation as installation

from deerflow.agent_instances import agent_access
from deerflow.agent_instances.contract import AgentConflict, AgentDenied, DefinitionSnapshot, NotOwner, Ownerless, Refusal
from deerflow.agent_instances.directory import InstanceDirectory
from deerflow.agent_instances.service import AgentInstances
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentDefinitionRevisionRow, AgentInstanceGrantRow, AgentInstanceJobRow, AgentInstanceRow, AgentLifecycleRow, SynthLibraryEntryRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.service_connections.model import ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.spaces.contract import InvalidPrincipal, Permission, PrincipalRef, SpaceConflict, SpaceDenied, SpaceNotFound
from deerflow.spaces.principals import HostPrincipalResolver


async def make_instances(tmp_path, request, monkeypatch):
    from deerflow.config import agents_api_config

    # Identity/storage tests exercise multiple independent instances. Creation
    # limit cases set their own policy after this shared fixture is established.
    monkeypatch.setattr(agents_api_config, "_agents_api_config", agents_api_config.get_agents_api_config().model_copy(update={"synths_per_user": 10}))
    async for files, sf, catalog in make_storage_fixture(tmp_path, request):
        async with sf.kw["bind"].begin() as connection:
            # A full Home names its owner, and who reads an assignment depends on whose account is on.
            from deerflow.persistence.user.access import DisabledIdentityRow, HeldConnectionGrantRow
            from deerflow.persistence.user.model import UserRow

            models = (
                DisabledIdentityRow,
                HeldConnectionGrantRow,
                AgentDefinitionRevisionRow,
                AgentInstanceRow,
                AgentInstanceGrantRow,
                AgentInstanceJobRow,
                AgentLifecycleRow,
                AgentWorkRow,
                AgentConversationRow,
                AgentConversationParticipantRow,
                SynthLibraryEntryRow,
                UserRow,
                ServiceConnectionRow,
                SynthConnectionGrantRow,
                *task_tables(),
            )
            await connection.run_sync(Base.metadata.create_all, tables=[row.__table__ for row in models])
        human = files.registry._resolver._human
        directory = InstanceDirectory(sf, human=human)
        files.registry._resolver = HostPrincipalResolver(human=human, nonhuman=directory.lookup, nonhuman_in_session=directory.lookup_in_session)
        yield AgentInstances(files, directory), files, sf, catalog


instances = pytest_asyncio.fixture(name="instances", params=["sqlite", "postgres"])(make_instances)


def definition(owner="alice", name="analyst", soul="Help with analysis."):
    return DefinitionSnapshot.capture(owner_id=owner, config={"name": name, "skills": [], "mcp_plugins": []}, soul=soul)


async def share(service, agent, *people):
    """Share a synth with people, as the owner's sharing leaves the rows."""
    async with service._sf() as session, session.begin():
        for person in people:
            session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id=person.subject_id, shared_by=agent.owner_id))


def as_sent(snapshot):
    """The brief and the settings a person would send to create a synth like this revision."""
    from deerflow.agent_instances.brief import SETTINGS

    return {"brief": snapshot.soul, "settings": {name: value for name, value in snapshot.config.items() if name in SETTINGS}}


async def create(service, *, actor=ALICE, creation_id=None, name="Analyst", sharing="shared", shared_with=None, snapshot=None, custody=None):
    """A synth this person creates, shared unless asked otherwise; ``custody`` is an older name that chooses nothing.

    Its revision is then the definition's exact document, as for a synth that came
    through the upgrade, so that what it remembers is filed under that name.
    """
    snapshot = snapshot or definition(actor.subject_id)
    agent = await service.create(actor=actor, creation_id=creation_id or operation(), name=name, sharing=sharing, **as_sent(snapshot))
    if agent.definition_revision != snapshot.revision:
        async with service._sf() as session, session.begin():
            if await session.get(AgentDefinitionRevisionRow, snapshot.revision) is None:
                try:
                    async with session.begin_nested():
                        session.add(AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id=snapshot.owner_id, config=snapshot.config, soul=snapshot.soul))
                except IntegrityError:
                    pass  # A concurrent call of this helper stored the same revision first.
            (await session.get(AgentInstanceRow, agent.id)).definition_revision = snapshot.revision
        agent = await service.get(actor=actor, instance_id=agent.id)
    if shared_with is not None:
        await share(service, agent, shared_with)
    return agent


async def owned_by(service, agent, person, *, keep_access=True):
    """Give a synth another owner; the one before stays a person it is shared with."""
    async with service._sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, agent.id)
        held = await session.get(AgentInstanceGrantRow, (agent.id, person.subject_id))
        if held is not None:
            await session.delete(held)
        if keep_access:
            session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id=row.owner_id))
        row.owner_id = person.subject_id


async def set_access(sf, instance_id, person, held):
    """Give one person ``"owner"``, ``"shared"`` or no access; another person owns it when they do not."""
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, instance_id)
        shared = await session.get(AgentInstanceGrantRow, (instance_id, person.subject_id))
        if held == "shared" and shared is None:
            session.add(AgentInstanceGrantRow(instance_id=instance_id, user_id=person.subject_id))
        elif held != "shared" and shared is not None:
            await session.delete(shared)
        if held == "owner":
            row.owner_id = person.subject_id
        elif row.owner_id == person.subject_id:
            row.owner_id = "bob" if person.subject_id == "alice" else "alice"
            other = await session.get(AgentInstanceGrantRow, (instance_id, row.owner_id))
            if other is not None:
                await session.delete(other)


def host(agent, person=ALICE):
    """The host acting on a synth's Home for one person, as the owner's actions do."""
    return agent_access.area(agent, person, admitted=agent_access.home_rights("owner"))


async def pending_creation(service, *, with_home=False, actor=ALICE, sharing="shared", custody=None):
    """A creation that stopped after its first transaction, or after its Home was bound."""
    from deerflow.agent_instances.brief import first_revision

    creation_id = operation()
    snapshot = first_revision(author=actor, creation_id=creation_id, brief="Help.", settings={})
    pending = await service._enroll(actor, {"name": "Unfinished", "sharing": sharing, "brief": "Help."}, snapshot, creation_id)
    return await service._bind_home(actor, pending) if with_home else pending


@pytest.mark.asyncio
async def test_list_leaves_out_provisioning_rows_unless_include_provisioning(instances, monkeypatch):
    import httpx
    from test_agent_conversation_http import app_for

    service, _files, _sf, _catalog = instances
    ready = await create(service)
    pending = await pending_creation(service)
    app = app_for(service, None, None, monkeypatch, actor=ALICE)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        response = await client.get("/api/agent-instances")
        assert response.status_code == 200, response.text
        assert [row["id"] for row in response.json()["instances"]] == [ready.id]
        response = await client.get("/api/agent-instances", params={"include_provisioning": "true"})
        assert {row["id"] for row in response.json()["instances"]} == {ready.id, pending.id}


@pytest.mark.asyncio
async def test_list_tells_the_callers_own_synths_from_those_shared_with_them_and_puts_their_own_first(instances, monkeypatch):
    import httpx
    from test_agent_conversation_http import app_for

    service, _files, _sf, _catalog = instances
    other = await create(service, actor=BOB, shared_with=ALICE)
    await create(service, actor=BOB)
    own = await create(service, custody="company")
    app = app_for(service, None, None, monkeypatch, actor=ALICE)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        response = await client.get("/api/agent-instances")
        assert response.status_code == 200, response.text
        assert [(row["id"], row["access"]) for row in response.json()["instances"]] == [(own.id, "owner"), (other.id, "shared")]
        for relation, expected in (("mine", own.id), ("shared", other.id)):
            response = await client.get("/api/agent-instances", params={"filter": relation})
            assert [row["id"] for row in response.json()["instances"]] == [expected]
        assert (await client.get("/api/agent-instances", params={"filter": "invalid"})).status_code == 422


@pytest.mark.asyncio
async def test_a_synth_is_returned_with_its_sharing_the_callers_access_and_how_its_owner_was_set(instances, monkeypatch):
    """Why a synth has no owner and who had it before are left out of what everybody reads."""
    import httpx
    from test_agent_conversation_http import app_for

    service, _files, sf, _catalog = instances
    agent = await create(service, shared_with=BOB)
    fields = {"id", "principal", "name", "owner_id", "creator_id", "definition_revision", "home_id", "status", "generation", "sharing", "ownerless_since", "owner_since", "owner_set_by", "owner_set_how", "access", "before_upgrade"}
    fields |= {"shared_count", "shared_by", "shared_at", "is_new", "working", "memory_enabled"}
    for person, access in ((ALICE, "owner"), (BOB, "shared")):
        app = app_for(service, None, None, monkeypatch, actor=person)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
            [row] = (await client.get("/api/agent-instances")).json()["instances"]
        assert set(row) == fields
        assert (row["sharing"], row["access"], row["owner_id"], row["ownerless_since"]) == ("shared", access, "alice", None)
        assert (row["owner_set_by"], row["owner_set_how"]) == ("alice", "created") and datetime.fromisoformat(row["owner_since"]).utcoffset() == timedelta(0)
    async with sf() as session, session.begin():
        stored = await session.get(AgentInstanceRow, agent.id)
        assert stored.owner_seen_at == stored.owner_since
        stored.owner_id, stored.previous_owner_id, stored.ownerless_reason, stored.ownerless_since = None, "alice", "account-off", datetime.now(UTC)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        [row] = (await client.get("/api/agent-instances")).json()["instances"]
    assert row["owner_id"] is None and row["ownerless_since"] and [row[name] for name in ("owner_since", "owner_set_by", "owner_set_how")] == [None] * 3


@pytest.mark.asyncio
async def test_an_ownerless_synth_keeps_working_for_the_people_it_is_shared_with(instances):
    service, _files, sf, _catalog = instances
    agent = await create(service, shared_with=BOB)
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, agent.id)
        row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = None, "alice", "account-off", datetime.now(UTC)
    assert (await service.get(actor=BOB, instance_id=agent.id)).access == "shared"
    assert (await service.directory.lookup(agent.principal)).reference == agent.principal
    for person, refusal in ((ALICE, AgentDenied), (BOB, Ownerless)):
        with pytest.raises(refusal):
            await service.rename(actor=person, instance_id=agent.id, expected_generation=agent.generation, name="Changed")
    with pytest.raises(AgentDenied):
        await service.get(actor=ALICE, instance_id=agent.id)


@pytest.mark.asyncio
async def test_list_carries_the_callers_unfinished_creations(instances, monkeypatch):
    import httpx
    from test_agent_conversation_http import app_for

    service, _files, _sf, _catalog = instances
    personal = await pending_creation(service)
    company = await pending_creation(service, custody="company")
    await pending_creation(service, actor=BOB)
    app = app_for(service, None, None, monkeypatch, actor=ALICE)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        response = await client.get("/api/agent-instances", params={"limit": 1, "offset": 500})
        assert response.status_code == 200, response.text
        assert response.json()["instances"] == []
        assert [row["id"] for row in response.json()["unfinished"]] == [personal.id, company.id]
        assert all(set(row) == {"id", "name", "created_at"} for row in response.json()["unfinished"])
        assert all(datetime.fromisoformat(row["created_at"]).utcoffset() == timedelta(0) for row in response.json()["unfinished"])


@pytest.mark.asyncio
async def test_an_administrators_list_holds_no_synth_they_have_no_access_to(instances, monkeypatch):
    import httpx
    from test_agent_conversation_http import app_for

    service, _files, _sf, _catalog = instances
    own, other = await create(service, custody="company"), await create(service, actor=BOB)
    app = app_for(service, None, None, monkeypatch, actor=ALICE)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        assert [row["id"] for row in (await client.get("/api/agent-instances")).json()["instances"]] == [own.id]
        assert (await client.get("/api/agent-instances/" + other.id)).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("person", ["owner", "creator", "colleague", "stranger"])
async def test_an_unfinished_creation_is_removed_by_its_owner_or_the_person_who_began_it(instances, monkeypatch, person):
    """After the upgrade the owner of one still being set up need not be who began it."""
    import httpx
    from test_agent_conversation_http import app_for

    service, _files, sf, _catalog = instances
    pending = await pending_creation(service)
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, pending.id)
        row.owner_id, row.creator_id = {"owner": ("bob", "alice"), "creator": ("alice", "bob")}.get(person, ("alice", "alice"))
        if person == "colleague":
            session.add(AgentInstanceGrantRow(instance_id=pending.id, user_id="bob"))
    app = app_for(service, None, None, monkeypatch, actor=BOB)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        response = await client.delete("/api/agent-instances/" + pending.id)
    assert response.status_code == {"owner": 204, "creator": 204, "colleague": 403, "stranger": 404}[person]
    async with sf() as session:
        assert (await session.get(AgentInstanceRow, pending.id) is None) is (person in {"owner", "creator"})


@pytest.mark.asyncio
async def test_abandon_creation_without_a_space_deletes_the_row_and_its_grants(instances, monkeypatch):
    from unittest.mock import AsyncMock

    service, _files, sf, _catalog = instances
    pending = await pending_creation(service)
    monkeypatch.setattr(service.directory, "human", AsyncMock(side_effect=AssertionError("Host abandonment does not resolve a principal")))
    assert await service.abandon_creation(pending.id) is None
    async with sf() as session:
        assert await session.get(AgentInstanceRow, pending.id) is None
        assert await session.scalar(select(func.count()).select_from(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == pending.id)) == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("on_behalf_of", [None, "bob"])
async def test_abandon_creation_with_a_space_marks_the_agent_and_its_space_deleted_together(instances, monkeypatch, on_behalf_of):
    from unittest.mock import AsyncMock

    from deerflow.persistence.spaces.files import SpaceBackingRow
    from deerflow.persistence.spaces.model import SpaceEventRow, SpaceRow

    service, files, sf, _catalog = instances
    pending = await pending_creation(service, with_home=True)
    async with sf() as session:
        generation = (await session.get(SpaceRow, pending.home_id)).generation
    with monkeypatch.context() as patch:
        patch.setattr(service.directory, "human", AsyncMock(side_effect=AssertionError("Host abandonment does not resolve a principal")))
        patch.setattr(files, "_volume", lambda *_args: pytest.fail("Abandonment marks rows; release owns file cleanup"))
        assert await service.abandon_creation(pending.id, on_behalf_of=on_behalf_of) == pending.home_id
    async with sf() as session:
        agent, home = await session.get(AgentInstanceRow, pending.id), await session.get(SpaceRow, pending.home_id)
        assert agent.status == home.status == "deleted"
        assert agent.generation == pending.generation + 1 and home.generation == generation + 1
        (event,) = (await session.scalars(select(SpaceEventRow).where(SpaceEventRow.space_id == home.id, SpaceEventRow.action == "delete"))).all()
        assert (event.actor_kind, event.actor_id) == ("human", on_behalf_of or "alice")
        assert event.details == {"retained_backups": False, "retained_binding": True, "by": "host", "cause": "creation-abandoned"}
        assert await session.scalar(select(SpaceBackingRow).where(SpaceBackingRow.space_id == home.id)) is not None
    assert (await service.counts(actor=ALICE))["mine"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["active", "suspended", "deleted"])
async def test_abandon_creation_refuses_a_row_that_is_not_provisioning(instances, status):
    from deerflow.persistence.spaces.model import SpaceRow

    service, _files, sf, _catalog = instances
    agent = await create(service)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = status
    with pytest.raises(Refusal) as refused:
        await service.abandon_creation(agent.id)
    assert refused.value.reason == "not-removable"
    async with sf() as session:
        assert (await session.get(AgentInstanceRow, agent.id)).status == status
        assert (await session.get(SpaceRow, agent.home_id)).status == "active"


@pytest.mark.asyncio
@pytest.mark.parametrize("exhausted", ["agent", "space"])
async def test_abandon_creation_rolls_back_both_rows_when_a_generation_is_exhausted(instances, exhausted):
    from deerflow.persistence.spaces.model import SpaceRow

    service, _files, sf, _catalog = instances
    pending = await pending_creation(service, with_home=True)
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, pending.id) if exhausted == "agent" else await session.get(SpaceRow, pending.home_id)
        row.generation = 2**31 - 1
    with pytest.raises((AgentConflict, SpaceConflict)):
        await service.abandon_creation(pending.id)
    async with sf() as session:
        assert (await session.get(AgentInstanceRow, pending.id)).status == "provisioning"
        assert (await session.get(SpaceRow, pending.home_id)).status == "active"


@pytest.mark.asyncio
async def test_abandon_creation_restarts_with_parent_lock_when_a_home_was_bound_after_the_read(instances, monkeypatch):
    from deerflow.persistence.spaces.model import SpaceRow

    service, _files, sf, _catalog = instances
    pending = await pending_creation(service)
    reserve, bound = service._reserve_writer, []

    async def bind_before_reserving(session):
        if not bound:
            bound.append(await service._bind_home(ALICE, pending))
        await reserve(session)

    monkeypatch.setattr(service, "_reserve_writer", bind_before_reserving)
    assert await service.abandon_creation(pending.id) == bound[0].home_id
    async with sf() as session:
        assert (await session.get(AgentInstanceRow, pending.id)).status == "deleted"
        assert (await session.get(SpaceRow, bound[0].home_id)).status == "deleted"


@pytest.mark.asyncio
@pytest.mark.parametrize("with_home", [False, True])
@pytest.mark.parametrize("release_outcome", ["complete", "pending", "raises"])
async def test_delete_removes_a_provisioning_row_with_or_without_a_space_and_refuses_any_other(instances, monkeypatch, with_home, release_outcome):
    from unittest.mock import AsyncMock

    import httpx
    from test_agent_conversation_http import app_for

    from app.gateway.refusals import refusal_handler
    from deerflow.agent_instances.contract import Refusal
    from deerflow.spaces.recovery import SpaceRecovery

    service, _files, _sf, _catalog = instances
    pending = await pending_creation(service, with_home=with_home)
    app = app_for(service, None, None, monkeypatch, actor=ALICE)
    app.add_exception_handler(Refusal, refusal_handler)
    service.execution_probe = AsyncMock(side_effect=AssertionError("Removing an unfinished creation needs no execution admission"))
    original = SpaceRecovery.host_release

    async def reclaim(recovery, home_id):
        if release_outcome == "raises":
            raise OSError("private-reclamation-error")
        if release_outcome == "pending":
            return {"complete": False, "slot_released": False}
        return await original(recovery, home_id)

    release = AsyncMock(side_effect=reclaim)
    monkeypatch.setattr(SpaceRecovery, "host_release", lambda recovery, home_id: release(recovery, home_id))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        path = "/api/agent-instances/" + pending.id
        response = await client.delete(path)
        assert response.status_code == 204 and response.content == b"", response.text
        assert release.await_count == int(with_home)
        assert (await client.delete(path)).status_code == 404
        active = await create(service)
        response = await client.delete("/api/agent-instances/" + active.id)
        assert response.status_code == 409 and response.json()["reason"] == "not-removable"


@pytest.mark.asyncio
async def test_roles_route_serves_the_template_list_or_the_tenant_file(tmp_path, monkeypatch, caplog):
    import json
    from types import SimpleNamespace

    import httpx
    from test_agent_conversation_http import app_for
    from test_tenant_bundle import _role

    from app.gateway import deps
    from app.gateway.routers import agent_instances as routes
    from deerflow.agent_instances import roles as role_catalog
    from deerflow.config.app_config import AppConfig
    from deerflow.skills.types import SkillCategory

    config = AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "tenant_bundle": {"path": str(tmp_path)}, "ui": {"roles": [_role()]}})
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: config)
    monkeypatch.setattr(role_catalog, "get_app_config", lambda: config)
    monkeypatch.setattr(
        "deerflow.agents.lead_agent.prompt.get_enabled_skills_for_config", lambda *_args, **_kwargs: [SimpleNamespace(name="data-analysis", category=SkillCategory.PUBLIC), SimpleNamespace(name="private-value", category="custom")]
    )
    app = app_for(None, None, None, monkeypatch)
    monkeypatch.setattr(deps, "get_config", lambda: config)
    path = "/api/agent-instances/roles"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        response = await client.get(path)
        assert response.status_code == 200, response.text
        assert response.json()["roles"] == [{**_role(), "work_policy": None}]
        role = _role(id="tenant-researcher", skills=["data-analysis", "private-value", "not-installed"])
        file = tmp_path / "roles.json"
        file.write_text(json.dumps([role]), encoding="utf-8")
        response = await client.get(path)
        assert response.status_code == 200 and response.json()["roles"][0]["id"] == "tenant-researcher"
        assert response.json()["roles"][0]["skills"] == ["data-analysis"]
        assert "unknown skill" in caplog.text and "private-value" not in caplog.text and "not-installed" not in caplog.text
        file.write_text("[]", encoding="utf-8")
        assert (await client.get(path)).json()["roles"] == []
        file.write_text("{}", encoding="utf-8")
        assert (await client.get(path)).json()["roles"] == [{**_role(), "work_policy": None}]
        monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=False))
        assert (await client.get(path)).status_code == 403
    denied = app_for(None, None, None, monkeypatch, permissions=[])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=denied), base_url="http://test", cookies={"access_token": "fixture"}) as client:
        assert (await client.get(path)).status_code == 403


@pytest.mark.asyncio
async def test_two_instances_from_one_definition_have_independent_persistent_principals_and_homes(instances):
    service, files, sf, _ = instances
    first = await create(service)
    second = await create(service)
    assert first.id != second.id and first.principal != second.principal and first.home_id != second.home_id
    assert first.definition_revision == second.definition_revision
    assert first.principal == PrincipalRef("nonhuman", "agent:" + first.id)
    assert first.status == second.status == "active"
    assert first.owner_id == "alice" and first.access == "owner"
    first_home = await files.registry.get(actor=first.principal, space_id=first.home_id)
    assert first_home.custody.kind == "company" and first_home.custody.principal is None
    assert await files.registry.list(actor=ALICE) == []
    assert first_home.permissions == Permission.READ | Permission.WRITE | Permission.EXPORT
    await files.write(actor=first.principal, space_id=first.home_id, expected_generation=first_home.generation, operation_id=operation(), path=".notes", content=b"first", create=True)
    with pytest.raises(SpaceDenied):
        await files.read(actor=second.principal, space_id=first.home_id, path=".notes", max_bytes=20)
    # Restarting the consumer keeps all identities without a chat or sandbox.
    restarted = AgentInstances(files, service.directory)
    retained = await restarted.get(actor=ALICE, instance_id=first.id)
    assert retained.principal == first.principal and retained.home_id == first.home_id
    assert await files.read(actor=retained.principal, space_id=retained.home_id, path=".notes", max_bytes=20) == b"first"
    async with sf() as session:
        # One stored document serves both: a revision is kept once by its hash.
        assert await session.scalar(select(func.count()).select_from(AgentDefinitionRevisionRow).where(AgentDefinitionRevisionRow.revision == first.definition_revision)) == 1


@pytest.mark.asyncio
async def test_rename_is_generation_fenced_and_preserves_adopted_definition_and_home(instances):
    service, _, _, _ = instances
    agent = await create(service)
    renamed = await service.rename(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, name="研究助手")
    assert renamed.name == "研究助手" and renamed.generation == agent.generation + 1
    assert (renamed.id, renamed.principal, renamed.home_id, renamed.definition_revision) == (agent.id, agent.principal, agent.home_id, agent.definition_revision)
    with pytest.raises(AgentConflict):
        await service.rename(actor=ALICE, instance_id=agent.id, expected_generation=agent.generation, name="stale")
    with pytest.raises(AgentDenied):
        await service.rename(actor=BOB, instance_id=agent.id, expected_generation=renamed.generation, name="other")


@pytest.mark.asyncio
async def test_a_person_a_synth_is_shared_with_uses_it_and_changes_nothing(instances):
    service, files, sf, _ = instances
    agent = await create(service, custody="company", shared_with=BOB)
    assert agent.owner_id == agent.creator_id == "alice" and agent.sharing == "shared"
    assert (await service.get(actor=BOB, instance_id=agent.id)).access == "shared"
    for person in (ALICE, BOB):
        with pytest.raises(SpaceNotFound):
            await files.registry.get(actor=person, space_id=agent.home_id)
    with pytest.raises(NotOwner):
        await service.rename(actor=BOB, instance_id=agent.id, expected_generation=agent.generation, name="Company analyst")
    with pytest.raises(NotOwner):
        await service.get(actor=BOB, instance_id=agent.id, owner=True)
    # Anybody creates a synth of their own.
    assert (await create(service, actor=BOB, snapshot=definition("bob"))).owner_id == "bob"
    async with sf() as session:
        row = await session.get(AgentInstanceRow, agent.id)
        assert row.owner_id == "alice" and row.principal_id != row.creator_id


@pytest.mark.asyncio
async def test_nonhuman_directory_rechecks_instance_without_synthesizing_a_user(instances):
    service, files, sf, _ = instances
    agent = await create(service)
    resolved = await service.directory.lookup(agent.principal)
    assert resolved.reference == agent.principal and not resolved.can_provision_company
    assert await service.directory.lookup(PrincipalRef("human", agent.principal.subject_id)) is None
    assert await service.directory.lookup(PrincipalRef("nonhuman", "agent:" + uuid.uuid4().hex)) is None
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = "suspended"
    assert await service.directory.lookup(agent.principal) is None
    with pytest.raises(InvalidPrincipal):
        await files.registry.get(actor=agent.principal, space_id=agent.home_id)


@pytest.mark.asyncio
async def test_same_creation_id_recovers_the_same_home_after_a_grant_failure(instances, monkeypatch):
    service, files, sf, _ = instances
    key = operation()
    original = files.registry.set_grant
    calls = 0

    async def lost_ack(**kwargs):
        nonlocal calls
        value = await original(**kwargs)
        calls += 1
        if calls == 1:
            raise OSError("acknowledgement lost after grant commit")
        return value

    monkeypatch.setattr(files.registry, "set_grant", lost_ack)
    with pytest.raises(OSError):
        await create(service, creation_id=key)
    pending = (await service.list(actor=ALICE))[0]
    assert pending.status == "provisioning" and pending.home_id is not None
    assert await service.directory.lookup(pending.principal) is None
    ready = await create(service, creation_id=key)
    assert ready.status == "active" and ready.id == pending.id and ready.home_id == pending.home_id
    again = await create(service, creation_id=key)
    assert again.id == ready.id and again.generation == ready.generation
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentInstanceRow)) == 1
    with pytest.raises(AgentConflict):
        await create(service, creation_id=key, name="different")


@pytest.mark.asyncio
async def test_concurrent_identical_creation_does_not_allocate_two_homes(instances):
    service, _, sf, _ = instances
    key = operation()
    outcomes = await asyncio.gather(create(service, creation_id=key), create(service, creation_id=key))
    assert outcomes[0].id == outcomes[1].id and outcomes[0].home_id == outcomes[1].home_id
    assert all(value.status == "active" for value in outcomes)
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentInstanceRow)) == 1


@pytest.mark.asyncio
async def test_definition_is_an_adopted_snapshot_not_mutable_requester_configuration(instances):
    service, _, _, _ = instances
    snapshot = definition(soul="Original")
    agent = await create(service, snapshot=snapshot)
    newer = definition(soul="Changed later")
    assert newer.revision != agent.definition_revision
    saved = await service.definition(actor=ALICE, instance_id=agent.id)
    assert saved.soul == "Original" and saved.revision == snapshot.revision
    with pytest.raises(AgentDenied):
        await service.definition(actor=BOB, instance_id=agent.id)


@pytest.mark.asyncio
async def test_pending_capacity_never_becomes_an_active_unbacked_agent(instances):
    service, files, _, catalog = instances
    catalog.volumes.clear()
    from deerflow.spaces.contract import SpaceConflict

    key = operation()
    with pytest.raises(SpaceConflict):
        await create(service, creation_id=key)
    pending = (await service.list(actor=ALICE))[0]
    assert pending.status == "provisioning" and pending.home_id is None
    assert await service.directory.lookup(pending.principal) is None
    assert await files.registry.list(actor=ALICE) == []


@pytest.mark.parametrize("name", ["", " ", "x" * 129, "a\nb"])
@pytest.mark.asyncio
async def test_invalid_creation_inputs_do_not_persist_identity(instances, name):
    service, _, sf, _ = instances
    with pytest.raises(ValueError):
        await create(service, name=name)
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentInstanceRow)) == 0


def request_app(service, *, actor=ALICE, permissions=("agents:read", "agents:write"), source="session", role="user"):
    from types import SimpleNamespace

    from fastapi import FastAPI

    from app.gateway.authz import AuthContext
    from app.gateway.refusals import refusal_handler
    from app.gateway.routers.agent_instances import router
    from deerflow.agent_instances.contract import Refusal

    app = FastAPI()
    app.add_exception_handler(Refusal, refusal_handler)
    app.state.agent_instances = service
    app.state.storage_spaces = service.files

    @app.middleware("http")
    async def bind(request, call_next):
        user = SimpleNamespace(id=actor.subject_id, system_role=role) if actor else None
        request.state.user = user
        request.state.auth = AuthContext(user, list(permissions))
        request.state.auth_source = source
        return await call_next(request)

    app.add_exception_handler(Refusal, refusal_handler)
    app.include_router(router)
    return app


@pytest.mark.asyncio
async def test_http_provider_ceiling_and_credential_kind_precede_creation(instances, monkeypatch):
    from types import SimpleNamespace

    import httpx

    from app.gateway.routers import agent_instances as routes

    service, _, _, _ = instances
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    body = {"creation_id": operation(), "name": "Analyst", "sharing": "shared", "brief": ""}
    for app, status in [(request_app(service, permissions=("agents:read",)), 403), (request_app(service, permissions=("agents:write",)), 403), (request_app(service, actor=None), 401), (request_app(service, source="pat"), 403)]:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            assert (await client.post("/api/agent-instances", json=body)).status_code == status
    assert await service.list(actor=ALICE) == []


@pytest.mark.asyncio
async def test_a_synth_runs_for_nobody_while_its_owners_account_is_off_and_everybody_keeps_reading_it(instances):
    """An account that is only inert is not off."""
    service, _files, _, _ = instances
    agent = await create(service, shared_with=BOB)
    human = service.directory.human

    async def current(reference):
        return None if reference == ALICE else await human(reference)

    service.directory.human = current
    assert await service.directory.lookup(agent.principal) is None
    assert (await service.get(actor=BOB, instance_id=agent.id)).access == "shared"

    async def departed(reference, *, session=None):
        return False

    current.departed = departed
    assert (await service.directory.lookup(agent.principal)).reference == agent.principal


@pytest.mark.asyncio
async def test_startup_connects_real_instance_directory_to_resource_provider(instances, monkeypatch):
    from types import SimpleNamespace

    from app.gateway import storage_spaces
    from deerflow.config.storage_spaces_config import StorageSpacesConfig

    service, _, sf, catalog = instances
    agent = await create(service)
    monkeypatch.setattr(storage_spaces, "human_lookup", lambda repository: service.directory.human)
    monkeypatch.setattr(storage_spaces.PreparedVolumeCatalog, "from_manifest", lambda path: catalog)
    app = SimpleNamespace(state=SimpleNamespace())
    await storage_spaces.initialize_storage_spaces(app, StorageSpacesConfig(enabled=True, inventory_path="/fixture/inventory.json"), session_factory=sf)
    assert isinstance(app.state.agent_instances, AgentInstances)
    assert (await app.state.storage_spaces.registry._resolver.resolve(agent.principal)).reference == agent.principal
    assert (await app.state.agent_instances.get(actor=ALICE, instance_id=agent.id)).home_id == agent.home_id


@pytest.mark.asyncio
async def test_creation_retry_rejects_corrupted_adopted_definition(instances):
    service, _, sf, _ = instances
    key = operation()
    agent = await create(service, creation_id=key)
    async with sf() as session, session.begin():
        (await session.get(AgentDefinitionRevisionRow, agent.definition_revision)).soul = "unrecorded revision"
    with pytest.raises(AgentConflict):
        await create(service, creation_id=key)


@pytest.mark.asyncio
async def test_ready_creation_retry_does_not_restore_revoked_home_authority(instances):
    service, files, _, _ = instances
    key = operation()
    agent = await create(service, creation_id=key)
    home = await files.registry.get(actor=agent.principal, space_id=agent.home_id)
    await files.registry.set_grant(actor=host(agent), space_id=home.id, expected_generation=home.generation, subject=agent.principal, permissions=Permission.READ)
    assert (await create(service, creation_id=key)).home_id == home.id
    assert (await files.registry.get(actor=agent.principal, space_id=home.id)).permissions == Permission.READ


@pytest.mark.asyncio
async def test_cancelled_creation_drains_owned_home_and_grant_writes(instances, monkeypatch):
    service, files, _, _ = instances
    entered, resume = asyncio.Event(), asyncio.Event()
    original = files.registry.set_grant

    async def paused(**kwargs):
        entered.set()
        await resume.wait()
        return await original(**kwargs)

    monkeypatch.setattr(files.registry, "set_grant", paused)
    task = asyncio.create_task(create(service))
    try:
        await entered.wait()
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        agent = (await service.list(actor=ALICE))[0]
        assert agent.status == "active"
        assert (await files.registry.get(actor=agent.principal, space_id=agent.home_id)).permissions == Permission.READ | Permission.WRITE | Permission.EXPORT
    finally:
        resume.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_a_new_synth_is_refused_before_enrollment_when_its_stored_first_revision_is_corrupted(instances, monkeypatch):
    """A creation's revision is unique to it, so only a stored document that differs from its hash can collide."""
    from deerflow.agent_instances.brief import first_revision

    service, files, sf, _ = instances
    creation_id = operation()
    snapshot = first_revision(author=ALICE, creation_id=creation_id, brief="Help.", settings={})
    async with sf() as session, session.begin():
        session.add(AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id="alice", config=snapshot.config, soul="unrecorded bytes"))
    with pytest.raises(AgentConflict):
        await service.create(actor=ALICE, creation_id=creation_id, name="Analyst", sharing="shared", brief="Help.")
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentInstanceRow)) == 0
        assert await session.scalar(select(func.count()).select_from(SpaceRow)) == 0


@pytest.mark.parametrize("malformed", ["id", "revision", "creator", "owner", "name"])
@pytest.mark.asyncio
async def test_directory_rejects_sql_valid_but_malformed_persisted_identity(instances, malformed):
    from deerflow.spaces.contract import Custody, MutationMode

    service, files, sf, _ = instances
    first = await create(service)
    home = await files.create(actor=ALICE, name="Malformed binding fixture", custody=Custody.company(), mode=MutationMode.NATIVE)
    key = "short" if malformed == "id" else operation()
    revision = "g" * 64 if malformed == "revision" else first.definition_revision
    async with sf() as session, session.begin():
        if malformed == "revision":
            session.add(AgentDefinitionRevisionRow(revision=revision, owner_id="alice", config={"name": "analyst"}, soul="fixture"))
            await session.flush()
        session.add(
            AgentInstanceRow(
                id=key,
                principal_id="agent:" + key,
                name="bad\nlabel" if malformed == "name" else "fixture",
                owner_id="bad id" if malformed == "owner" else "bob",
                creator_id="bad id" if malformed == "creator" else "alice",
                sharing="shared",
                owner_set_how="created",
                definition_revision=revision,
                home_id=home.id,
                status="active",
                generation=1,
                creation_id=operation(),
                creation_request={},
            )
        )
    principal = PrincipalRef("nonhuman", "agent:" + key)
    assert await service.directory.lookup(principal) is None
    with pytest.raises(InvalidPrincipal):
        await files.registry.set_grant(actor=ALICE, space_id=home.id, expected_generation=home.generation, subject=principal, permissions=Permission.READ, acknowledge_existing_data=True)


@pytest.mark.asyncio
async def test_identical_concurrent_creation_reuses_home_after_last_slot_is_consumed(instances, monkeypatch):
    from contextlib import asynccontextmanager

    service, files, _, catalog = instances
    slot = sorted(catalog.volumes)[0]
    catalog.volumes = {slot: catalog.volumes[slot]}
    leader_arrived = asyncio.Event()
    follower_arrived, leader_done = asyncio.Event(), asyncio.Event()
    original = files.provisioning

    @asynccontextmanager
    async def paused(**kwargs):
        if not leader_arrived.is_set():
            leader_arrived.set()
            await asyncio.wait_for(follower_arrived.wait(), timeout=30)
        else:
            follower_arrived.set()
            await asyncio.wait_for(leader_done.wait(), timeout=30)
        async with original(**kwargs) as result:
            yield result

    monkeypatch.setattr(files, "provisioning", paused)
    key = operation()
    async with asyncio.TaskGroup() as attempts:
        leader = attempts.create_task(create(service, creation_id=key))
        # Reach the provisioning barrier before launching the same creation.
        # Task submission order alone cannot order the preceding database reads.
        await asyncio.wait_for(leader_arrived.wait(), timeout=30)
        follower = attempts.create_task(create(service, creation_id=key))
        ready = await leader
        leader_done.set()
        recovered = await follower
    assert recovered.status == "active" and recovered.id == ready.id and recovered.home_id == ready.home_id


@pytest.mark.parametrize("boundary", ["home-binding", "grant-admission"])
@pytest.mark.asyncio
async def test_stale_creation_follower_never_restores_a_ready_agents_revoked_grant(instances, monkeypatch, boundary):
    from contextlib import asynccontextmanager
    from contextvars import ContextVar

    service, files, _, _ = instances
    role = ContextVar("fixture_creation_role", default=None)
    follower_paused, leader_done = asyncio.Event(), asyncio.Event()
    original_provision = files.provisioning
    original_grant = files.registry.set_grant

    @asynccontextmanager
    async def paused_home(**kwargs):
        if role.get() == "leader":
            await follower_paused.wait()
        else:
            follower_paused.set()
            await leader_done.wait()
        async with original_provision(**kwargs) as result:
            yield result

    async def paused_grant(**kwargs):
        if role.get() == "leader":
            await follower_paused.wait()
        elif role.get() == "follower":
            follower_paused.set()
            await leader_done.wait()
        return await original_grant(**kwargs)

    if boundary == "home-binding":
        monkeypatch.setattr(files, "provisioning", paused_home)
    else:
        monkeypatch.setattr(files.registry, "set_grant", paused_grant)

    key = operation()

    async def named(name):
        token = role.set(name)
        try:
            return await create(service, creation_id=key)
        finally:
            role.reset(token)

    leader, follower = asyncio.create_task(named("leader")), asyncio.create_task(named("follower"))
    try:
        ready = await leader
        home = await files.registry.get(actor=ready.principal, space_id=ready.home_id)
        await original_grant(actor=host(ready), space_id=home.id, expected_generation=home.generation, subject=ready.principal, permissions=Permission.READ)
        leader_done.set()
        retained = await follower
        assert retained.id == ready.id and retained.status == "active"
        assert (await files.registry.get(actor=ready.principal, space_id=ready.home_id)).permissions == Permission.READ
    finally:
        follower_paused.set()
        leader_done.set()
        await asyncio.gather(leader, follower, return_exceptions=True)


@pytest.mark.asyncio
async def test_company_connection_routes_follow_live_grants_and_provider_switch(instances, tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    import httpx

    from app.gateway.routers import agent_instances as routes
    from deerflow.capabilities.runtime import installation_id

    service, _, sf, _ = instances
    employee = await create(service)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    enabled = True
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: enabled)
    file = tmp_path / "extensions.json"
    server = {"type": "http", "url": "https://example.test/private", "headers": {"Authorization": "Bearer sample"}}
    file.write_text(json.dumps({"mcpServers": {"records": server}}))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    async with sf() as session, session.begin():
        session.add(AgentInstanceGrantRow(instance_id=employee.id, user_id=BOB.subject_id))

    path = f"/api/agent-instances/{employee.id}/connections"

    def http(actor, **kwargs):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=request_app(service, actor=actor, **kwargs)), base_url="http://test")

    async with http(ALICE) as manager, http(BOB) as member:
        [row] = (await manager.get(path)).json()["connections"]
        give = path + "/" + row["id"]
        assert (await member.get(path)).json() == {"connections": []}
        refused = await member.put(give)
        assert (refused.status_code, refused.json()["reason"], refused.json()["owner_id"]) == (403, "not-owner", ALICE.subject_id)
        async with http(ALICE, source="pat") as token:
            assert (await token.put(give)).status_code == 403
        async with http(ALICE, permissions=("agents:read",)) as limited:
            assert (await limited.put(give)).status_code == 403
        response = await manager.put(give)
        assert response.status_code == 204, response.text
        assert installation_id("records", json.loads(file.read_text())["mcpServers"]["records"]) == installation_id("records", server)
        assert (await member.get(path)).json() == {"connections": [{"name": "records", "service_name": None, "picture": None, "glyph": None}]}
        assert (await member.delete(give)).json()["reason"] == "not-owner"
        give = path + "/" + (await manager.get(path)).json()["connections"][0]["id"]
        enabled = False
        assert (await member.get(path)).json() == {"connections": []}
        assert (await manager.put(give)).json()["reason"] == "not-available"
        enabled = True
        assert (await member.get(path)).json()["connections"]
        assert (await manager.delete(give)).status_code == 204
        assert (await member.get(path)).json() == {"connections": []}
        assert (await manager.delete(give)).status_code == 204


@pytest.mark.asyncio
async def test_the_company_account_reaches_only_an_owner_who_is_an_administrator(instances, installation, tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    import httpx

    from app.gateway.routers import agent_instances as routes

    service, *_ = instances
    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        db.get(ServiceConnectionRow, env.id).account_label = "accounts@company.example"
    employee = await create(service, shared_with=BOB)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: True)
    file = tmp_path / "extensions.json"
    file.write_text(json.dumps({"mcpServers": {"parts": {"type": "http", "url": "https://mcp.parts.example/mcp", "description": "Orders and deliveries"}}}))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    path = f"/api/agent-instances/{employee.id}/connections"

    async def read(actor, **kwargs):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request_app(service, actor=actor, **kwargs)), base_url="http://test") as client:
            return await client.get(path)

    owner = {row["name"]: row for row in (await read(ALICE)).json()["connections"]}
    assert owner["sample-mail"]["account_label"] is None
    assert owner["sample-mail"]["service_name"] == "Sample Mail"
    # Where an address leads is told to every owner, and only the host of it.
    assert (owner["parts"]["host"], owner["parts"]["service_id"], owner["parts"]["description"]) == ("mcp.parts.example", None, "Orders and deliveries")
    assert "/mcp" not in (await read(ALICE)).text
    administrator = {row["name"]: row for row in (await read(ALICE, role="admin")).json()["connections"]}
    assert administrator["sample-mail"]["account_label"] == "accounts@company.example"
    # An automation token of the same administrator is not one.
    assert "accounts@company.example" not in (await read(ALICE, role="admin", source="pat")).text
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request_app(service)), base_url="http://test") as client:
        assert (await client.put(f"{path}/{owner['sample-mail']['id']}")).status_code == 204
    # Somebody who does not own the synth is not told either, administrator or not.
    for role in ("user", "admin"):
        [shared] = (await read(BOB, role=role)).json()["connections"]
        assert set(shared) == {"name", "service_name", "picture", "glyph", "choice", "company_choice", "choices"}
        assert shared["service_name"] == "Sample Mail"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("address", "host", "usable"),
    [
        ("https://mcp.parts.example:8443/private/sample-key?key=sample-secret", "mcp.parts.example", True),
        # An address with its own credentials is not used, and they are not told.
        ("https://sample-user:sample-secret@mcp.parts.example/private", "mcp.parts.example", False),
        ("sample-secret", "", False),
        (None, "", False),
    ],
)
async def test_an_address_from_the_environment_tells_an_owner_its_host_alone(instances, tmp_path, monkeypatch, address, host, usable):
    import json
    from types import SimpleNamespace

    import httpx

    from app.gateway.routers import agent_instances as routes

    service, *_ = instances
    employee = await create(service, shared_with=BOB)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: True)
    file = tmp_path / "extensions.json"
    file.write_text(json.dumps({"mcpServers": {"parts": {"type": "http", "url": "$SAMPLE_PARTS_ADDRESS"}}}))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    if address is None:
        monkeypatch.delenv("SAMPLE_PARTS_ADDRESS", raising=False)
    else:
        monkeypatch.setenv("SAMPLE_PARTS_ADDRESS", address)
    path = f"/api/agent-instances/{employee.id}/connections"

    def http(actor):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=request_app(service, actor=actor)), base_url="http://test")

    async with http(ALICE) as owner, http(BOB) as other:
        answer = await owner.get(path)
        [row] = answer.json()["connections"]
        assert (row["host"], row["can_give"], row["reason"]) == (host, usable, None if usable else "not-available")
        assert not any(kept in answer.text for kept in ("sample-user", "sample-secret", "sample-key", "private", "8443", "SAMPLE_PARTS_ADDRESS"))
        given = await owner.put(f"{path}/{row['id']}")
        assert given.status_code == (204 if usable else 409)
        shared = await other.get(path)
        # Somebody who only talks to the synth is told the name, and not where it leads.
        assert [item["name"] for item in shared.json()["connections"]] == (["parts"] if usable else [])
        assert "mcp.parts.example" not in shared.text and "sample-secret" not in shared.text
    # The file keeps the name of the variable, not what it stands for.
    assert json.loads(file.read_text())["mcpServers"]["parts"]["url"] == "$SAMPLE_PARTS_ADDRESS"


@pytest.mark.asyncio
async def test_admin_connection_counts_follow_current_registry_and_live_instances(instances, tmp_path, monkeypatch):
    import json

    from test_mcp_config_secrets import _request_with_role

    from app.gateway.routers import mcp
    from deerflow.agent_instances import connections

    service, _, sf, _ = instances
    first = await create(service)
    second = await create(service, name="Assistant")
    request = _request_with_role("admin")
    request.app.state.agent_instances = service
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: True)
    file = tmp_path / "extensions.json"
    source = {"type": "http", "url": "https://notices.example.test"}
    file.write_text(json.dumps({"mcpServers": {"notices": source}}))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))

    async def counts():
        return (await mcp.get_mcp_configuration(request)).given_agent_counts

    assert await counts() == {"notices": 0}
    [target] = connections.list_connections(first.id, manager=True)
    for instance in (first.id, second.id, "previously-removed"):
        connections.change_grant(instance, target["id"], "manager", give=True)
    assert await counts() == {"notices": 2}
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, first.id)).status = "deleted"
    assert await counts() == {"notices": 1}
    # An administrator learns nothing of a private synth, not even that it uses a connection.
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, second.id)).sharing = "private"
    assert await counts() == {"notices": 0}
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, second.id)).sharing = "shared"
    raw = json.loads(file.read_text())
    raw["mcpServers"]["notices"] = source
    file.write_text(json.dumps(raw))
    assert await counts() == {"notices": 0}


@pytest.mark.asyncio
async def test_connection_manager_read_rechecks_authority_before_delivering_registry(instances, tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace

    import httpx

    from app.gateway.routers import agent_instances as routes

    service, _, sf, _ = instances
    employee = await create(service)
    file = tmp_path / "extensions.json"
    file.write_text(json.dumps({"mcpServers": {"notices": {"type": "http", "url": "https://notices.example.test"}}}))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    monkeypatch.setattr("deerflow.config.app_config.agent_connections_enabled", lambda: True)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    get = service.get
    changed = False

    async def drop_manage_after_first_read(**kwargs):
        nonlocal changed
        view = await get(**kwargs)
        if not changed:
            async with sf() as session, session.begin():
                (await session.get(AgentInstanceRow, employee.id)).owner_id = BOB.subject_id
                session.add(AgentInstanceGrantRow(instance_id=employee.id, user_id=ALICE.subject_id))
            changed = True
        return view

    monkeypatch.setattr(service, "get", drop_manage_after_first_read)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request_app(service)), base_url="http://test") as client:
        path = f"/api/agent-instances/{employee.id}/connections"
        response = await client.get(path)
        assert changed and response.status_code == 403 and "notices" not in response.text
        assert (await client.get(path)).json() == {"connections": []}

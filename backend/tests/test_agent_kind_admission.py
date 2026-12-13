"""Creation limits borrow real SQL; fixture backings never qualify native quotas."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import func, select
from test_agent_instances import create
from test_agent_instances import instances as instances

from deerflow.agent_instances.contract import AgentDenied, Refusal
from deerflow.config import agents_api_config
from deerflow.config.agents_api_config import AgentsApiConfig
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.spaces.contract import InvalidPrincipal


@pytest.fixture(autouse=True)
def configuration(monkeypatch, request):
    monkeypatch.setattr(agents_api_config, "_agents_api_config", AgentsApiConfig(enabled=True, synths=10, synths_per_user=10))
    if "single_connection" in request.node.name:
        import _storage_spaces_test_support as support

        factory = support.create_async_engine
        monkeypatch.setattr(support, "create_async_engine", lambda *args, **kwargs: factory(*args, **kwargs, pool_size=1, max_overflow=0, pool_timeout=0.5))


def policy(service, *, prepared=4, allowed_key=4):
    """The allowance of synth slots as the Gateway reads it: every synth that is not deleted is in use."""

    async def allowance(kind, *, session):
        assert kind == "synth" and session.in_transaction() and session.is_active
        assert session.bind is service._sf.kw["bind"]
        count = await session.scalar(select(func.count()).select_from(AgentInstanceRow).where(AgentInstanceRow.status != "deleted"))
        allowed = min(prepared, max(allowed_key, count))
        return SimpleNamespace(allowed=allowed, allowed_key=allowed_key, prepared=prepared, in_use=count, free=allowed - count)

    service.allowance_of = allowance


def limits(*, synths=10, per_user=10):
    agents_api_config.set_agents_api_config(AgentsApiConfig(enabled=True, synths=synths, synths_per_user=per_user))


async def row_count(sf):
    async with sf() as session:
        return await session.scalar(select(func.count()).select_from(AgentInstanceRow))


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 1])
async def test_a_person_at_their_own_limit_is_refused_by_name_of_the_limit_administrators_included(instances, limit):
    service, _files, sf, _catalog = instances
    limits(synths=4, per_user=limit)
    policy(service)
    if limit:
        await create(service)
    with pytest.raises(Refusal) as error:
        await create(service)
    assert error.value.reason == "synth-owner-limit" and error.value.status == 409
    assert error.value.extra == {"per_user": limit, "mine": limit, "user_id": "alice"}
    assert error.value.detail.startswith(f"You own {limit} synths, and each person can own at most {limit}.")
    assert await row_count(sf) == limit


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["provisioning", "active", "suspended", "ownerless"])
async def test_the_company_at_its_limit_refuses_and_unfinished_paused_and_ownerless_synths_count(instances, status):
    service, _files, sf, _catalog = instances
    policy(service, allowed_key=2)
    first, _second = await create(service, actor=BOB), await create(service)
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, first.id)
        if status == "ownerless":
            from datetime import UTC, datetime

            row.owner_id, row.previous_owner_id, row.ownerless_since, row.ownerless_reason = None, "bob", datetime.now(UTC), "account-off"
        else:
            row.status = status
    for actor, mine, administrator in ((ALICE, 1, True), (BOB, 0 if status == "ownerless" else 1, False)):
        with pytest.raises(Refusal) as error:
            await create(service, actor=actor)
        assert error.value.reason == "synth-limit"
        assert error.value.extra == {"allowed": 2, "in_use": 2, "mine": mine, "administrator": administrator}
        assert "as many synths as are allowed (2)" in error.value.detail
    assert await row_count(sf) == 2


@pytest.mark.asyncio
async def test_a_deleted_synth_counts_toward_no_limit(instances):
    service, _files, sf, _catalog = instances
    limits(per_user=1)
    policy(service, allowed_key=1)
    first = await create(service)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, first.id)).status = "deleted"
    assert (await create(service)).id != first.id


@pytest.mark.asyncio
async def test_an_installation_above_its_key_keeps_every_synth_and_adds_none(instances):
    """``allowed`` is the key's value even where more synths are in use than it allows."""
    service, _files, sf, _catalog = instances
    policy(service, allowed_key=3)
    for _ in range(3):
        await create(service)
    policy(service, allowed_key=1)
    with pytest.raises(Refusal) as error:
        await create(service, actor=BOB)
    assert error.value.reason == "synth-limit" and (error.value.extra["allowed"], error.value.extra["in_use"]) == (1, 3)
    async with sf() as session:
        assert set(await session.scalars(select(AgentInstanceRow.status))) == {"active"} and await row_count(sf) == 3


@pytest.mark.asyncio
async def test_without_a_storage_allowance_the_company_limit_is_the_key(instances):
    service, _files, sf, _catalog = instances
    limits(synths=1)
    await create(service)
    with pytest.raises(Refusal) as error:
        await create(service, actor=BOB)
    assert (error.value.reason, error.value.extra["allowed"]) == ("synth-limit", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("prepared", [0, 1])
async def test_no_free_storage_refuses_without_a_new_row(instances, prepared):
    service, _files, sf, _catalog = instances
    policy(service)
    if prepared:
        await create(service)
    policy(service, prepared=prepared)
    before = await row_count(sf)
    with pytest.raises(Refusal) as error:
        await create(service)
    assert error.value.reason == "synth-none-free"
    assert error.value.extra == {"allowed": 4, "in_use": before}
    assert await row_count(sf) == before


@pytest.mark.asyncio
async def test_exact_creation_retry_bypasses_counts_and_allocates_no_second_home(instances):
    service, _files, sf, _catalog = instances
    limits(synths=2, per_user=1)
    policy(service, prepared=1, allowed_key=1)
    creation_id = operation()
    original = await create(service, creation_id=creation_id)
    assert await create(service, creation_id=creation_id) == original
    with pytest.raises(Refusal):
        await create(service)
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(SpaceBackingRow)) == 1


@pytest.mark.asyncio
async def test_simultaneous_creations_at_the_companys_last_place_commit_only_one(instances):
    service, _files, sf, _catalog = instances
    policy(service, prepared=4, allowed_key=1)
    outcomes = await asyncio.gather(create(service), create(service, actor=BOB), return_exceptions=True)
    accepted = [value for value in outcomes if not isinstance(value, BaseException)]
    refused = [value for value in outcomes if isinstance(value, Refusal)]
    assert len(accepted) == len(refused) == 1 and refused[0].reason == "synth-limit"
    assert await row_count(sf) == 1


@pytest.mark.asyncio
async def test_two_creations_at_once_by_a_person_with_room_for_one_create_one(instances):
    service, _files, sf, _catalog = instances
    limits(per_user=1)
    policy(service)
    outcomes = await asyncio.gather(create(service), create(service), return_exceptions=True)
    accepted = [value for value in outcomes if not isinstance(value, BaseException)]
    refused = [value for value in outcomes if isinstance(value, Refusal)]
    assert len(accepted) == len(refused) == 1 and refused[0].reason == "synth-owner-limit", outcomes
    assert await row_count(sf) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded", ["synth", "assistant", "employee"])
async def test_every_synth_takes_a_synth_slot_and_never_consumes_a_user_or_company_slot(instances, recorded):
    """A slot not yet relabelled still serves, whichever older kind it carries."""
    service, _files, sf, catalog = instances
    specs = list(catalog.volumes.values())
    for spec, kind in zip(specs, ("user", recorded, recorded, "company"), strict=True):
        spec.kind = kind
    policy(service, prepared=2, allowed_key=4)
    first = await create(service, sharing="private")
    second = await create(service)
    async with sf() as session:
        rows = (await session.scalars(select(SpaceBackingRow).where(SpaceBackingRow.space_id.in_((first.home_id, second.home_id))))).all()
    assert sorted(catalog.volumes[row.slot_id].kind for row in rows) == [recorded, recorded]
    with pytest.raises(Refusal):
        await create(service)


@pytest.mark.asyncio
async def test_typed_physical_exhaustion_retains_unfinished_identity_and_retry_never_takes_another_kind(instances):
    service, _files, sf, catalog = instances
    specs = list(catalog.volumes.values())
    for spec, kind in zip(specs, ("synth", "user", "user", "company"), strict=True):
        spec.kind = kind
    policy(service)
    await create(service)
    creation_id = operation()
    with pytest.raises(Refusal) as error:
        await create(service, creation_id=creation_id)
    assert error.value.reason == "synth-none-free"
    async with sf() as session:
        pending = await session.scalar(select(AgentInstanceRow).where(AgentInstanceRow.creation_id == creation_id))
        assert pending.status == "provisioning" and pending.home_id is None
        pending_id = pending.id
        assert await session.scalar(select(func.count()).select_from(SpaceBackingRow)) == 1
    specs[2].kind = "synth"
    resumed = await create(service, creation_id=creation_id)
    assert resumed.id == pending_id and resumed.status == "active"
    async with sf() as session:
        binding = await session.scalar(select(SpaceBackingRow).where(SpaceBackingRow.space_id == resumed.home_id))
    assert catalog.volumes[binding.slot_id].kind == "synth"


@pytest.mark.asyncio
@pytest.mark.parametrize("sharing", ["private", "shared"])
async def test_http_late_capacity_refusal_retains_intent_and_exact_retry_resumes_it(instances, sharing):
    import httpx

    service, _files, sf, catalog = instances
    specs = list(catalog.volumes.values())
    for spec, kind in zip(specs, ("synth", "user", "user", "company"), strict=True):
        spec.kind = kind
    policy(service)
    await create(service, sharing=sharing)
    body = {"creation_id": operation(), "name": "New synth", "sharing": sharing, "brief": "Help."}
    async with sf() as session:
        original_bindings = await session.scalar(select(func.count()).select_from(SpaceBackingRow))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=http_app(service)), base_url="http://test") as client:
        response = await client.post("/api/agent-instances", json=body)
        assert response.status_code == 409, response.text
        assert response.json()["reason"] == "synth-none-free"
        assert response.json()["allowed"] == 4 and response.json()["in_use"] == 2
        async with sf() as session:
            pending = await session.scalar(select(AgentInstanceRow).where(AgentInstanceRow.creation_id == body["creation_id"]))
            assert pending is not None and pending.status == "provisioning" and pending.home_id is None
            pending_id = pending.id
            assert await session.scalar(select(func.count()).select_from(SpaceBackingRow)) == original_bindings
        specs[2].kind = "synth"
        response = await client.post("/api/agent-instances", json=body)
        assert response.status_code == 201, response.text
        assert response.json()["id"] == pending_id and response.json()["status"] == "active" and response.json()["sharing"] == sharing
        async with sf() as session:
            binding = await session.scalar(select(SpaceBackingRow).where(SpaceBackingRow.space_id == response.json()["home_id"]))
            assert binding.slot_id == specs[2].slot_id


async def sql_human(service, files, sf):
    from deerflow.spaces.principals import HostPrincipalResolver

    human = service.directory.human
    borrowed = []

    async def current(reference, *, session=None):
        if session is None:
            async with sf() as reader:
                await reader.scalar(select(func.count()).select_from(AgentInstanceRow))
        else:
            assert session.in_transaction()
            await session.scalar(select(func.count()).select_from(AgentInstanceRow))
            borrowed.append(reference)
        return await human(reference)

    async def in_session(reference, session):
        return await current(reference, session=session)

    current.in_session = in_session
    service.directory.human = current
    files.registry._resolver = HostPrincipalResolver(human=current, nonhuman=service.directory.lookup, nonhuman_in_session=service.directory.lookup_in_session)
    return borrowed


@pytest.mark.asyncio
async def test_actual_single_connection_creation_and_exact_retry_borrow_all_writer_lookups(instances):
    service, files, sf, _catalog = instances
    borrowed = await sql_human(service, files, sf)
    policy(service)
    creation_id = operation()
    async with asyncio.timeout(5):
        instance = await create(service, creation_id=creation_id)
        assert await create(service, creation_id=creation_id) == instance
    assert len(borrowed) >= 4


@pytest.mark.asyncio
async def test_actual_single_connection_http_conversation_creation_borrows_writer(instances):
    import httpx
    from test_agent_conversations import conversations

    service, authority, _threads, sf = await conversations(instances)
    await sql_human(service, instances[1], sf)
    source = await create(service)
    service.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="ready", reason=None))
    app = http_app(service)
    app.state.agent_conversations = authority
    async with asyncio.timeout(5), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/agent-instances/{source.id}/conversations", json={"creation_id": operation()})
    assert response.status_code == 201, response.text


@pytest.mark.asyncio
@pytest.mark.parametrize("sharing", ["private", "shared"])
async def test_anybody_creates_a_synth_of_either_kind_and_owns_it(instances, sharing):
    """No administrator right is needed, also for a shared synth."""
    service, _files, _sf, _catalog = instances
    policy(service)
    synth = await create(service, actor=BOB, sharing=sharing)
    assert (synth.owner_id, synth.creator_id, synth.sharing, synth.status) == ("bob", "bob", sharing, "active")


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["binding", "publication"])
async def test_a_creator_turned_off_midway_leaves_the_creation_unfinished_and_a_retry_once_on_finishes_it(instances, monkeypatch, phase):
    service, _files, sf, _catalog = instances
    policy(service)
    human = service.directory.human
    off = [False]

    async def current(reference):
        return None if reference == ALICE and off[0] else await human(reference)

    service.directory.human = current
    method = "_bind_home" if phase == "binding" else "_finish"
    original = getattr(service, method)

    async def turn_off(*args):
        off[0] = True
        return await original(*args)

    monkeypatch.setattr(service, method, turn_off)
    creation_id = operation()
    with pytest.raises((AgentDenied, InvalidPrincipal)):
        await create(service, creation_id=creation_id)
    async with sf() as session:
        row = (await session.scalars(select(AgentInstanceRow))).one()
        assert row.status == "provisioning"
        assert (row.home_id is None) == (phase == "binding")
        retained_id, retained_home = row.id, row.home_id
    off[0] = False
    monkeypatch.setattr(service, method, original)
    ready = await create(service, creation_id=creation_id)
    assert ready.id == retained_id and ready.status == "active"
    if retained_home is not None:
        assert ready.home_id == retained_home


def http_app(service, *, actor=ALICE):
    from test_agent_instances import request_app

    from app.gateway.refusals import refusal_handler

    app = request_app(service, actor=actor, permissions=("agents:read", "agents:write", "threads:write"))
    app.add_exception_handler(Refusal, refusal_handler)
    return app


@pytest.mark.asyncio
async def test_the_list_answers_the_callers_counts_and_when_it_was_read(instances):
    from datetime import UTC, datetime

    import httpx

    service, _files, _sf, _catalog = instances
    policy(service)
    await create(service)
    await create(service, actor=BOB)
    before = datetime.now(UTC)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=http_app(service)), base_url="http://test") as client:
        response = await client.get("/api/agent-instances")
    after = datetime.now(UTC)
    assert response.status_code == 200
    body = response.json()
    assert body["synths"] == {"per_user": 10, "allowed": 4, "in_use": 2, "mine": 1}
    assert "ai_assistants" not in body and before <= datetime.fromisoformat(body["loaded_at"]) <= after


@pytest.mark.asyncio
async def test_operator_hold_keeps_both_synth_lists_and_detail_readable(instances):
    import httpx
    from test_agent_conversations import conversations

    service, authority, _threads, _sf = await conversations(instances)
    policy(service)
    synth = await create(service)
    colleague_synth = await create(service, actor=BOB, shared_with=ALICE)
    service.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="unavailable", reason="operator-hold"))
    app = http_app(service)
    app.state.agent_conversations = authority
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        mine = await client.get("/api/agent-instances", params={"filter": "mine"})
        shared = await client.get("/api/agent-instances", params={"filter": "shared"})
        detail = await client.get(f"/api/agent-instances/{synth.id}")
    assert mine.status_code == shared.status_code == detail.status_code == 200
    assert [item["id"] for item in mine.json()["instances"]] == [synth.id]
    assert [item["id"] for item in shared.json()["instances"]] == [colleague_synth.id]
    assert detail.json()["id"] == synth.id
    assert detail.json()["execution"] == {"execution": "unavailable", "reason": "operator-hold"}


@pytest.mark.asyncio
async def test_unavailable_creation_refuses_before_enrollment(instances):
    import httpx

    service, _files, sf, _catalog = instances
    service.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="unavailable", reason="operator-hold"))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=http_app(service)), base_url="http://test") as client:
        response = await client.post("/api/agent-instances", json={"creation_id": operation(), "name": "Analyst", "sharing": "private", "brief": ""})
    assert response.status_code == 409 and response.json()["reason"] == "execution-unavailable"
    assert response.json()["execution_reason"] == "operator-hold" and await row_count(sf) == 0


@pytest.mark.asyncio
async def test_conversation_creation_checks_grants_then_execution_before_creating_a_thread(instances):
    import httpx

    service, _files, _sf, _catalog = instances
    instance = await create(service)
    service.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="unavailable", reason="operator-hold"))
    app = http_app(service)
    authority = SimpleNamespace(create=AsyncMock(return_value={"thread_id": "thread"}))
    app.state.agent_conversations = authority
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/agent-instances/{instance.id}/conversations", json={"creation_id": operation()})
    assert response.status_code == 409 and response.json()["execution_reason"] == "operator-hold"
    authority.create.assert_not_awaited()
    service.execution_probe.reset_mock()
    hidden_app = http_app(service, actor=BOB)
    hidden_app.state.agent_conversations = authority
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=hidden_app), base_url="http://test") as client:
        denied = await client.post(f"/api/agent-instances/{instance.id}/conversations", json={"creation_id": operation()})
    assert denied.status_code == 404
    service.execution_probe.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["operator-hold", "storage-unavailable", "agents-none", "space-unverified"])
@pytest.mark.parametrize("action", ["suspend", "delete", "abandon"])
async def test_lifecycle_checks_manage_then_execution_and_allows_unverified_delete(instances, monkeypatch, reason, action):
    import httpx

    from deerflow.agent_instances.lifecycle import InstanceLifecycle

    service, _files, _sf, _catalog = instances
    instance = await create(service)
    service.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="unavailable", reason=reason))
    result = {"complete": True, "instance": instance}
    effect = AsyncMock(return_value=result)
    monkeypatch.setattr(InstanceLifecycle, "abandon" if action == "abandon" else "change", effect)
    suffix = "lifecycle/abandon" if action == "abandon" else "lifecycle"
    body = {"operation_id": operation(), "generation": instance.generation}
    if action != "abandon":
        body["action"] = action
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=http_app(service)), base_url="http://test") as client:
        response = await client.post(f"/api/agent-instances/{instance.id}/{suffix}", json=body)
    if reason == "space-unverified" and action in {"delete", "abandon"}:
        assert response.status_code == 200, response.text
        effect.assert_awaited_once()
    else:
        assert response.status_code == 409, response.text
        assert response.json()["execution_reason"] == reason
        effect.assert_not_awaited()
    service.execution_probe.reset_mock()
    effect.reset_mock()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=http_app(service, actor=BOB)), base_url="http://test") as client:
        hidden = await client.post(f"/api/agent-instances/{instance.id}/{suffix}", json=body)
    assert hidden.status_code == 404
    service.execution_probe.assert_not_awaited()
    effect.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["archive", "delete", "recovery"])
async def test_space_routes_know_no_home_not_even_for_the_synths_owner(instances, monkeypatch, action):
    import httpx
    from test_storage_spaces_routes import request_app

    from app.gateway.refusals import refusal_handler
    from deerflow.features.resources import StorageFeatureLinkRow
    from deerflow.spaces.recovery import SpaceRecovery

    service, files, sf, _catalog = instances
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(StorageFeatureLinkRow.__table__.create)
    instance = await create(service)
    home = await files.registry.get(actor=instance.principal, space_id=instance.home_id)
    effect = AsyncMock(return_value=home)
    monkeypatch.setattr(SpaceRecovery, "accept_current_state" if action == "recovery" else action, effect)
    app = request_app(files)
    app.state.agent_instances = service
    app.add_exception_handler(Refusal, refusal_handler)
    body = {"operation_id": operation(), "generation": home.generation}
    if action == "recovery":
        body["acknowledge_uncertain_outcome"] = True
    else:
        body["action"] = action
    suffix = "recovery" if action == "recovery" else "lifecycle"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post(f"/api/spaces/{home.id}/{suffix}", json=body)
        unknown = await client.post(f"/api/spaces/{operation()}/{suffix}", json=body)
    assert (response.status_code, response.json()) == (unknown.status_code, unknown.json()) and response.status_code == 404, response.text
    effect.assert_not_awaited()

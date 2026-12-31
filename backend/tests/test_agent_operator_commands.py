"""Operator documents from real SQL and filesystem policy, with offline Docker."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import make_storage_fixture, operation, task_tables
from sqlalchemy import select
from test_agent_instances import definition, host
from test_native_create_bridge import fixture as fixture

from app.gateway.auth.models import User
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.storage_spaces import build_storage_services
from deerflow.config.agents_api_config import AgentsApiConfig
from deerflow.config.storage_spaces_config import StoragePlan, StorageSpacesConfig
from deerflow.features.resources import StorageFeatureLinkRow
from deerflow.persistence.agent_instances.model import (
    AgentConversationRow,
    AgentDefinitionRevisionRow,
    AgentInstanceGrantRow,
    AgentInstanceJobRow,
    AgentInstanceRow,
    AgentLifecycleRow,
    AgentMemoryMarkRow,
    AgentMemoryRow,
    SynthLibraryEntryRow,
)
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.memory_clearings import InstanceMemoryNameLeftRow, MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.service_connections.model import ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.spaces.files import SpaceBackingRow, SpaceFileOperationRow
from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow, SpaceMountRow, StorageHostReplacementRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.user.access import AccountActRow, DisabledIdentityRow, HeldConnectionGrantRow, InstallationFactRow, RoleLimitRow
from deerflow.persistence.user.administrator_source import AdministratorSourceRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def operator(tmp_path, request, monkeypatch):
    from app.gateway.agent_operator_services import OperatorCommands

    monkeypatch.setattr("app.gateway.auth.mode.sign_on_only", lambda: False)
    async for original, sf, catalog in make_storage_fixture(tmp_path, request):
        tables = [
            UserRow,
            AdministratorSourceRow,
            AccountActRow,
            InstallationFactRow,
            DisabledIdentityRow,
            RoleLimitRow,
            StorageFeatureLinkRow,
            AgentDefinitionRevisionRow,
            AgentInstanceRow,
            AgentConversationRow,
            AgentInstanceGrantRow,
            AgentInstanceJobRow,
            AgentLifecycleRow,
            AgentMemoryRow,
            AgentMemoryMarkRow,
            InstanceMemoryNameLeftRow,
            MemoryClearingRow,
            MemoryItemRow,
            ServiceConnectionRow,
            SynthConnectionGrantRow,
            HeldConnectionGrantRow,
            SynthLibraryEntryRow,
            AgentWorkRow,
            AgentWorkEventRow,
            *task_tables(),
            RunRow,
            RunChangeClockRow,
        ]
        async with sf.kw["bind"].begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=[row.__table__ for row in tables])
        repository = SQLiteUserRepository(sf)
        owner = User(email="owner@example.com", system_role="admin")
        other = User(email="other@example.com")
        await repository.create_user(owner)
        await repository.create_user(other)
        plan = StoragePlan(users=1, user_gib=1, synths=2, synth_gib=1, company_gib=1)
        config = StorageSpacesConfig(enabled=True, inventory_path=str(tmp_path / "inventory.v2.json"), plan=plan)
        for spec, kind in zip(catalog.volumes.values(), ("user", "synth", "synth", "company"), strict=True):
            spec.kind = kind
        files, agents = build_storage_services(config, catalog, sf, repository)

        class Docker:
            host_id = "current-daemon"

            def _same_host(self):
                pass

            def _call(self, *args):
                assert args == ("ps", "--no-trunc", "--format", "{{.Names}}")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

        app_config = SimpleNamespace(storage_spaces=config, sandbox=SimpleNamespace(replicas=2), agents_api=AgentsApiConfig(enabled=True, synths=2, synths_per_user=3))
        monkeypatch.setattr("app.gateway.storage_spaces.AGENTS_HOLD_PATH", tmp_path / "agents-hold")
        command = OperatorCommands(files=files, agents=agents, repository=repository, runs=RunRepository(sf), config=app_config, adapter=Docker(), home=tmp_path)
        command.fixture = SimpleNamespace(sf=sf, catalog=catalog, owner=owner, other=other, path=tmp_path)
        yield command


async def create(command, *, custody=None, name="Analyst", sharing="private"):
    """``custody`` is an older name that chooses nothing."""
    owner = command.fixture.owner
    snapshot = definition(str(owner.id))
    return await command.agents.create(actor=PrincipalRef("human", str(owner.id)), creation_id=operation(), name=name, sharing=sharing, brief=snapshot.soul, settings={"skills": []})


@pytest.mark.asyncio
async def test_list_reads_current_accounts_and_inflight_runs_without_updating_bindings(operator):
    agent = await create(operator)
    now = datetime.now(UTC)
    for identifier, status, lease in (("live", "running", now + timedelta(minutes=1)), ("expired", "running", now - timedelta(seconds=1)), ("finished", "success", now + timedelta(minutes=1))):
        await bind_chat(operator, agent, identifier)
        await operator.runs.put(identifier, thread_id=identifier, user_id=str(operator.fixture.owner.id), status=status, metadata={"agent_instance_id": agent.id}, lease_expires_at=lease.isoformat())
    async with operator.fixture.sf() as session:
        binding = (await session.scalars(select(SpaceBackingRow))).one()
        before = binding.max_bytes, binding.max_inodes
    document = await operator.run("list", all=False)
    assert document["returncode"] == 0 and document["count"] == 1 and document["deleted_released"] == 0
    row = document["instances"][0]
    assert (row["id"], row["sharing"], row["shared_with"], row["runs_in_flight"], row["attempts_unresolved"]) == (agent.id, "private", 0, 1, 0)
    assert (row["previous_owner_id"], row["ownerless_reason"], row["ownerless_since"]) == (None, None, None)
    assert not {"kind", "custody", "supervisor", "owner_live"} & row.keys()
    assert row["space"]["verified"] is True and row["workspace"] is None
    assert row["last_run_at"] is not None and row["execution"] == "ready"
    async with operator.fixture.sf() as session:
        binding = (await session.scalars(select(SpaceBackingRow))).one()
        assert (binding.max_bytes, binding.max_inodes) == before
    async with operator.fixture.sf() as session, session.begin():
        stored = await session.get(AgentInstanceRow, agent.id)
        stored.sharing, stored.owner_id, stored.previous_owner_id, stored.ownerless_reason, stored.ownerless_since = "shared", None, str(operator.fixture.owner.id), "account-off", now
        session.add(AgentInstanceGrantRow(instance_id=agent.id, user_id=str(operator.fixture.other.id)))
    row = (await operator.run("list", all=True))["instances"][0]
    assert (row["sharing"], row["shared_with"], row["previous_owner_id"], row["ownerless_reason"]) == ("shared", 1, str(operator.fixture.owner.id), "account-off")
    assert datetime.fromisoformat(row["ownerless_since"]) == now


@pytest.mark.asyncio
async def test_list_omits_only_deleted_agents_whose_binding_was_released(operator):
    agent = await create(operator)
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(AgentInstanceRow, agent.id)).status = "deleted"
        (await session.get(SpaceRow, agent.home_id)).status = "deleted"
    document = await operator.run("list", all=False)
    assert document["count"] == 1 and document["instances"][0]["space"]["release"] == "pending"
    async with operator.fixture.sf() as session, session.begin():
        await session.delete((await session.scalars(select(SpaceBackingRow))).one())
    document = await operator.run("list", all=False)
    assert (document["count"], document["deleted_released"], document["instances"]) == (0, 1, [])
    document = await operator.run("list", all=True)
    assert document["count"] == document["deleted_released"] == 1
    assert document["instances"][0]["space"]["slot_id"] is None
    assert document["instances"][0]["space"]["release"] == "done"


@pytest.mark.asyncio
async def test_verify_lists_missing_bound_slot_and_does_not_repair_inventory(operator):
    agent = await create(operator)
    async with operator.fixture.sf() as session:
        binding = (await session.scalars(select(SpaceBackingRow))).one()
    removed = operator.fixture.catalog.volumes.pop(binding.slot_id)
    document = await operator.run("verify")
    assert document["returncode"] == 2 and document["total"] == 3 and document["verified"] == 3
    row = next(row for row in document["spaces"] if row["slot_id"] == removed.slot_id)
    assert row["listed"] is False and row["kind"] is None and row["state"] == "unverified"
    assert row["holder_id"] == agent.id and row["space_id"] == agent.home_id
    assert row["used_bytes"] is row["empty"] is None and row["max_bytes"] == binding.max_bytes
    assert removed.slot_id not in operator.fixture.catalog.volumes


@pytest.mark.asyncio
async def test_verify_shows_a_slot_not_yet_relabelled_with_its_recorded_kind_and_counts_it_as_a_synth_slot(operator):
    """A slot that storage preparation has not relabelled yet is shown as recorded, used and counted as a synth slot."""
    agent = await create(operator)
    async with operator.fixture.sf() as session:
        binding = (await session.scalars(select(SpaceBackingRow))).one()
    for spec, kind in zip(operator.fixture.catalog.volumes.values(), ("user", "assistant", "employee", "company"), strict=True):
        spec.kind = kind
    document = await operator.run("verify")
    rows = {row["slot_id"]: row for row in document["spaces"]}
    assert [rows[slot]["kind"] for slot in operator.fixture.catalog.volumes] == ["user", "assistant", "employee", "company"]
    bound = rows[binding.slot_id]
    assert bound["use"] == "synth" and bound["holder_id"] == agent.id
    assert set(document["plan"]) == {"company", "user", "synth"}
    assert document["plan"]["synth"] == {"allowed_key": 2, "prepared": 2, "in_use": 1}


@pytest.mark.asyncio
async def test_status_reports_the_three_kinds_the_synth_key_and_the_per_person_key(operator):
    from app.gateway.gateway_observation import publish

    lifetime = publish(operator.fixture.path, started_at=datetime.now(UTC) - timedelta(seconds=10))
    try:
        document = await operator.run("status")
        assert set(document["spaces"]) == set(document["unclaimed"]) == set(document["surplus"]) == {"company", "user", "synth"}
        assert document["spaces"]["synth"]["allowed_key"] == 2 and document["per_user"] == 3
        assert (document["execution"], document["reason"]) == ("ready", None)
        operator.config.storage_spaces.plan = operator.config.storage_spaces.plan.model_copy(update={"synths": 0})
        document = await operator.run("status")
        assert (document["execution"], document["reason"]) == ("none", "agents-none")
    finally:
        lifetime.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("kinds", [("user", "synth", "synth", "company"), ("user", "assistant", "employee", "company")])
async def test_status_counts_an_unverified_slot_as_a_synth_slot_whichever_name_the_inventory_records(operator, kinds):
    from app.gateway.gateway_observation import publish

    lifetime = publish(operator.fixture.path, started_at=datetime.now(UTC) - timedelta(seconds=10))
    catalog = operator.fixture.catalog
    specs = list(catalog.volumes.values())
    for spec, kind in zip(specs, kinds, strict=True):
        spec.kind = kind
    original, failing = catalog.verify, specs[1].slot_id

    def verify(slot, **kwargs):
        if slot == failing:
            raise RuntimeError("fixture slot fails its proof")
        return original(slot, **kwargs)

    catalog.verify = verify
    try:
        document = await operator.run("status")
        assert document["storage"] == "incomplete"
        assert document["spaces"]["synth"]["unverified"] == 1 and document["spaces"]["user"]["unverified"] == document["spaces"]["company"]["unverified"] == 0
        assert document["unclaimed"]["synth"] == 1
    finally:
        catalog.verify = original
        lifetime.close()


@pytest.mark.asyncio
async def test_status_requires_actual_gateway_lifetime_and_keeps_daemon_outage_an_answer(operator):
    from app.gateway.gateway_observation import GatewayObservationUnavailable, publish

    with pytest.raises(GatewayObservationUnavailable):
        await operator.run("status")
    start = datetime.now(UTC) - timedelta(seconds=10)
    lifetime = publish(operator.fixture.path, started_at=start)
    try:
        operator.adapter = None
        operator.adapter_error = OSError("offline daemon")
        document = await operator.run("status")
        assert document["returncode"] == 0 and document["storage"] == document["execution"] == "unavailable"
        assert document["storage_reason"] == "admission-failed" and document["reason"] == "storage-unavailable"
        assert document["since_gateway_start"] == {"at": start.isoformat(), "attachments_fenced": {}, "work_attempts_settled": 0, "file_operations_settled": 0}
        assert document["host_id"] is None and document["foreign_hosts"] == []
        assert document["sandbox_slots"] == {"limit": 2, "workspaces_running": None, "chat_sandboxes_running": None}
    finally:
        lifetime.close()


@pytest.mark.asyncio
async def test_status_counts_committed_transitions_since_gateway_start_not_intent_dates(operator):
    from app.gateway.gateway_observation import publish

    agent, other = await create(operator), await create(operator, custody="company", sharing="shared")
    start = datetime.now(UTC) - timedelta(seconds=10)
    old, recent = start - timedelta(days=1), start + timedelta(seconds=1)
    lifetime = publish(operator.fixture.path, started_at=start)
    try:
        async with operator.fixture.sf() as session, session.begin():
            attachment = operation()
            session.add(
                SpaceAttachmentRow(
                    id=attachment,
                    incarnation=operation(),
                    actor_kind="nonhuman",
                    actor_id=agent.principal.subject_id,
                    host_id="current-daemon",
                    container_id="a" * 64,
                    phase="fenced",
                    fence_reason="operator",
                    fenced_by_kind="host",
                    fenced_by_id="current-daemon",
                    fenced_at=recent,
                )
            )
            await session.flush()
            for item in (agent, other):
                session.add(SpaceMountRow(attachment_id=attachment, space_id=item.home_id, generation=1, alias="home" if item == agent else "other", writable=1))
            for result in ({"resolution": "host-settled", "host_settled_at": recent.isoformat()}, {"resolution": "host-settled"}, {"resolution": "host-discarded", "host_settled_at": old.isoformat()}, {"value": "ordinary completion"}):
                session.add(
                    SpaceFileOperationRow(
                        space_id=agent.home_id,
                        operation_id=operation(),
                        actor_kind="human",
                        actor_id=str(operator.fixture.owner.id),
                        generation=1,
                        phase="complete",
                        request={"action": "remove", "path": "absent"},
                        result=result,
                        created_at=old,
                    )
                )
            work_id = operation()
            session.add(
                AgentWorkRow(
                    id=work_id,
                    instance_id=agent.id,
                    creator_id=str(operator.fixture.owner.id),
                    objective="Check",
                    success_criteria="Done",
                    priority="normal",
                    definition_revision=agent.definition_revision,
                    assignment_revision=1,
                    revision=3,
                    status="open",
                    review_required=False,
                    review_state="none",
                )
            )
            await session.flush()
            for revision, action, at in ((1, "attempt_contained", old), (2, "attempt_contained", recent), (3, "attempt_finished", recent)):
                session.add(
                    AgentWorkEventRow(
                        id=operation(),
                        instance_id=agent.id,
                        work_id=work_id,
                        actor_id="current-daemon",
                        actor_kind="host",
                        operation_id=operation(),
                        action=action,
                        revision=revision,
                        assignment_revision=1,
                        request={},
                        result={},
                        created_at=at,
                    )
                )
        document = await operator.run("status")
        assert document["returncode"] == 0 and document["storage"] == document["execution"] == "ready"
        assert document["since_gateway_start"] == {"at": start.isoformat(), "attachments_fenced": {"operator": 1}, "work_attempts_settled": 1, "file_operations_settled": 1}
        assert document["host_id"] == "current-daemon" and document["attachments_active"] == 0
        assert document["instances"] == {"provisioning": 0, "active": 2, "suspended": 0, "deleted": 0, "ownerless": 0, "private": 1, "shared": 1}
    finally:
        lifetime.close()


@pytest.mark.asyncio
async def test_status_reads_incomplete_while_a_slot_fails_verification(operator, monkeypatch):
    from app.gateway.gateway_observation import publish

    lifetime = publish(operator.fixture.path, started_at=datetime.now(UTC) - timedelta(seconds=10))
    try:
        assert (await operator.run("status"))["storage"] == "ready"
        original = operator._slots

        async def failing(snapshot, moves=None):
            slots, allowances = await original(snapshot, moves)
            return [{**slots[0], "state": "unverified"}, *slots[1:]], allowances

        monkeypatch.setattr(operator, "_slots", failing)
        document = await operator.run("status")
        assert document["storage"] == "incomplete" and document["storage_reason"] is None
    finally:
        lifetime.close()


@pytest.mark.asyncio
async def test_status_refuses_a_gateway_restart_during_its_sql_snapshot(operator, monkeypatch):
    from app.gateway.gateway_observation import GatewayObservationUnavailable, publish

    lifetimes = [publish(operator.fixture.path, started_at=datetime.now(UTC))]
    snapshot = operator._snapshot

    async def restarted(**options):
        result = await snapshot(**options)
        lifetimes[0].close()
        lifetimes.append(publish(operator.fixture.path, started_at=datetime.now(UTC)))
        return result

    monkeypatch.setattr(operator, "_snapshot", restarted)
    try:
        with pytest.raises(GatewayObservationUnavailable):
            await operator.run("status")
    finally:
        for lifetime in lifetimes:
            lifetime.close()


async def attachment(command, agent, *, host="current-daemon", phase="active"):
    identifier = operation()
    async with command.fixture.sf() as session, session.begin():
        row = SpaceAttachmentRow(id=identifier, incarnation=operation(), actor_kind="nonhuman", actor_id=agent.principal.subject_id, host_id=host, container_id="a" * 64, phase=phase)
        session.add(row)
        await session.flush()
        home = await session.get(SpaceRow, agent.home_id)
        session.add(SpaceMountRow(attachment_id=identifier, space_id=agent.home_id, generation=home.generation, alias="home", writable=1))
    return identifier


@pytest.mark.asyncio
async def test_adopt_host_requires_explicit_acknowledgement_and_changes_only_the_mapping(operator):
    from app.gateway.agent_operator_contract import CommandRefused

    agent = await create(operator)
    wanted = await attachment(operator, agent, host="old-daemon")
    await attachment(operator, agent, host="old-daemon", phase="fenced")
    with pytest.raises(CommandRefused) as refused:
        await operator.run("adopt-host", old_host="old-daemon", acknowledge_old_host_gone=False)
    assert str(refused.value) == "1 attachments are held by Docker host old-daemon; confirm that VM is powered off or destroyed, then pass --acknowledge-old-host-gone"
    assert refused.value.fields == {"attachments_named": 1}
    async with operator.fixture.sf() as session:
        assert (await session.scalars(select(StorageHostReplacementRow))).all() == []
        before = [(row.id, row.phase, row.container_id, row.fenced_at) for row in (await session.scalars(select(SpaceAttachmentRow).order_by(SpaceAttachmentRow.id))).all()]
    document = await operator.run("adopt-host", old_host="old-daemon", acknowledge_old_host_gone=True)
    assert document["returncode"] == 0 and document["verdict"] == "adopted" and document["attachments_named"] == 1
    assert document["from"] == "old-daemon" and document["host_id"] == "current-daemon" and document["acknowledged"] is True
    async with operator.fixture.sf() as session:
        assert [(row.id, row.phase, row.container_id, row.fenced_at) for row in (await session.scalars(select(SpaceAttachmentRow).order_by(SpaceAttachmentRow.id))).all()] == before
        mapping = await session.get(StorageHostReplacementRow, ("old-daemon", "current-daemon"))
        assert mapping.attachments_named == 1
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(SpaceAttachmentRow, wanted)).phase = "fenced"
    repeated = await operator.run("adopt-host", old_host="old-daemon", acknowledge_old_host_gone=True)
    assert repeated["verdict"] == "already_adopted" and repeated["attachments_named"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "old,expected", [(None, "give --from <Docker engine ID>"), ("current-daemon", "current-daemon is this Docker host; there is nothing to adopt"), ("missing-daemon", "no attachment names Docker host missing-daemon; hosts on record: ")]
)
async def test_adopt_host_refuses_missing_current_and_unknown_hosts_before_a_mapping(operator, old, expected):
    from app.gateway.agent_operator_contract import CommandRefused

    with pytest.raises(CommandRefused) as refused:
        await operator.run("adopt-host", old_host=old, acknowledge_old_host_gone=True)
    assert str(refused.value) == expected
    async with operator.fixture.sf() as session:
        assert (await session.scalars(select(StorageHostReplacementRow))).all() == []


@pytest.mark.asyncio
async def test_verify_refuses_an_unreadable_inventory_instead_of_success_with_a_fallback_catalog(operator):
    from app.gateway.agent_operator_contract import CommandRefused

    operator.storage_reason, operator.storage_text = "inventory-unreadable", "invalid manifest version"
    with pytest.raises(CommandRefused, match="^the inventory cannot be loaded: invalid manifest version$"):
        await operator.run("verify")


@pytest.mark.asyncio
@pytest.mark.parametrize("foreign,missing_id", [(True, False), (False, True)])
async def test_list_keeps_unconfirmed_sandboxes_visible_without_claiming_absence(operator, foreign, missing_id):
    agent = await create(operator)
    identifier = await attachment(operator, agent, host="old-daemon" if foreign else "current-daemon", phase="pending" if missing_id else "active")
    if missing_id:
        async with operator.fixture.sf() as session, session.begin():
            (await session.get(SpaceAttachmentRow, identifier)).container_id = None
    row = (await operator.run("list", all=False))["instances"][0]
    assert row["workspace"]["container"] == "unknown" and row["workspace"]["attachment_id"] == identifier
    if foreign:
        assert row["execution"] == "unavailable" and row["execution_reason"] == "host-replaced"


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["close-sandbox", "close-workspace"])
async def test_close_sandbox_already_closed_has_every_field_and_no_runtime_effect(verb, operator):
    agent = await create(operator)
    document = await operator.run(verb, instance_id=agent.id, end_running_work=False, wait_seconds=0)
    assert document == {
        "command": verb,
        "returncode": 0,
        "note": f"the sandbox for {agent.id} is already closed. A later reply starts a new sandbox if needed.",
        "instance_id": agent.id,
        "verdict": "already_closed",
        "attachments": [],
        "attachments_unconfirmed": [],
        "runs_found": 0,
        "runs_ended": 0,
        "runs_unconfirmed": [],
        "attempts_settled": [],
        "attempts_unconfirmed": [],
        "waited_seconds": 0.0,
    }


async def bind_chat(operator, agent, thread_id):
    async with operator.fixture.sf() as session, session.begin():
        session.add(AgentConversationRow(thread_id=thread_id, instance_id=agent.id, requester_id=str(operator.fixture.owner.id), creation_id=operation(), kind="conversation"))


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["hold", "close", "close-and-stop"])
@pytest.mark.parametrize("verb", ["close-sandbox", "close-workspace"])
async def test_stale_metadata_cannot_target_an_unbound_or_another_synths_run(verb, operator, action):
    agent = await create(operator)
    other = await create(operator, name="Other")
    await bind_chat(operator, other, "elsewhere")
    names = ["unbound", "elsewhere"]
    for name in names:
        await operator.runs.put(
            name, thread_id=name, user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, owner_worker_id="local", lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat()
        )
    if action == "hold":
        assert await operator.runs.interrupt_held_synth_runs(agent.id, "local", names) == []
    else:
        result = await operator.run(verb, instance_id=agent.id, end_running_work=action == "close-and-stop", wait_seconds=0)
        assert result["runs_unconfirmed"] == []
    for name in names:
        assert (await operator.runs.get(name, user_id=None)).get("cancel_action") is None


@pytest.mark.asyncio
async def test_hold_limits_interrupts_to_verified_live_replies(operator):
    agent = await create(operator)
    for name, worker in [("active", "local"), ("moved", "remote"), ("new", "local"), ("prior", "local")]:
        await bind_chat(operator, agent, name)
        await operator.runs.put(
            name, thread_id=name, user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, owner_worker_id=worker, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat()
        )
    await operator.runs.request_cancel("prior", action="interrupt", requested_by=str(operator.fixture.owner.id))
    targets = await operator.runs.interrupt_held_synth_runs(agent.id, "local", ["active", "moved", "prior"])
    assert targets == ["active", "prior"]
    for name in ("active", "prior", "moved", "new"):
        saved = await operator.runs.get(name, user_id=None)
        assert (saved.get("cancel_actor_kind") == "operator") == (name == "active")
        assert saved.get("cancel_action") == ("interrupt" if name in {"active", "prior"} else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["close-sandbox", "close-workspace"])
async def test_close_cannot_claim_no_changes_after_losing_the_order_acknowledgement(verb, operator, monkeypatch):
    from app.gateway.agent_operator_contract import CommandFailed

    agent = await create(operator)
    await bind_chat(operator, agent, "chat")
    await operator.runs.put("reply", thread_id="chat", user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat())
    locked = operator.files.registry.host_locked

    @asynccontextmanager
    async def lose_ack(*args, **kwargs):
        async with locked(*args, **kwargs) as result:
            yield result
        raise OSError("lost acknowledgement")

    monkeypatch.setattr(operator.files.registry, "host_locked", lose_ack)
    with pytest.raises(CommandFailed, match="Could not confirm"):
        await operator.run(verb, instance_id=agent.id, end_running_work=True, wait_seconds=0)
    assert (await operator.runs.get("reply", user_id=None))["cancel_actor_kind"] == "operator"


@pytest.mark.asyncio
async def test_close_rechecks_sandbox_replacement_before_stop(operator, monkeypatch):
    from test_storage_spaces_attachments import ContainedProvider

    from deerflow.spaces.attachments import ResourceMount, SpaceAttachments

    agent = await create(operator)
    provider = operator.adapter = ContainedProvider()
    provider._same_host = lambda: None
    mounts = operator.attachments = SpaceAttachments(operator.files, provider)
    home = await operator.files.registry.get(actor=agent.principal, space_id=agent.home_id)

    async def attach():
        return await mounts.attach(actor=agent.principal, incarnation=operation(), resources=[ResourceMount(agent.home_id, home.generation, "home", writable=True)])

    original = await attach()
    await bind_chat(operator, agent, "chat")
    await operator.runs.put("reply", thread_id="chat", user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat())
    contain = mounts.contain_host
    replacement = None

    async def replace_before_admission(identifier, reason, **kwargs):
        nonlocal replacement
        if replacement is None:
            assert identifier == original.id
            assert await contain(original.id, "idle")
            replacement = await attach()
        else:
            assert identifier == replacement.id
            assert not (await operator.runs.get("reply", user_id=None)).get("cancel_action")
        return await contain(identifier, reason, **kwargs)

    monkeypatch.setattr(mounts, "contain_host", replace_before_admission)
    result = await operator.run("close-sandbox", instance_id=agent.id, end_running_work=True, wait_seconds=0)
    assert result["verdict"] == "closed"
    assert [item["attachment_id"] for item in result["attachments"]] == [replacement.id]
    assert not provider.containers
    assert (await operator.runs.get("reply", user_id=None))["cancel_actor_kind"] == "operator"


@pytest.mark.asyncio
async def test_close_finds_sandbox_opened_while_waiting_for_home_lock(operator, monkeypatch):
    from test_storage_spaces_attachments import ContainedProvider

    from deerflow.spaces.attachments import ResourceMount, SpaceAttachments

    agent = await create(operator)
    operator.adapter = ContainedProvider()
    operator.adapter._same_host = lambda: None
    home = await operator.files.registry.get(actor=agent.principal, space_id=agent.home_id)
    operator.attachments = SpaceAttachments(operator.files, operator.adapter)
    locked = operator.files.registry.host_locked
    waiting, release = asyncio.Event(), asyncio.Event()

    @asynccontextmanager
    async def delayed(*args, **kwargs):
        waiting.set()
        await release.wait()
        async with locked(*args, **kwargs) as result:
            yield result

    monkeypatch.setattr(operator.files.registry, "host_locked", delayed)
    close = asyncio.create_task(operator.run("close-sandbox", instance_id=agent.id, end_running_work=True, wait_seconds=0))
    try:
        await asyncio.wait_for(waiting.wait(), 5)
        attached = await operator.attachments.attach(actor=agent.principal, incarnation=operation(), resources=[ResourceMount(agent.home_id, home.generation, "home", writable=True)])
    finally:
        release.set()
        result = await close
    assert result["verdict"] == "closed"
    assert result["attachments"][0]["attachment_id"] == attached.id
    assert not operator.adapter.containers


@pytest.mark.asyncio
@pytest.mark.parametrize("order", ["close", "hold", "hold-before-start"])
async def test_order_blocks_late_attachment(operator, monkeypatch, order):
    from unittest.mock import AsyncMock

    from test_resident_preparation import setup
    from test_storage_spaces_attachments import ContainedProvider

    from app.gateway.storage_spaces import AGENTS_HOLD_PATH, hold_present
    from deerflow.agent_instances import resident_preparation, runtime
    from deerflow.agent_instances.contract import ExecutionUnavailable
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.spaces.attachments import SpaceAttachments

    agent = await create(operator)
    await bind_chat(operator, agent, "chat")
    await operator.runs.put("reply", thread_id="chat", user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat())
    _, _, residents, *_ = setup(operator.fixture.path, monkeypatch)
    residents.run_manager = RunManager(operator.runs)
    record = residents.run_manager._record_from_store(await operator.runs.get("reply", user_id=None))
    provider = ContainedProvider()
    provider._same_host = lambda: None
    mounts = residents.attachments = SpaceAttachments(operator.files, provider)
    waiting, release = asyncio.Event(), asyncio.Event()
    held = order != "close"
    refreshes = 0

    async def roots():
        nonlocal refreshes
        refreshes += 1
        if refreshes == 1:  # resume checks the same roots before reporting absence
            return ()
        waiting.set()
        await release.wait()
        return ()

    provider.readonly_roots = roots
    instances = SimpleNamespace(files=operator.files, residents=residents, operator_hold=hold_present)
    home = await operator.files.registry.get(actor=agent.principal, space_id=agent.home_id)
    execution = SimpleNamespace(instance=agent, home_generation=home.generation, work=None, requester=PrincipalRef("human", str(operator.fixture.owner.id)), authority=SimpleNamespace(instances=instances), validate=AsyncMock())
    environment = runtime.ExecutionEnvironment(execution, run_record=record)
    if order == "hold-before-start":
        prepare = provider.prepare

        def hold_after_prepare(plan):
            container = prepare(plan)
            AGENTS_HOLD_PATH.touch()
            return container

        provider.prepare = hold_after_prepare

    pending = asyncio.create_task(resident_preparation._attachment(execution, environment, residents, mounts, "reply"))
    try:
        await asyncio.wait_for(waiting.wait(), 5)
        if order == "hold":
            AGENTS_HOLD_PATH.touch()
        elif order == "close":
            result = await operator.run("close-sandbox", instance_id=agent.id, end_running_work=True, wait_seconds=0)
            assert result["runs_unconfirmed"] == ["reply"]
    finally:
        release.set()
    with pytest.raises(ExecutionUnavailable if held else asyncio.CancelledError):
        await pending
    if not held:
        assert record.abort_event.is_set() and record.cancel_actor_kind == "operator"
    assert not provider.containers and not provider.started
    assert residents.entry(agent).preparation is None
    async with operator.fixture.sf() as session:
        row = await session.scalar(select(SpaceAttachmentRow))
        if order == "hold-before-start":
            assert row.phase == "fenced" and row.container_id
        else:
            assert row is None


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["close-sandbox", "close-workspace"])
@pytest.mark.parametrize("heartbeat", [False, True])
async def test_operator_stops_only_the_active_replies_even_without_a_container(verb, operator, heartbeat):
    from app.gateway.agent_operator_contract import CommandRefused

    agent = await create(operator)

    async def begin(name):
        await bind_chat(operator, agent, name)
        lease = (datetime.now(UTC) + timedelta(minutes=2)).isoformat() if heartbeat else None
        await operator.runs.put(name, thread_id=name, user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=lease)

    await begin("first")
    await begin("finished")
    assert (await operator.runs.finalize_if_not_cancelled("finished", status="success")).finalized
    with pytest.raises(CommandRefused):
        await operator.run(verb, instance_id=agent.id, end_running_work=False, wait_seconds=0)
    document = await operator.run(verb, instance_id=agent.id, end_running_work=True, wait_seconds=0)
    assert document["runs_unconfirmed"] == ["first"]
    await begin("after")
    from deerflow.agent_instances.runtime import ExecutionEnvironment, require_live_sandbox
    from deerflow.runtime.runs.manager import RunManager

    manager = RunManager(operator.runs)
    execution = SimpleNamespace(authority=SimpleNamespace(instances=SimpleNamespace(residents=SimpleNamespace(run_manager=manager))), instance=agent)
    record = manager._record_from_store(await operator.runs.get("first", user_id=None))
    env = ExecutionEnvironment(execution, run_record=record)
    with pytest.raises(asyncio.CancelledError):
        await require_live_sandbox(execution, env)
    assert record.abort_event.is_set() and record.cancel_actor_kind == "operator"
    record = env.run_record = manager._record_from_store(await operator.runs.get("after", user_id=None))
    record.abort_event.clear()
    await require_live_sandbox(execution, env)
    assert not record.abort_event.is_set()
    decision = await operator.runs.finalize_if_not_cancelled("first", status="success")
    assert not decision.finalized and decision.cancel_action == "interrupt" and decision.cancel_actor_kind == "operator"
    assert (await operator.runs.finalize_if_not_cancelled("after", status="success")).finalized
    assert (await operator.runs.get("finished", user_id=None))["status"] == "success"


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["close-sandbox", "close-workspace"])
async def test_close_sandbox_refuses_live_work_before_opening_native_evidence(verb, operator, monkeypatch):
    from app.gateway.agent_operator_contract import CommandRefused

    agent = await create(operator)
    identifier = await attachment(operator, agent)
    await bind_chat(operator, agent, "live")
    await operator.runs.put("live", thread_id="live", user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat())
    with pytest.raises(CommandRefused) as refused:
        await operator.run(verb, instance_id=agent.id, end_running_work=False, wait_seconds=0)
    assert str(refused.value) == f"{agent.id} has 1 run in flight; wait for it to end or pass --end-running-work"
    async with operator.fixture.sf() as session:
        row = await session.get(SpaceAttachmentRow, identifier)
        assert row.phase == "active" and row.fenced_at is None
    assert (await operator.runs.get("live", user_id=None))["status"] == "running"


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["close-sandbox", "close-workspace"])
async def test_close_sandbox_foreign_preflight_refuses_before_any_native_effect(verb, operator):
    from app.gateway.agent_operator_contract import CommandRefused

    agent = await create(operator)
    local = await attachment(operator, agent)
    foreign = await attachment(operator, agent, host="old-daemon")
    with pytest.raises(CommandRefused) as refused:
        await operator.run(verb, instance_id=agent.id, end_running_work=True, wait_seconds=0)
    assert str(refused.value) == f"attachment {foreign} was started by Docker host old-daemon, not this one; see adopt-host"
    async with operator.fixture.sf() as session:
        assert (await session.get(SpaceAttachmentRow, local)).phase == (await session.get(SpaceAttachmentRow, foreign)).phase == "active"


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_original,late_run", [(False, False), (True, False), (False, True), (False, None)])
@pytest.mark.parametrize("verb", ["close-sandbox", "close-workspace"])
async def test_close_sandbox_uses_original_graph_and_leaves_finalization_to_the_worker(verb, operator, fixture, changed_original, late_run):
    from test_native_resident_containment_scope import prepare
    from test_storage_spaces_attachments import ContainedProvider

    from deerflow.spaces.attachments import SpaceAttachments
    from deerflow.spaces.native_create_evidence import NativeEvidenceReader
    from deerflow.spaces.operator_containment import OperatorResidentContainmentScopes

    agent = await create(operator)
    provider = ContainedProvider()
    attachments = SpaceAttachments(operator.files, provider)
    storage = (operator.files, operator.fixture.sf, operator.fixture.catalog, attachments, provider)
    _gateway, saved, _captured, objects, calls = await prepare(storage, fixture, space_id=agent.home_id, actor=host(agent, PrincipalRef("human", str(operator.fixture.owner.id))))
    provider._operator_only = True
    evidence = NativeEvidenceReader(fixture[0].pool, daemon_id=provider.host_id)
    provider._containment_scope = OperatorResidentContainmentScopes(files=operator.files, adapter=provider, evidence=evidence)
    operator.adapter, operator.attachments = provider, attachments
    journal = fixture[0].pool / ".native-creates" / (saved.id + ".json")
    before = journal.read_bytes(), journal.stat().st_ino, journal.stat().st_mtime_ns
    try:
        if late_run is None:
            result = await operator.run(verb, instance_id=agent.id, end_running_work=False, wait_seconds=0)
            assert result["command"] == verb and result["returncode"] == 0 and result["verdict"] == "closed"
            assert result["note"] == f"the sandbox for {agent.id} closed. 1 container removed. 0 run ended. A later reply starts a new sandbox if needed."
            assert result["attachments"][0]["attachment_id"] == saved.attachment_id and not objects
            other = "close-workspace" if verb == "close-sandbox" else "close-sandbox"
            again = await operator.run(other, instance_id=agent.id, end_running_work=False, wait_seconds=0)
            assert again["command"] == other and again["returncode"] == 0 and again["verdict"] == "already_closed"
            assert not again["attachments"] and not objects
            return
        if late_run:
            from app.gateway.agent_operator_contract import CommandRefused

            entered, release = asyncio.Event(), asyncio.Event()

            async def held_factory():
                entered.set()
                await release.wait()
                operator.attachments = attachments

            operator.attachments, operator._attachment_factory = None, held_factory
            task = asyncio.create_task(operator.run(verb, instance_id=agent.id, end_running_work=False, wait_seconds=0))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                await bind_chat(operator, agent, "late")
                await operator.runs.put("late", thread_id="late", user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat())
                release.set()
                with pytest.raises(CommandRefused, match="has 1 run in flight"):
                    await task
                assert objects and not any(command[1] in ("stop", "rm") for command in calls)
                async with operator.fixture.sf() as session:
                    assert (await session.get(SpaceAttachmentRow, saved.attachment_id)).phase == "active"
                assert (journal.read_bytes(), journal.stat().st_ino, journal.stat().st_mtime_ns) == before
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
            return
        await bind_chat(operator, agent, "live")
        await operator.runs.put("live", thread_id="live", user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat())
        if changed_original:
            objects[saved.container_id]["Created"] = "changed original"
        document = await operator.run(verb, instance_id=agent.id, end_running_work=True, wait_seconds=0)
        assert document["returncode"] == 2 and document["runs_found"] == 1 and document["runs_ended"] == 0 and document["runs_unconfirmed"] == ["live"]
        if changed_original:
            assert document["verdict"] == "unconfirmed" and document["attachments"] == [] and document["attachments_unconfirmed"] == [saved.attachment_id]
            assert objects and not any(command[1] in ("rm", "stop") for command in calls)
        else:
            assert document["verdict"] == "closed" and document["attachments_unconfirmed"] == []
            closed = document["attachments"][0]
            assert (closed["attachment_id"], closed["container_id"], closed["fence_reason"]) == (saved.attachment_id, saved.container_id, "operator")
            assert closed["fenced_at"] and not objects
        run = await operator.runs.get("live", user_id=None)
        assert run["status"] == "running"
        # The order commits before the daemon confirms removal.
        assert run["cancel_action"] == "interrupt"
        assert run["cancel_actor_kind"] == "operator"
        assert (journal.read_bytes(), journal.stat().st_ino, journal.stat().st_mtime_ns) == before
        assert not any(command[1] in ("create", "start", "run") for command in calls)
    finally:
        evidence.close()


@pytest.mark.asyncio
async def test_closure_wait_deadline_covers_a_stalled_session_and_preserves_original_ids(operator, monkeypatch):
    closed = asyncio.Event()

    @asynccontextmanager
    async def stalled():
        try:
            await asyncio.sleep(10)
            pytest.fail("Stalled checkout must time out")
            yield
        finally:
            closed.set()

    monkeypatch.setattr(operator.files.registry, "_sf", stalled)
    result = await asyncio.wait_for(operator._wait_closed_work(["original-run"], ["original-attempt"], wait_seconds=0.01), 1)
    assert result["runs_found"] == 1 and result["runs_ended"] == 0
    assert result["runs_unconfirmed"] == ["original-run"] and result["attempts_unconfirmed"] == ["original-attempt"]
    assert result["attempts_settled"] == [] and closed.is_set()


@pytest.mark.asyncio
async def test_delete_refuses_a_live_owner_before_sandbox_or_data_changes(operator):
    from app.gateway.agent_operator_contract import CommandRefused

    agent = await create(operator)
    identifier = await attachment(operator, agent)
    with pytest.raises(CommandRefused) as refused:
        await operator.run("delete", instance_id=agent.id, end_running_work=True, wait_seconds=0)
    assert refused.value.fields == {"reason": "owner-active"}
    async with operator.fixture.sf() as session:
        assert (await session.get(AgentInstanceRow, agent.id)).status == "active"
        assert (await session.get(SpaceRow, agent.home_id)).status == "active"
        assert (await session.get(SpaceAttachmentRow, identifier)).phase == "active"


@pytest.mark.asyncio
async def test_delete_tombstones_atomically_and_leaves_the_bound_slot_for_gateway(operator, monkeypatch):
    from deerflow.spaces.recovery import SpaceRecovery

    agent = await create(operator)
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(UserRow, str(operator.fixture.owner.id))).released_at = datetime.now(UTC)
        binding = (await session.scalars(select(SpaceBackingRow))).one()
        slot, handle = binding.slot_id, binding.backing_handle

    async def forbidden(*_args, **_kwargs):
        pytest.fail("The operator command cannot free capacity")

    monkeypatch.setattr(SpaceRecovery, "host_release", forbidden)
    document = await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    assert document["returncode"] == 2 and document["verdict"] == "deleted"
    assert document["space"] == {"space_id": agent.home_id, "slot_id": slot, "release": "pending", "use": "releasing"}
    async with operator.fixture.sf() as session:
        assert (await session.get(AgentInstanceRow, agent.id)).status == (await session.get(SpaceRow, agent.home_id)).status == "deleted"
        assert (await session.get(SpaceBackingRow, handle)).slot_id == slot
    # The Gateway's independent release is observed on an idempotent command retry.
    async with operator.fixture.sf() as session, session.begin():
        await session.delete(await session.get(SpaceBackingRow, handle))
    repeated = await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    assert repeated["returncode"] == 0 and repeated["verdict"] == "already_deleted"
    assert repeated["space"] == {"space_id": agent.home_id, "slot_id": None, "release": "done", "use": None}
    assert not {"memory_left"} & (document.keys() | repeated.keys())


@pytest.mark.asyncio
async def test_delete_says_what_the_memory_service_did_not_remove(operator, monkeypatch):
    from _named_memory_backend import NamedMemoryBackend

    from deerflow.agents.memory import manager
    from deerflow.agents.memory.manager import InstanceMemoryName

    agent = await create(operator)
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(UserRow, str(operator.fixture.owner.id))).released_at = datetime.now(UTC)
        session.add(AgentMemoryRow(instance_id=agent.id, epoch=3))
    backend = NamedMemoryBackend()
    backend.store.refuse(InstanceMemoryName(agent.id, 2))
    monkeypatch.setattr(manager, "_memory_manager", backend)
    document = await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    assert document["verdict"] == "deleted" and document["memory_left"] == [f"{agent.id}.bot.2"]
    assert f"remove there: {agent.id}.bot.2" in document["note"]
    assert [texts for _operation, _bound, texts in backend.store.calls] == [(f"{agent.id}.bot.{number}",) for number in (3, 2, 1)]


@pytest.mark.asyncio
@pytest.mark.parametrize("refused", [True, False], ids=["left", "gone"])
async def test_delete_that_fails_afterwards_still_says_what_is_left(operator, monkeypatch, caplog, refused):
    from _named_memory_backend import NamedMemoryBackend

    from app.gateway.agent_operator_contract import CommandFailed
    from deerflow.agents.memory import manager

    agent = await create(operator)
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(UserRow, str(operator.fixture.owner.id))).released_at = datetime.now(UTC)
        await session.delete((await session.scalars(select(SpaceBackingRow))).one())
        session.add(AgentMemoryRow(instance_id=agent.id, epoch=2))
    told_before = []

    class Watching(NamedMemoryBackend):
        def remove(self, names):
            told_before.extend(record.levelname for record in caplog.records if f"{agent.id}.bot.2, {agent.id}.bot.1" in record.getMessage())
            super().remove(names)

    backend = Watching()
    backend.store.refuse_all = refused
    monkeypatch.setattr(manager, "_memory_manager", backend)

    def broken(*_args, **_kwargs):
        raise RuntimeError("no answer")

    monkeypatch.setattr(type(operator), "_answer", staticmethod(broken))
    with pytest.raises(CommandFailed if refused else RuntimeError, match="no answer") as failed:
        await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    # A command shows warnings only, and has to say the names before it can be stopped.
    assert told_before == ["WARNING"]
    if refused:
        assert failed.value.fields == {"memory_left": [f"{agent.id}.bot.2", f"{agent.id}.bot.1"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("end_running_work", [False, True])
async def test_delete_cannot_skip_unfinished_work_when_sandbox_was_already_closed(operator, end_running_work):
    from app.gateway.agent_operator_contract import CommandRefused

    agent = await create(operator)
    await bind_chat(operator, agent, "live")
    await operator.runs.put("live", thread_id="live", user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat())
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(UserRow, str(operator.fixture.owner.id))).released_at = datetime.now(UTC)
    if end_running_work:
        document = await operator.run("delete", instance_id=agent.id, end_running_work=True, wait_seconds=0)
        assert document["returncode"] == 2 and document["verdict"] == "workspace_closed" and document["runs_unconfirmed"] == ["live"]
        assert document["space"]["release"] is None
    else:
        with pytest.raises(CommandRefused, match="has 1 run in flight"):
            await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    async with operator.fixture.sf() as session:
        assert (await session.get(AgentInstanceRow, agent.id)).status == (await session.get(SpaceRow, agent.home_id)).status == "active"


@pytest.mark.asyncio
async def test_export_writes_a_private_external_archive_without_changing_home(operator, monkeypatch):
    import hashlib
    import os
    import tarfile

    from app.gateway import agent_operator_actions as module

    agent = await create(operator)
    async with operator.fixture.sf() as session:
        binding = (await session.scalars(select(SpaceBackingRow))).one()
    volume = operator.fixture.catalog.verified[binding.slot_id]
    source = volume.data_path / "outputs" / "result.txt"
    source.write_text("Verified result", encoding="utf-8")
    destination = operator.fixture.path.parent / (operator.fixture.path.name + "-exports")
    monkeypatch.setattr(module, "EXPORT_ROOT", destination, raising=False)
    monkeypatch.setattr(os, "statvfs", lambda _path: SimpleNamespace(f_bavail=1 << 50, f_frsize=1))
    ownership = []

    def assign_container_owner(descriptor, uid, gid):
        # Host tests cannot chown to the deployment's container UID. Verify the
        # exact requested ownership without claiming physical qualification.
        assert os.fstat(descriptor).st_mode & 0o777 == 0o600
        ownership.append((uid, gid))

    monkeypatch.setattr(os, "fchown", assign_container_owner)
    document = await operator.run("export", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    archive = destination / Path(document["path"]).name
    assert document["returncode"] == 0 and document["verdict"] == "exported" and archive.exists()
    assert document["space"] == {"space_id": agent.home_id, "slot_id": binding.slot_id, "kind": "synth"}
    assert archive.stat().st_mode & 0o777 == 0o600
    assert ownership == ([(1000, 1000)] if (os.getuid(), os.getgid()) != (1000, 1000) else [])
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == document["sha256"] and archive.stat().st_size == document["bytes"]
    with tarfile.open(archive) as contents:
        assert contents.extractfile("outputs/result.txt").read() == b"Verified result"
        assert len(contents.getmembers()) == document["files"]
    assert source.read_text(encoding="utf-8") == "Verified result"
    assert document["workspace_closed"] is False and document["attachments_unconfirmed"] == []


@pytest.mark.asyncio
async def test_an_order_is_an_effect_even_if_the_archive_no_longer_fits(operator, monkeypatch):
    from app.gateway import agent_operator_actions as module
    from app.gateway.agent_operator_contract import CommandFailed, CommandRefused

    agent = await create(operator)
    await bind_chat(operator, agent, "chat")
    await operator.runs.put("reply", thread_id="chat", user_id=str(operator.fixture.owner.id), status="running", metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat())
    checks = []

    def check(*args):
        checks.append(True)
        if len(checks) > 1:
            raise CommandRefused("Not enough room")

    monkeypatch.setattr(module, "_archive_headroom", check)
    with pytest.raises(CommandFailed, match="Not enough room"):
        await operator.run("export", instance_id=agent.id, end_running_work=True, wait_seconds=0)
    assert (await operator.runs.get("reply", user_id=None))["cancel_actor_kind"] == "operator"


@pytest.mark.asyncio
async def test_export_checks_disk_headroom_before_closing_sandbox_or_creating_a_file(operator, monkeypatch):
    import os

    from app.gateway import agent_operator_actions as module
    from app.gateway.agent_operator_contract import CommandRefused

    agent = await create(operator)
    identifier = await attachment(operator, agent)
    destination = operator.fixture.path.parent / (operator.fixture.path.name + "-exports")
    monkeypatch.setattr(module, "EXPORT_ROOT", destination, raising=False)
    monkeypatch.setattr(os, "statvfs", lambda _path: SimpleNamespace(f_bavail=1 << 29, f_frsize=1))
    with pytest.raises(CommandRefused, match="would leave the data disk under 1 GiB free"):
        await operator.run("export", instance_id=agent.id, end_running_work=True, wait_seconds=0)
    assert not destination.exists()
    async with operator.fixture.sf() as session:
        assert (await session.get(SpaceAttachmentRow, identifier)).phase == "active"


@pytest.mark.asyncio
@pytest.mark.parametrize("discard", [False, True])
async def test_settle_acts_only_on_the_exact_pending_pair_and_reports_the_files(operator, discard):
    agent = await create(operator)
    wanted, sibling = operation(), operation()
    request = {"action": "remove", "path": "outputs/result.txt" if discard else "outputs/absent.txt"}
    async with operator.fixture.sf() as session, session.begin():
        generation = (await session.get(SpaceRow, agent.home_id)).generation
        binding = (await session.scalars(select(SpaceBackingRow))).one()
        for identifier in (wanted, sibling):
            session.add(SpaceFileOperationRow(space_id=agent.home_id, operation_id=identifier, actor_kind="human", actor_id=str(operator.fixture.owner.id), generation=generation, phase="pending", request=request))
    volume = operator.fixture.catalog.verified[binding.slot_id]
    (volume.data_path / "outputs" / "result.txt").write_bytes(b"Kept")
    document = await operator.run("settle", space_id=agent.home_id, operation_id=wanted, discard=discard)
    assert document["returncode"] == 0 and document["verdict"] == ("discarded" if discard else "settled-complete")
    assert document["resolution"] == ("host-discarded" if discard else "host-settled")
    assert document["kind"] == "synth" and document["namespace"] is document["on_behalf_of"] is document["receipt"] is None
    assert document["request"] == request and document["files"] == ["result.txt"]
    async with operator.fixture.sf() as session:
        assert (await session.get(SpaceFileOperationRow, (agent.home_id, sibling))).phase == "pending"
        row = await session.get(SpaceFileOperationRow, (agent.home_id, wanted))
        assert row.phase == ("failed" if discard else "complete") and row.result["host_settled_at"]
        if discard:
            assert row.result["by"] == "operator" and row.result["host_id"] == "current-daemon"
    assert (volume.data_path / "outputs" / "result.txt").read_bytes() == b"Kept"


@pytest.mark.asyncio
@pytest.mark.parametrize("discard", [False, True])
async def test_settle_under_unreadable_parent_keeps_listing_distinct_from_empty(operator, discard):
    import os

    assert os.geteuid() != 0, "A non-root process must encounter the actual directory permissions"
    agent = await create(operator)
    identifier = operation()
    async with operator.fixture.sf.begin() as session:
        binding = (await session.scalars(select(SpaceBackingRow))).one()
        session.add(SpaceFileOperationRow(space_id=agent.home_id, operation_id=identifier, actor_kind="human", actor_id=str(operator.fixture.owner.id), generation=1, phase="pending", request={"action": "remove", "path": "outputs/item"}))
    folder = operator.fixture.catalog.verified[binding.slot_id].data_path / "outputs"
    (folder / "item").write_bytes(b"original")
    prior = folder.stat().st_mode
    try:
        folder.chmod(0)
        with pytest.raises(PermissionError):
            list(folder.iterdir())
        answer = await operator.run("settle", space_id=agent.home_id, operation_id=identifier, discard=discard)
        assert answer["returncode"] == 0
        assert answer["files"] is None and "could not be listed" in answer["note"]
        assert answer["verdict"] == ("discarded" if discard else "settled-unconfirmed")
        assert answer["resolution"] == ("host-discarded" if discard else "host-unconfirmed")
    finally:
        folder.chmod(prior)
    assert (folder / "item").read_bytes() == b"original"


@pytest.mark.asyncio
async def test_settle_preserves_unknown_terminal_resolution(operator, monkeypatch):
    from app.gateway.agent_operator_contract import CommandRefused
    from deerflow.spaces import maintenance

    agent = await create(operator)
    identifier = operation()
    async with operator.fixture.sf.begin() as session:
        session.add(SpaceFileOperationRow(space_id=agent.home_id, operation_id=identifier, actor_kind="human", actor_id=str(operator.fixture.owner.id), generation=1, phase="pending", request={"action": "remove", "path": "outputs/item"}))

    async def settle_from_another_build(_files, candidate, **_options):
        async with operator.fixture.sf.begin() as session:
            row = await session.get(SpaceFileOperationRow, (candidate.space_id, candidate.operation_id))
            row.phase, row.result = "failed", {"resolution": "future-resolution"}

    monkeypatch.setattr(maintenance, "settle_file_operation", settle_from_another_build)
    document = await operator.run("settle", space_id=agent.home_id, operation_id=identifier)
    assert document["verdict"] == "settled-unconfirmed" and document["resolution"] == "future-resolution"
    with pytest.raises(CommandRefused, match="file outcome was not confirmed") as terminal:
        await operator.run("settle", space_id=agent.home_id, operation_id=identifier)
    assert terminal.value.fields == {"verdict": "settled-unconfirmed", "resolution": "future-resolution", "note": "Inspect the target before starting another operation"}


@pytest.mark.asyncio
async def test_pending_pages_include_the_retained_home_after_the_summary_limit(operator):
    from app.gateway.gateway_observation import publish

    homes = sorted([await create(operator), await create(operator, custody="company")], key=lambda instance: instance.home_id)
    first, last = homes
    claim, incarnation = operation(), operation()
    async with operator.fixture.sf.begin() as session:
        for number in range(201):
            session.add(SpaceFileOperationRow(space_id=first.home_id, operation_id=f"{number:032x}", actor_kind="human", actor_id=str(operator.fixture.owner.id), generation=1, phase="pending", request={"action": "remove"}))
        session.add(SpaceFileOperationRow(space_id=last.home_id, operation_id=operation(), actor_kind="human", actor_id=str(operator.fixture.owner.id), generation=1, phase="pending", request={"action": "copy"}))
        session.add(SpaceAttachmentRow(id=claim, incarnation=incarnation, actor_kind="nonhuman", actor_id=last.principal.subject_id, host_id=operator.adapter.host_id, container_id="a" * 64, phase="active"))
        await session.flush()
        session.add(SpaceMountRow(attachment_id=claim, space_id=last.home_id, generation=1, alias="home", writable=1))
    lifetime = publish(operator.fixture.path, started_at=datetime.now(UTC))
    try:
        summary = await operator.run("status")
    finally:
        lifetime.close()
    assert summary["file_operations_pending"] == 202
    assert len(summary["pending_operations"]) == 200 and summary["pending_operations_truncated"]
    page = await operator.run("pending")
    assert page["total"] == 202 and page["operations"] == summary["pending_operations"]
    tail = await operator.run("pending", after=page["next_after"])
    assert tail["total"] == 202 and tail["next_after"] is None and len(tail["operations"]) == 2
    row = tail["operations"][-1]
    assert (row["space_id"], row["instance_id"], row["generation"], row["action"]) == (last.home_id, last.id, 1, "copy")
    assert row["attachments"] == [{"attachment_id": claim, "incarnation": incarnation, "host_id": operator.adapter.host_id, "container_id": "a" * 64, "generation": 1, "phase": "active"}]


@pytest.mark.asyncio
async def test_untyped_home_owner_is_verified_before_operator_settlement_and_rollback(operator, monkeypatch):
    import os

    from app.gateway.agent_operator_contract import CommandRefused
    from deerflow.spaces import incarnations
    from deerflow.spaces.runtime_owner import RUNTIME_LOCK

    agent = await create(operator)
    identifier = operation()
    async with operator.fixture.sf.begin() as session:
        binding = (await session.scalars(select(SpaceBackingRow))).one()
        session.add(SpaceFileOperationRow(space_id=agent.home_id, operation_id=identifier, actor_kind="human", actor_id=str(operator.fixture.owner.id), generation=1, phase="pending", request={"action": "remove", "path": "outputs/item"}))
    volume = operator.fixture.catalog.verified[binding.slot_id]
    volume.spec.kind = None
    volume.data_path.chmod(0o770)
    target = volume.data_path.stat()

    class ObservedHost:
        def __getattr__(self, name):
            return getattr(os, name)

        def fstat(self, fd):
            observed = os.fstat(fd)
            if (observed.st_dev, observed.st_ino) != (target.st_dev, target.st_ino):
                return observed
            fields = list(observed)
            fields[4] = target.st_uid + 1
            return os.stat_result(fields)

    # The fixture process cannot chown a directory. Substitute only the UID
    # read from the actual Home descriptor; paths, bindings and SQL stay real.
    monkeypatch.setattr(incarnations, "os", ObservedHost())
    (operator.fixture.path / RUNTIME_LOCK).touch(mode=0o600)
    for command, arguments in (("settle", {"space_id": agent.home_id, "operation_id": identifier}), ("check-rollback", {})):
        with pytest.raises(CommandRefused, match="unqualified owner"):
            await operator.run(command, **arguments)
    async with operator.fixture.sf() as session:
        assert (await session.get(SpaceFileOperationRow, (agent.home_id, identifier))).phase == "pending"


@pytest.mark.asyncio
async def test_rollback_requires_original_readonly_inode_and_unique_agent_owner(operator):
    from dataclasses import replace

    from app.gateway.agent_operator_contract import CommandRefused
    from app.gateway.agent_operator_rollback import _check_roots
    from app.gateway.agent_operator_services import inspect_operator_volume
    from deerflow.spaces.attachments import ResourceMount, RetainedAttachment
    from deerflow.spaces.native_resident_evidence import NativeResidentRoot
    from deerflow.spaces.readonly_roots import ReadOnlyRoot

    agent = await create(operator)
    other = await create(operator, custody="company")
    async with operator.fixture.sf() as session:
        bindings = {binding.space_id: inspect_operator_volume(operator.files, binding)[0] for binding in (await session.scalars(select(SpaceBackingRow))).all()}
    home = ResourceMount(agent.home_id, 1, "home", True)
    claim = RetainedAttachment(operation(), operation(), agent.principal, operator.adapter.host_id, (home,), "active", "a" * 64)
    shared = bindings[other.home_id]
    (shared.data_path / "shared").mkdir()
    projection = ReadOnlyRoot.capture(shared, "shared", "/mnt/user-data/shared")
    record = SimpleNamespace(roots=(NativeResidentRoot.from_view(home, bindings[agent.home_id]), NativeResidentRoot.from_readonly(projection)))
    bound = {agent.home_id: (1, bindings[agent.home_id])}
    owners = {agent.home_id: agent.principal.subject_id}
    seen = set()
    _check_roots(claim, record, bound, owners, seen, (projection,))
    with pytest.raises(CommandRefused, match="one active Home and owner"):
        _check_roots(replace(claim, id=operation()), record, bound, owners, seen, (projection,))
    with pytest.raises(CommandRefused, match="one active Home and owner"):
        _check_roots(replace(claim, actor=other.principal), record, bound, owners, set(), (projection,))
    (shared.data_path / "shared").rename(shared.data_path / "original")
    (shared.data_path / "shared").mkdir()
    current = ReadOnlyRoot.capture(shared, "shared", "/mnt/user-data/shared")
    assert current.source == projection.source and current.identity != projection.identity
    with pytest.raises(CommandRefused, match="current storage roots"):
        _check_roots(claim, record, bound, owners, set(), (current,))


def test_rollback_reports_bounded_mismatches_in_attachment_order(fixture):
    from app.gateway.agent_operator_contract import CommandRefused
    from app.gateway.agent_operator_rollback import _check_host

    journal = fixture[0]
    keys = [f"{number:032x}" for number in range(201)]
    files = SimpleNamespace(catalog=SimpleNamespace(volumes={}))
    adapter = SimpleNamespace(host_id=journal.daemon_id, bootstrap_residents=lambda **kwargs: [SimpleNamespace(attachment_id=key) for key in reversed(keys[1:])])
    claims = [SimpleNamespace(id=key) for key in keys[:2]]
    with pytest.raises(CommandRefused) as refused:
        _check_host(files, adapter, journal.pool, claims, {}, {}, ())
    assert refused.value.fields["workspace_mismatch_count"] == 201
    assert refused.value.fields["workspace_mismatches"] == [{"attachment_id": key, "in_docker": number != 0, "in_native_journal": False, "in_retained_sql": number < 2} for number, key in enumerate(keys[:200])]


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["close-sandbox", "close-workspace"])
async def test_offline_rollback_refuses_active_pool_or_home_writer_and_checks_every_page(verb, operator, monkeypatch):
    from app.gateway import agent_operator_rollback
    from app.gateway.agent_operator_contract import CommandRefused
    from deerflow.spaces.runtime_owner import RUNTIME_LOCK, PoolRuntimeOwner
    from deerflow.spaces.workflows import acquire, close

    agent = await create(operator)
    path = operator.fixture.path
    (path / RUNTIME_LOCK).touch(mode=0o600)
    (path / ".native-creates").mkdir(mode=0o700)
    monkeypatch.setattr(operator.adapter, "bootstrap_residents", lambda **kwargs: (), raising=False)
    async with operator.fixture.sf.begin() as session:
        binding = (await session.scalars(select(SpaceBackingRow))).one()
        for number in range(201):
            session.add(SpaceFileOperationRow(space_id=agent.home_id, operation_id=f"{number:032x}", actor_kind="human", actor_id=str(operator.fixture.owner.id), generation=1, phase="pending", request={"action": "copy"}))
    owner = PoolRuntimeOwner(path)
    owner.acquire()
    try:
        with pytest.raises(CommandRefused, match="pool"):
            await operator.run("check-rollback")
    finally:
        owner.close()
    locked = acquire({agent.home_id: operator.fixture.catalog.verified[binding.slot_id]})
    try:
        with pytest.raises(CommandRefused, match="workflow"):
            await operator.run("check-rollback")
    finally:
        close(locked)
    async with agent_operator_rollback.operator_exclusion(operator.home, exclusive=False):
        with pytest.raises(CommandRefused, match="operator command"):
            await operator.run("check-rollback")
    async with agent_operator_rollback.operator_exclusion(operator.home, exclusive=True):
        with pytest.raises(CommandRefused, match="rollback check"):
            await operator.run(verb, instance_id=agent.id)
    document = await operator.run("check-rollback")
    assert document["returncode"] == 0 and document["checked"] == document["total"] == 201
    assert document["pages"] == 2
    page = agent_operator_rollback.pending_page

    async def missing_tail(session, after=None):
        if after:
            return [], None
        return await page(session, after)

    with monkeypatch.context() as patch:
        patch.setattr(agent_operator_rollback, "pending_page", missing_tail)
        with pytest.raises(CommandRefused, match="page is missing"):
            await operator.run("check-rollback")
    async with operator.fixture.sf.begin() as session:
        session.add(SpaceAttachmentRow(id=operation(), incarnation=operation(), host_id=operator.adapter.host_id, phase="pending", actor_kind="nonhuman", actor_id=agent.principal.subject_id))
    with pytest.raises(CommandRefused):
        await operator.run("check-rollback")


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", ["[]", "null", '{"facts":[]}'])
@pytest.mark.parametrize("discard", [False, True])
async def test_settle_malformed_receipt_remains_inspectable_and_can_be_explicitly_discarded(operator, payload, discard):
    from deerflow.spaces.workflows import WorkflowReceipt

    agent = await create(operator)
    identifier = operation()
    request = {"action": "feature-workflow", "namespace": "hm.shared"}
    async with operator.fixture.sf() as session, session.begin():
        generation = (await session.get(SpaceRow, agent.home_id)).generation
        binding = (await session.scalars(select(SpaceBackingRow))).one()
        session.add(SpaceFileOperationRow(space_id=agent.home_id, operation_id=identifier, actor_kind="human", actor_id=str(operator.fixture.owner.id), generation=generation, phase="pending", request=request))
    receipt = WorkflowReceipt(operator.fixture.catalog.verified[binding.slot_id], identifier, request)
    receipt.path.write_text(payload, encoding="utf-8")
    receipt.path.chmod(0o600)
    before = receipt.path.read_bytes(), receipt.path.stat().st_ino
    document = await operator.run("settle", space_id=agent.home_id, operation_id=identifier, discard=discard)
    assert (document["verdict"], document["returncode"]) == (("discarded", 0) if discard else ("unsettled", 2))
    assert document["receipt"] is None
    assert (receipt.path.read_bytes(), receipt.path.stat().st_ino) == before
    async with operator.fixture.sf() as session:
        assert (await session.get(SpaceFileOperationRow, (agent.home_id, identifier))).phase == ("failed" if discard else "pending")


@pytest.mark.asyncio
async def test_gateway_logs_operator_delete_only_after_actual_slot_reclamation(operator, monkeypatch, caplog):
    import logging

    from test_compose_user_reclamation import ContainmentFixture

    from app.gateway import storage_reclamation as module
    from app.gateway import storage_spaces as ss

    agent = await create(operator, custody="company")
    async with operator.fixture.sf() as session, session.begin():
        (await session.get(UserRow, str(operator.fixture.owner.id))).released_at = datetime.now(UTC)
        slot = (await session.scalars(select(SpaceBackingRow))).one().slot_id
    await operator.run("delete", instance_id=agent.id, end_running_work=False, wait_seconds=0)
    provider = ContainmentFixture(operator.fixture.sf)
    app = SimpleNamespace(state=SimpleNamespace(storage_spaces=operator.files, storage_spaces_enabled=True, agent_instances=operator.agents, agent_execution=ss.ExecutionStatus(qualified_provider=provider)))

    async def no_users(_app):
        return 0

    monkeypatch.setattr(module, "reclaim_released_user_spaces", no_users)
    caplog.set_level(logging.INFO)
    expected = f"agents: synth {agent.id} deleted by the operator; space {slot} released"
    provider.proof_error = RuntimeError("absence is unconfirmed")
    assert await module.finish_releases(app) == 0
    assert expected not in caplog.messages
    provider.proof_error = None
    assert await module.finish_releases(app) == 1
    assert caplog.messages.count(expected) == 1
    assert await module.finish_releases(app) == 0
    assert caplog.messages.count(expected) == 1


@pytest.mark.asyncio
async def test_closure_wait_requires_terminal_runs_and_preserves_normal_completion_without_a_fence_reason(operator):
    agent = await create(operator)
    owner = str(operator.fixture.owner.id)
    for identifier, status in (("completed", "success"), ("expired", "running")):
        await bind_chat(operator, agent, identifier)
        await operator.runs.put(identifier, thread_id=identifier, user_id=owner, status=status, metadata={"agent_instance_id": agent.id}, lease_expires_at=(datetime.now(UTC) - timedelta(seconds=5)).isoformat())
    work_id, attempt_id = operation(), operation()
    async with operator.fixture.sf() as session, session.begin():
        session.add(
            AgentWorkRow(
                id=work_id,
                instance_id=agent.id,
                creator_id=owner,
                objective="Check",
                success_criteria="Done",
                priority="normal",
                definition_revision=agent.definition_revision,
                assignment_revision=1,
                revision=1,
                status="open",
                review_required=False,
                review_state="none",
            )
        )
        await session.flush()
        session.add(
            AgentWorkAttemptRow(
                id=attempt_id,
                work_id=work_id,
                activation_id=operation(),
                requester_id=owner,
                assignment_revision=1,
                instance_generation=agent.generation,
                definition_revision=agent.definition_revision,
                status="succeeded",
                run_id="completed",
                request={},
                settled_at=datetime.now(UTC),
                contained_reason=None,
            )
        )
    result = await operator._wait_closed_work(["completed", "expired"], [attempt_id], wait_seconds=0.5)
    assert result["runs_found"] == 2 and result["runs_ended"] == 1 and result["runs_unconfirmed"] == ["expired"]
    assert result["attempts_settled"] == [{"attempt_id": attempt_id, "work_id": work_id, "run_id": "completed", "reason": None}]
    assert result["attempts_unconfirmed"] == []

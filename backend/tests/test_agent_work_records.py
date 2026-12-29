"""Real SQL and authority for records-only Work; no simulated execution claims."""

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_instances import create, definition, owned_by
from test_agent_instances import instances as instances

from deerflow.agent_instances.contract import AgentConflict, AgentDenied, DefinitionSnapshot, NotGiver, NotOwner
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import DelegateWork, WorkCommand
from deerflow.persistence.agent_instances.human_input import HumanInputEventRow, HumanInputReadRow, HumanInputRequestRow, HumanInputResponseRow
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceGrantRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow


@pytest_asyncio.fixture
async def work(instances):
    from deerflow.features.resources import StorageFeatureLinkRow

    agents, files, sf, catalog = instances
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(StorageFeatureLinkRow.__table__.create, checkfirst=True)
        await connection.run_sync(lambda c: AgentWorkRow.__table__.create(c, checkfirst=True))
        await connection.run_sync(lambda c: AgentWorkAttemptRow.__table__.create(c, checkfirst=True))
        await connection.run_sync(lambda c: AgentWorkEventRow.__table__.create(c))
        for model in (HumanInputRequestRow, HumanInputResponseRow, HumanInputEventRow, HumanInputReadRow):
            await connection.run_sync(model.__table__.create)
    snapshot = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "work_policy": {"enabled": True}}, soul="Maintain useful technical documentation.")
    instance = await create(agents, custody="company", shared_with=BOB, snapshot=snapshot)
    return AgentWork(agents), instance, sf


async def delegate(service, instance, *, actor=ALICE, open_to_everyone=True, **kwargs):
    """A task that everybody with access to the synth reads, unless a test closes it."""
    request = DelegateWork(operation_id=operation(), objective="Review the deployment guide", success_criteria="Explain the verified gaps", **kwargs)
    return await service.delegate(actor=actor, instance_id=instance.id, request=request, open_to_everyone=open_to_everyone)


async def in_hand_of(sf, record, person):
    """From now on this person has the task in hand; it is open to everyone."""
    async with sf() as session, session.begin():
        row = await session.get(AgentWorkRow, record["id"])
        row.giver_id, row.open_to_everyone = person.subject_id, True


def command(record, action, **kwargs):
    return WorkCommand(operation_id=operation(), expected_revision=record["revision"], expected_assignment_revision=record["assignment_revision"], action=action, **kwargs)


@pytest.mark.asyncio
async def test_delegation_is_idempotent_attributed_and_records_only(work):
    service, instance, sf = work
    body = DelegateWork(operation_id=operation(), objective="Review guide", success_criteria="List gaps")
    first = await service.delegate(actor=ALICE, instance_id=instance.id, request=body, open_to_everyone=True)
    assert await service.delegate(actor=ALICE, instance_id=instance.id, request=body, open_to_everyone=True) == first
    assert first["status"] == "open" and first["review_required"] is True
    assert first["assignment_revision"] == first["revision"] == 1
    assert first["creator_id"] == "alice" and first["execution_available"] is True
    assert first["attempt"] is None
    history = await service.history(actor=BOB, instance_id=instance.id, work_id=first["id"])
    assert len(history) == 1 and history[0]["actor_id"] == "alice"
    with pytest.raises(AgentConflict):
        await service.delegate(actor=ALICE, instance_id=instance.id, request=body.model_copy(update={"objective": "Different"}))


@pytest.mark.asyncio
async def test_work_reads_keep_records_and_probe_once_per_agent(work):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    service, instance, _ = work
    first = await delegate(service, instance)
    await delegate(service, instance)
    probe = AsyncMock(return_value=SimpleNamespace(execution="unavailable", reason="space-unverified"))
    service.agents.execution_probe = probe
    records = await service.list(actor=ALICE, instance_id=instance.id)
    assert len(records) == 2
    assert all(record["availability"] == "unavailable" and not record["execution_available"] and record["execution_reason"] == "space-unverified" for record in records)
    probe.assert_awaited_once_with(instance.id)
    probe.reset_mock()
    record = await service.get(actor=ALICE, instance_id=instance.id, work_id=first["id"])
    assert record["execution_reason"] == "space-unverified" and record["objective"] == first["objective"]
    probe.assert_awaited_once_with(instance.id)


@pytest.mark.asyncio
async def test_current_grants_filter_work_before_pagination_and_retry(work):
    service, instance, sf = work
    first = await delegate(service, instance)
    async with sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (instance.id, "bob")))
    assert await service.list(actor=BOB, limit=1) == []
    with pytest.raises(AgentDenied):
        await service.get(actor=BOB, instance_id=instance.id, work_id=first["id"])
    with pytest.raises(AgentDenied):
        await service.delegate(actor=BOB, instance_id=instance.id, request=DelegateWork(operation_id=operation(), objective="Hidden", success_criteria="Hidden"))


@pytest.mark.asyncio
async def test_assignment_and_row_revisions_fence_edits_and_exact_retries(work):
    service, instance, sf = work
    first = await delegate(service, instance)
    edit = command(first, "edit", objective="Review the revised deployment guide")
    changed = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=edit)
    assert changed["assignment_revision"] == changed["revision"] == 2
    assert await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=edit) == changed
    with pytest.raises(AgentConflict):
        await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "cancel"))
    cancelled = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(changed, "cancel"))
    assert cancelled["status"] == "cancelled"
    with pytest.raises(AgentConflict):
        await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(cancelled, "edit", objective="Changed behind completion"))
    reopened = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(cancelled, "reopen", note="Continue after review"))
    assert reopened["status"] == "open" and reopened["assignment_revision"] == 4


@pytest.mark.asyncio
async def test_a_brief_without_any_rules_for_assignments_takes_one_by_the_defaults(work):
    """There is no switch: a synth whose brief says nothing about assignments, or once switched them off, has them."""
    from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow

    service, instance, sf = work
    first = await delegate(service, instance)
    disabled = definition()
    async with sf() as session, session.begin():
        session.add(AgentDefinitionRevisionRow(revision=disabled.revision, owner_id=disabled.owner_id, config=disabled.config, soul=disabled.soul))
        await session.flush()
        (await session.get(AgentInstanceRow, instance.id)).definition_revision = disabled.revision
    given = await delegate(service, instance)
    assert (given["priority"], given["review_required"], given["definition_revision"]) == ("normal", True, disabled.revision)
    switched_off = DefinitionSnapshot.capture(owner_id="alice", config={"name": "analyst", "work_policy": {"enabled": False, "default_priority": "high"}}, soul="Help.")
    async with sf() as session, session.begin():
        session.add(AgentDefinitionRevisionRow(revision=switched_off.revision, owner_id="alice", config=switched_off.config, soul=switched_off.soul))
        await session.flush()
        (await session.get(AgentInstanceRow, instance.id)).definition_revision = switched_off.revision
    assert (await delegate(service, instance))["priority"] == "high"
    current = await service.get(actor=BOB, instance_id=instance.id, work_id=first["id"])
    assert current["needs_mandate_reconciliation"] is True
    changed = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(current, "cancel"))
    assert changed["status"] == "cancelled"
    assert len(await service.history(actor=BOB, instance_id=instance.id, work_id=first["id"])) == 2


@pytest.mark.asyncio
async def test_sources_require_shared_audience_and_are_redacted_after_revocation(work):
    from deerflow.agent_instances.work_contract import WorkSource
    from deerflow.persistence.spaces.model import SpaceRow
    from deerflow.spaces.contract import Custody, MutationMode

    service, instance, sf = work
    private = await service.agents.files.create(actor=ALICE, name="Private source", custody=Custody.personal(ALICE), mode=MutationMode.NATIVE)
    with pytest.raises(AgentDenied) as caught:
        await delegate(service, instance, sources=[WorkSource(space_id=private.id, path="private.txt")])
    assert caught.value.reason == "source-not-shared"
    ref = WorkSource(space_id=instance.home_id, path="library/guide.txt")
    request = DelegateWork(operation_id=operation(), objective="Review guide", success_criteria="List gaps", sources=[ref])
    first = await service.delegate(actor=ALICE, instance_id=instance.id, request=request, open_to_everyone=True)
    assert first["sources"][0]["current_contents"] == "not_checked"
    # Whoever reads the task reads the synth's Home without any right on the Space.
    assert (await service.get(actor=BOB, instance_id=instance.id, work_id=first["id"]))["sources"] == first["sources"]
    async with sf() as session, session.begin():
        (await session.get(SpaceRow, instance.home_id)).status = "deleted"
    retry = await service.delegate(actor=ALICE, instance_id=instance.id, request=request, open_to_everyone=True)
    assert retry["id"] == first["id"] and retry["sources"] == [{"kind": "unavailable", "current_contents": "not_checked"}]
    history = await service.history(actor=ALICE, instance_id=instance.id, work_id=first["id"])
    assert history[0]["record"]["sources"] == retry["sources"]
    changed = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "cancel"))
    assert changed["status"] == "cancelled"


@pytest.mark.asyncio
async def test_defaults_and_current_authority_hold_on_retry(work):
    service, instance, sf = work
    body = DelegateWork(operation_id=operation(), objective="Colleague request", success_criteria="Explain result")
    first = await service.delegate(actor=BOB, instance_id=instance.id, request=body)
    with pytest.raises(NotOwner):
        await service.delegate(actor=BOB, instance_id=instance.id, request=body.model_copy(update={"operation_id": operation(), "priority": "urgent"}))
    await in_hand_of(sf, first, ALICE)
    with pytest.raises(NotGiver):
        await service.command(actor=BOB, instance_id=instance.id, work_id=first["id"], request=command(first, "cancel"))
    assert (await service.get(actor=BOB, instance_id=instance.id, work_id=first["id"]))["id"] == first["id"]
    async with sf() as session, session.begin():
        await session.delete(await session.get(AgentInstanceGrantRow, (instance.id, "bob")))
    with pytest.raises(AgentDenied):
        await service.delegate(actor=BOB, instance_id=instance.id, request=body)


@pytest.mark.asyncio
async def test_concurrent_delegation_and_edits_have_one_effect(work):
    import asyncio

    from sqlalchemy import func, select

    service, instance, sf = work
    body = DelegateWork(operation_id=operation(), objective="Once", success_criteria="One record")
    one, two = await asyncio.gather(*(service.delegate(actor=ALICE, instance_id=instance.id, request=body) for _ in range(2)))
    assert one == two
    changes = [command(one, "edit", objective=value) for value in ("First change", "Second change")]
    results = await asyncio.gather(*(service.command(actor=ALICE, instance_id=instance.id, work_id=one["id"], request=c) for c in changes), return_exceptions=True)
    assert sum(isinstance(r, AgentConflict) for r in results) == 1
    async with sf() as session:
        assert await session.scalar(select(func.count()).select_from(AgentWorkRow)) == 1
        assert await session.scalar(select(func.count()).select_from(AgentWorkEventRow)) == 2
        assert await session.scalar(select(func.count()).select_from(AgentWorkAttemptRow)) == 0


async def submit_fixture(sf, record):
    """Seed a future host report directly; no public submission shortcut exists."""
    outcome_id = operation()
    attempt_id = operation()
    async with sf() as session, session.begin():
        row = await session.get(AgentWorkRow, record["id"])
        session.add(
            AgentWorkAttemptRow(
                id=attempt_id, work_id=row.id, activation_id=operation(), requester_id="alice", assignment_revision=row.assignment_revision, instance_generation=1, definition_revision=row.definition_revision, status="succeeded", request={}
            )
        )
        await session.flush()
        row.status, row.review_state = "submitted", "pending"
        row.outcome_id = outcome_id
        row.outcome_assignment_revision = row.assignment_revision
        row.outcome = {"id": outcome_id, "attempt_id": attempt_id, "assignment_revision": row.assignment_revision, "statement": "Documentation checked", "evidence_revision": 1, "sources": record["sources"]}
    return outcome_id


@pytest.mark.asyncio
async def test_acceptance_binds_exact_outcome_and_remains_statement_only(work):
    service, instance, sf = work
    first = await delegate(service, instance)
    outcome = await submit_fixture(sf, first)
    with pytest.raises(AgentConflict):
        await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "edit", objective="Change submitted assignment"))
    for wrong in ({"outcome_id": operation()}, {"evidence_revision": 2}):
        args = {"outcome_id": outcome, "evidence_revision": 1, "basis": "outcome_statement", "acknowledge_unchecked_sources": True, **wrong}
        with pytest.raises(AgentConflict):
            await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "accept", **args))
    accepted = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "accept", outcome_id=outcome, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True))
    assert accepted["status"] == "completed" and accepted["review"]["actor_id"] == "alice"
    assert accepted["review"]["assignment_revision"] == 1
    assert accepted["review"]["current_contents"] == "not_checked"
    reopened = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(accepted, "reopen", note="Recheck the guide"))
    assert reopened["outcome"] is None and reopened["review"] is None
    history = await service.history(actor=BOB, instance_id=instance.id, work_id=first["id"])
    assert history[1]["record"]["review"]["outcome_id"] == outcome


@pytest.mark.asyncio
async def test_factual_input_does_not_become_decision_or_clear_blocker(work):
    service, instance, sf = work
    first = await delegate(service, instance)
    blocker_id = operation()
    async with sf() as session, session.begin():
        row = await session.get(AgentWorkRow, first["id"])
        row.status = "blocked"
        row.blocker = {"id": blocker_id, "revision": 1, "assignment_revision": 1, "kind": "decision", "question": "Which document is the priority?", "sources": []}
    args = {"blocker_id": blocker_id, "blocker_revision": 1, "note": "The guide was updated."}
    with pytest.raises(NotGiver):
        await service.command(actor=BOB, instance_id=instance.id, work_id=first["id"], request=command(first, "input", **args))
    given = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "input", **args))
    assert given["status"] == "blocked" and given["assignment_revision"] == 1 and given["revision"] == 2
    with pytest.raises(NotGiver):
        await service.command(actor=BOB, instance_id=instance.id, work_id=first["id"], request=command(given, "decide", **args))
    with pytest.raises(AgentConflict):
        await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(given, "decide", **{**args, "blocker_revision": 2}))
    decided = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(given, "decide", **args))
    assert decided["status"] == "open" and decided["assignment_revision"] == 1 and decided["review_required"]
    assert decided["blocker"]["resolution"]["actor_id"] == "alice" and decided["attempt"] is None


@pytest.mark.asyncio
async def test_database_rejects_invalid_review_pairs_and_unresolved_attempts(work):
    from sqlalchemy.exc import IntegrityError

    service, instance, sf = work
    first = await delegate(service, instance)
    invalid = [
        {"status": "submitted", "review_state": "pending", "outcome_id": operation()},
        {"status": "submitted", "review_state": "pending", "outcome_id": operation(), "outcome_assignment_revision": 1},
        {"status": "completed", "review_state": "accepted", "outcome_id": operation(), "outcome_assignment_revision": 1, "outcome": {}},
        {"outcome": {"stale": True}},
        {"review": {"stale": True}},
        {"status": "submitted", "review_required": False},
    ]
    for fields in invalid:
        with pytest.raises(IntegrityError):
            async with sf() as session, session.begin():
                row = await session.get(AgentWorkRow, first["id"])
                for key, value in fields.items():
                    setattr(row, key, value)
                await session.flush()

    def attempt():
        return AgentWorkAttemptRow(
            id=operation(),
            work_id=first["id"],
            activation_id=operation(),
            requester_id="alice",
            assignment_revision=1,
            instance_generation=instance.generation,
            definition_revision=instance.definition_revision,
            status="uncertain",
            request={},
        )

    async with sf() as session, session.begin():
        session.add(attempt())
    with pytest.raises(IntegrityError):
        async with sf() as session, session.begin():
            session.add(attempt())
            await session.flush()
    with pytest.raises(AgentConflict):
        await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "reopen", note="Cannot replace unresolved execution"))


@pytest.mark.asyncio
async def test_work_migration_rebuild_and_used_downgrade_guard(work):
    import importlib

    import sqlalchemy as sa
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import inspect

    from deerflow.persistence.migrations._helpers import safe_add_column

    service, instance, sf = work
    module = importlib.import_module("deerflow.persistence.migrations.versions.0038_agent_work")

    def rebuild(connection):
        from deerflow.persistence.user.model import UserRow

        UserRow.__table__.create(connection, checkfirst=True)
        # A downgrade writes to it first, so that on SQLite nobody else can write until it is done.
        connection.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(64))")

        def columns():
            inspector = inspect(connection)
            return {table.name: sorted((c["name"], str(c["type"]), c["nullable"]) for c in inspector.get_columns(table.name)) for table in module._tables}

        def indexes():
            inspector = inspect(connection)
            return {table.name: sorted((i["name"], tuple(i["column_names"]), bool(i["unique"])) for i in inspector.get_indexes(table.name)) for table in module._tables}

        before = columns()
        before_indexes = indexes()
        operation_indexes = importlib.import_module("deerflow.persistence.migrations.versions.0053_work_operation_indexes")
        who_reads_it = importlib.import_module("deerflow.persistence.migrations.versions.0089_tasks_of_synths")
        from test_migration_work_that_makes_news import MIGRATION as makes_news

        with Operations.context(MigrationContext.configure(connection)) as operations:
            operations.drop_column("agent_work", "began_at")
            makes_news.downgrade()
            who_reads_it.downgrade()
            operation_indexes.downgrade()
            importlib.import_module("deerflow.persistence.migrations.versions.0041_storage_host_replacements").downgrade()
            importlib.import_module("deerflow.persistence.migrations.versions.0040_work_execution").downgrade()
        for row in (HumanInputReadRow, HumanInputEventRow, HumanInputResponseRow, HumanInputRequestRow, AgentConversationParticipantRow, AgentConversationRow):
            row.__table__.drop(connection)
        with Operations.context(MigrationContext.configure(connection)):
            module.upgrade()
            module.downgrade()
            module.upgrade()
            module.upgrade()
            importlib.import_module("deerflow.persistence.migrations.versions.0039_human_input").upgrade()
            importlib.import_module("deerflow.persistence.migrations.versions.0040_work_execution").upgrade()
            importlib.import_module("deerflow.persistence.migrations.versions.0041_storage_host_replacements").upgrade()
            operation_indexes.upgrade()
            who_reads_it.upgrade()
            makes_news.upgrade()
            safe_add_column("agent_work", sa.Column("began_at", sa.DateTime(timezone=True), nullable=True))
        assert columns() == before
        assert indexes() == before_indexes

    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(rebuild)
    await delegate(service, instance)

    def refuse(connection):
        with Operations.context(MigrationContext.configure(connection)), pytest.raises(RuntimeError, match="Refusing to erase"):
            module.downgrade()

    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(refuse)


@pytest.mark.asyncio
async def test_http_work_ceiling_visibility_and_no_execution_shortcuts(work, monkeypatch):
    from types import SimpleNamespace

    import httpx
    from test_agent_instances import request_app

    from app.gateway.routers import agent_instances as routes
    from app.gateway.routers.agent_work import router
    from deerflow.config.app_config import AppConfig
    from deerflow.config.sandbox_config import SandboxConfig

    service, instance, sf = work
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: AppConfig(models=[], sandbox=SandboxConfig(use="deerflow.sandbox.local:LocalSandboxProvider", replicas=3)))
    body = {"operation_id": operation(), "objective": "Review", "success_criteria": "Explain"}
    for kwargs, status in [({"permissions": ("agents:read",)}, 403), ({"permissions": ("agents:write",)}, 403), ({"source": "pat"}, 403), ({"actor": None}, 401), ({}, 201)]:
        app = request_app(service.agents, **kwargs)
        app.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            result = await client.post(f"/api/agent-instances/{instance.id}/work", json=body)
            assert result.status_code == status, result.text
            if status == 201:
                record = result.json()
                for shortcut in ("run", "resume", "outcome"):
                    assert (await client.post(f"/api/agent-instances/{instance.id}/work/{record['id']}/{shortcut}", json={})).status_code == 404
                for forged in ({"action": "complete"}, {"status": "completed"}, {"actor_id": "bob"}):
                    response = await client.post(
                        f"/api/agent-instances/{instance.id}/work/{record['id']}/commands", json={"operation_id": operation(), "expected_revision": 1, "expected_assignment_revision": 1, "action": "cancel", **forged}
                    )
                    assert response.status_code == 422
                assert (await client.get(f"/api/agent-instances/{instance.id}/work")).json()["execution_available"] is True


@pytest.mark.asyncio
async def test_assignment_edits_supersede_exact_blockers_and_keep_history(work):
    service, instance, sf = work
    first = await delegate(service, instance)
    blocker_id = operation()
    async with sf() as session, session.begin():
        row = await session.get(AgentWorkRow, first["id"])
        row.status, row.revision = "blocked", 2
        row.blocker = {"id": blocker_id, "revision": 1, "assignment_revision": 1, "kind": "information", "question": "Which guide?", "sources": []}
        await session.flush()
        session.add(
            AgentWorkEventRow(
                id=operation(),
                instance_id=instance.id,
                work_id=row.id,
                actor_id=instance.principal.subject_id,
                actor_kind="nonhuman",
                operation_id=operation(),
                action="blocked",
                revision=2,
                assignment_revision=1,
                request={},
                result=service._snapshot(row),
            )
        )
    current = await service.get(actor=BOB, instance_id=instance.id, work_id=first["id"])
    changed = await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(current, "edit", objective="A different objective"))
    assert changed["status"] == "open" and changed["blocker"] is None and changed["assignment_revision"] == 2
    with pytest.raises(AgentConflict):
        await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(changed, "input", blocker_id=blocker_id, blocker_revision=1, note="Old question reply"))
    history = await service.history(actor=BOB, instance_id=instance.id, work_id=first["id"])
    assert history[1]["record"]["blocker"]["question"] == "Which guide?"


@pytest.mark.asyncio
async def test_malformed_outcome_bindings_cannot_be_reviewed_and_history_has_no_new_attempt(work):
    from copy import deepcopy

    service, instance, sf = work
    first = await delegate(service, instance)
    outcome_id = await submit_fixture(sf, first)
    current = await service.get(actor=BOB, instance_id=instance.id, work_id=first["id"])
    assert current["attempt"] is not None
    history = await service.history(actor=BOB, instance_id=instance.id, work_id=first["id"])
    assert history[0]["record"]["attempt"] is None
    async with sf() as session:
        original = deepcopy((await session.get(AgentWorkRow, first["id"])).outcome)
    for invalid in ({"id": operation()}, {"attempt_id": operation()}, {"assignment_revision": 2}, {"statement": "x" * 4097}, {"sources": [{"kind": "private_chat", "thread_id": "private"}]}):
        async with sf() as session, session.begin():
            (await session.get(AgentWorkRow, first["id"])).outcome = {**original, **invalid}
        with pytest.raises(AgentConflict):
            await service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "accept", outcome_id=outcome_id, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True))
    async with sf() as session, session.begin():
        (await session.get(AgentWorkRow, first["id"])).outcome = original


@pytest.mark.asyncio
async def test_decision_locks_persisted_sources_before_instance_and_rechecks_revocation(work, monkeypatch):
    import asyncio

    service, instance, sf = work
    first = await delegate(service, instance)
    blocker_id = operation()
    source = {"kind": "space_file", "space_id": instance.home_id, "path": "guide.txt"}
    async with sf() as session, session.begin():
        row = await session.get(AgentWorkRow, first["id"])
        row.status = "blocked"
        row.blocker = {"id": blocker_id, "revision": 1, "assignment_revision": 1, "kind": "decision", "question": "Accept the selected guide?", "sources": [source]}
    captured, resume = asyncio.Event(), asyncio.Event()
    original = service._lock_sources

    async def paused(session, sources):
        assert [s.model_dump() for s in sources] == [source]
        captured.set()
        await resume.wait()
        await original(session, sources)

    monkeypatch.setattr(service, "_lock_sources", paused)
    action = asyncio.create_task(service.command(actor=ALICE, instance_id=instance.id, work_id=first["id"], request=command(first, "decide", blocker_id=blocker_id, blocker_revision=1, note="Use the guide")))
    try:
        # SQLite reserves its writer before resource locks, so nothing can be
        # revoked while a command is being admitted on that backend.
        await asyncio.wait_for(captured.wait(), timeout=5)
        if sf.kw["bind"].dialect.name == "sqlite":
            resume.set()
            await action
        else:
            await owned_by(service.agents, instance, BOB)
            await in_hand_of(sf, first, BOB)
            resume.set()
            with pytest.raises(NotGiver):
                await action
    finally:
        resume.set()
        await asyncio.gather(action, return_exceptions=True)


@pytest.mark.asyncio
async def test_brief_change_date_is_only_in_owner_web_detail(work):
    from datetime import UTC, datetime

    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    service, instance, sf = work
    row = await delegate(service, instance)
    target = dict(instance_id=instance.id, work_id=row["id"])
    assert (await service.get(actor=ALICE, **target, web_detail=True))["brief_changed_at"] is None
    when = datetime(2026, 2, 10, 3, 4, tzinfo=UTC)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, instance.id)).brief_changed_at = when
    assert (await service.get(actor=ALICE, **target, web_detail=True))["brief_changed_at"] == when.isoformat()
    assert "brief_changed_at" not in await service.get(actor=BOB, **target, web_detail=True)
    assert "brief_changed_at" not in await service.get(actor=ALICE, **target)


@pytest.mark.asyncio
async def test_owner_sees_actual_adoption_time_until_confirmation(work, instances):
    from datetime import UTC, datetime

    from test_agent_lifecycle import lifecycle_fixture

    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    service, instance, sf = work
    first = await delegate(service, instance)
    _, _, _, lifecycle, *_ = await lifecycle_fixture(instances)
    result = await lifecycle.change(actor=ALICE, instance_id=instance.id, expected_generation=instance.generation, operation_id=operation(), action="adopt", definition=definition(soul="Review shipping documents"))
    assert result["complete"]
    async with sf() as session:
        current = await session.get(AgentInstanceRow, instance.id)
        when = current.brief_changed_at.replace(tzinfo=UTC)
    target = dict(actor=ALICE, instance_id=instance.id, work_id=first["id"])
    detail = await service.get(**target, web_detail=True)
    assert detail["needs_mandate_reconciliation"]
    assert datetime.fromisoformat(detail["brief_changed_at"]) == when
    confirmed = await service.command(**target, request=command(detail, "reconcile_mandate", note="The documents still apply"))
    assert not confirmed["needs_mandate_reconciliation"]


@pytest.mark.asyncio
async def test_owner_edits_and_withdraws_an_existing_assignment_while_paused(work):
    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    service, instance, sf = work
    first = await delegate(service, instance)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, instance.id)).status = "suspended"
    target = dict(actor=ALICE, instance_id=instance.id, work_id=first["id"])
    edited = await service.command(**target, request=command(first, "edit", objective="Check the revised guide"))
    assert edited["objective"] == "Check the revised guide"
    withdrawn = await service.command(**target, request=command(edited, "cancel"))
    assert withdrawn["status"] == "cancelled"

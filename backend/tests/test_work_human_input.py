"""Durable human input through the qualified Work adapter, without execution."""

import asyncio

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_instances import instances as instances
from test_agent_instances import set_access
from test_agent_work_records import command, delegate, in_hand_of
from test_agent_work_records import work as work

from deerflow.agent_instances.contract import AgentConflict, AgentDenied, NotGiver
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.human_input_contract import CreateRequest, RequestCommand, Respond


@pytest_asyncio.fixture
async def attention(work):
    service, instance, sf = work
    record = await delegate(service, instance)
    await set_access(sf, instance.id, BOB, "owner")
    await set_access(sf, instance.id, ALICE, "shared")
    await in_hand_of(sf, record, BOB)
    return HumanInput(service), instance, record, sf


async def ask(fixture, **changes):
    service, instance, work, _ = fixture
    body = CreateRequest(
        operation_id=operation(),
        expected_work_revision=work["revision"],
        expected_assignment_revision=work["assignment_revision"],
        purpose="information",
        question="Which guide should be checked?",
        reason="The source is missing.",
        expected_response="A file reference or explanation",
        **changes,
    )
    return await service.create(actor=BOB, instance_id=instance.id, work_id=work["id"], request=body)


async def leave_ownerless(sf, instance_id):
    """The owner's account was turned off, so nobody owns the synth."""
    from datetime import UTC, datetime

    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, instance_id)
        row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = None, row.owner_id, "account-off", datetime.now(UTC)


def reply(request, **changes):
    return Respond(operation_id=operation(), expected_request_revision=request["request_revision"], expected_assignment_revision=request["assignment_revision"], text="Use the current guide.", **changes)


@pytest.mark.asyncio
async def test_addressed_discovery_and_concurrent_attributed_replies(attention):
    service, instance, work, sf = attention
    request = await ask(attention)
    assert request["state"] == "pending"
    assert (await service.list(actor=BOB))["counts"]["pending"] == 1
    assert (await service.list(actor=ALICE))["counts"]["pending"] == 1, "the task is open to everyone"
    bodies = [reply(request), reply(request)]
    results = await asyncio.gather(*(service.respond(actor=BOB, request_id=request["id"], request=body) for body in bodies))
    assert len({r["receipt"]["response_id"] for r in results}) == 2
    current = await service.get(actor=BOB, request_id=request["id"])
    assert current["request_revision"] == 1 and current["revision"] == 3
    assert current["state"] == "answered" and current["execution_available"] is False
    assert (await service.list(actor=BOB))["counts"] == {"pending": 0, "answered": 1}
    assert len((await service.responses(actor=BOB, request_id=request["id"]))["responses"]) == 2
    retried = await service.respond(actor=BOB, request_id=request["id"], request=bodies[0])
    assert retried["receipt"] == results[0]["receipt"]
    with pytest.raises(AgentConflict):
        await service.respond(actor=BOB, request_id=request["id"], request=bodies[0].model_copy(update={"text": "Another reply"}))
    assert (await service.work.get(actor=ALICE, instance_id=instance.id, work_id=work["id"]))["status"] == "blocked"


@pytest.mark.asyncio
async def test_a_question_follows_the_synth_to_its_next_owner_and_leaves_the_one_before(attention):
    """Nobody passes it on: once the giver's account is off, who owns the synth decides on it, with no change to the question."""
    from datetime import UTC, datetime

    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.user.access import DisabledIdentityRow
    from deerflow.persistence.user.model import UserRow

    service, instance, work, sf = attention
    request = await ask(attention)
    await leave_ownerless(sf, instance.id)
    async with sf() as session, session.begin():
        session.add(UserRow(id=BOB.subject_id, email="bob@example.com"))
        session.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=BOB.subject_id, disabled_at=datetime.now(UTC)))
    assert (await service.list(actor=BOB))["counts"]["pending"] == 0
    with pytest.raises(AgentDenied):
        await service.respond(actor=BOB, request_id=request["id"], request=reply(request))
    # Nobody owns it: everybody else may answer, as on every open task, and nobody decides or withdraws.
    withdraw = RequestCommand(operation_id=operation(), action="withdraw", note="Not needed", expected_revision=1, expected_request_revision=1)
    assert (await service.list(actor=ALICE))["counts"]["pending"] == 1
    shown = await service.get(actor=ALICE, request_id=request["id"])
    assert (shown["state"], shown["can_answer"], shown["can_decide"]) == ("pending", True, False)
    with pytest.raises(NotGiver):
        await service.command(actor=ALICE, request_id=request["id"], request=withdraw)
    async with sf() as session, session.begin():
        row = await session.get(AgentInstanceRow, instance.id)
        row.owner_id, row.previous_owner_id, row.ownerless_reason, row.ownerless_since = ALICE.subject_id, None, None, None
    await set_access(sf, instance.id, ALICE, "owner")
    assert (await service.list(actor=ALICE))["counts"]["pending"] == 1
    assert (await service.get(actor=ALICE, request_id=request["id"]))["can_decide"]
    assert (await service.respond(actor=ALICE, request_id=request["id"], request=reply(request)))["state"] == "answered"
    with pytest.raises(AgentDenied):
        await service.get(actor=BOB, request_id=request["id"])
    assert not (await service.list(actor=BOB, view="all"))["requests"]


@pytest.mark.asyncio
async def test_read_and_cannot_provide_do_not_resolve(attention):
    service, _, _, _ = attention
    request = await ask(attention)
    await service.mark_read(actor=BOB, request_id=request["id"], revision=1)
    current = await service.get(actor=BOB, request_id=request["id"])
    assert current["revision"] == 1 and current["read_revision"] == 1
    await service.respond(actor=BOB, request_id=request["id"], request=reply(request, disposition="cannot_provide"))
    assert (await service.get(actor=BOB, request_id=request["id"]))["state"] == "pending"
    assert (await service.list(actor=BOB))["counts"]["pending"] == 1


@pytest.mark.asyncio
async def test_work_scope_change_atomically_supersedes_and_rejects_late_reply(attention):
    service, instance, work, _ = attention
    request = await ask(attention)
    current = await service.work.get(actor=ALICE, instance_id=instance.id, work_id=work["id"])
    await service.work.command(actor=BOB, instance_id=instance.id, work_id=work["id"], request=command(current, "edit", objective="Changed scope"))
    closed = await service.get(actor=BOB, request_id=request["id"])
    assert closed["state"] == "closed" and closed["closed_reason"] == "superseded"
    with pytest.raises(AgentConflict):
        await service.respond(actor=BOB, request_id=request["id"], request=reply(request))


@pytest.mark.asyncio
async def test_decision_requires_canonical_command_with_exact_response_set(attention):
    service, instance, work, _ = attention
    body = CreateRequest(operation_id=operation(), expected_work_revision=1, expected_assignment_revision=1, purpose="decision", question="Select the scope", reason="A scope decision is needed", expected_response="An explicit decision")
    req = await service.create(actor=BOB, instance_id=instance.id, work_id=work["id"], request=body)
    response = await service.respond(actor=BOB, request_id=req["id"], request=reply(req).model_copy(update={"text": "approved"}))
    assert response["state"] == "pending"
    current = await service.work.get(actor=BOB, instance_id=instance.id, work_id=work["id"])
    args = dict(blocker_id=req["basis_id"], blocker_revision=req["basis_revision"], note="Proceed with the guide")
    for action in ("input", "decide"):
        with pytest.raises(AgentConflict):
            await service.work.command(actor=BOB, instance_id=instance.id, work_id=work["id"], request=command(current, action, **args))
    basis = dict(id=req["id"], revision=response["revision"], request_revision=response["request_revision"], response_ids=[])
    with pytest.raises(AgentConflict):
        await service.work.command(actor=BOB, instance_id=instance.id, work_id=work["id"], request=command(current, "decide", **args, request_basis=basis))
    basis["response_ids"] = [response["receipt"]["response_id"]]
    decided = await service.work.command(actor=BOB, instance_id=instance.id, work_id=work["id"], request=command(current, "decide", **args, request_basis=basis))
    assert decided["status"] == "open"
    assert (await service.get(actor=BOB, request_id=req["id"]))["closed_reason"] == "resolved"


@pytest.mark.asyncio
async def test_review_context_is_not_acceptance_and_exact_outcome_is_required(attention):
    from test_agent_work_records import submit_fixture

    service, instance, work, sf = attention
    await submit_fixture(sf, work)
    body = CreateRequest(operation_id=operation(), expected_work_revision=1, expected_assignment_revision=1, purpose="review", question="Review the result", reason="Required review", expected_response="Review the outcome statement")
    req = await service.create(actor=BOB, instance_id=instance.id, work_id=work["id"], request=body)
    responded = await service.respond(actor=BOB, request_id=req["id"], request=reply(req))
    assert responded["state"] == "pending"
    current = await service.work.get(actor=BOB, instance_id=instance.id, work_id=work["id"])
    accepted = await service.work.command(
        actor=BOB,
        instance_id=instance.id,
        work_id=work["id"],
        request=command(
            current,
            "accept",
            outcome_id=req["basis_id"],
            evidence_revision=req["basis_revision"],
            basis="outcome_statement",
            acknowledge_unchecked_sources=True,
            request_basis=dict(id=req["id"], revision=responded["revision"], request_revision=req["request_revision"], response_ids=[responded["receipt"]["response_id"]]),
        ),
    )
    assert accepted["status"] == "completed"
    assert (await service.get(actor=BOB, request_id=req["id"]))["closed_reason"] == "resolved"


@pytest.mark.asyncio
async def test_withdrawal_fences_unseen_replies_and_keeps_attribution(attention):
    service, instance, work, sf = attention
    req = await ask(attention)
    answer = await service.respond(actor=BOB, request_id=req["id"], request=reply(req))
    second = await service.respond(actor=BOB, request_id=req["id"], request=reply(req, disposition="cannot_provide"))
    assert second["state"] == "answered"
    body = RequestCommand(
        operation_id=operation(), action="withdraw", note="The scope no longer needs this source", expected_revision=second["revision"], expected_request_revision=req["request_revision"], response_ids=[answer["receipt"]["response_id"]]
    )
    with pytest.raises(AgentConflict):
        await service.command(actor=BOB, request_id=req["id"], request=body)
    body = body.model_copy(update={"response_ids": [answer["receipt"]["response_id"], second["receipt"]["response_id"]]})
    closed = await service.command(actor=BOB, request_id=req["id"], request=body)
    assert closed["closed_reason"] == "withdrawn"
    assert len((await service.responses(actor=ALICE, request_id=req["id"]))["responses"]) == 2
    assert (await service.history(actor=ALICE, request_id=req["id"]))["events"][0]["actor_id"] == "bob"


@pytest.mark.asyncio
async def test_a_deleted_synth_removes_the_request_and_its_admission(attention):
    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    service, instance, _, sf = attention
    req = await ask(attention)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, instance.id)).status = "deleted"
    with pytest.raises(AgentDenied):
        await service.get(actor=BOB, request_id=req["id"])
    with pytest.raises(AgentDenied):
        await service.respond(actor=BOB, request_id=req["id"], request=reply(req))


@pytest.mark.asyncio
async def test_decision_rechecks_source_references_in_human_replies(attention):
    from deerflow.agent_instances.work_contract import WorkSource
    from deerflow.persistence.spaces.model import SpaceRow

    service, instance, work, sf = attention
    req = await service.create(
        actor=BOB,
        instance_id=instance.id,
        work_id=work["id"],
        request=CreateRequest(operation_id=operation(), expected_work_revision=1, expected_assignment_revision=1, purpose="decision", question="Select a source", reason="Need authority", expected_response="A decision"),
    )
    response = await service.respond(actor=BOB, request_id=req["id"], request=reply(req, sources=[WorkSource(space_id=instance.home_id, path="library/guide.txt")]))
    async with sf() as session, session.begin():
        (await session.get(SpaceRow, instance.home_id)).status = "deleted"
    current = await service.work.get(actor=ALICE, instance_id=instance.id, work_id=work["id"])
    with pytest.raises(AgentDenied):
        await service.work.command(
            actor=BOB,
            instance_id=instance.id,
            work_id=work["id"],
            request=command(
                current,
                "decide",
                note="Use this source",
                blocker_id=req["basis_id"],
                blocker_revision=1,
                request_basis={"id": req["id"], "revision": response["revision"], "request_revision": 1, "response_ids": [response["receipt"]["response_id"]]},
            ),
        )
    assert (await service.get(actor=BOB, request_id=req["id"]))["state"] == "pending"
    assert (await service.responses(actor=ALICE, request_id=req["id"]))["responses"][0]["sources"][0]["kind"] == "unavailable"


@pytest.mark.asyncio
async def test_request_migration_roundtrip_and_used_history_protection(attention):
    import importlib

    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    service, instance, work, sf = attention
    migration = importlib.import_module("deerflow.persistence.migrations.versions.0039_human_input")

    def rebuild(conn):
        with Operations.context(MigrationContext.configure(conn)):
            importlib.import_module("deerflow.persistence.migrations.versions.0040_work_execution").downgrade()
            migration.upgrade()
            migration.downgrade()
            migration.upgrade()
            migration.upgrade()
            importlib.import_module("deerflow.persistence.migrations.versions.0040_work_execution").upgrade()

    async with sf.kw["bind"].begin() as conn:
        await conn.run_sync(rebuild)
    req = await ask(attention)

    def refuse(conn):
        with Operations.context(MigrationContext.configure(conn)), pytest.raises(RuntimeError, match="Refusing to erase"):
            migration.downgrade()

    async with sf.kw["bind"].begin() as conn:
        await conn.run_sync(refuse)
    # A fresh service still discovers the persisted request without a chat/run.
    assert (await HumanInput(service.work).get(actor=BOB, request_id=req["id"]))["id"] == req["id"]


@pytest.mark.asyncio
async def test_http_request_permissions_discovery_and_no_execution(attention, monkeypatch):
    from types import SimpleNamespace

    import httpx
    from test_agent_instances import request_app

    from app.gateway.routers import agent_instances as routes
    from app.gateway.routers.human_input import router

    service, instance, work, sf = attention
    req = await ask(attention)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    for permissions, status in [(("agents:read",), 403), (("agents:read", "agents:write"), 200)]:
        app = request_app(service.agents, actor=BOB, permissions=permissions)
        app.include_router(router)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            inbox = await client.get("/api/human-input")
            assert inbox.status_code == 200, inbox.text
            assert inbox.headers["cache-control"] == "no-store"
            assert inbox.json()["counts"]["pending"] == (1 if status == 200 else 0)
            response = await client.post(f"/api/human-input/{req['id']}/responses", json=reply(req).model_dump(mode="json"))
            assert response.status_code == status, response.text
            assert (await client.post(f"/api/human-input/{req['id']}/resume", json={})).status_code == 404


@pytest.mark.asyncio
async def test_only_whoever_has_the_task_decides_and_withdraws_and_everyone_who_reads_it_answers(attention):
    from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow

    service, instance, work, sf = attention
    req = await ask(attention)
    shown = await service.get(actor=ALICE, request_id=req["id"])
    assert [shown[flag] for flag in ("can_answer", "can_decide", "can_recover_response", "can_recover_management")] == [True, False, False, False]
    assert all(req[flag] for flag in ("can_answer", "can_decide", "can_recover_response", "can_recover_management"))
    unwritten = await service.get(actor=BOB, request_id=req["id"], can_write=False)
    assert not any(unwritten[flag] for flag in ("can_answer", "can_decide", "can_recover_response", "can_recover_management"))
    current = await service.work.get(actor=ALICE, instance_id=instance.id, work_id=work["id"])
    withdraw = RequestCommand(operation_id=operation(), action="withdraw", note="Not needed", expected_revision=1, expected_request_revision=1)
    decide = command(current, "decide", blocker_id=req["basis_id"], blocker_revision=1, note="Proceed")
    for refused in (
        service.respond(actor=ALICE, request_id=req["id"], request=reply(req, disposition="cannot_provide")),
        service.command(actor=ALICE, request_id=req["id"], request=withdraw),
        service.work.command(actor=ALICE, instance_id=instance.id, work_id=work["id"], request=decide),
    ):
        with pytest.raises(NotGiver) as raised:
            await refused
        assert (raised.value.reason, raised.value.status, raised.value.extra) == ("not-giver", 403, {})
    assert [item["id"] for item in (await service.list(actor=ALICE, view="all"))["requests"]] == [req["id"]]
    async with sf() as session:
        assert (await session.get(HumanInputRequestRow, req["id"])).stored_recipient_id is None
    # An answered question still stands; a closed one is recovered by the owner and answered by nobody.
    await service.respond(actor=BOB, request_id=req["id"], request=reply(req))
    assert (await service.get(actor=BOB, request_id=req["id"]))["can_answer"]
    answered = await service.get(actor=BOB, request_id=req["id"])
    closed = await service.command(
        actor=BOB,
        request_id=req["id"],
        request=withdraw.model_copy(update={"expected_revision": answered["revision"], "response_ids": [(await service.responses(actor=BOB, request_id=req["id"]))["responses"][0]["id"]]}),
    )
    assert closed["can_recover_response"] and closed["can_recover_management"] and not closed["can_answer"] and not closed["can_decide"]


@pytest.mark.asyncio
async def test_no_body_names_who_a_question_goes_to_and_no_answer_says_it_is_the_wrong_person(attention, monkeypatch):
    """Passing a question on is refused as an invalid request, and so is the view that listed the ones to pass on."""
    from types import SimpleNamespace

    import httpx
    from test_agent_instances import request_app

    from app.gateway.routers import agent_instances as routes
    from app.gateway.routers.human_input import router

    service, instance, work, _sf = attention
    req = await ask(attention)
    monkeypatch.setattr(routes, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    app = request_app(service.agents, actor=BOB, permissions=("agents:read", "agents:write"))
    app.include_router(router)
    withdraw = {"operation_id": operation(), "action": "withdraw", "note": "n", "expected_revision": 1, "expected_request_revision": 1}
    create = {"operation_id": operation(), "expected_work_revision": 1, "expected_assignment_revision": 1, "purpose": "information", "question": "Q", "reason": "R", "expected_response": "E"}
    bodies = [
        (f"/api/human-input/{req['id']}/commands", {**withdraw, "action": "route", "recipient_id": "alice"}),
        (f"/api/human-input/{req['id']}/commands", {**withdraw, "recipient_id": "alice"}),
        (f"/api/human-input/{req['id']}/responses", {**reply(req).model_dump(mode="json"), "disposition": "wrong_recipient"}),
        (f"/api/agent-instances/{instance.id}/work/{work['id']}/requests", {**create, "recipient_id": "alice"}),
    ]
    gone = {"recipient_id", "needs_routing", "can_respond", "can_manage"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for path, body in bodies:
            assert (await client.post(path, json=body)).status_code == 422, path
        assert (await client.get("/api/human-input", params={"view": "routing"})).status_code == 422
        listed = (await client.get("/api/human-input")).json()
        assert listed["counts"] == {"pending": 1, "answered": 0} and not gone & set(listed["requests"][0])
        shown = (await client.get(f"/api/human-input/{req['id']}")).json()
        replied = (await client.post(f"/api/human-input/{req['id']}/responses", json=reply(req).model_dump(mode="json"))).json()
        assert not gone & set(shown) and not gone & set(replied) and shown["can_answer"] is True


@pytest.mark.asyncio
async def test_closed_history_is_excluded_from_action_poll_and_receipt_recovery_stays_authorized(attention, monkeypatch):
    service, instance, work, sf = attention
    req = await ask(attention)
    body = RequestCommand(operation_id=operation(), action="withdraw", note="The scope changed", expected_revision=1, expected_request_revision=1)
    closed = await service.command(actor=BOB, request_id=req["id"], request=body)
    assert not closed["can_decide"] and closed["can_recover_management"]
    original = service._project

    async def project(*args, **kwargs):
        assert args[4].state != "closed", "An actionable poll must not project closed history"
        return await original(*args, **kwargs)

    monkeypatch.setattr(service, "_project", project)
    assert (await service.list(actor=BOB))["counts"] == dict(pending=0, answered=0)
    monkeypatch.setattr(service, "_project", original)
    assert (await service.command(actor=BOB, request_id=req["id"], request=body))["receipt"] == closed["receipt"]
    await in_hand_of(sf, work, ALICE)
    shown = await service.get(actor=BOB, request_id=req["id"])
    assert not shown["can_recover_management"]
    with pytest.raises(NotGiver):
        await service.command(actor=BOB, request_id=req["id"], request=body)


@pytest.mark.asyncio
async def test_failed_canonical_acceptance_rolls_back_request_closure(attention):
    from test_agent_work_records import submit_fixture

    service, instance, work, sf = attention
    await submit_fixture(sf, work)
    req = await service.create(
        actor=BOB,
        instance_id=instance.id,
        work_id=work["id"],
        request=CreateRequest(operation_id=operation(), expected_work_revision=1, expected_assignment_revision=1, purpose="review", question="Review outcome", reason="Required review", expected_response="Acceptance or changes"),
    )
    current = await service.work.get(actor=ALICE, instance_id=instance.id, work_id=work["id"])
    with pytest.raises(AgentConflict):
        await service.work.command(
            actor=BOB,
            instance_id=instance.id,
            work_id=work["id"],
            request=command(
                current, "accept", outcome_id=operation(), evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True, request_basis={"id": req["id"], "revision": 1, "request_revision": 1, "response_ids": []}
            ),
        )
    assert (await service.get(actor=ALICE, request_id=req["id"]))["state"] == "pending"
    assert len((await service.history(actor=ALICE, request_id=req["id"]))["events"]) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["information", "decision"])
async def test_paused_synth_keeps_owner_input_but_cannot_start(attention, purpose):
    from deerflow.agent_instances.contract import WorkRefused
    from deerflow.agent_instances.work_execution import WorkExecution
    from deerflow.agent_instances.work_execution_contract import ActivateWork
    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    service, instance, work, sf = attention
    target = dict(actor=BOB, instance_id=instance.id, work_id=work["id"])
    body = CreateRequest(operation_id=operation(), expected_work_revision=1, expected_assignment_revision=1, purpose=purpose, question="Which guide?", reason="Select a guide", expected_response="A guide name")
    req = await service.create(**target, request=body)
    async with sf() as session, session.begin():
        (await session.get(AgentInstanceRow, instance.id)).status = "suspended"
    if purpose == "information":
        result = await service.respond(actor=BOB, request_id=req["id"], request=reply(req))
        assert result["state"] == "answered"
    else:
        current = await service.work.get(**target)
        basis = dict(id=req["id"], revision=req["revision"], request_revision=req["request_revision"], response_ids=[])
        result = await service.work.command(**target, request=command(current, "decide", blocker_id=req["basis_id"], blocker_revision=req["basis_revision"], note="Use the latest guide", request_basis=basis))
        assert result["status"] == "open"
    current = await service.work.get(**target)
    with pytest.raises(WorkRefused) as refused:
        await WorkExecution(service.work).require_startable(**target, request=ActivateWork(operation_id=operation(), expected_revision=current["revision"], expected_assignment_revision=current["assignment_revision"]))
    assert refused.value.reason == "agent-not-active"


@pytest.mark.asyncio
@pytest.mark.parametrize("paused", ["synth", "provider"])
async def test_owner_can_answer_once_with_a_library_file_during_a_pause(attention, paused):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from deerflow.agent_instances.contract import WorkRefused
    from deerflow.agent_instances.work_contract import WorkSource
    from deerflow.persistence.agent_instances.model import AgentInstanceRow

    service, instance, _, sf = attention
    req = await ask(attention)
    if paused == "synth":
        async with sf() as session, session.begin():
            (await session.get(AgentInstanceRow, instance.id)).status = "suspended"
    else:
        service.agents.execution_probe = AsyncMock(return_value=SimpleNamespace(execution="unavailable", reason="operator-hold"))

    def with_file(path):
        return Respond(operation_id=operation(), expected_request_revision=req["request_revision"], expected_assignment_revision=req["assignment_revision"], sources=[WorkSource(space_id=instance.home_id, path=path)])

    target = dict(actor=BOB, request_id=req["id"])
    with pytest.raises(WorkRefused) as refused:
        await service.respond(**target, request=with_file("conversations/private/uploads/parcel.jpg"))
    assert refused.value.reason == "source-not-shared"
    body = with_file("library/parcel (2).jpg")
    saved = await service.respond(**target, request=body)
    again = await service.respond(**target, request=body)
    assert saved["receipt"] == again["receipt"]
    replies = (await service.responses(**target))["responses"]
    assert len(replies) == 1
    assert replies[0]["sources"][0]["path"] == "library/parcel (2).jpg"

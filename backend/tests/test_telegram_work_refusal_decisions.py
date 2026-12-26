"""Check refusal decisions independently of opening a card or pressing a button."""

import asyncio
from datetime import UTC, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from uuid import uuid4

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from _run_output_capture_test_support import capture_environment as capture_environment
from _run_output_capture_test_support import output_store as output_store
from _telegram_compose_turn_support import render_compose_config
from _telegram_work_worker_support import deny_route, installed_worker
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging

from app.telegram_bots.producer import ProductSourceRetired
from app.telegram_bots.work_callback_denials import DenialProjection, permissions_for, validate_intent
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.spaces.contract import PrincipalRef


@pytest.mark.asyncio
async def test_saved_refusals_follow_current_grants_lifecycle_and_routes(capture_environment, monkeypatch, tmp_path):
    """Change real SQL grants and RBAC between reads of the same bound account."""
    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={"OPENAI_API_KEY": "sk-synthetic"})
    async with installed_worker(capture_environment, monkeypatch, tmp_path) as e:
        metadata = e.host.work_saved_refusals.metadata
        owner = e.link.owner_user_id
        human = HumanInput(AgentWork(e.app.state.agent_instances))
        given = DelegateWork(operation_id=uuid4().hex, objective="Review the guide", success_criteria="Report verified gaps")
        work = await human.work.delegate(actor=PrincipalRef("human", owner), instance_id=e.instance.id, request=given)
        metadata = partial(metadata, work_id=work["id"])

        async def check(edit, cancel, stop, *, active=False):
            required = frozenset({"agents:write", "runs:cancel"})
            management = required if active else frozenset({"agents:write"})
            for kind, expected in (("edit", edit), ("cancel", cancel)):
                result = await metadata(e.link, management_kind=kind, required_routes=management)
                assert (result.key if result else None) == expected, kind
            result = await metadata(e.link, stop_requester=owner, required_routes=required)
            assert (result.key if result else None) == stop

        await check(None, None, None)
        async with e.e.sf.begin() as writer:
            await e.hold(writer, e.instance.id, owner, "shared")
        # Whoever gave the task keeps it without the synth.
        await check(None, None, None)
        async with e.e.sf.begin() as writer:
            await e.hold(writer, e.instance.id, owner, "shared", with_tasks=True)
        # Once it is somebody else's, having started the work gives no say in it.
        await check("denied.change", "denied.withdraw", "stop.not_yours")
        async with e.e.sf.begin() as writer:
            await e.hold(writer, e.instance.id, owner, None)
        await check("access.agent_off", "access.agent_off", "access.agent_off")
        async with e.e.sf.begin() as writer:
            await e.hold(writer, e.instance.id, owner, "owner")
            (await writer.get(AgentInstanceRow, e.instance.id)).status = "suspended"
        await check("agent.paused", "agent.paused", "agent.paused")
        async with e.e.sf.begin() as writer:
            (await writer.get(AgentInstanceRow, e.instance.id)).status = "active"
        with monkeypatch.context() as policy:
            deny_route(policy, "agents:write")
            await check("denied.change", "denied.withdraw", "denied.permission")
        with monkeypatch.context() as policy:
            deny_route(policy, "runs:cancel")
            await check(None, None, "denied.permission")
            await check("denied.change", "denied.withdraw", "denied.permission", active=True)
        await check(None, None, None, active=True)


def denial_intent(kind, target, key, routes):
    return {
        "version": 1,
        "callback": {
            "id": "control",
            "group_id": "group",
            "link_id": "link",
            "chat_id": 11,
            "binding_generation": 1,
            "message_id": 42,
            "message_thread_id": None,
            "kind": kind,
            "target_kind": target,
            "target_id": "work-id",
            "payload": {"anchor_outbox_id": "anchor", "presentation_version": 1},
            "created_at": "2026-01-01T00:00:00+00:00",
            "expires_at": None,
        },
        "signature": "a" * 64,
        "query_id": "q" * 256,
        "key": key,
        "protected": True,
        "reason": "capability",
        "required": routes,
    }


@pytest.fixture(
    params=[
        ("work_start", "work", "denied.start", ["agents:write", "runs:create"]),
        ("assign_start", "draft", "denied.start", ["agents:write", "runs:create"]),
        ("assign_save", "draft", "denied.start", ["agents:write"]),
        ("stop_attempt", "attempt", "denied.permission", ["agents:write", "runs:cancel"]),
    ],
    ids=lambda case: case[0],
)
def capability_intent(request):
    return denial_intent(*request.param)


def test_callback_refusal_requires_exact_routes(capability_intent):
    routes = capability_intent["required"]
    assert permissions_for(capability_intent["callback"]["kind"], None) == set(routes)
    assert validate_intent(capability_intent) == capability_intent
    for invalid in (routes[:-1], [*routes, routes[-1]], sorted([*routes, "agents:read"])):
        with pytest.raises(ProductSourceRetired):
            validate_intent({**capability_intent, "required": invalid})


@pytest.mark.parametrize("damage", ["query", "callback", "signature"])
def test_invalid_callback_denial_is_retired(capability_intent, damage):
    assert validate_intent(capability_intent) == capability_intent
    if damage == "query":
        capability_intent["query_id"] += "q"
    elif damage == "callback":
        capability_intent["callback"]["unexpected"] = True
    else:
        capability_intent["signature"] = "g" * 64
    with pytest.raises(ProductSourceRetired):
        validate_intent(capability_intent)


@pytest.mark.parametrize(
    "captured,reason,offset,accepted",
    [(False, None, None, True), (False, "superseded", 1, False), (True, "superseded", -1, False), (True, "superseded", 0, True), (True, "superseded", 1, True), (True, "discarded", 1, False)],
)
def test_only_supersession_since_capture_preserves_a_closed_control(captured, reason, offset, accepted):
    intent = denial_intent("work_start", "work", "denied.start", ["agents:write", "runs:create"])
    created = datetime(2026, 1, 1, tzinfo=UTC)
    capture = SimpleNamespace(item=SimpleNamespace(created_at=created)) if captured else None
    projection = DenialProjection(None, None, intent, captured=capture)
    row = SimpleNamespace(closed_reason=reason, consumed_at=None if offset is None else created + timedelta(microseconds=offset))
    assert projection.original_control(row) is accepted

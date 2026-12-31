"""Authorization for one submitted synth website answer, with no external services."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import HumanMessage
from langgraph.runtime import Runtime
from test_agent_network_policy import agent_context
from test_resident_preparation import prepare, setup

from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agent_instances.runtime import execution_scope
from deerflow.sandbox.exceptions import SandboxRuntimeError
from deerflow.sandbox.middleware import SandboxMiddleware


def answer():
    return {"version": 1, "kind": "human_input_response", "source": "sandbox_network", "request_id": "question", "response_kind": "option", "option_id": "allow_temporary", "value": "Allow"}


@pytest.mark.parametrize("outcome", ["pending", "confirmed", "missing", "retired"])
@pytest.mark.parametrize("submitted", [True, False])
def test_only_the_original_verified_submission_may_apply(monkeypatch, outcome, submitted):
    from deerflow.agent_instances.network_answers import NetworkAnswer

    context = agent_context()
    execution = context[AGENT_EXECUTION_CONTEXT_KEY]
    monkeypatch.setattr(type(execution), "validate_sync", Mock())
    provider = Mock()
    provider.sandbox_network_mode.return_value = "allowlist"
    provider.resident_network_decision.return_value = "applied" if submitted and outcome == "pending" else outcome
    monkeypatch.setattr("deerflow.sandbox.middleware.get_sandbox_provider", lambda: provider)
    message = HumanMessage(content="answer", additional_kwargs={"human_input_response": answer()})
    state = {"messages": [message], "sandbox": {"sandbox_id": "original"}}
    middleware = SandboxMiddleware()
    with execution_scope(execution) as env:
        env.provider = provider
        if submitted:
            env.network_answer = NetworkAnswer(answer(), sandbox_id="original", verified=True)
        if (submitted and outcome == "pending") or (not submitted and outcome == "confirmed"):
            middleware._apply_network_policy_response(state, Runtime(context=context))
        else:
            with pytest.raises(SandboxRuntimeError):
                middleware._apply_network_policy_response(state, Runtime(context=context))
        provider.resident_network_decision.assert_called_once_with("original", "question", "allow_temporary", action="apply" if submitted else "inspect")
        with pytest.raises(SandboxRuntimeError):
            middleware._apply_network_policy_response({"messages": [message]}, Runtime(context=context))


@pytest.mark.asyncio
async def test_admission_requires_live_original_before_capacity(tmp_path, monkeypatch):
    from app.gateway.agent_conversations import resident_run_admission
    from deerflow.agent_instances.network_answers import NetworkRequestExpired

    execution, _, residents, *_ = setup(tmp_path, monkeypatch)
    execution.authority.admit = AsyncMock()
    execution.authority.instances.execution_probe = None
    residents.admit = AsyncMock()
    residents.take_slot = AsyncMock()
    verify = AsyncMock(side_effect=NetworkRequestExpired())
    manager = SimpleNamespace(find_idempotent_run=AsyncMock(side_effect=[None, None, None, "existing"]))
    with pytest.raises(NetworkRequestExpired):
        async with resident_run_admission(execution, manager, idempotency_key="key", run_id="new", verify_network_reply=verify):
            pytest.fail("expired answer entered admission")
    async with resident_run_admission(execution, manager, idempotency_key="key", run_id="new", verify_network_reply=verify) as record:
        assert record == "existing"
    residents.admit.assert_not_awaited()
    residents.take_slot.assert_not_awaited()


@pytest.mark.asyncio
async def test_worker_never_replaces_original(tmp_path, monkeypatch):
    from deerflow.agent_instances.network_answers import NetworkAnswer, NetworkRequestExpired

    parts = setup(tmp_path, monkeypatch)
    _, environment, residents, mounts, *_ = parts
    environment.network_answer = NetworkAnswer(answer(), sandbox_id="d" * 32)
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", AsyncMock(side_effect=NetworkRequestExpired()))
    residents.take_slot = AsyncMock()
    with pytest.raises(NetworkRequestExpired):
        await prepare(parts)
    residents.take_slot.assert_not_awaited()
    mounts.attach.assert_not_awaited()
    mounts.resume.assert_not_awaited()


@pytest.mark.asyncio
async def test_late_expiry_preserves_a_concurrently_saved_answer():
    from app.gateway.services import _verify_or_reuse_network_reply
    from deerflow.agent_instances.network_answers import NetworkRequestExpired

    manager = SimpleNamespace(find_idempotent_run=AsyncMock(side_effect=[None, "saved", None, None]))
    verify = AsyncMock(side_effect=NetworkRequestExpired())
    assert await _verify_or_reuse_network_reply(manager, "thread", "key", "owner", verify) == "saved"
    with pytest.raises(NetworkRequestExpired):
        await _verify_or_reuse_network_reply(manager, "thread", "key", "owner", verify)


@pytest.mark.asyncio
async def test_full_home_prevents_original_resume(tmp_path, monkeypatch):
    from deerflow.agent_instances.contract import ResidentFilesFull
    from deerflow.agent_instances.network_answers import NetworkAnswer

    parts = setup(tmp_path, monkeypatch)
    execution, environment, _, mounts, attached, *_ = parts
    attached.incarnation = "original"
    mounts.resume.return_value = attached
    environment.network_answer = NetworkAnswer(answer(), sandbox_id=attached.id)
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", AsyncMock(return_value=attached))
    execution.authority.instances.files.quota.return_value = {"available_bytes": 0, "available_inodes": 0}
    with pytest.raises(ResidentFilesFull):
        await prepare(parts)
    mounts.resume.assert_not_awaited()


@pytest.mark.asyncio
async def test_verified_answer_resumes_once_without_replacement(tmp_path, monkeypatch):
    from deerflow.agent_instances.network_answers import NetworkAnswer

    parts = setup(tmp_path, monkeypatch)
    _, environment, residents, mounts, attached, *_ = parts
    attached.incarnation = "original"
    mounts.resume.side_effect = [attached, None]
    environment.network_answer = NetworkAnswer(answer(), sandbox_id=attached.id)
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", AsyncMock(return_value=attached))
    residents.take_slot = AsyncMock()
    await prepare(parts)
    mounts.resume.assert_awaited_once()
    assert mounts.resume.await_args.kwargs["incarnation"] == "original"
    mounts.attach.assert_not_awaited()
    residents.take_slot.assert_not_awaited()


def test_only_exact_telegram_refusal_can_end_this_attempt():
    from dataclasses import replace

    from test_telegram_manager_sentences import scoped_run

    from app.channels.execution import ChannelExecutionContext, ChannelExecutionProtocolError, ChannelNetworkExpired
    from app.channels.execution_client import ChannelExecutionFacade
    from app.channels.outcomes import capture_creation_refusal
    from app.telegram_bots.errors import classify_creation_refusal

    scope, run = scoped_run()
    scope = replace(scope, instance_id="a" * 32)
    context = ChannelExecutionContext(scope, SimpleNamespace(), SimpleNamespace(current=lambda operation: True))
    response = SimpleNamespace(status_code=409, body={"detail": {"code": "network-request-expired", "instance_id": scope.instance_id, "submission": run.receipt.model_dump()}})
    with pytest.raises(ChannelNetworkExpired) as caught:
        ChannelExecutionFacade._creating_status(response, scope=scope)
    proof = capture_creation_refusal(context, caught.value)
    assert classify_creation_refusal(proof, scope).text_key == "net.expired"
    for changed in (replace(scope, publication_id="e" * 32), replace(scope, instance_id=None)):
        with pytest.raises(ChannelExecutionProtocolError):
            ChannelExecutionFacade._creating_status(response, scope=changed)
        with pytest.raises(ChannelExecutionProtocolError):
            classify_creation_refusal(proof, changed)
    del response.body["detail"]["submission"]
    with pytest.raises(ChannelExecutionProtocolError):
        ChannelExecutionFacade._creating_status(response, scope=scope)


@pytest.mark.asyncio
async def test_expired_staged_answer_never_enters_full_queue(monkeypatch):
    from app.telegram_bots.turns import ChatTurns

    link = SimpleNamespace(id="bot", agent_kind="instance")
    channel = Mock(link=link)
    channel._callback_current.return_value = True
    stage = SimpleNamespace(origins=[SimpleNamespace(message_thread_id=None)], record=None, route_complete=False, callback_id="choice", text="answer", thread_id="thread", human_message_kwargs={"human_input_response": answer()})
    box = SimpleNamespace(inbox=SimpleNamespace(read_submission=AsyncMock(return_value=stage)), plan_input_outcome=AsyncMock())
    host = Mock(outbox=box, channel=Mock(return_value=channel))
    turns = ChatTurns(host)
    turns.queue = Mock(waiting_inputs=Mock(return_value=()), admit_callback=Mock(return_value="full"))
    monkeypatch.setattr("app.telegram_bots.network.expired_choice", AsyncMock(return_value=True))
    assert await turns.accept_staged(channel, stage)
    turns.queue.admit_callback.assert_not_called()
    options = box.plan_input_outcome.await_args.kwargs
    assert options["source_ref"]["key"] == "net.expired"
    assert options["keyboard"] == ()
    assert options["input_owner_callback_id"] == "choice"


@pytest.mark.asyncio
@pytest.mark.parametrize("result", ["confirmed", "retired", "missing"])
async def test_interrupted_allow_requires_original_saved_message_and_atomic_resolution(monkeypatch, result):
    from deerflow.agent_instances.network_answers import NetworkAnswer, interrupted_allow

    execution = agent_context()[AGENT_EXECUTION_CONTEXT_KEY]
    execution.authority.validate = AsyncMock()
    record = SimpleNamespace(run_id="run", thread_id="chat", ownership_lost=False)
    human = HumanMessage(content="answer", additional_kwargs={"human_input_response": answer(), "run_id": "other"})
    checkpoint = SimpleNamespace(values={"messages": [human], "sandbox": {"sandbox_id": "original"}})
    checkpointer = SimpleNamespace(aget=AsyncMock(return_value=checkpoint))
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", AsyncMock())
    with execution_scope(execution) as env:
        env.provider = Mock()
        env.provider.resident_network_decision.return_value = result
        env.network_answer = NetworkAnswer(answer(), sandbox_id="original", verified=True)
        assert not await interrupted_allow(execution, record, checkpointer)
        env.provider.resident_network_decision.assert_not_called()
        human.additional_kwargs["run_id"] = "run"
        assert await interrupted_allow(execution, record, checkpointer) == (result == "retired")
        env.provider.resident_network_decision.assert_called_once_with("original", "question", "allow_temporary", action="retire")


@pytest.mark.asyncio
@pytest.mark.parametrize("replay,receipt,status", [(True, "confirmed", None), (True, "pending", 409), (True, "retired", 409), (False, "pending", None), (False, "confirmed", 409), (False, "missing", 409)])
async def test_gateway_checks_exact_checkpoint_answer(monkeypatch, replay, receipt, status):
    from fastapi import HTTPException
    from test_sandbox_middleware import _network_notice

    from app.gateway import services
    from app.gateway.routers import thread_runs
    from deerflow.agent_instances.network_answers import NetworkAnswer

    execution = agent_context()[AGENT_EXECUTION_CONTEXT_KEY]
    relay = Mock()
    relay.resident_network_decision.side_effect = [receipt, "retired"]
    execution.authority.instances = SimpleNamespace(residents=SimpleNamespace(provider=relay))
    notice = _network_notice("call", "question")
    reply = answer() | {"value": notice.artifact["human_input"]["options"][1]["value"]}
    values = {"messages": [notice], "sandbox": {"sandbox_id": "original"}}
    base = SimpleNamespace(config={"configurable": {"checkpoint_id": "base"}}, checkpoint={"channel_values": values})
    human = HumanMessage(content="answer", additional_kwargs={"human_input_response": reply})
    metadata = {"regenerate_from_message_id": "message", "regenerate_from_run_id": "run"} if replay else {}
    monkeypatch.setattr(thread_runs, "_regenerate_target", AsyncMock(return_value=(None, human, "run", base)))
    monkeypatch.setattr(services, "build_thread_checkpoint_state_accessor", AsyncMock(return_value=(SimpleNamespace(aget=AsyncMock(return_value=base)), {})))
    monkeypatch.setattr(services, "get_run_manager", lambda _: SimpleNamespace(get=AsyncMock(return_value=SimpleNamespace(thread_id="chat", status="interrupted"))))
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", AsyncMock())
    bound = NetworkAnswer(reply, replay=replay)
    call = services._require_current_network_card(None, "chat", reply, "base", metadata, execution, None, answer=bound)
    if replay and status:
        from deerflow.agent_instances.contract import Refusal

        with pytest.raises(Refusal) as refused:
            await call
        assert refused.value.status == status and refused.value.reason == "network-allow-unapplied"
    elif status:
        with pytest.raises(HTTPException) as refused:
            await call
        assert refused.value.status_code == status
    else:
        await call
        assert bound.sandbox_id == "original" and not bound.verified
    operations = [item.kwargs["action"] for item in relay.resident_network_decision.call_args_list]
    assert operations == (["inspect", "retire"] if replay and receipt == "pending" else ["inspect"])


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["fenced", "missing", "wrong-host", "wrong-home", "pending", "recovery", "lost-id", "wrong-incarnation"])
async def test_only_verified_original_closure_proves_expiry(case):
    from datetime import UTC, datetime

    from deerflow.agent_instances.network_answers import NetworkRequestExpired, require_original
    from deerflow.spaces.attachments import AttachmentPending, SpaceAttachments

    execution = agent_context()[AGENT_EXECUTION_CONTEXT_KEY]
    instance = execution.instance
    sid = "d" * 32
    row = SimpleNamespace(
        id=sid,
        actor_kind=instance.principal.kind,
        actor_id=instance.principal.subject_id,
        host_id="host",
        incarnation="c" * 32,
        container_id="a" * 64,
        phase="fenced",
        fenced_by_kind="host",
        fenced_by_id="host",
        fence_reason="idle",
        fenced_at=datetime.now(UTC),
    )
    home = (instance.home_id, execution.home_generation, "home", True)
    if case == "wrong-host":
        row.host_id = "other"
    if case == "wrong-home":
        home = ("other", 1, "home", True)
    if case == "lost-id":
        row.container_id = None
    if case == "pending":
        row.phase, row.fenced_at = "fence_pending", None
    session = AsyncMock()
    session.get.return_value = None if case == "missing" else row
    factory = Mock()
    factory.return_value.__aenter__ = AsyncMock(return_value=session)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    mounts = object.__new__(SpaceAttachments)
    mounts.registry = SimpleNamespace(_sf=factory)
    mounts.provider = SimpleNamespace(host_id="host")
    mounts._mount_scope = AsyncMock(return_value={sid: {home}})
    retained = {sid: SimpleNamespace(incarnation="f" * 32)} if case == "wrong-incarnation" else {}
    residents = SimpleNamespace(attachments=mounts, entry=lambda _: SimpleNamespace(reconciling=False, attachment_id=None), retained=retained, restoration_complete=case != "recovery", _closing=False)
    execution.authority.instances = SimpleNamespace(residents=residents)
    with pytest.raises(NetworkRequestExpired if case == "fenced" else AttachmentPending):
        await require_original(execution, sid)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["expired", "temporary", "altered", "changed-owner"])
async def test_telegram_reads_the_current_card_before_concluding_expiry(monkeypatch, case):
    import asyncio

    from test_sandbox_middleware import _network_notice

    from app.gateway import services
    from app.telegram_bots.network import expired_choice
    from deerflow.agent_instances.network_answers import NetworkRequestExpired

    execution = agent_context(manage=case != "changed-owner")[AGENT_EXECUTION_CONTEXT_KEY]
    residents = SimpleNamespace(entry=lambda _: SimpleNamespace(lock=asyncio.Lock()))
    execution.authority.instances = SimpleNamespace(residents=residents)
    link = SimpleNamespace(agent_kind="instance", agent_ref=execution.instance.id, owner_user_id=execution.requester.subject_id)
    conversations = SimpleNamespace(execution=AsyncMock(return_value=execution), inspection=AsyncMock())
    state = SimpleNamespace(agent_conversations=conversations)
    authority = SimpleNamespace(app=SimpleNamespace(state=state), instance_view=AsyncMock())
    notice = _network_notice("call", "question")
    reply = answer() | {"value": notice.artifact["human_input"]["options"][1]["value"]}
    snapshot = SimpleNamespace(values={"messages": [notice], "sandbox": {"sandbox_id": "original"}})
    monkeypatch.setattr(services, "build_checkpoint_state_accessor", lambda *args, **kwargs: (SimpleNamespace(aget=AsyncMock(return_value=snapshot)), {}))
    verify = AsyncMock(side_effect=RuntimeError() if case == "temporary" else NetworkRequestExpired())
    monkeypatch.setattr("deerflow.agent_instances.network_answers.require_original", verify)
    if case == "altered":
        reply["value"] = "wrong"
    assert await expired_choice(authority, link, "chat", {"human_input_response": reply}) == (case == "expired")
    if case in {"altered", "changed-owner"}:
        verify.assert_not_awaited()
    else:
        verify.assert_awaited_once_with(execution, "original")

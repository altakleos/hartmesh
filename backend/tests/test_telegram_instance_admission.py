"""Instance send refusals keep real SQL input and never publish an unavailable run."""

import asyncio

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_instance_network_cards import network as network
from test_telegram_instance_publication import publication as publication
from test_telegram_network_settlement import staged as staged

from app.telegram_bots.callbacks import CallbackRepository
from app.telegram_bots.turns import ChatTurns, _Turn
from deerflow.agent_instances.contract import ExecutionUnavailable, ResidentFilesBusy, ResidentRestarting, ResidentRunLimit
from deerflow.persistence.telegram_bots.model import TelegramInboundMarkRow, TelegramOutboxRow

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def admission(publication):
    e = publication
    services = e.channel._services
    services.authority = e.live.authority
    services._app = e.http_app
    services._app_config = e.live.config
    services.thread_client = e.http_client
    services.threads = e.threads
    services.publication_authority = e.host
    services.publications = e.coordinator
    services.prepare_live_owner = e.live.authority.prepare_live_owner
    services.callbacks = CallbackRepository(e.db.sessions)

    async def values(link):
        return {"name": (await e.live.authority.instance_view(link)).name}

    services.prepare_ingress_values = values
    e.turns = ChatTurns(services)
    incoming = e.turns._inbound(e.link, (e.origin,))
    assert e.turns.queue.admit(e.link, incoming) == "run"
    e.turn = _Turn(e.channel, e.link, incoming, (e.origin,))
    e.turns._turns[(e.link.id, None)] = e.turn
    try:
        yield e
    finally:
        e.turns._turns.clear()
        await e.turns.stop()


@pytest_asyncio.fixture
async def network_admission(staged, monkeypatch):
    from unittest.mock import AsyncMock

    e = staged
    e.services.threads = e.threads
    e.services._app = e.http_app
    e.services._app_config = e.live.config
    incoming = e.turns._inbound(e.link, e.stage.origins)
    assert e.turns.queue.admit_callback(e.link, incoming, callback_id=e.stage.callback_id) == "run"
    e.turn = _Turn(e.channel, e.link, incoming, e.stage.origins, callback_id=e.stage.callback_id)
    e.turns._turns[(e.link.id, None)] = e.turn
    e.closed_choice = AsyncMock(return_value=False)
    monkeypatch.setattr("app.telegram_bots.network.expired_choice", e.closed_choice)
    try:
        yield e
    finally:
        e.turns._turns.clear()
        await e.turns.stop()


async def test_plain_conversation_reaches_the_bus_without_checking_capacity(admission):
    e = admission
    e.admissions.clear()

    async def full(*args, **kwargs):
        raise AssertionError("A full sandbox must not hold a plain message")

    e.http_app.state.agent_instances.residents.admit = full
    assert await e.turns._prepare(e.turn)
    assert ("eligible", e.link.agent_ref) in e.admissions
    assert e.bus.inbound_queue.qsize() == 1
    assert not e.turn.capacity_waiting


async def test_full_sandbox_allows_a_clarification_but_not_a_network_decision(admission):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from deerflow.agent_instances.residents import ResidentRegistry

    e = admission
    registry = ResidentRegistry(
        attachments=SimpleNamespace(), provider=SimpleNamespace(), run_manager=SimpleNamespace(task_runs=lambda _: {}), settle=AsyncMock(), owner_of=AsyncMock(), replicas=1, idle_timeout=60, max_runs_per_synth_sandbox=1
    )
    e.http_app.state.agent_instances.residents = registry
    view = await e.live.authority.instance_view(e.link)
    registry.claim_use(view, "other-run")
    choice = {"version": 1, "kind": "human_input_response", "request_id": "card", "source": "ask_clarification", "response_kind": "option", "option_id": "deny", "value": "deny"}
    assert await e.live.authority.admit_instance(e.link, message_kwargs={"human_input_response": choice}) == view
    with pytest.raises(ResidentRunLimit):
        await e.live.authority.admit_instance(e.link, message_kwargs={"human_input_response": {**choice, "source": "sandbox_network"}})
    assert registry.entry(view).users == {"other-run"} and not registry.reservations and not registry.slots


async def test_expired_network_answer_closes_before_preliminary_admission(network_admission):
    e = network_admission
    e.closed_choice.return_value = True
    e.admissions.clear()
    assert not await e.turns._prepare(e.turn)
    assert e.turn.input_closed and e.turn.record is None and e.bus.inbound_queue.empty()
    assert not e.admissions


@pytest.mark.parametrize(
    "reason,key",
    [
        ("agents-none", "unavailable.off"),
        ("operator-hold", "unavailable.paused"),
        ("host-replaced", "unavailable.moved"),
        ("space-unverified", "unavailable.files_unchecked"),
        ("storage-unavailable", "unavailable.fix"),
        ("unknown-code", "unavailable.fix"),
    ],
)
async def test_execution_refusal_plans_fixed_input_ending_and_starts_nothing(admission, monkeypatch, reason, key):
    from app.gateway import storage_spaces

    e = admission

    async def refuse(*args):
        raise ExecutionUnavailable(reason)

    async def storage(app):
        return storage_spaces.StorageState("unavailable", "inventory-unreadable")

    monkeypatch.setattr(storage_spaces, "require_execution", refuse)
    monkeypatch.setattr(storage_spaces, "storage_state", storage)
    assert await e.turns._prepare(e.turn) is False
    assert e.turn.input_closed and e.turn.record is None and e.bus.inbound_queue.empty()
    async with e.db.sessions() as reader:
        rows = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == e.link.id)))
        reply = next(row for row in rows if row.parts[0]["source_ref"]["key"] == key)
        source = reply.parts[0]["source_ref"]
        if reason == "storage-unavailable":
            assert source["values"]["code"] == "storage-unreadable"
        marks = list(await reader.scalars(select(TelegramInboundMarkRow).where(TelegramInboundMarkRow.message_id == e.origin.message_id)))
        assert marks and all(mark.route_complete and mark.turn_id is None for mark in marks)


@pytest.mark.parametrize("error,key", [(ResidentRestarting, "refused.restarting"), (ResidentFilesBusy, "refused.files_busy")])
async def test_manual_send_refusal_is_not_retried(admission, error, key):
    e = admission
    calls = []

    def refuse(view):
        calls.append(view.id)
        raise error(view.name, cause="lifecycle")

    e.http_app.state.agent_instances.residents.require_eligible = refuse
    assert await e.turns._prepare(e.turn) is False
    assert calls == [e.link.agent_ref] and e.bus.inbound_queue.empty()
    async with e.db.sessions() as reader:
        rows = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == e.link.id)))
        assert any(row.parts[0]["source_ref"]["key"] == key for row in rows)


@pytest.mark.parametrize("quota,key", [({"available_bytes": 1, "available_inodes": 1024}, "refused.files_full"), (OSError("unreadable"), "start.ws_failed")])
async def test_a_message_to_an_agent_without_room_is_answered_and_starts_nothing(admission, quota, key):
    e = admission

    async def read(*, actor, space_id):
        assert actor.kind == "nonhuman" and space_id
        if isinstance(quota, Exception):
            raise quota
        return quota

    e.http_app.state.agent_instances.files.quota = read
    assert await e.turns._prepare(e.turn) is False
    assert e.turn.input_closed and e.turn.record is None and e.bus.inbound_queue.empty()
    async with e.db.sessions() as reader:
        rows = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == e.link.id)))
        assert any(row.parts[0]["source_ref"]["key"] == key for row in rows)


@pytest.mark.parametrize("cancel", ["stop", "button"])
async def test_run_limit_wait_is_cancelled_before_any_publication(network_admission, cancel):
    e = network_admission
    entered = asyncio.Event()

    async def refuse(view, *, work):
        entered.set()
        raise ResidentRunLimit(view.name)

    e.http_app.state.agent_instances.residents.admit = refuse
    task = e.turn.task = asyncio.create_task(e.turns._prepare(e.turn))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        for _ in range(100):
            if e.turn.capacity_notice_sent:
                break
            await asyncio.sleep(0.01)
        assert e.turn.capacity_waiting and e.turn.capacity_notice_sent
        assert not task.done() and e.bus.inbound_queue.empty()
        if cancel == "stop":
            await e.turns._stop_turn(e.turn, stop_id="fixture:stop")
        else:
            from deerflow.persistence.telegram_bots.model import TelegramCallbackRow

            callbacks = e.channel._services.callbacks
            async with e.db.sessions() as reader:
                saved = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.link_id == e.link.id, TelegramCallbackRow.kind == "cancel_wait"))
                identity, group, parent = saved.id, saved.group_id, saved.payload["anchor_outbox_id"]
            assert await callbacks.adopt(e.link, group, 2300, chat_id=e.link.chat_id, message_thread_id=None, outbox_id=parent, presentation_version=0, check_current=lambda: True)
            await e.turns.execute_callback(e.channel, await callbacks.get(identity), update_id=2301, query_id="fixture-cancel")
        assert await asyncio.wait_for(task, 3) is False
        assert e.turn.input_closed and e.turn.record is None and e.bus.inbound_queue.empty()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("ending", ["ready", "gave_up"])
async def test_run_limit_wait_obeys_retry_deadline_and_publishes_at_most_once(network_admission, ending):
    e = network_admission
    allowed, entered = asyncio.Event(), asyncio.Event()

    async def admit(view, *, work):
        assert not work and e.closed_choice.await_args.args[-1] == e.stage.human_message_kwargs
        entered.set()
        if not allowed.is_set():
            raise ResidentRunLimit(view.name)

    e.http_app.state.agent_instances.residents.admit = admit
    task = e.turn.task = asyncio.create_task(e.turns._prepare(e.turn))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        for _ in range(100):
            if e.turn.capacity_notice_sent:
                break
            await asyncio.sleep(0.01)
        assert e.turn.capacity_notice_sent and e.bus.inbound_queue.empty()
        if ending == "ready":
            allowed.set()
        e.channel._services.outbox.clock.__self__.advance(10 if ending == "ready" else 120)
        e.turn.wake.set()
        assert await asyncio.wait_for(task, 5) is (ending == "ready")
        assert e.bus.inbound_queue.qsize() == (1 if ending == "ready" else 0)
        assert e.turn.input_closed is (ending == "gave_up")
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_lost_use_never_reads_storage_diagnostic_after_readiness_refusal(admission, monkeypatch):

    from app.gateway import storage_spaces
    from app.telegram_bots.instance_refusals import describe_send_refusal
    from deerflow.agent_instances.contract import AgentDenied

    e = admission
    async with e.db.sessions.begin() as writer:
        await writer.execute(e.db.access_lost())

    async def forbidden(app):
        raise AssertionError("Storage diagnostics cannot precede current Use")

    monkeypatch.setattr(storage_spaces, "storage_state", forbidden)
    with pytest.raises(AgentDenied):
        await describe_send_refusal(e.live.authority, e.link, ExecutionUnavailable("storage-unavailable"))


@pytest.mark.parametrize("reason", ["busy", "starting-elsewhere", "work-limit"])
async def test_only_send_refusals_can_select_prepublication_retry(admission, reason):
    from app.telegram_bots.instance_refusals import describe_send_refusal
    from deerflow.agent_instances.contract import Refusal

    with pytest.raises(Refusal):
        await describe_send_refusal(admission.live.authority, admission.link, Refusal("Synthetic host refusal", reason=reason))


@pytest.mark.parametrize("sharing", ["private", "shared"])
@pytest.mark.parametrize("administrator", [False, True])
async def test_unavailable_presentation_limits_support_reference(admission, sharing, administrator):
    from sqlalchemy import update

    from app.telegram_bots.publication import fixed_source
    from app.telegram_bots.render import render_plain
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.user.model import UserRow

    e = admission
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(AgentInstanceRow).values(sharing=sharing))
        await writer.execute(update(UserRow).where(UserRow.id == e.link.owner_user_id).values(system_role="admin" if administrator else "user"))
    source = await fixed_source(e.channel._services, e.link, "unavailable.off")
    text = render_plain(source["key"], "en", **source["values"])
    assert text.startswith("Synths are not offered here. Fixture employee and its files are kept.") and "Reference" not in text
    assert text.endswith("can offer synths here." if administrator else "Ask an administrator.")
    source = await fixed_source(e.channel._services, e.link, "unavailable.moved")
    text = render_plain(source["key"], "en", code="server-moved", **source["values"])
    assert ("Reference for support: server-moved" in text) is administrator
    assert "host-replaced" not in text
    paused = await fixed_source(e.channel._services, e.link, "unavailable.paused")
    text = render_plain(paused["key"], "en", **paused["values"])
    assert "Ask " not in text and "Reference" not in text
    rendered = await e.channel._render_source(e.link, paused, plain=True)
    assert rendered.startswith("Synths are paused by " if administrator else "Synths are paused. ")
    assert "Fixture employee and its files are kept." in rendered
    from test_telegram_bot_adapter import message

    from app.telegram_bots.adapter import SendContext

    request = e.channel.bot.request
    message(request)
    context = SendContext(e.link.id, e.link.chat_id, e.link.binding_generation, e.link.token_revision, "optional")
    assert await e.channel.send_notice(paused["key"], context=context, **paused["values"]) == 501
    assert rendered == request.calls[-1].parameters["text"]
    if administrator:
        async with e.db.sessions.begin() as writer:
            await writer.execute(update(UserRow).where(UserRow.id == e.link.owner_user_id).values(system_role="user"))
        assert (await e.channel._render_source(e.link, paused, plain=True)).startswith("Synths are paused. ")


@pytest.mark.parametrize("reason,key", [("restarting", "refused.restarting"), ("execution-unavailable", "unavailable.paused")])
async def test_refusal_after_thread_preparation_still_closes_input_before_reservation(admission, monkeypatch, reason, key):
    from app.gateway import storage_spaces

    e = admission
    original = e.threads.ensure_thread

    def restarting(view):
        raise ResidentRestarting(view.name)

    async def refuse(*args, **kwargs):
        raise ExecutionUnavailable("operator-hold")

    async def prepared(*args, **kwargs):
        thread = await original(*args, **kwargs)
        if reason == "restarting":
            e.http_app.state.agent_instances.residents.require_eligible = restarting
        else:
            monkeypatch.setattr(storage_spaces, "require_execution", refuse)
        return thread

    monkeypatch.setattr(e.threads, "ensure_thread", prepared)
    assert await e.turns._prepare(e.turn) is False
    assert e.turn.input_closed and e.turn.record is None and e.bus.inbound_queue.empty()
    async with e.db.sessions() as reader:
        rows = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == e.link.id)))
        assert any(row.parts[0]["source_ref"]["key"] == key for row in rows)


@pytest.mark.parametrize("ending", ["alive", "ready", "cancelled", "limiter", "final_authority"])
async def test_preparation_wait_notice_cannot_dispatch_after_wait_ends(network_admission, ending):
    from test_telegram_bot_adapter import message
    from test_telegram_callback_commands import drain
    from test_telegram_publication_primary import _primary

    from app.telegram_bots.producer import OutboxSender

    e = network_admission
    services = e.channel._services
    message(e.request, "editMessageText", identity=701)
    await drain(e)
    services.turns = e.turns
    services.eligibility = e.live.authority.delivery

    async def refuse(view, *, work):
        raise ResidentRunLimit(view.name)

    e.http_app.state.agent_instances.residents.admit = refuse
    task = e.turn.task = asyncio.create_task(e.turns._prepare(e.turn))
    try:
        for _ in range(150):
            if e.turn.capacity_notice_sent:
                break
            await asyncio.sleep(0.01)
        assert e.turn.capacity_notice_sent
        async with e.db.sessions() as reader:
            identity = await reader.scalar(select(TelegramOutboxRow.id).where(TelegramOutboxRow.dedupe_key.startswith("notice:preparation-capacity:")))
        assert identity
        request = e.channel.bot.request
        # The network card has already been delivered.
        before_notice = len(request.calls)
        e.clock.advance(2)
        message(request)

        async def finish_wait(delay=0):
            e.turn.capacity_waiting = False
            e.channel.bot.rate_limiter._short_hold_until = 0

        if ending == "limiter":
            e.channel.bot.rate_limiter._short_hold_until = e.channel.bot.rate_limiter._time() + 1
            e.channel.bot.rate_limiter._sleep = finish_wait
        elif ending == "cancelled":
            e.turn.stop_requested = True
        elif ending == "ready":
            await finish_wait()

        final_checks = []
        if ending == "final_authority":
            import inspect

            async def final_authority(*args):
                final = inspect.currentframe().f_back.f_code.co_name == "check_instance_part"
                verdict = await e.live.authority.delivery(*args)
                if final:
                    final_checks.append(True)
                    await finish_wait()
                return verdict

            services.eligibility = final_authority

        errors = []

        async def raw(*, link_id, **kwargs):
            try:
                return await e.channel.send_part(**kwargs)
            except Exception as error:
                errors.append(repr(error))
                raise

        sender = OutboxSender(services.outbox, run_id="preparation-fixture", deliver_part=raw, eligibility=e.live.authority.delivery, jitter=lambda: 0)
        try:
            await sender.tick()
            await asyncio.wait_for(sender.drain(), 3)
            saved = await _primary(e.db, identity)
            if ending == "final_authority":
                assert final_checks
            assert any(call.endpoint == "sendMessage" for call in request.calls[before_notice:]) is (ending == "alive"), (errors, saved.state, saved.payload, saved.parts)
            assert (saved.state == "sent") is (ending == "alive")
        finally:
            await sender.stop()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

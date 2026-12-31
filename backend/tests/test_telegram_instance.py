"""Persistent conversation preparation through real SQL and Gateway reads."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from _storage_spaces_test_support import EveryHomeMoved
from _telegram_ingress_test_support import install_live_owner
from _telegram_repository_test_support import code_of, employee_definition_row
from _telegram_repository_test_support import db as db
from sqlalchemy import select, update
from test_telegram_bot_adapter import build, start
from test_telegram_threads import close, inbound, origin
from test_telegram_threads_http import http_environment

from app.gateway.auth.models import User
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio


async def _instance_transport(db, monkeypatch):
    """Bind the instance directly without starting and removing a lead bot first."""
    live = await install_live_owner(db, monkeypatch)
    instance_id, home = uuid4().hex, uuid4().hex
    owner = live.id
    await db.settings.ensure(owner, timezone="America/New_York", locale="en-US")
    async with db.sessions.begin() as writer:
        writer.add(SpaceRow(id=home, backing_handle=uuid4().hex, name="Fixture Home", custody_kind="company", custodian_kind=None, custodian_id=None, mode="native", status="active", generation=1))
        definition = employee_definition_row(owner)
        writer.add(definition)
        await writer.flush()
        writer.add(
            AgentInstanceRow(
                id=instance_id,
                principal_id="agent:" + instance_id,
                name="Fixture employee",
                owner_id=owner,
                creator_id=owner,
                sharing="shared",
                owner_set_how="created",
                definition_revision=definition.revision,
                home_id=home,
                status="active",
                generation=1,
                creation_id=uuid4().hex,
                creation_request={},
            )
        )
    link = await db.links.add(owner_user_id=owner, agent_kind="instance", agent_ref=instance_id, bot_id=9_000_000_002, bot_username="instance_fixture_bot", encrypted_token="wrapped-fixture", actor_id=owner)
    link = await db.links.bind(
        link,
        telegram_user_id=7_000_000_001,
        chat_id=7_000_000_001,
        first_name="Fixture",
        username=None,
        code=code_of(await db.links.mint_code(link)),
        start_identity={"update_id": 202, "message_id": 102, "chat_id": 7_000_000_001},
        hello_parts=[{"source_ref": {"key": "hello.synth", "values": {"name": "Fixture employee", "email": "fixture@example.test"}}}, {"source_ref": {"key": "hello.privacy", "values": {}}}],
    )
    transport = await build(db, connected=False, link=link, construct_off_loop=True)
    transport.live = live
    transport.active = [True]
    transport.services.send_allowed = lambda: transport.active[0]
    await start(transport)
    return transport


async def instance_environment(db, monkeypatch):
    e = await http_environment(db, monkeypatch, instance_transport=_instance_transport)
    e.live.authority.app = e.http_app
    agents = e.http_app.state.agent_conversations.instances

    async def quota(*, actor, space_id):
        return {"available_bytes": 1 << 30, "available_inodes": 1 << 16}

    agents.files = SimpleNamespace(_operation_id=lambda value: value, quota=quota, moved_homes=EveryHomeMoved())
    e.http_app.state.agent_instances = agents
    e.admissions = []

    async def execution(app, identity):
        e.admissions.append(("execution", identity))

    def eligible(view):
        e.admissions.append(("eligible", view.id))

    async def admit(view, *, work):
        e.admissions.append(("resident", view.id, work))

    from app.gateway import storage_spaces

    monkeypatch.setattr(storage_spaces, "require_execution", execution)
    agents.residents = SimpleNamespace(require_eligible=eligible, admit=admit, in_flight=lambda _instance_id: ())
    return e


async def test_instance_link_creates_conversation_as_requester_and_reuses_binding(db, monkeypatch):
    e = await instance_environment(db, monkeypatch)
    try:
        row = await origin(e)
        identity = await e.threads.ensure_thread(e.link, inbound(e), origin=row)
        authority = e.http_app.state.agent_conversations
        assert await authority.binding(identity) == e.link.agent_ref
        thread = await e.http_app.state.thread_store.get(identity, user_id=None)
        assert thread["user_id"] == e.link.owner_user_id
        assert thread["metadata"] == {"channel_source": {"type": "im_channel", "provider": "telegram", "connection_id": e.link.connection_id}}
        assert await e.threads.ensure_thread(e.link, inbound(e), origin=row) == identity
        assert await db.connections.get_thread_id(e.link.connection_id, str(e.link.chat_id), None) == identity
        assert e.observed and all(method == "GET" for method, *_ in e.observed)
    finally:
        await close(e)


@pytest.mark.parametrize("held", ["owner", "shared"])
async def test_a_telegram_conversation_has_its_person_as_its_only_participant_and_no_other_reader(db, monkeypatch, held):
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceGrantRow

    e = await instance_environment(db, monkeypatch)
    try:
        peer = await e.live.users.create_user(User(email="another-person@example.com"))
        async with db.sessions.begin() as writer:
            await db.hold(writer, e.link.agent_ref, e.link.owner_user_id, held)
            writer.add(AgentInstanceGrantRow(instance_id=e.link.agent_ref, user_id=str(peer.id)))
        identity = await e.threads.ensure_thread(e.link, inbound(e), origin=await origin(e))
        async with db.sessions() as reader:
            binding = await reader.get(AgentConversationRow, identity)
            assert (binding.kind, binding.begun_alone) == ("telegram", True)
            people = list(await reader.scalars(select(AgentConversationParticipantRow).where(AgentConversationParticipantRow.thread_id == identity)))
            assert [(row.user_id, row.left_at) for row in people] == [(e.link.owner_user_id, None)]
            if held == "owner":
                assert await reader.get(AgentInstanceGrantRow, (e.link.agent_ref, e.link.owner_user_id)) is None
        authority = e.http_app.state.agent_conversations
        assert await authority.allowed(actor=PrincipalRef("human", e.link.owner_user_id), thread_id=identity)
        assert not await authority.allowed(actor=PrincipalRef("human", str(peer.id)), thread_id=identity)
    finally:
        await close(e)


async def test_access_is_checked_before_execution_or_conversation_creation(db, monkeypatch):
    e = await instance_environment(db, monkeypatch)
    try:
        async with db.sessions.begin() as writer:
            await db.hold(writer, e.link.agent_ref, e.link.owner_user_id, None)
        with pytest.raises(AgentDenied):
            await e.threads.ensure_thread(e.link, inbound(e), origin=await origin(e))
        assert e.admissions == []
        assert not e.observed
        assert await db.connections.get_thread_id(e.link.connection_id, str(e.link.chat_id), None) is None
    finally:
        await close(e)


@pytest.mark.parametrize("status", ["suspended", "deleted"])
async def test_inactive_instance_keeps_link_and_refuses_preparation(db, monkeypatch, status):
    e = await instance_environment(db, monkeypatch)
    try:
        async with db.sessions.begin() as writer:
            await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == e.link.agent_ref).values(status=status))
        assert await e.live.authority.target(e.link) == ("instance_paused" if status == "suspended" else "agent_unavailable")
        with pytest.raises(AgentDenied):
            await e.threads.ensure_thread(e.link, inbound(e), origin=await origin(e))
        assert not e.admissions
        assert await db.links.get(e.link.id) is not None
    finally:
        await close(e)


async def test_lost_instance_service_is_uncertain_and_preserves_link(db, monkeypatch):
    from app.telegram_bots.authority import AuthorityUnavailable

    e = await instance_environment(db, monkeypatch)
    try:
        e.http_app.state.agent_instances = None
        with pytest.raises(AuthorityUnavailable):
            await e.live.authority.target(e.link)
        assert await db.links.get(e.link.id) is not None
    finally:
        await close(e)


async def test_live_instance_delivery_uses_current_policy_and_notice_context(db, monkeypatch):
    from app.telegram_bots.adapter import SendContext
    from app.telegram_bots.producer import DeliveryClaimRetired, OutboxItem

    e = await instance_environment(db, monkeypatch)
    try:
        assert await e.live.authority.target(e.link) == "ok"
        async with db.sessions() as reader:
            row = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.link_id == e.link.id))
            item = OutboxItem(**{name: getattr(row, name) for name in OutboxItem.__dataclass_fields__})
        assert (await e.live.authority.delivery(e.link, item)).decision == "allow"
        assert await e.live.authority.protect_notice(SendContext(e.link.id, e.link.chat_id, e.link.binding_generation, e.link.token_revision, "bound_message")) is False
        with pytest.raises(DeliveryClaimRetired):
            await e.live.authority.protect_notice(SendContext(e.link.id, e.link.chat_id, e.link.binding_generation + 1, e.link.token_revision, "bound_message"))
    finally:
        await close(e)


async def test_instance_admission_runs_use_execution_and_resident_checks_in_order(db, monkeypatch):
    e = await instance_environment(db, monkeypatch)
    try:
        view = await e.live.authority.admit_instance(e.link)
        assert view.access == "owner"
        assert e.admissions == [("execution", e.link.agent_ref), ("eligible", e.link.agent_ref)]
        assert (await e.http_app.state.agent_instances.get(actor=PrincipalRef("human", e.link.owner_user_id), instance_id=e.link.agent_ref)).id == view.id
    finally:
        await close(e)


async def test_instance_unavailable_keeps_target_and_never_creates_a_conversation(db, monkeypatch):
    from deerflow.agent_instances.contract import ExecutionUnavailable

    e = await instance_environment(db, monkeypatch)
    try:

        async def refused(app, instance_id):
            raise ExecutionUnavailable("operator-hold")

        monkeypatch.setattr("app.gateway.storage_spaces.require_execution", refused)
        assert await e.live.authority.target(e.link) == "ok"
        with pytest.raises(ExecutionUnavailable):
            await e.threads.ensure_thread(e.link, inbound(e), origin=await origin(e))
        assert await db.links.get(e.link.id) is not None
        assert await db.connections.get_thread_id(e.link.connection_id, str(e.link.chat_id), None) is None
    finally:
        await close(e)


async def test_wrong_stored_binding_is_replaced_without_reusing_conversation(db, monkeypatch):
    e = await instance_environment(db, monkeypatch)
    try:
        previous = uuid4().hex
        await e.http_app.state.thread_store.create(previous, user_id=e.link.owner_user_id, metadata={"channel_source": {"provider": "telegram"}})
        await db.connections.set_thread_id(connection_id=e.link.connection_id, owner_user_id=e.link.owner_user_id, provider="telegram", external_conversation_id=str(e.link.chat_id), thread_id=previous)
        identity = await e.threads.ensure_thread(e.link, inbound(e), origin=await origin(e))
        assert identity != previous
        assert await e.http_app.state.agent_conversations.binding(identity) == e.link.agent_ref
        assert await e.http_app.state.agent_conversations.binding(previous) is None
    finally:
        await close(e)


async def test_cancellation_drains_instance_creation_and_reuses_saved_identity(db, monkeypatch):
    import asyncio

    e = await instance_environment(db, monkeypatch)
    entered, release = asyncio.Event(), asyncio.Event()
    create = e.http_app.state.agent_conversations.create
    identities = []

    async def held(**kwargs):
        identities.append(kwargs["creation_id"])
        result = await create(**kwargs)
        entered.set()
        await release.wait()
        return result

    monkeypatch.setattr(e.http_app.state.agent_conversations, "create", held)
    task = None
    try:
        row = await origin(e)
        task = asyncio.create_task(e.threads.ensure_thread(e.link, inbound(e), origin=row))
        await asyncio.wait_for(entered.wait(), 5)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        identity = await e.threads.ensure_thread(e.link, inbound(e), origin=row)
        assert set(identities) == {identity}
    finally:
        release.set()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        await close(e)


async def test_instance_fixture_starts_only_the_link_under_test(db, monkeypatch):
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkEventRow

    e = await instance_environment(db, monkeypatch)
    try:
        async with db.sessions() as reader:
            actions = list(await reader.scalars(select(TelegramBotLinkEventRow.action)))
        assert sorted(actions) == ["add", "connect"]
        assert e.services is e.channel.services
        assert e.request is e.channel.bot.request
        assert [call.endpoint for call in e.request.calls] == ["getMe"]
    finally:
        await close(e)

"""Public SDK, real Gateway auth/CSRF and stored thread/binding authority."""

import asyncio
import json
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from _storage_spaces_test_support import task_tables
from _telegram_repository_test_support import db as db
from _telegram_repository_test_support import employee_definition_row
from fastapi import FastAPI
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select, text
from test_telegram_bot_adapter import build as build_channel
from test_telegram_bot_adapter import start as start_channel
from test_telegram_bot_handlers import ingress
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging
from test_telegram_threads import attach_threads, close, inbound, origin
from test_threads_router import _RawStateAccessor, _write_checkpoint

from app.gateway import services
from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.csrf_middleware import CSRFMiddleware
from app.gateway.routers import threads
from app.telegram_bots.gateway_client import GatewayClientOwner
from deerflow.agent_instances.conversations import AgentConversations
from deerflow.agent_instances.directory import InstanceDirectory
from deerflow.agent_instances.service import AgentInstances
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentDefinitionRevisionRow, AgentInstanceGrantRow, AgentInstanceJobRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.channel_connections.model import ChannelConversationRow
from deerflow.persistence.run.model import RunChangeClockRow, RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.runtime.runs.manager import RunManager
from deerflow.spaces.contract import PrincipalRef, ResolvedPrincipal

pytestmark = pytest.mark.asyncio


async def http_environment(db, monkeypatch, *, instance_transport=None):
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "0")
    tables = [
        SpaceRow.__table__,
        AgentDefinitionRevisionRow.__table__,
        AgentInstanceRow.__table__,
        AgentInstanceGrantRow.__table__,
        # Telegram names a synth by the job it was made for.
        AgentInstanceJobRow.__table__,
        AgentWorkRow.__table__,
        AgentConversationRow.__table__,
        AgentConversationParticipantRow.__table__,
        ThreadMetaRow.__table__,
        RunRow.__table__,
        RunChangeClockRow.__table__,
        # Who reads an assignment depends on its scheduled task and on whose account is on.
        DisabledIdentityRow.__table__,
        *(row.__table__ for row in task_tables()),
    ]
    async with db.engine.begin() as connection:
        if db.dialect == "sqlite":
            await connection.execute(text("BEGIN"))
        await connection.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    if instance_transport is None:
        e = await ingress(db, monkeypatch=monkeypatch, lead=True, off_loop=True)
    else:
        e = await instance_transport(db, monkeypatch)
    app = FastAPI()
    app.add_middleware(CSRFMiddleware)
    app.add_middleware(AuthMiddleware)
    app.state.thread_store = ThreadMetaRepository(db.sessions)
    app.state.checkpointer = InMemorySaver()

    async def human(reference):
        from app.gateway.auth.mode import account_refusal

        user = await e.live.users.get_user_by_id(reference.subject_id)
        return ResolvedPrincipal(reference) if user is not None and account_refusal(user, sign_on_only_mode=False) is None else None

    instances = AgentInstances(None, InstanceDirectory(db.sessions, human=human))
    app.state.agent_conversations = AgentConversations(instances)
    app.state.run_manager = RunManager(RunRepository(db.sessions))
    app.include_router(threads.router)
    e.observed = []

    @app.middleware("http")
    async def observe(request, next_handler):
        response = await next_handler(request)
        e.observed.append((request.method, request.url.path, str(getattr(getattr(request.state, "user", None), "id", "")), request.headers.get("x-csrf-token") == request.cookies.get("csrf_token")))
        return response

    def accessor(request, *, thread_id, assistant_id=None, checkpoint_id=None, agent_inspection=None):
        # Read the real checkpoint after the Gateway's normal conversation inspection.
        config = {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
        if checkpoint_id is not None:
            config["configurable"]["checkpoint_id"] = checkpoint_id
        return _RawStateAccessor(app.state.checkpointer), config

    monkeypatch.setattr(services, "build_checkpoint_state_accessor", accessor)
    e.http_app = app
    client = GatewayClientOwner(gateway_url="http://gateway.example", langgraph_url="http://runtime.example/api", transport=httpx.ASGITransport(app=app))
    return attach_threads(db, monkeypatch, e, client)


async def test_sdk_create_replay_and_get_prove_actual_stored_owner_with_real_middleware(db, monkeypatch):
    e = await http_environment(db, monkeypatch)
    try:
        identity = await e.threads.ensure_thread(e.channel.link, inbound(e), origin=await origin(e))
        record = await e.http_app.state.thread_store.get(identity, user_id=e.link.owner_user_id)
        assert record["user_id"] == e.link.owner_user_id
        assert e.observed == [("POST", "/api/threads", e.link.owner_user_id, True), ("GET", f"/api/threads/{identity}", e.link.owner_user_id, True)]
        replay = await e.http_client.create_thread(e.link.owner_user_id, thread_id=identity, metadata={"owner_user_id": "forged-owner"})
        assert replay["owner_user_id"] == e.link.owner_user_id
        proof = await e.http_client.get_thread(e.link.owner_user_id, identity)
        assert proof["owner_user_id"] == e.link.owner_user_id and proof["agent_instance"] is None
    finally:
        await close(e)


@pytest.mark.parametrize("populated", [False, True], ids=["empty", "populated"])
async def test_create_replay_default_is_not_proof_when_real_binding_exists(db, monkeypatch, populated):
    e = await http_environment(db, monkeypatch)
    try:
        row = await origin(e)
        owner_check = await e.live.authority.prepare_live_owner(e.link.owner_user_id)
        intent = await db.links.reserve_thread_preparation(e.link, row, purpose="ensure", endpoint_id=e.http_client.endpoint_id, check_live_owner=owner_check, check_attempt_current=lambda: True)
        identity, agent, home = intent.creation_id, uuid4().hex, uuid4().hex
        await e.http_app.state.thread_store.create(identity, user_id=e.link.owner_user_id, metadata={"channel_agent_name": "lead_agent"})
        async with db.sessions.begin() as writer:
            writer.add(
                SpaceRow(
                    id=home,
                    backing_handle=uuid4().hex,
                    name="Fixture Home",
                    custody_kind="company",
                    custodian_kind=None,
                    custodian_id=None,
                    mode="native",
                    status="active",
                    generation=1,
                    feature_namespace=None,
                    feature_controller=None,
                    feature_metadata_version=None,
                )
            )
            definition = employee_definition_row(e.link.owner_user_id)
            writer.add(definition)
            await writer.flush()
            writer.add(
                AgentInstanceRow(
                    id=agent,
                    principal_id="agent:" + agent,
                    name="Fixture AI employee",
                    owner_id=e.link.owner_user_id,
                    creator_id=e.link.owner_user_id,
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
            await writer.flush()
            writer.add(AgentConversationRow(thread_id=identity, instance_id=agent, requester_id=e.link.owner_user_id, creation_id=uuid4().hex, kind="telegram"))
            await writer.flush()
            writer.add(AgentConversationParticipantRow(thread_id=identity, user_id=e.link.owner_user_id))
        replay = await e.http_client.create_thread(e.link.owner_user_id, thread_id=identity, metadata={"channel_agent_name": "lead_agent"})
        assert replay["agent_instance"] is None  # the POST's default is unsafe proof
        if populated:
            await _write_checkpoint(e.http_app.state.checkpointer, identity, str(uuid4()), [], step=1)
        authority = e.http_app.state.agent_conversations
        inspection = AsyncMock(wraps=authority.inspection)
        monkeypatch.setattr(authority, "inspection", inspection)
        proof = await e.http_client.get_thread(e.link.owner_user_id, identity)
        assert proof["agent_instance"]["id"] == agent
        inspection.assert_awaited_once_with(actor=PrincipalRef("human", e.link.owner_user_id), thread_id=identity)
        with pytest.raises(ValueError, match="invalid-thread-proof"):
            await e.threads.ensure_thread(e.link, inbound(e), origin=row)
        assert await db.connections.get_thread_id(e.link.connection_id, str(e.link.chat_id)) is None
    finally:
        await close(e)


async def test_sdk_strict_get_refuses_absent_remote_binding_authority(db, monkeypatch):
    e = await http_environment(db, monkeypatch)
    del e.http_app.state.agent_conversations
    try:
        with pytest.raises(httpx.HTTPStatusError) as failure:
            await e.threads.ensure_thread(e.link, inbound(e), origin=await origin(e))
        assert failure.value.request.method == "GET"
        assert failure.value.response.status_code == 503
        assert failure.value.response.json() == {"detail": "Thread binding authority unavailable"}
        assert await db.connections.get_thread_id(e.link.connection_id, str(e.link.chat_id)) is None
    finally:
        await close(e)


@pytest.mark.parametrize("lost", [False, True])
async def test_actual_committed_http_creation_survives_token_rotation_and_response_loss(db, monkeypatch, lost):
    entered, release = asyncio.Event(), asyncio.Event()
    e = await http_environment(db, monkeypatch)

    class CommitBarrier(httpx.AsyncBaseTransport):
        def __init__(self):
            self.inner = httpx.ASGITransport(app=e.http_app)
            self.created_ids = []

        async def handle_async_request(self, request):
            response = await self.inner.handle_async_request(request)
            if request.method == "POST":
                self.created_ids.append(json.loads(request.content)["thread_id"])
                if len(self.created_ids) == 1:
                    entered.set()
                    await release.wait()
                    if lost:
                        await response.aclose()
                        raise httpx.ReadError("synthetic response loss after committed POST")
            return response

        async def aclose(self):
            await self.inner.aclose()

    barrier = CommitBarrier()
    await e.http_client.stop()
    e.http_client = GatewayClientOwner(gateway_url="http://gateway.example", langgraph_url="http://runtime.example/api", transport=barrier)
    e.threads.client = e.http_client
    task, successor = None, None
    try:
        row = await origin(e)
        task = asyncio.create_task(e.threads.ensure_thread(e.link, inbound(e), origin=row))
        await asyncio.wait_for(entered.wait(), 3)
        async with db.sessions() as reader:
            committed = list(await reader.scalars(select(ThreadMetaRow)))
        assert len(committed) == 1 and committed[0].thread_id == barrier.created_ids[0]
        current = await db.links.store_token(e.link.id, "synthetic-new-wrapped-token", actor_id=e.link.owner_user_id, expected_revision=e.link.token_revision, token_changed=True)
        successor = await build_channel(db, connected=False, link=current, construct_off_loop=True)
        await start_channel(successor)
        e.current[0] = successor.channel
        release.set()
        with pytest.raises(httpx.ReadError if lost else ValueError):
            await task
        assert await db.connections.get_thread_id(e.link.connection_id, str(e.link.chat_id)) is None
        ready = await e.threads.ensure_thread(current, inbound(e), origin=row)
        assert barrier.created_ids == [ready, ready]
        async with db.sessions() as reader:
            assert list(await reader.scalars(select(ThreadMetaRow.thread_id))) == [ready]
            assert list(await reader.scalars(select(ChannelConversationRow.thread_id))) == [ready]
    finally:
        release.set()
        if task is not None:
            await asyncio.gather(task, return_exceptions=True)
        if successor is not None:
            await successor.channel.stop()
        await close(e)

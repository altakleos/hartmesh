"""HTTP runs with a real resident registry and chat slot accounting. No native containers."""

import asyncio
import threading
import time
from base64 import b64encode
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import pytest_asyncio
from _agent_e2e_helpers import FakeToolCallingModel
from _sandbox_provider_fakes import _make_provider
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import make_surface
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from support.run_config import run_config
from test_agent_instances import instances as instances
from test_run_worker_delivery import _make_bridge

from app.gateway import deps, services
from deerflow.agent_instances import connection_tools, public_skills, runtime
from deerflow.agent_instances.middleware import InstanceAuthorityMiddleware
from deerflow.agent_instances.residents import ResidentRegistry
from deerflow.agents.memory import tools as memory
from deerflow.agents.middlewares.view_image_middleware import ViewImageMiddleware
from deerflow.agents.thread_state import ThreadState
from deerflow.config.app_config import reset_app_config, set_app_config
from deerflow.runtime import RunStatus
from deerflow.sandbox.middleware import SandboxMiddleware
from deerflow.sandbox.tools import bash_tool, read_file_tool
from deerflow.tools.builtins.view_image_tool import view_image_tool

PNG = b"\x89PNG\r\n\x1a\nframe1"
REVISION = "c" * 64
GUIDE = f"/mnt/spaces/home/.agent-skill-packages/{REVISION}/public/packing/SKILL.md"


def call(name, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": operation()}])


def shell():
    return call("bash", command="echo ready")


def shipping_status(gateway, monkeypatch):
    """Give the real connection tool an offline grant, discovery and transport."""
    server = SimpleNamespace(tool_call_timeout=5)
    grant = SimpleNamespace(name="shipping", binding=operation(), server=server, catalogue=None)

    async def status(request, **kwargs):
        return ToolMessage("In transit", tool_call_id=request["id"])

    remote = SimpleNamespace(name="shipping_status", remote_name="status", ainvoke=AsyncMock(side_effect=status))
    tools = SimpleNamespace(definition=server, reason=None, tools=[remote])
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    monkeypatch.setattr(connection_tools, "current_grant", lambda *_: grant)
    monkeypatch.setattr("deerflow.mcp.cache.get_company_server_tools", AsyncMock(return_value=tools))
    gateway.status = remote.ainvoke
    return connection_tools.InstanceConnectionTool(
        name=remote.name, description="Find the parcel", args_schema={}, instance_id=gateway.surface.agent.id, connection_name=grant.name, connection_id=grant.binding, remote_name=remote.remote_name
    )


class Reply(FakeToolCallingModel):
    """Block before one model response so another HTTP request can interleave."""

    def __init__(self, *calls, hold=None):
        super().__init__(responses=[*calls, AIMessage("Done.")])
        self._hold = hold
        self._open = asyncio.Event()
        self._asked = []

    async def _agenerate(self, messages, *args, **kwargs):
        self._asked.append(messages)
        if len(self._asked) == self._hold:
            await self._open.wait()
        return await super()._agenerate(messages, *args, **kwargs)

    @property
    def record(self):
        return self._record

    def release(self):
        self._open.set()

    @property
    def results(self):
        return [m.content for m in self._asked[-1] if isinstance(m, ToolMessage)]

    async def until(self, condition):
        async with asyncio.timeout(12):
            while not condition():
                assert not self.record.task.done(), (self.record.error, self._asked)
                await asyncio.sleep(0.01)

    async def held(self):
        await self.until(lambda: len(self._asked) == self._hold)

    async def finish(self, status=RunStatus.success):
        self.release()
        async with asyncio.timeout(12):
            await asyncio.gather(self.record.task, return_exceptions=True)
        assert self.record.status == status, (self.record.error, self._asked)


class Gateway:
    def __init__(self, surface, provider):
        self.surface = surface
        self.provider = provider
        self.state = surface.app.state
        self.residents = ResidentRegistry(attachments=self, provider=provider, run_manager=self.state.run_manager, settle=AsyncMock(return_value=[]), owner_of=AsyncMock(return_value=None), replicas=1, idle_timeout=600)
        self.surface.agents.residents = self.residents
        provider.external_slots = self.residents.external_slots
        provider.evict_external = self.residents.evict_external
        self.entry = self.residents.entry(surface.agent)
        self.starts = []
        self.commands = []
        self.command_done = threading.Event()
        self.command_done.set()
        self.replies = []
        self.ready = asyncio.Event()
        self.ready.set()
        self.fence_reason = AsyncMock(return_value=None)
        self.resume = AsyncMock(side_effect=self._resume)
        self.provider.host_id = "local"

    def _resume(self, **kwargs):
        if self.entry.attachment_id:
            return SimpleNamespace(id=self.entry.attachment_id)

    async def attach(self, **kwargs):
        self.starts.append(operation())
        return SimpleNamespace(id=self.starts[-1], container_id=operation())

    async def contain_host(self, attachment_id, reason):
        await self.residents.contained(attachment_id, [self.entry.home_id], reason)
        return True

    async def prepare(self, execution, provider, attached, capture, config, *, validate, on_ready, check_order):
        await self.ready.wait()
        on_ready()
        await check_order()

        def execute(command, **kwargs):
            self.commands.append((attached.id, command))
            assert self.command_done.wait(12)
            return "ready"

        sandbox = SimpleNamespace(id=attached.id, close=Mock(), release_command_scope=Mock(), requires_container_recycle=False, execution_outcome_uncertain=False, execute_command=execute, download_file=lambda *a, **kw: PNG)
        return runtime.InstanceSandboxProvider(execution, sandbox, app_config=config, skill_revision=capture.revision)

    def graph(self, **kwargs):
        tools = [bash_tool, read_file_tool, memory.memory_search_tool, self.shipping, view_image_tool]
        middleware = [SandboxMiddleware(), ViewImageMiddleware()]
        if runtime.current_environment() is not None:
            middleware.insert(0, InstanceAuthorityMiddleware(lead=True, allowed_tool_names={tool.name for tool in tools}))
        return create_agent(self.replies[-1], tools=tools, middleware=middleware, state_schema=ThreadState, context_schema=dict)

    async def send(self, *calls, hold=None, thread=None, person=BOB, text="Check this"):
        if thread is None:
            created = await self.surface.post(person, "/conversations", creation_id=operation())
            assert created.status_code == 201, created.text
            thread = created.json()["thread_id"]
        reply = Reply(*calls, hold=hold)
        self.replies.append(reply)
        sent = await self.surface.post(person, f"/api/threads/{thread}/runs", input={"messages": [{"type": "human", "content": text}]})
        assert sent.status_code == 200, sent.text
        reply._record = await self.state.run_manager.get(sent.json()["run_id"])
        return reply

    async def stop(self, reply):
        run = reply.record
        result = await self.surface.post(BOB, f"/api/threads/{run.thread_id}/runs/{run.run_id}/cancel")
        assert result.status_code == 202, result.text

    def notices(self, reply):
        messages = (call.args[2] for call in self.state.stream_bridge.publish.await_args_list if call.args[:2] == (reply.record.run_id, "custom"))
        return [message["active"] for message in messages if isinstance(message, dict) and message.get("type") == "synth_start"]

    async def occupy(self):
        await self.provider._admit_create_async("chat")

    def free(self):
        self.provider._unmark_starting("chat")


@pytest_asyncio.fixture
async def gateway(instances, tmp_path, monkeypatch):
    config = run_config()
    set_app_config(config)
    surface = await make_surface(instances, monkeypatch)
    provider, _ = _make_provider(tmp_path, monkeypatch, replicas=1)
    gateway = Gateway(surface, provider)
    gateway.shipping = shipping_status(gateway, monkeypatch)
    monkeypatch.setattr("deerflow.sandbox.sandbox_provider._default_sandbox_provider", provider)
    state = gateway.state
    state.checkpointer, state.store, state.stream_bridge = InMemorySaver(), InMemoryStore(), _make_bridge()
    state.checkpoint_channel_mode, state.run_events_config, state.scheduled_task_service = "full", None, None
    capture = public_skills.PublicSkillCapture(REVISION, frozenset({"packing"}), (("public/packing/SKILL.md", b"Use paper."),))
    gateway.capture = public_skills.capture_public_skills
    gateway.prepare_client = runtime._prepare_client
    monkeypatch.setattr(public_skills, "capture_public_skills", lambda *_: capture)
    monkeypatch.setattr(memory.reach, "for_run_sync", Mock(return_value=SimpleNamespace(search=Mock(return_value=[{"content": "Blue ribbon"}]))))
    monkeypatch.setattr(deps, "get_config", lambda: config)
    monkeypatch.setattr(runtime, "qualified_attachments", AsyncMock(return_value=(provider, gateway)))
    monkeypatch.setattr(runtime, "_prepare_client", gateway.prepare)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: gateway.graph)
    monkeypatch.setattr(provider, "admit_external_async", AsyncMock(wraps=provider.admit_external_async))
    try:
        yield gateway
    finally:
        gateway.ready.set()
        gateway.command_done.set()
        if "chat" in provider._starting:
            gateway.free()
        for reply in gateway.replies:
            reply.release()
        await asyncio.gather(*(reply.record.task for reply in gateway.replies if hasattr(reply, "_record")), return_exceptions=True)
        try:
            await asyncio.to_thread(provider.shutdown)
        finally:
            reset_app_config()


@pytest.mark.asyncio
@pytest.mark.parametrize("full", [False, True])
async def test_answers_without_reserving_a_slot(gateway, full):
    from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
    from deerflow.runtime.events.store.db import DbRunEventStore

    # A connection call requires a committed journal receipt before dispatch.
    async with gateway.surface.sf.kw["bind"].begin() as conn:
        await conn.run_sync(RunEventRow.metadata.create_all, tables=[RunEventRow.__table__, RunEventThreadSeqRow.__table__])
    gateway.state.run_event_store = DbRunEventStore(gateway.surface.sf)
    if full:
        await gateway.occupy()
    for calls, expected in [
        ([], None),
        ([call("memory_search", query="ribbon")], "Blue ribbon"),
        ([call("shipping_status")], "In transit"),
        ([call("read_file", path=GUIDE)], "Use paper."),
    ]:
        reply = await gateway.send(*calls)
        await reply.finish()
        assert len(reply._asked) == len(calls) + 1
        if expected:
            assert expected in reply.results[0]
    gateway.provider.admit_external_async.assert_not_called()
    gateway.status.assert_awaited_once()
    gateway.resume.assert_not_called()
    assert not gateway.starts and not gateway.entry.users


@pytest.mark.asyncio
async def test_retry_in_same_reply(gateway):
    gateway.provider._config["capacity_wait_timeout"] = 0.1
    await gateway.occupy()
    reply = await gateway.send(shell(), shell(), hold=2)
    await reply.held()
    assert "sandbox pool is busy" in reply.results[0]
    gateway.free()
    await reply.finish()
    assert reply.results[-1] == "ready"
    assert len(gateway.starts) == len(gateway.commands) == 1


@pytest.mark.asyncio
async def test_busy_synth_matches_ordinary_chat(gateway, monkeypatch):
    budget = gateway.provider._config["capacity_wait_timeout"] = 0.5
    refused = []
    refusal = gateway.provider._capacity_refusal

    def observe(*args, **kwargs):
        refused.append((time.monotonic(), kwargs["waited"]))
        return refusal(*args, **kwargs)

    monkeypatch.setattr(gateway.provider, "_capacity_refusal", observe)
    await gateway.occupy()
    created = await gateway.surface.post(BOB, "/api/threads", thread_id=operation())
    assert created.status_code in (200, 201), created.text
    results = []
    for thread in (created.json()["thread_id"], None):
        refused.clear()
        reply = await gateway.send(shell(), thread=thread)
        await reply.finish()
        [(at, waited)] = refused
        if thread:
            assert waited >= budget
        else:
            # The synth starts the same clock before competing for a use of its own sandbox.
            assert at >= gateway.provider.admit_external_async.await_args.kwargs["deadline"]
        assert len(reply._asked) == 2 and "sandbox pool is busy" in reply.results[0]
        results.append(reply.results)
    assert results[0] == results[1]
    assert not gateway.starts and not gateway.entry.users


@pytest.mark.asyncio
async def test_concurrent_replies_and_capacity_wait(gateway):
    gateway.provider._config["capacity_wait_timeout"] = 60
    await gateway.occupy()
    first = await gateway.send(shell(), hold=2)
    await first.until(lambda: getattr(gateway.provider, "_capacity_async_waiters", None))
    plain = await gateway.send()
    await plain.finish()
    gateway.ready.clear()
    gateway.free()
    await first.until(lambda: gateway.starts)
    assert not await gateway.residents._evict_idle()
    plain = await gateway.send()
    await plain.finish()
    gateway.command_done.clear()
    gateway.ready.set()
    await first.until(lambda: gateway.commands)
    plain = await gateway.send(hold=1)
    await plain.held()
    assert not await gateway.residents._evict_idle()
    await plain.finish()
    gateway.command_done.set()
    await first.held()
    assert first.results == ["ready"]
    second = await gateway.send(shell(), hold=2)
    await second.held()
    assert second.results == ["ready"]
    assert not await gateway.residents._evict_idle()
    third = await gateway.send(shell())
    await third.until(lambda: gateway.entry.waiters)
    fourth = await gateway.send(call("memory_search", query="ribbon"))
    await fourth.finish()
    assert "Blue ribbon" in fourth.results[0]
    assert gateway.entry.users == {first.record.run_id, second.record.run_id}
    await first.finish()
    await third.finish()
    assert third.results == ["ready"]
    await second.finish()
    assert not gateway.entry.users and len(gateway.starts) == 1


@pytest.mark.asyncio
async def test_idle_eviction_during_an_answer(gateway):
    warm = await gateway.send(shell())
    await warm.finish()
    assert warm.results == ["ready"]
    reply = await gateway.send(shell(), hold=1, thread=warm.record.thread_id)
    await reply.held()
    await gateway.occupy()
    assert not gateway.residents.slots and gateway.entry.attachment_id is None
    assert "chat" in gateway.provider._starting
    gateway.free()
    await reply.finish()
    assert reply.results == ["ready", "ready"]
    assert [identifier for identifier, _ in gateway.commands] == gateway.starts
    assert len(set(gateway.starts)) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("waiting", ["plain", "slot", "use"])
@pytest.mark.parametrize("action", ["stop", "revoke"])
async def test_waiter_cleanup(gateway, waiting, action):
    gateway.provider._config["capacity_wait_timeout"] = 60
    holders = []
    if waiting == "plain":
        reply = await gateway.send(hold=1)
        await reply.held()
    elif waiting == "slot":
        await gateway.occupy()
        reply = await gateway.send(shell())
        await reply.until(lambda: getattr(gateway.provider, "_capacity_async_waiters", None))
    else:
        for _ in range(2):
            holder = await gateway.send(shell(), hold=2, person=ALICE)
            await holder.held()
            holders.append(holder)
        reply = await gateway.send(shell())
        await reply.until(lambda: gateway.entry.waiters)

    if action == "stop":
        await gateway.stop(reply)
    else:
        response = await gateway.surface.call(ALICE, "DELETE", "/sharing/bob")
        assert response.status_code == 200, response.text
    await reply.finish(RunStatus.interrupted)
    assert not gateway.entry.waiters and not getattr(gateway.provider, "_capacity_async_waiters", None)
    assert gateway.entry.users == {holder.record.run_id for holder in holders}
    for holder in holders:
        await holder.finish()
    assert not gateway.entry.users
    assert len(gateway.commands) == (2 if waiting == "use" else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("joined", [True, False])
async def test_stop_while_starting(gateway, joined):
    gateway.ready.clear()
    reply = await gateway.send(shell())
    await reply.until(lambda: gateway.starts)
    if joined:
        peer = await gateway.send(shell())
        await peer.until(lambda: len(gateway.entry.users) == 2)
    await gateway.stop(reply)
    gateway.ready.set()
    await reply.finish(RunStatus.interrupted)
    if not joined:
        assert not gateway.entry.users and gateway.entry.attachment_id == gateway.starts[0]
        peer = await gateway.send(shell(), thread=reply.record.thread_id)
    await peer.finish()
    assert peer.results[-1] == "ready"
    assert len(gateway.starts) == len(gateway.commands) == 1
    assert not gateway.entry.users


@pytest.mark.asyncio
@pytest.mark.parametrize("copy", ["blob", "missing", "changed"])
async def test_stopped_image_is_restored_without_reopening_sandbox(gateway, copy, tmp_path, monkeypatch):
    from deerflow.storage.backends.local_fs.local_fs_store import LocalFsBlobStore

    saved = copy == "blob"
    store = LocalFsBlobStore(tmp_path / "blobs") if saved else None
    monkeypatch.setattr("deerflow.storage.get_blob_store_if_enabled", lambda: store)
    path = "/mnt/user-data/outputs/parcel.png"
    reply = await gateway.send(call("view_image", image_path=path), hold=2)
    await reply.held()
    assert reply.results == ["Successfully read image"]
    await gateway.stop(reply)
    await reply.finish(RunStatus.interrupted)
    thread = reply.record.thread_id
    graph = gateway.graph()
    graph.checkpointer = gateway.state.checkpointer
    state = (await graph.aget_state({"configurable": {"thread_id": thread}})).values
    assert state["sandbox"]["sandbox_id"] == gateway.starts[0]
    image = state["viewed_images"][path]
    assert image["source_sandbox_id"] == gateway.starts[0]
    assert ("blob_ref" in image) == saved
    if copy == "changed":
        relative = image["actual_path"].removeprefix("/mnt/spaces/home/")
        assert relative == f"conversations/{thread}/outputs/parcel.png"
        await gateway.surface.put(relative, PNG[:-1] + b"2")
    assert await gateway.residents._evict_idle()
    await gateway.occupy()
    gateway.provider.admit_external_async.reset_mock()
    gateway.resume.reset_mock()
    lookup = Mock(return_value=None)
    monkeypatch.setattr(runtime.InstanceSandboxProvider, "get", lookup)
    again = await gateway.send(thread=thread)
    await again.finish()
    assert len(again._asked) == 1
    content = str(again._asked[0])
    if saved:
        assert "data:image/png;base64," + b64encode(PNG).decode() in content
    else:
        assert "file unavailable or changed" in content and "data:image/" not in content
    lookup.assert_not_called()
    gateway.provider.admit_external_async.assert_not_called()
    gateway.resume.assert_not_called()
    assert len(gateway.starts) == 1


@pytest.mark.asyncio
async def test_path_hint_only_prewarms_an_ordinary_chat(gateway, monkeypatch):
    sandbox = deps.get_config().sandbox
    sandbox.use = "deerflow.community.aio_sandbox:AioSandboxProvider"
    sandbox.prewarm = True
    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox.AioSandboxClient", Mock())
    provider = gateway.provider
    monkeypatch.setattr(provider, "acquire_async", AsyncMock(wraps=provider.acquire_async))
    used = await gateway.send(shell())
    await used.finish()
    assert used.results == ["ready"]
    assert gateway.notices(used) == [True, False]
    assert await gateway.residents._evict_idle()
    gateway.resume.reset_mock()
    provider.admit_external_async.reset_mock()
    hint = "Tell me about /tmp/example"
    for thread in (None, used.record.thread_id):
        plain = await gateway.send(thread=thread, text=hint)
        await plain.finish()
        assert len(plain._asked) == 1
        assert not gateway.notices(plain)
    gateway.resume.assert_not_called()
    provider.admit_external_async.assert_not_called()
    provider.acquire_async.assert_not_called()
    assert len(gateway.starts) == 1 and not provider._backend.created

    created = await gateway.surface.post(BOB, "/api/threads", thread_id=operation())
    assert created.status_code in (200, 201), created.text
    chat = await gateway.send(thread=created.json()["thread_id"], text=hint, hold=1)
    await chat.held()
    await chat.until(lambda: provider._sandboxes)
    await chat.finish()
    provider.acquire_async.assert_awaited_once()
    assert len(provider._backend.created) == 1


def offline_lead(gateway, monkeypatch):
    from deerflow.agents.lead_agent import agent

    config = deps.get_config()
    config.memory.enabled = config.summarization.enabled = config.title.enabled = False
    monkeypatch.setattr(agent, "create_chat_model", lambda **kwargs: gateway.replies[-1])
    monkeypatch.setattr(agent, "_load_enabled_available_skills", lambda *args, **kwargs: [])
    monkeypatch.setattr(agent, "build_tracing_callbacks", lambda: [])
    monkeypatch.setattr(agent, "apply_prompt_template", lambda **kwargs: "Check the parcel.")
    monkeypatch.setattr("deerflow.tools.get_available_tools", lambda **kwargs: [read_file_tool, bash_tool])

    def assemble(config, app_config):
        result = agent.assemble_lead_agent(config, app_config=app_config)
        gateway.descriptor = result.descriptor
        return result

    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_: assemble)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [False, True])
async def test_skill_capture_precedes_the_model_and_survives_changes(gateway, change, monkeypatch, tmp_path):
    from dataclasses import replace

    import httpx

    from deerflow.runtime.assembly_evidence import EVIDENCE_KEY, project_assembly_evidence

    offline_lead(gateway, monkeypatch)
    root = tmp_path / "packing"
    root.mkdir()
    guide = root / "SKILL.md"
    guide.write_text("Use paper.", encoding="utf-8")
    skill = SimpleNamespace(skill_dir=root, skill_file=guide, name="packing", relative_path=root.relative_to(tmp_path))
    monkeypatch.setattr(public_skills, "_selected", lambda *_: [skill])
    monkeypatch.setattr(public_skills, "capture_public_skills", gateway.capture)
    revision = gateway.capture(None, None).revision
    path = GUIDE.replace(REVISION, revision)
    copied = {}

    def command(text, **kwargs):
        if "HARTMESH_HOME_READY" in text:
            return "HARTMESH_HOME_READY"
        if text.startswith("mkdir"):
            return ""
        assert f"cat {path}" in text
        return copied[path].decode()

    def client(identifier, *args, **kwargs):
        return SimpleNamespace(id=identifier, close=Mock(), release_command_scope=Mock(), execute_command=command, update_file=copied.__setitem__, download_file=copied.__getitem__)

    monkeypatch.setattr(runtime, "_prepare_client", gateway.prepare_client)
    monkeypatch.setattr("deerflow.agent_instances.docker_transport.DockerControlTransport", lambda *_: httpx.MockTransport(lambda request: httpx.Response(200)))
    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox.AioSandbox", client)
    calls = [call("read_file", path=path), call("bash", command=f"cat {path}")] if change else []
    reply = await gateway.send(*calls, hold=1)
    await reply.held()
    thread, run = reply.record.thread_id, reply.record.run_id
    checkpoint = await gateway.state.checkpointer.aget_tuple({"configurable": {"thread_id": thread}})
    assert checkpoint.metadata["agent_public_package_revision"] == revision
    [event] = await gateway.state.run_event_store.list_events(thread, run, event_types=["agent.environment"])
    descriptor = gateway.descriptor
    policies = descriptor.effective_policies
    for facts in (event["content"], policies):
        assert facts["public_package_capture_revision"] == revision
        assert facts["native_package_copy"] == "deferred"
    stored = (await gateway.state.run_store.get(run))["metadata"][EVIDENCE_KEY]
    assert stored == project_assembly_evidence(descriptor, thread_id=thread, run_id=run)
    assert "public_package_capture_revision" not in stored
    changed = replace(descriptor, effective_policies={**policies, "public_package_capture_revision": "e" * 64})
    assert stored["policy_version"] != project_assembly_evidence(changed, thread_id=thread, run_id=run)["policy_version"]
    assert not gateway.starts and not copied
    if change:
        guide.write_text("Use cotton.", encoding="utf-8")
        reply._hold = 2
        reply.release()
        reply._open.clear()
        await reply.held()
        assert "Use paper." in reply.results[0] and not gateway.starts and not copied
    await reply.finish()
    if change:
        assert len(reply.results) == 2 and all("Use paper." in result for result in reply.results)
        assert copied == {path: b"Use paper."}
    else:
        assert not gateway.starts and not copied

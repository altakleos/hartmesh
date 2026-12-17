"""Offline integration of lazy Agent skill views and AIO acquisition."""

from __future__ import annotations

import asyncio
import atexit
import base64
import json
import re
import threading
from collections import UserDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from contextvars import ContextVar
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from agent_sandbox import Sandbox as AioClient
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.tools import ToolRuntime
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langgraph.runtime import Runtime

from deerflow.community.aio_sandbox import aio_sandbox_provider as aio_mod
from deerflow.community.aio_sandbox.local_backend import LocalContainerBackend
from deerflow.community.aio_sandbox.sandbox_info import SandboxInfo
from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.config.paths import Paths
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.config.skills_config import SkillsConfig
from deerflow.sandbox.exceptions import SandboxCapacityExceededError, SandboxRuntimeError
from deerflow.sandbox.lease import get_sandbox_lease_manager, sandbox_lease_owner
from deerflow.sandbox.middleware import SandboxMiddleware
from deerflow.sandbox.sandbox_provider import reset_sandbox_provider, set_sandbox_provider
from deerflow.sandbox.tools import ensure_sandbox_initialized, ensure_sandbox_initialized_async


class _RecordingContainerBackend(LocalContainerBackend):
    """Replace container I/O, retaining the provider's real mount/identity code."""

    def __init__(self) -> None:
        self.created: list[tuple[str | None, str, dict]] = []
        self.discovered: list[str] = []
        self.running: dict[str, SandboxInfo] = {}

    def discover(self, sandbox_id: str) -> SandboxInfo | None:
        self.discovered.append(sandbox_id)
        return self.running.get(sandbox_id)

    def create(self, thread_id: str | None, sandbox_id: str, **kwargs) -> SandboxInfo:
        self.created.append((thread_id, sandbox_id, kwargs))
        info = SandboxInfo(sandbox_id=sandbox_id, sandbox_url="http://sandbox.invalid")
        self.running[sandbox_id] = info
        return info

    def is_alive(self, info: SandboxInfo) -> bool:
        return info.sandbox_id in self.running

    def destroy(self, info: SandboxInfo) -> None:
        self.running.pop(info.sandbox_id, None)

    def is_absent(self, sandbox_id: str) -> bool:
        return sandbox_id not in self.running

    def complete_absent_teardown(self, sandbox_id: str) -> None:
        assert self.is_absent(sandbox_id)


def _mock_aio_transport(monkeypatch, transport):
    def client(**kwargs):
        return AioClient(**{**kwargs, "httpx_client": httpx.Client(transport=httpx.MockTransport(transport))})

    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox.AioSandboxClient", client)


def _record_remote_files(monkeypatch):
    files = {}
    downloads = []

    def remote_files(request):
        if request.url.path == "/v1/file/download":
            downloads.append(request.url.params["path"])
            data = files.get(downloads[-1])
            return httpx.Response(404) if data is None else httpx.Response(200, content=data)
        body = json.loads(request.content) if request.content else {}
        if request.url.path == "/v1/shell/sessions/create":
            result = {"session_id": body["id"], "working_dir": "/mnt/user-data/workspace"}
        elif request.method == "DELETE" and request.url.path.startswith("/v1/shell/sessions/"):
            result = None
        elif request.url.path == "/v1/file/write":
            files[body["file"]] = base64.b64decode(body["content"]) if body.get("encoding") == "base64" else body["content"].encode("utf-8")
            result = {"file": body["file"], "bytes_written": len(files[body["file"]])}
        elif request.url.path == "/v1/shell/exec":
            command = body["command"]
            output = ""
            if command.startswith("test -f "):
                path = command.split()[2]
                output = "OK" if path in files and f"-eq {len(files[path])} " in command else "MISSING"
            result = {"session_id": body["id"], "command": command, "status": "completed", "exit_code": 0, "output": output}
        else:
            raise AssertionError(request.url)
        return httpx.Response(200, json={"success": True, "message": "ok", "data": result})

    # No background jobs exist in this in-memory file service.
    monkeypatch.setattr(aio_mod.AioSandbox, "_snapshot_existing_abort_processes", lambda *_: frozenset())
    _mock_aio_transport(monkeypatch, remote_files)
    return downloads


def _write_skill(root: Path, name: str) -> None:
    target = root / name / "SKILL.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"---\nname: {name}\ndescription: Test skill\n---\n\n# {name}\n", encoding="utf-8")


@pytest.fixture
def lazy_aio_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    paths = Paths(base_dir=tmp_path / "state")
    skills_root = tmp_path / "skills"
    config = SimpleNamespace(
        sandbox=SandboxConfig(use="deerflow.community.aio_sandbox:AioSandboxProvider", idle_timeout=0),
        skills=SkillsConfig(path=str(skills_root)),
        stream_bridge=None,
    )
    extensions = ExtensionsConfig()
    monkeypatch.setattr("deerflow.config.get_app_config", lambda: config)
    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: paths)
    monkeypatch.setattr(aio_mod, "get_paths", lambda: paths)
    monkeypatch.setattr(aio_mod, "get_app_config", lambda: config)
    monkeypatch.setattr("deerflow.config.extensions_config.ExtensionsConfig.from_file", lambda *a, **kw: extensions)
    monkeypatch.setattr("deerflow.config.extensions_config.get_extensions_config", lambda: extensions)

    for name in ("public-allowed", "public-denied"):
        _write_skill(skills_root / "public", name)
    for name in ("custom-allowed", "custom-denied"):
        _write_skill(paths.user_custom_skills_dir("alice"), name)
    for name in ("integration-allowed", "integration-denied"):
        _write_skill(paths.integration_skills_dir() / "test-provider", name)
    _write_skill(skills_root / "custom", "legacy-denied")

    backend = _RecordingContainerBackend()
    monkeypatch.setattr(aio_mod.AioSandboxProvider, "_create_backend", lambda self: backend)
    # No daemon, signal handler, or startup orphan probe is needed for the
    # deterministic single-provider lifecycle under test.
    for method in ("_register_signal_handlers", "_reconcile_orphans", "_start_lease_renewal"):
        monkeypatch.setattr(aio_mod.AioSandboxProvider, method, lambda self: None)
    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready", lambda *a, **kw: True)

    async def ready(*args, **kwargs):
        return True

    monkeypatch.setattr(aio_mod, "wait_for_sandbox_ready_async", ready)
    provider = aio_mod.AioSandboxProvider()
    set_sandbox_provider(provider)
    try:
        yield SimpleNamespace(paths=paths, provider=provider, backend=backend)
    finally:
        try:
            provider.shutdown()
        finally:
            atexit.unregister(provider.shutdown)
            reset_sandbox_provider()


def _tool_runtime(state: dict, context: dict) -> ToolRuntime:
    return ToolRuntime(
        state=state,
        context=context,
        config={"configurable": {}},
        stream_writer=lambda _: None,
        tools=[],
        tool_call_id="first-sandbox-tool",
        store=None,
    )


@pytest.mark.anyio
@pytest.mark.parametrize("async_init", [False, True], ids=["sync", "async"])
async def test_lazy_aio_projects_before_first_tool_and_reuses_filtered_mounts(lazy_aio_env, async_init):
    env = lazy_aio_env
    thread_id = "thread-policy"
    shared_id = env.provider._sandbox_id_for_thread(thread_id, "alice")
    allowed = {"public-allowed", "custom-allowed", "integration-allowed"}
    middleware = SandboxMiddleware(lazy_init=True, available_skills=allowed)
    context = {"thread_id": thread_id, "user_id": "alice"}
    state = {"messages": [HumanMessage(content="Hello, how are you?")]}
    runtime = Runtime(context=context)

    if async_init:
        update = await middleware.abefore_agent(state, runtime)
    else:
        update = middleware.before_agent(state, runtime)

    projection = env.paths.thread_skills_view_dir(thread_id, user_id="alice")
    assert update is None
    assert "sandbox" not in state
    assert "sandbox_id" not in context
    assert env.backend.created == []
    assert env.backend.discovered == []
    assert (projection / "public/public-allowed/SKILL.md").is_file()
    assert (projection / "custom/custom-allowed/SKILL.md").is_file()
    assert (projection / "integrations/test-provider/integration-allowed/SKILL.md").is_file()
    assert not any(projection.rglob("*-denied"))

    tool_runtime = _tool_runtime(state, context)
    if async_init:
        sandbox = await ensure_sandbox_initialized_async(tool_runtime)
    else:
        sandbox = ensure_sandbox_initialized(tool_runtime)

    policy_id = env.provider._sandbox_id_for_thread(thread_id, "alice")
    assert sandbox.id == policy_id != shared_id
    assert env.backend.discovered == [policy_id]
    assert len(env.backend.created) == 1
    created_thread, created_id, kwargs = env.backend.created[0]
    assert (created_thread, created_id) == (thread_id, policy_id)
    skill_mounts = {destination: (Path(source), read_only) for source, destination, read_only in kwargs["extra_mounts"] if destination.startswith("/mnt/skills/")}
    assert skill_mounts == {f"/mnt/skills/{category}": (projection / category, True) for category in ("public", "custom", "legacy", "integrations")}
    assert kwargs["config_mount_exclusion_root"] == "/mnt/skills"
    assert state["sandbox"] == {"sandbox_id": policy_id}
    assert context["sandbox_id"] == policy_id

    # A later run can narrow the stable mounted view before claiming this
    # thread's warm sandbox. It must not fall back to shared-view discovery.
    if async_init:
        await middleware.aafter_agent(state, runtime)
    else:
        middleware.after_agent(state, runtime)
    assert policy_id in env.provider._warm_pool
    narrowed = SandboxMiddleware(lazy_init=True, available_skills={"public-allowed"})
    next_context = {"thread_id": thread_id, "user_id": "alice"}
    next_state = {"messages": [HumanMessage(content="Hello again")]}
    next_runtime = Runtime(context=next_context)
    if async_init:
        assert await narrowed.abefore_agent(next_state, next_runtime) is None
        reused = await ensure_sandbox_initialized_async(_tool_runtime(next_state, next_context))
    else:
        assert narrowed.before_agent(next_state, next_runtime) is None
        reused = ensure_sandbox_initialized(_tool_runtime(next_state, next_context))
    assert reused.id == policy_id
    assert len(env.backend.created) == 1
    assert env.backend.discovered == [policy_id]
    assert (skill_mounts["/mnt/skills/public"][0] / "public-allowed/SKILL.md").is_file()
    assert not (skill_mounts["/mnt/skills/custom"][0] / "custom-allowed").exists()
    assert not (skill_mounts["/mnt/skills/integrations"][0] / "test-provider/integration-allowed").exists()


def _install_local_provider(monkeypatch):
    from deerflow.config import get_app_config
    from deerflow.config.app_config import AppConfig
    from deerflow.sandbox.local.local_sandbox_provider import LocalSandboxProvider

    app_config = AppConfig(sandbox=SandboxConfig(use="deerflow.sandbox.local:LocalSandboxProvider", allow_host_bash=False), skills=get_app_config().skills)
    app_config.authorization.enabled = False
    monkeypatch.setattr("deerflow.config.get_app_config", lambda: app_config)
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: app_config)
    monkeypatch.setattr("deerflow.sandbox.security.get_app_config", lambda: app_config)
    provider = LocalSandboxProvider()
    set_sandbox_provider(provider)
    return provider


def _agent_calling_tool(tool, *, num_calls=1, lazy_init=True, runtime_middlewares=None, following_tools=(), **tool_args):
    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    sequence = [(tool, tool_args)] * num_calls + [(following, {}) for following in following_tools]
    calls = [AIMessage(content="", tool_calls=[{"name": current.name, "args": args, "id": f"call-{i}"}]) for i, (current, args) in enumerate(sequence)]
    model = Model(responses=[*calls, AIMessage(content="done"), AIMessage(content="no tool needed")])
    if runtime_middlewares is None:
        runtime_middlewares = [SandboxMiddleware(lazy_init=lazy_init)]
    return create_agent(model, tools=[tool, *following_tools], middleware=runtime_middlewares)


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("initial_id", [None, ""])
async def test_parallel_sandbox_tools_bind_one_uninitialized_checkpoint(lazy_aio_env, use_async, initial_id):
    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    def sandbox_id(runtime: ToolRuntime) -> str:
        return ensure_sandbox_initialized(runtime).id

    async def sandbox_id_async(runtime: ToolRuntime) -> str:
        return (await ensure_sandbox_initialized_async(runtime)).id

    tool = StructuredTool.from_function(sandbox_id, coroutine=sandbox_id_async, description="Get the sandbox ID.")
    calls = [{"name": tool.name, "args": {}, "id": name} for name in ("first", "second")]
    model = Model(responses=[AIMessage(content="", tool_calls=calls), AIMessage(content="done")])
    graph = create_agent(model, tools=[tool], middleware=[SandboxMiddleware()])
    state = {"messages": [HumanMessage(content="Use the sandbox.")], "sandbox": {"sandbox_id": initial_id}}
    config = {"configurable": {"thread_id": "parallel-start"}}
    result = await graph.ainvoke(state, config=config) if use_async else graph.invoke(state, config=config)
    bound = result["sandbox"]["sandbox_id"]
    assert [message.content for message in result["messages"] if isinstance(message, ToolMessage)] == [bound, bound]
    assert bound in lazy_aio_env.provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("tool_fails", [False, True], ids=["success", "tool-error"])
async def test_graph_without_context_releases_only_its_acquired_aio_client(lazy_aio_env, monkeypatch, use_async, tool_fails):
    provider = lazy_aio_env.provider
    acquired = []
    release = Mock(wraps=provider._release_for_lease)
    monkeypatch.setattr(provider, "_release_for_lease", release)

    def use(sandbox):
        acquired.append(sandbox)
        if tool_fails:
            raise RuntimeError("error after acquiring sandbox")
        return sandbox.id

    def sandbox_id(runtime: ToolRuntime) -> str:
        return use(ensure_sandbox_initialized(runtime))

    async def sandbox_id_async(runtime: ToolRuntime) -> str:
        return use(await ensure_sandbox_initialized_async(runtime))

    tool = StructuredTool.from_function(sandbox_id, coroutine=sandbox_id_async, description="Get the sandbox ID.")
    graph = _agent_calling_tool(tool)
    thread_id = "ownerless-thread"
    config = {"configurable": {"thread_id": thread_id}}

    async def invoke(state):
        if use_async:
            return await graph.ainvoke(state, config=config)
        return graph.invoke(state, config=config)

    state = {"messages": [HumanMessage(content="Get the sandbox ID.")]}
    if tool_fails:
        with pytest.raises(RuntimeError, match="error after acquiring sandbox"):
            await invoke(state)
    else:
        result = await invoke(state)
        assert any(isinstance(message, ToolMessage) and message.content == acquired[0].id for message in result["messages"])
        assert result["sandbox"] == {"sandbox_id": acquired[0].id}

    (original,) = acquired
    release.assert_called_once_with(original.id, original)
    assert original.id in provider._warm_pool

    if not tool_fails:
        # A later run can see this checkpoint while a new client is active
        # under the same ID. Completing without a tool must leave it active.
        current = provider.get(provider.acquire(thread_id))
        assert current.id == original.id and current is not original
        await invoke({"messages": [HumanMessage(content="Say hello.")], "sandbox": result["sandbox"]})
        assert provider.get(original.id) is current
        release.assert_called_once()


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("lazy_init", [True, False], ids=["lazy", "eager"])
async def test_read_only_context_supports_tool_scoped_acquisition(lazy_aio_env, use_async, lazy_init):
    def sandbox_id(runtime: ToolRuntime[MappingProxyType]) -> str:
        return ensure_sandbox_initialized(runtime).id

    async def sandbox_id_async(runtime: ToolRuntime[MappingProxyType]) -> str:
        return (await ensure_sandbox_initialized_async(runtime)).id

    tool = StructuredTool.from_function(sandbox_id, coroutine=sandbox_id_async, description="Get the sandbox ID.")
    graph = _agent_calling_tool(tool, lazy_init=lazy_init)
    context = MappingProxyType({"thread_id": "read-only-thread"})
    state = {"messages": [HumanMessage(content="Get the sandbox ID.")]}

    async def invoke():
        if use_async:
            return await graph.ainvoke(state, context=context)
        return graph.invoke(state, context=context)

    if lazy_init:
        result = await invoke()
        acquired_id = result["sandbox"]["sandbox_id"]
        assert any(isinstance(message, ToolMessage) and message.content == acquired_id for message in result["messages"])
        assert acquired_id in lazy_aio_env.provider._warm_pool
    else:
        with pytest.raises(SandboxRuntimeError, match="requires a mutable run context"):
            await invoke()
        assert lazy_aio_env.backend.discovered == []
        assert lazy_aio_env.backend.created == []


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("context", [None, MappingProxyType({"thread_id": "budget-thread"})], ids=["no-context", "read-only"])
@pytest.mark.parametrize("producer_kind", ["sandbox-tool", "subsequent-search", "next-run-search", "first-search", "cold-search", "unbound-search", "empty-id-search"])
async def test_ownerless_budgeted_output_is_readable_in_unmounted_aio(lazy_aio_env, monkeypatch, request, use_async, context, producer_kind):
    from deerflow.agents.middlewares import thread_data_middleware
    from deerflow.agents.middlewares.thread_data_middleware import ThreadDataMiddleware
    from deerflow.agents.middlewares.tool_output_budget_middleware import TOOL_OUTPUT_BLOB_KEY, ToolOutputBudgetMiddleware
    from deerflow.config.tool_output_config import ToolOutputConfig
    from deerflow.sandbox.tools import read_file_tool

    env = lazy_aio_env
    monkeypatch.setitem(env.provider._config, "thread_data_mounts", False)
    monkeypatch.setattr(thread_data_middleware, "get_paths", lambda: env.paths)
    _record_remote_files(monkeypatch)
    middlewares = [ToolOutputBudgetMiddleware(ToolOutputConfig(externalize_min_chars=100)), ThreadDataMiddleware(), SandboxMiddleware()]
    payload = "结果\r\n" * 700

    def generate(runtime: ToolRuntime[MappingProxyType | None]) -> str:
        ensure_sandbox_initialized(runtime)
        return payload if producer_kind == "sandbox-tool" else "ready"

    async def generate_async(runtime: ToolRuntime[MappingProxyType | None]) -> str:
        await ensure_sandbox_initialized_async(runtime)
        return payload if producer_kind == "sandbox-tool" else "ready"

    async def invoke(tool, *, sandbox_state=None, **args):
        graph = _agent_calling_tool(tool, runtime_middlewares=middlewares, **args)
        state = {"messages": [HumanMessage(content="Use the sandbox.")]}
        if sandbox_state is not None:
            state["sandbox"] = sandbox_state
        config = {"configurable": {"thread_id": "budget-thread"}}
        return await graph.ainvoke(state, config=config, context=context) if use_async else graph.invoke(state, config=config, context=context)

    def search() -> str:
        return payload

    producer = StructuredTool.from_function(generate, coroutine=generate_async, description="Generate sandbox output.")
    search_tool = StructuredTool.from_function(search, description="Search for results.")
    cold = producer_kind in ("cold-search", "empty-id-search")
    if cold:
        from deerflow.sandbox import sandbox_provider

        # Exercise real lazy construction, with the same offline backend.
        reset_sandbox_provider()
        caller = threading.get_ident()
        registered = []
        monkeypatch.setattr(aio_mod.AioSandboxProvider, "_register_signal_handlers", lambda self: registered.append((self, threading.get_ident())))
        construct = aio_mod.AioSandboxProvider.__init__

        def check_thread(self):
            if use_async:
                assert threading.get_ident() != caller
            construct(self)

        monkeypatch.setattr(aio_mod.AioSandboxProvider, "__init__", check_thread)
        monkeypatch.setattr(sandbox_provider, "get_app_config", aio_mod.get_app_config)
        monkeypatch.setattr(aio_mod.get_app_config().sandbox, "thread_data_mounts", False)

        def shutdown():
            provider = sandbox_provider.get_initialized_sandbox_provider()
            if provider is not None:
                provider.shutdown()
                atexit.unregister(provider.shutdown)

        request.addfinalizer(shutdown)
    if cold or producer_kind in ("first-search", "unbound-search"):
        initial = {"unbound-search": {"sandbox_id": None}, "empty-id-search": {"sandbox_id": ""}}
        generated = await invoke(search_tool, sandbox_state=initial.get(producer_kind))
    else:
        generated = await invoke(producer, following_tools=[search_tool] if producer_kind == "subsequent-search" else [])
    if producer_kind == "next-run-search":
        # A new run can restore the ID even after the previous graph gave up
        # its holder. Its first tool has no client of its own.
        assert generated["sandbox"]["sandbox_id"] in env.provider._warm_pool
        generated = await invoke(search_tool, sandbox_state=generated["sandbox"])
    output_tool = producer if producer_kind == "sandbox-tool" else search_tool
    message = next(m for m in generated["messages"] if isinstance(m, ToolMessage) and m.name == output_tool.name)
    assert TOOL_OUTPUT_BLOB_KEY not in message.additional_kwargs
    preview = message.content
    path = re.search(r"saved to (/mnt/user-data/outputs/\S+)", preview).group(1)
    provider = sandbox_provider.get_initialized_sandbox_provider() if cold else env.provider
    assert generated["sandbox"]["sandbox_id"] in provider._warm_pool
    for saved in (generated["sandbox"], None):
        read = await invoke(read_file_tool, sandbox_state=saved, path=path)
        assert next(m.content for m in read["messages"] if isinstance(m, ToolMessage)) == payload
        assert generated["sandbox"]["sandbox_id"] in provider._warm_pool
    assert [sandbox_id for _, sandbox_id, _ in env.backend.created] == [generated["sandbox"]["sandbox_id"]]
    if cold and use_async:
        assert registered == [(provider, caller)]
        assert not provider._signal_handlers_deferred
    assert not (Path(generated["thread_data"]["outputs_path"]) / ".tool-results").exists()


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("ending", ["model-error", "stream-close"])
@pytest.mark.parametrize("context_type,local", [(None, False), (dict, False), (UserDict, False), (dict, True), (UserDict, True)])
async def test_graph_releases_after_terminal_model_or_stream_exit(lazy_aio_env, monkeypatch, use_async, ending, context_type, local):
    provider = _install_local_provider(monkeypatch) if local else lazy_aio_env.provider
    clients = []

    def sandbox_id(runtime: ToolRuntime) -> str:
        client = ensure_sandbox_initialized(runtime)
        clients.append(client)
        return client.id

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            if ending == "model-error" and isinstance(messages[-1], ToolMessage):
                assert provider.get(clients[0].id) is clients[0]
                raise RuntimeError("model failed after tool")
            return super()._generate(messages, *args, **kwargs)

    model = Model(responses=[AIMessage(content="", tool_calls=[{"name": "sandbox_id", "args": {}, "id": "acquire"}]), AIMessage(content="done")])
    graph = create_agent(model, tools=[StructuredTool.from_function(sandbox_id, description="Read the sandbox ID.")], middleware=[SandboxMiddleware()])
    state = {"messages": [HumanMessage(content="Use the sandbox.")]}
    config = {"configurable": {"thread_id": "terminal-graph"}}
    context = context_type(thread_id="terminal-graph") if context_type else None
    if ending == "model-error":
        with pytest.raises(RuntimeError, match="model failed after tool"):
            if use_async:
                await graph.ainvoke(state, config, context=context)
            else:
                graph.invoke(state, config, context=context)
    elif use_async:
        stream = graph.astream(state, config, context=context, stream_mode="updates")
        try:
            async for update in stream:
                if "tools" in update:
                    assert provider.get(clients[0].id) is clients[0]
                    break
        finally:
            await stream.aclose()
    else:
        stream = graph.stream(state, config, context=context, stream_mode="updates")
        try:
            for update in stream:
                if "tools" in update:
                    assert provider.get(clients[0].id) is clients[0]
                    break
        finally:
            stream.close()
    assert len(clients) == 1
    if not local:
        assert clients[0].id in provider._warm_pool
    if context is not None:
        owner = sandbox_lease_owner(context)
        assert owner and get_sandbox_lease_manager(provider).binding_for(owner) is None
        if local:
            manager = get_sandbox_lease_manager(provider)
            assert not manager._bindings_by_owner
            retry = _agent_calling_tool(StructuredTool.from_function(sandbox_id, description="Read the sandbox ID."))
            await retry.ainvoke(state, config=config, context=context)
            assert len(clients) == 2
            assert not manager._bindings_by_owner


def test_nested_ownerless_graph_releases_its_own_client(lazy_aio_env):
    provider = lazy_aio_env.provider

    def identify(runtime: ToolRuntime) -> str:
        return ensure_sandbox_initialized(runtime).id

    child = _agent_calling_tool(StructuredTool.from_function(identify, description="Read the sandbox ID."))
    state = {"messages": [HumanMessage(content="Use the sandbox.")]}

    def delegate(runtime: ToolRuntime) -> str:
        parent = ensure_sandbox_initialized(runtime)
        result = child.invoke(state, config={"configurable": {"thread_id": "nested-child"}})
        child_id = result["sandbox"]["sandbox_id"]
        assert child_id != parent.id
        assert child_id in provider._warm_pool
        assert provider.get(parent.id) is parent
        return parent.id

    graph = _agent_calling_tool(StructuredTool.from_function(delegate, description="Run a nested graph."))
    result = graph.invoke(state, config={"configurable": {"thread_id": "nested-parent"}})
    assert result["sandbox"]["sandbox_id"] in provider._warm_pool


def test_userdict_context_holds_one_aio_client_across_tool_calls(lazy_aio_env):
    provider = lazy_aio_env.provider
    manager = get_sandbox_lease_manager(provider)
    context = UserDict({"thread_id": "mapping-thread"})
    clients = []

    def sandbox_id(runtime: ToolRuntime[UserDict]) -> str:
        client = ensure_sandbox_initialized(runtime)
        owner = sandbox_lease_owner(runtime.context)
        assert owner is not None and manager.binding_for(owner) == client.id
        clients.append(client)
        return client.id

    tool = StructuredTool.from_function(sandbox_id, description="Get the sandbox ID.")
    graph = _agent_calling_tool(tool, num_calls=2)
    graph.invoke({"messages": [HumanMessage(content="Check the sandbox twice.")]}, context=context)
    first, second = clients
    assert first is second
    assert manager.binding_for(sandbox_lease_owner(context)) is None
    assert first.id in provider._warm_pool


@pytest.mark.anyio
async def test_overlapping_ownerless_graphs_keep_the_shared_client_until_the_last_tool_finishes(lazy_aio_env):
    provider = lazy_aio_env.provider
    entered, finish = asyncio.Event(), asyncio.Event()
    clients = []

    async def use_sandbox(wait: bool, runtime: ToolRuntime) -> str:
        client = await ensure_sandbox_initialized_async(runtime)
        clients.append(client)
        if wait:
            entered.set()
            await finish.wait()
        return client.id

    tool = StructuredTool.from_function(coroutine=use_sandbox, description="Use the sandbox.")
    state = {"messages": [HumanMessage(content="Get the sandbox ID.")]}
    config = {"configurable": {"thread_id": "shared-thread"}}
    first = asyncio.create_task(_agent_calling_tool(tool, wait=True).ainvoke(state, config=config))
    try:
        await asyncio.wait_for(entered.wait(), timeout=10)
        await _agent_calling_tool(tool, wait=False).ainvoke(state, config=config)
        first_client, second_client = clients
        assert second_client is first_client
        assert provider.get(first_client.id) is first_client
        assert first_client.id not in provider._warm_pool
    finally:
        finish.set()
        await asyncio.wait_for(first, timeout=10)
    assert first_client.id in provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("worker", ["sync-tool", "custom-ainvoke", "offload", "executor", "late-acquire", "native-async", "persist", "offload-write", "nested-offload", "worker-first", "local-write", "graph"])
async def test_ownerless_tool_cancellation_drains_admitted_workers(lazy_aio_env, monkeypatch, worker):

    from deerflow.agents.middlewares.tool_output_budget_middleware import ToolOutputBudgetMiddleware
    from deerflow.config.tool_output_config import ToolOutputConfig
    from deerflow.sandbox.sandbox import current_sandbox_command_call

    provider = lazy_aio_env.provider
    monkeypatch.setitem(provider._config, "thread_data_mounts", False)
    middleware = SandboxMiddleware()
    budget = ToolOutputBudgetMiddleware(ToolOutputConfig(externalize_min_chars=50))
    context = None
    if worker == "local-write":
        provider = _install_local_provider(monkeypatch)
        context = {"thread_id": "ownerless-tool", "user_id": "alice"}

        def first(runtime: ToolRuntime) -> str:
            return ensure_sandbox_initialized(runtime).id

        graph = _agent_calling_tool(StructuredTool.from_function(first, description="Get a sandbox."))
        await graph.ainvoke({"messages": [HumanMessage(content="Use the sandbox.")]}, context=context)
        assert not get_sandbox_lease_manager(provider)._bindings_by_owner
    runtime = _tool_runtime({}, context)
    runtime.config["configurable"]["thread_id"] = "ownerless-tool"
    request = SimpleNamespace(runtime=runtime, tool_call={"name": "run", "id": "call"})
    started, finish = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    pool = None
    if worker == "offload-write":
        # Saturate the default executor with the command being cancelled.
        # Its abort must have an independent way to run.
        pool = ThreadPoolExecutor(max_workers=1)
        original = loop.run_in_executor
        monkeypatch.setattr(loop, "run_in_executor", lambda executor, func, *args: original(executor or pool, func, *args))
    submit = loop.run_in_executor
    late_rejection, signalled = asyncio.Event(), asyncio.Event()
    clients, aborted = [], []
    call_ids = []

    def block():
        loop.call_soon_threadsafe(started.set)
        assert finish.wait(timeout=10)

    def abort(call_id):
        aborted.append(call_id)
        loop.call_soon_threadsafe(signalled.set)

    def run(runtime: ToolRuntime) -> str:
        if worker == "late-acquire":
            block()
            with pytest.raises(SandboxRuntimeError, match="already finished"):
                ensure_sandbox_initialized(runtime)
            loop.call_soon_threadsafe(late_rejection.set)
            return "done"
        client = ensure_sandbox_initialized(runtime)
        clients.append(client)
        monkeypatch.setattr(client, "abort_running_commands", abort)
        call_ids.append(current_sandbox_command_call())
        block()
        return "done"

    class DelegatingTool(StructuredTool):
        async def ainvoke(self, input, config=None, **kwargs):
            return await super().ainvoke(input, config, **kwargs)

    tool_type = DelegatingTool if worker == "custom-ainvoke" else StructuredTool
    tool = tool_type.from_function(run, description="Hold the client while the worker runs.")

    async def handler(_request):
        if worker == "worker-first":
            import queue

            ready = asyncio.Event()
            handoff = queue.Queue()

            def write():
                loop.call_soon_threadsafe(ready.set)
                handoff.get(timeout=10).write_file("/tmp/report", "content")

            writer = loop.run_in_executor(None, write)
            await asyncio.wait_for(ready.wait(), 5)
            client = await ensure_sandbox_initialized_async(runtime)
            clients.append(client)
            monkeypatch.setattr(client, "write_file", lambda *args: block())
            monkeypatch.setattr(client, "abort_running_commands", abort)
            call_ids.append(current_sandbox_command_call())
            handoff.put(client)
            return await writer
        if worker in ("persist", "native-async", "offload-write", "nested-offload", "local-write"):
            if worker == "nested-offload":
                from langchain_core.runnables import RunnableLambda

                client = await RunnableLambda(ensure_sandbox_initialized_async).ainvoke(runtime)
            else:
                client = await ensure_sandbox_initialized_async(runtime)
            clients.append(client)
            if worker == "native-async":
                started.set()
                await asyncio.Event().wait()
            monkeypatch.setattr(client, "execute_command", lambda *args: "OK")
            monkeypatch.setattr(client, "write_file", lambda *args: block())
            if worker in ("offload-write", "nested-offload", "local-write"):
                monkeypatch.setattr(client, "abort_running_commands", abort)
                call_ids.append(current_sandbox_command_call())
                await asyncio.to_thread(client.write_file, "/tmp/report", "content")
            return ToolMessage("x" * 500, name="run", tool_call_id="call")
        if worker == "executor":
            return await loop.run_in_executor(None, run, runtime)
        if worker in ("offload", "late-acquire"):
            return await asyncio.to_thread(run, runtime)
        return await tool.ainvoke({"runtime": runtime})

    async def overlap():
        # A second tool can still own the event loop observer during cleanup.
        from deerflow.sandbox.tool_lease import sandbox_tool_lease_scope_async

        async with sandbox_tool_lease_scope_async(_tool_runtime({}, None)):
            await asyncio.Event().wait()

    other = asyncio.create_task(overlap())
    if worker == "graph":
        graph = _agent_calling_tool(tool, runtime_middlewares=[budget, middleware])
        call = asyncio.create_task(graph.ainvoke({"messages": [HumanMessage(content="Use the sandbox.")]}, config=runtime.config))
    else:
        call = asyncio.create_task(budget.awrap_tool_call(request, lambda req: middleware.awrap_tool_call(req, handler)))
    try:
        await asyncio.wait_for(started.wait(), timeout=10)
        call.cancel()
        await asyncio.sleep(0)
        call.cancel()
        if call_ids:
            await asyncio.wait_for(signalled.wait(), timeout=5)
        if worker not in ("native-async", "late-acquire"):
            assert not call.done()
            assert provider.get(clients[0].id) is clients[0]
            if worker == "local-write":
                assert get_sandbox_lease_manager(provider)._bindings_by_owner
        if worker == "late-acquire":
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(call), 3)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(call, timeout=10)
        if worker == "late-acquire":
            await asyncio.wait_for(late_rejection.wait(), timeout=10)
            assert not lazy_aio_env.backend.created
        elif worker == "local-write":
            assert not get_sandbox_lease_manager(provider)._bindings_by_owner
        else:
            assert clients[0].id in provider._warm_pool
        other.cancel()
        await asyncio.gather(other, return_exceptions=True)
        assert loop.run_in_executor == submit
        if call_ids:
            assert call_ids[0] is not None and aborted == call_ids
    finally:
        finish.set()
        call.cancel()
        other.cancel()
        await asyncio.gather(call, other, return_exceptions=True)
        if pool is not None:
            pool.shutdown(wait=False)


@pytest.mark.anyio
@pytest.mark.parametrize("context", [None, {"thread_id": "producer"}], ids=["ownerless", "run-owned"])
async def test_output_uses_producing_client_and_never_releases_a_same_id_replacement(lazy_aio_env, monkeypatch, context):
    from deerflow.agents.middlewares.tool_output_budget_middleware import ToolOutputBudgetMiddleware
    from deerflow.config.tool_output_config import ToolOutputConfig

    provider = lazy_aio_env.provider
    monkeypatch.setitem(provider._config, "thread_data_mounts", False)
    runtime = _tool_runtime({}, context)
    runtime.config["configurable"]["thread_id"] = "producer"
    request = SimpleNamespace(runtime=runtime, tool_call={"name": "run", "id": "call"})
    middleware = SandboxMiddleware()
    budget = ToolOutputBudgetMiddleware(ToolOutputConfig(externalize_min_chars=50))
    if context is not None:
        await middleware.abefore_agent(runtime.state, Runtime(context=context))
    writes = []
    replacement = Mock()

    async def handler(_request):
        original = await ensure_sandbox_initialized_async(runtime)
        monkeypatch.setattr(original, "execute_command", lambda *args: "OK")
        monkeypatch.setattr(original, "write_file", lambda path, content: writes.append((path, content)))
        replacement.id = original.id
        monkeypatch.setitem(provider._sandboxes, original.id, replacement)
        return ToolMessage("x" * 500, name="run", tool_call_id="call")

    await budget.awrap_tool_call(request, lambda req: middleware.awrap_tool_call(req, handler))
    await middleware.aafter_agent(runtime.state, Runtime(context=context))
    assert [content for _, content in writes] == ["x" * 500]
    assert provider.get(replacement.id) is replacement
    replacement.write_file.assert_not_called()
    replacement.release_command_scope.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("with_context", [False, True], ids=["ownerless", "run-owned"])
async def test_remote_image_reaches_the_model_after_view_image(lazy_aio_env, monkeypatch, use_async, with_context):
    from deerflow.agents.middlewares.thread_data_middleware import ThreadDataMiddleware
    from deerflow.agents.middlewares.view_image_middleware import ViewImageMiddleware
    from deerflow.config.blob_storage_config import BlobStorageConfig
    from deerflow.tools.builtins.view_image_tool import view_image_tool

    env = lazy_aio_env
    monkeypatch.setitem(env.provider._config, "thread_data_mounts", False)
    monkeypatch.setattr("deerflow.storage.manager.get_blob_storage_config", lambda: BlobStorageConfig(enabled=False))
    downloads = _record_remote_files(monkeypatch)
    path = "/mnt/user-data/outputs/chart.png"
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    model_inputs = []

    def draw(runtime: ToolRuntime) -> str:
        ensure_sandbox_initialized(runtime).update_file(path, png)
        return path

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            model_inputs.append(messages)
            return super()._generate(messages, *args, **kwargs)

    model = Model(
        responses=[
            AIMessage(content="", tool_calls=[{"name": "draw", "args": {}, "id": "draw-chart"}]),
            AIMessage(content="", tool_calls=[{"name": "view_image", "args": {"image_path": path}, "id": "view-chart"}]),
            AIMessage(content="done"),
        ]
    )
    graph = create_agent(
        model,
        tools=[StructuredTool.from_function(draw, description="Draw a chart."), view_image_tool],
        middleware=[ThreadDataMiddleware(base_dir=str(env.paths.base_dir)), SandboxMiddleware(lazy_init=True), ViewImageMiddleware()],
    )
    state = {"messages": [HumanMessage(content="Inspect the chart.")]}
    config = {"configurable": {"thread_id": "chart-thread"}}
    context = {"thread_id": "chart-thread"} if with_context else None
    result = await graph.ainvoke(state, config=config, context=context) if use_async else graph.invoke(state, config=config, context=context)

    viewed = next(m for m in result["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "view-chart")
    assert viewed.status == "success", viewed.content
    assert downloads == [path, path]
    metadata = result["viewed_images"][path]
    assert metadata["size"] == len(png) == 70 and "blob_ref" not in metadata
    assert not Path(metadata["actual_path"]).exists()
    blocks = model_inputs[-1][-1].content
    assert [b["image_url"]["url"] for b in blocks if b["type"] == "image_url"] == ["data:image/png;base64," + base64.b64encode(png).decode("ascii")]


@pytest.mark.anyio
async def test_ownerless_graph_cancels_a_queued_executor_submission(lazy_aio_env, monkeypatch):
    loop = asyncio.get_running_loop()
    submit = loop.run_in_executor
    queued = asyncio.Event()
    unblock_pool = threading.Event()
    called = threading.Event()
    route_tool = ContextVar("test_route_tool", default=False)

    class QueueTool(AgentMiddleware):
        async def awrap_tool_call(self, request, handler):
            token = route_tool.set(True)
            try:
                return await handler(request)
            finally:
                route_tool.reset(token)

    def use(runtime: ToolRuntime) -> str:
        called.set()
        return ensure_sandbox_initialized(runtime).id

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(unblock_pool.wait, 20)

        def route_submission(executor, func, *args):
            if route_tool.get() and executor is None:
                queued.set()
                executor = pool
            return submit(executor, func, *args)

        monkeypatch.setattr(loop, "run_in_executor", route_submission)
        tool = StructuredTool.from_function(use, description="Acquire the sandbox.")
        graph = _agent_calling_tool(tool, runtime_middlewares=[SandboxMiddleware(), QueueTool()])
        task = asyncio.create_task(graph.ainvoke({"messages": [HumanMessage(content="Use the tool.")]}, config={"configurable": {"thread_id": "queued"}}))
        try:
            await asyncio.wait_for(queued.wait(), 10)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(task), 10)
            assert loop.run_in_executor is route_submission
        finally:
            unblock_pool.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    assert not called.is_set()
    assert not lazy_aio_env.backend.created


@pytest.mark.anyio
@pytest.mark.parametrize("prepare_sandbox", [False, True])
async def test_cancellation_before_executor_dispatch_does_not_run_the_tool(lazy_aio_env, prepare_sandbox):
    entered, proceed, exited = asyncio.Event(), asyncio.Event(), asyncio.Event()
    called = Mock()
    requested_tools = []

    class Gate(AgentMiddleware):
        async def awrap_tool_call(self, request, handler):
            requested_tools.append(request.tool)
            if prepare_sandbox:
                await ensure_sandbox_initialized_async(request.runtime)
            entered.set()
            try:
                await proceed.wait()
            finally:
                exited.set()
            return await handler(request)

    def sync_tool() -> str:
        called()
        return "executed"

    tool = StructuredTool.from_function(sync_tool, description="Execute after approval.")
    graph = _agent_calling_tool(tool, runtime_middlewares=[SandboxMiddleware(), Gate()])
    run = asyncio.create_task(graph.ainvoke({"messages": [HumanMessage(content="Use the tool.")]}, config={"configurable": {"thread_id": "preparation"}}))
    try:
        await asyncio.wait_for(entered.wait(), timeout=10)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(run), timeout=10)
        assert exited.is_set()
        assert requested_tools[0] is tool
        called.assert_not_called()
        assert bool(lazy_aio_env.provider._warm_pool) == prepare_sandbox
    finally:
        proceed.set()
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
async def test_graph_keeps_its_client_between_tools_under_replica_pressure(lazy_aio_env, monkeypatch, use_async):
    env = lazy_aio_env

    monkeypatch.setitem(env.provider._config, "capacity_wait_timeout", 0.05)
    monkeypatch.setitem(env.provider._config, "replicas", 1)
    clients = []

    def use(runtime: ToolRuntime) -> str:
        clients.append(ensure_sandbox_initialized(runtime))
        return "ready"

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            if len(clients) == 1:
                # During model inference no tool is running. A second
                # conversation requests space before the first tool's file
                # can be used by a subsequent call.
                with pytest.raises(SandboxCapacityExceededError):
                    env.provider.acquire("competing-thread")
            return super()._generate(messages, *args, **kwargs)

    calls = [AIMessage(content="", tool_calls=[{"name": "use", "args": {}, "id": str(i)}]) for i in range(2)]
    model = Model(responses=[*calls, AIMessage(content="done")])
    graph = create_agent(model, tools=[StructuredTool.from_function(use, description="Use the sandbox.")], middleware=[SandboxMiddleware(lazy_init=True)])
    state = {"messages": [HumanMessage(content="Use the same sandbox twice.")]}
    config = {"configurable": {"thread_id": "first"}}
    if use_async:
        await graph.ainvoke(state, config=config)
    else:
        await asyncio.to_thread(graph.invoke, state, config=config)
    original, reused = clients
    assert reused is original
    assert original.id in env.provider._warm_pool
    await env.provider.acquire_async("third-thread")
    assert original.id not in env.backend.running


@pytest.mark.anyio
async def test_failed_storage_check_leaves_sibling_tool_client_active(lazy_aio_env, monkeypatch):
    from deerflow.sandbox import tools

    provider = lazy_aio_env.provider
    admitted, rejected = asyncio.Event(), asyncio.Event()
    clients = []
    validate = tools._validate_chat_tool_client_async

    async def validate_one(*args, **kwargs):
        if admitted.is_set():
            raise SandboxRuntimeError("storage unavailable")
        await validate(*args, **kwargs)

    monkeypatch.setattr(tools, "_validate_chat_tool_client_async", validate_one)

    async def use(runtime: ToolRuntime, first: bool) -> str:
        if first:
            client = await ensure_sandbox_initialized_async(runtime)
            clients.append(client)
            admitted.set()
            await asyncio.wait_for(rejected.wait(), 5)
            assert provider.get(client.id) is client
            return "done"
        await asyncio.wait_for(admitted.wait(), 5)
        try:
            with pytest.raises(SandboxRuntimeError, match="storage unavailable"):
                await ensure_sandbox_initialized_async(runtime)
        finally:
            rejected.set()
        return "denied"

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    calls = [{"name": "use", "args": {"first": flag}, "id": str(flag)} for flag in (True, False)]
    model = Model(responses=[AIMessage(content="", tool_calls=calls), AIMessage(content="done")])
    tool = StructuredTool.from_function(coroutine=use, description="Read the sandbox.")
    graph = create_agent(model, tools=[tool], middleware=[SandboxMiddleware()])
    await graph.ainvoke({"messages": [HumanMessage(content="Use the sandbox twice.")]}, config={"configurable": {"thread_id": "siblings"}})
    assert clients[0].id in provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("managed", [False, True], ids=["direct", "caller-owned"])
@pytest.mark.parametrize("local", [False, True])
async def test_model_error_after_eager_acquisition_respects_the_outer_owner(lazy_aio_env, monkeypatch, use_async, managed, local):
    from deerflow.sandbox.lease import ensure_sandbox_lease_owner

    context = {"thread_id": "eager"}
    provider = _install_local_provider(monkeypatch) if local else lazy_aio_env.provider
    manager = get_sandbox_lease_manager(provider)
    caller = ensure_sandbox_lease_owner(context) if managed else None
    owners = []

    class Model(FakeMessagesListChatModel):
        def _generate(self, messages, *args, **kwargs):
            owner = sandbox_lease_owner(context)
            assert owner is not None and manager.binding_for(owner) == context["sandbox_id"]
            owners.append(owner)
            raise RuntimeError("no model response")

    graph = create_agent(Model(responses=[]), middleware=[SandboxMiddleware(lazy_init=False)])
    state = {"messages": [HumanMessage(content="Use the sandbox.")]}
    config = {"configurable": {"thread_id": "eager"}}
    with pytest.raises(RuntimeError, match="no model response"):
        if use_async:
            await graph.ainvoke(state, config=config, context=context)
        else:
            await asyncio.to_thread(graph.invoke, state, config=config, context=context)
    (owner,) = owners
    if managed:
        assert caller == owner == sandbox_lease_owner(context)
        assert manager.binding_for(caller) == context["sandbox_id"]
        await manager.release_async(caller)
    else:
        assert sandbox_lease_owner(context) == owner
    assert manager.binding_for(owner) is None
    if not local:
        assert context["sandbox_id"] in provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("sibling", [False, True], ids=["same-tool", "parallel-tool"])
async def test_recovery_only_surrenders_the_reacquiring_tools_hold(lazy_aio_env, monkeypatch, sibling):
    provider = lazy_aio_env.provider
    manager = get_sandbox_lease_manager(provider)
    admitted, attempted = asyncio.Event(), asyncio.Event()
    clients, reservations = [], []
    acquire = provider.acquire_async

    async def try_recovery(runtime):
        original = clients[0]

        async def recover(thread_id, *, user_id):
            # Model the provider's recovery admission after a client is
            # sealed. AIO must reserve idle teardown before retiring it.
            with manager.reserve_idle_teardown(original.id) as reserved:
                reservations.append(reserved)
            if not reserved:
                raise SandboxRuntimeError("still in use")
            patch.undo()
            return await acquire(thread_id, user_id=user_id)

        with monkeypatch.context() as patch:
            patch.setattr(provider, "get", lambda sandbox_id: None)
            patch.setattr(provider, "get_scoped", lambda *args, **kwargs: None)
            patch.setattr(provider, "acquire_async", recover)
            with pytest.raises(SandboxRuntimeError, match="still in use") if sibling and not reservations else nullcontext():
                await ensure_sandbox_initialized_async(runtime)

    async def use(runtime: ToolRuntime, first: bool) -> str:
        if first:
            clients.append(await ensure_sandbox_initialized_async(runtime))
            admitted.set()
            if sibling:
                await asyncio.wait_for(attempted.wait(), 5)
            await try_recovery(runtime)
        else:
            await asyncio.wait_for(admitted.wait(), 5)
            try:
                await try_recovery(runtime)
            finally:
                attempted.set()
        return "done"

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    calls = [{"name": "use", "args": {"first": flag}, "id": str(flag)} for flag in ((True, False) if sibling else (True,))]
    model = Model(responses=[AIMessage(content="", tool_calls=calls), AIMessage(content="done")])
    graph = create_agent(model, tools=[StructuredTool.from_function(coroutine=use, description="Use a client.")], middleware=[SandboxMiddleware()])
    await graph.ainvoke({"messages": [HumanMessage(content="Recover the sandbox.")]}, config={"configurable": {"thread_id": "recover"}})
    assert reservations == ([False, True] if sibling else [True])


@pytest.mark.anyio
async def test_direct_graph_context_reuse_after_a_completed_run(lazy_aio_env):
    provider = lazy_aio_env.provider
    context = {"thread_id": "repeated"}
    clients = []

    def use(runtime: ToolRuntime) -> str:
        clients.append(ensure_sandbox_initialized(runtime))
        if len(clients) > 1:
            raise RuntimeError("second invocation")
        return "ok"

    tool = StructuredTool.from_function(use, description="Read a file.")
    for i in range(2):
        with pytest.raises(RuntimeError, match="second invocation") if i else nullcontext():
            await _agent_calling_tool(tool).ainvoke({"messages": [HumanMessage(content="Read.")]}, context=context)
        owner = sandbox_lease_owner(context)
        assert owner and get_sandbox_lease_manager(provider).binding_for(owner) is None
        assert clients[-1].id in provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("inline", [True, False])
@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize("saturated", [False, True])
async def test_offloaded_terminal_callback_does_not_hold_the_tool_lease(lazy_aio_env, monkeypatch, inline, failed, saturated):
    from langchain_core.callbacks import AsyncCallbackHandler
    from langchain_core.tools import BaseTool

    loop = asyncio.get_running_loop()
    pool = None
    if saturated:
        pool = ThreadPoolExecutor(max_workers=1)
        original = loop.run_in_executor
        monkeypatch.setattr(loop, "run_in_executor", lambda executor, func, *args: original(executor or pool, func, *args))
    entered, finish = asyncio.Event(), threading.Event()
    clients = []

    class Read(BaseTool):
        name: str = "read"
        description: str = "Use the sandbox."

        def _run(self, runtime: ToolRuntime) -> str:
            clients.append(ensure_sandbox_initialized(runtime))
            if failed:
                raise RuntimeError("report failed")
            return "done"

    class Callback(AsyncCallbackHandler):
        run_inline = inline

        async def on_tool_end(self, output, **kwargs):
            if not failed:
                await self.offload()

        async def on_tool_error(self, error, **kwargs):
            if failed:
                await self.offload()

        async def offload(self):
            def telemetry():
                loop.call_soon_threadsafe(entered.set)
                finish.wait(10)

            await asyncio.to_thread(telemetry)

    graph = _agent_calling_tool(Read())
    config = {"configurable": {"thread_id": "telemetry"}, "callbacks": [Callback()]}
    run = asyncio.create_task(graph.ainvoke({"messages": [HumanMessage(content="Read.")]}, config=config))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(run), 2)
        assert clients[0].id in lazy_aio_env.provider._warm_pool
    finally:
        finish.set()
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        if pool is not None:
            pool.shutdown(wait=False)


@pytest.mark.anyio
@pytest.mark.parametrize("phase", ["initializing", "writing"])
async def test_isolated_skill_tool_drains_before_graph_exit(lazy_aio_env, monkeypatch, phase):
    from deerflow.sandbox.skill_view import DeferredSkillView

    provider = lazy_aio_env.provider
    loop = asyncio.get_running_loop()
    entered, finish = asyncio.Event(), threading.Event()
    context = {"thread_id": "isolated-work", "user_id": "alice"}
    clients = []
    sync = DeferredSkillView.sync

    def hold(client):
        clients.append(client)
        loop.call_soon_threadsafe(entered.set)
        assert finish.wait(10)

    def publishing(view, provider, sandbox):
        sync(view, provider, sandbox)
        if phase == "initializing":
            hold(sandbox)

    def use(runtime: ToolRuntime) -> str:
        client = ensure_sandbox_initialized(runtime)
        if phase == "writing":
            hold(client)
        return client.id

    monkeypatch.setattr(DeferredSkillView, "sync", publishing)
    middleware = SandboxMiddleware(lazy_init=True, available_skills={"public-allowed"}, isolate_skill_files=True)
    graph = _agent_calling_tool(StructuredTool.from_function(use, description="Read a file."), runtime_middlewares=[middleware])
    run = asyncio.create_task(graph.ainvoke({"messages": [HumanMessage(content="Read.")]}, context=context))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        run.cancel()
        done, _ = await asyncio.wait([run], timeout=0.15)
        assert not done
        assert provider.get(clients[0].id) is clients[0]
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(run, 5)
        assert clients[0].id in provider._warm_pool
    finally:
        finish.set()
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)


def test_non_instance_provider_keeps_its_lookup_failure_rollback(lazy_aio_env, monkeypatch):
    from deerflow.sandbox.exceptions import SandboxNotFoundError

    provider = lazy_aio_env.provider
    monkeypatch.setattr(provider, "requires_instance_bound_leases", False)
    manager = get_sandbox_lease_manager(provider)
    context = {"thread_id": "unavailable"}
    owners = []

    def miss(owner_id, sandbox_id):
        assert manager.binding_for(owner_id) == sandbox_id
        owners.append(owner_id)
        return None

    def use(runtime: ToolRuntime) -> str:
        return ensure_sandbox_initialized(runtime).id

    monkeypatch.setattr(manager, "get_bound_client", miss)
    graph = _agent_calling_tool(StructuredTool.from_function(use, description="Use the sandbox."))
    with pytest.raises(SandboxNotFoundError):
        graph.invoke({"messages": [HumanMessage(content="Read.")]}, context=context)
    (owner,) = owners
    assert manager.binding_for(owner) is None


@pytest.mark.anyio
@pytest.mark.parametrize("resume", [False, True])
async def test_concurrent_direct_graphs_cannot_share_a_mutable_context(lazy_aio_env, resume):
    from langgraph.checkpoint.memory import InMemorySaver

    provider = lazy_aio_env.provider
    context = {"thread_id": "shared-context"}
    started, finish = asyncio.Event(), asyncio.Event()
    clients = []

    async def use(runtime: ToolRuntime) -> str:
        clients.append(await ensure_sandbox_initialized_async(runtime))
        started.set()
        await asyncio.wait_for(finish.wait(), 10)
        return clients[-1].id

    tool = StructuredTool.from_function(coroutine=use, description="Keep the sandbox active.")
    state = {"messages": [HumanMessage(content="Hold.")]}
    other = _agent_calling_tool(tool)
    config = {"configurable": {"thread_id": context["thread_id"]}}
    if resume:
        other.checkpointer = InMemorySaver()
        other.interrupt_before_nodes = ["tools"]
        await other.ainvoke(state, config=config, context=context)
        assert (await other.aget_state(config)).next == ("tools",)
        other.interrupt_before_nodes = None
    active = asyncio.create_task(_agent_calling_tool(tool).ainvoke(state, context=context))
    try:
        await asyncio.wait_for(started.wait(), 5)
        from deerflow.sandbox.skill_view import SHARED_THREAD_SKILL_VIEW_KEY

        context[SHARED_THREAD_SKILL_VIEW_KEY] = ("public-allowed",)
        with pytest.raises(SandboxRuntimeError, match="own mutable context"):
            await asyncio.wait_for(other.ainvoke(None if resume else state, config=config, context=context), 2)
        assert context[SHARED_THREAD_SKILL_VIEW_KEY] == ("public-allowed",)
        assert provider.get(clients[0].id) is clients[0]
    finally:
        finish.set()
        await active
    assert clients[0].id in provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("admission", ["gather", "wait-for", "create-task", "shield", "nested-acquire", "nested-write", "override", "middleware"])
async def test_client_from_child_task_stays_held_through_the_parent_tools_write(lazy_aio_env, monkeypatch, admission):
    provider = lazy_aio_env.provider
    loop = asyncio.get_running_loop()
    entered, signalled = asyncio.Event(), asyncio.Event()
    finish = threading.Event()
    clients = []

    def write(*args):
        loop.call_soon_threadsafe(entered.set)
        assert finish.wait(10)

    async def use(runtime: ToolRuntime) -> str:
        from langchain_core.runnables import RunnableLambda

        acquire = RunnableLambda(ensure_sandbox_initialized_async).ainvoke(runtime) if admission in ("nested-acquire", "override", "middleware") else ensure_sandbox_initialized_async(runtime)
        if admission == "gather":
            (client,) = await asyncio.gather(acquire)
        elif admission == "wait-for":
            client = await asyncio.wait_for(acquire, timeout=5)
        elif admission == "create-task":
            client = await asyncio.create_task(acquire)
        elif admission == "shield":
            client = await asyncio.shield(acquire)
        else:
            client = await acquire
        clients.append(client)
        monkeypatch.setattr(client, "abort_running_commands", lambda call: loop.call_soon_threadsafe(signalled.set))
        monkeypatch.setattr(client, "write_file", write)

        async def save(sandbox):
            await asyncio.to_thread(sandbox.write_file, "/tmp/result", "complete")

        if admission == "nested-write":
            await RunnableLambda(save).ainvoke(client)
        else:
            await save(client)
        return client.id

    class DirectTool(StructuredTool):
        async def ainvoke(self, input, config=None, **kwargs):
            return ToolMessage(content=await use(input["args"]["runtime"]), tool_call_id=input["id"])

    class WriteBeforeTool(AgentMiddleware):
        async def awrap_tool_call(self, request, handler):
            await use(request.runtime)
            return await handler(request)

    tool = DirectTool if admission == "override" else StructuredTool
    middleware = [SandboxMiddleware(), WriteBeforeTool()] if admission == "middleware" else None
    graph = _agent_calling_tool(tool.from_function(coroutine=use, description="Write a report."), runtime_middlewares=middleware)
    run = asyncio.create_task(graph.ainvoke({"messages": [HumanMessage(content="Write.")]}, config={"configurable": {"thread_id": "child"}}))
    try:
        await asyncio.wait_for(entered.wait(), 5)
        run.cancel()
        await asyncio.wait_for(signalled.wait(), 2)
        assert not run.done()
        assert provider.get(clients[0].id) is clients[0]
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(run, 5)
        assert clients[0].id in provider._warm_pool
    finally:
        finish.set()
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("use_async", [False, True], ids=["sync", "async"])
async def test_resuming_before_tools_reestablishes_direct_graph_cleanup(lazy_aio_env, use_async):
    from langgraph.checkpoint.memory import InMemorySaver

    provider = lazy_aio_env.provider
    context = {"thread_id": "resumed"}
    config = {"configurable": {"thread_id": "resumed"}}
    clients = []

    def use(runtime: ToolRuntime) -> str:
        clients.append(ensure_sandbox_initialized(runtime))
        raise RuntimeError("resumed tool failed")

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    model = Model(responses=[AIMessage(content="", tool_calls=[{"name": "use", "args": {}, "id": "resume"}])])
    graph = create_agent(model, tools=[StructuredTool.from_function(use, description="Use the sandbox.")], middleware=[SandboxMiddleware()], checkpointer=InMemorySaver(), interrupt_before=["tools"])

    async def invoke(state):
        if use_async:
            return await graph.ainvoke(state, config=config, context=context)
        return await asyncio.to_thread(graph.invoke, state, config=config, context=context)

    await invoke({"messages": [HumanMessage(content="Resume later.")]})
    assert not clients
    assert (await graph.aget_state(config)).next == ("tools",)
    graph.interrupt_before_nodes = None
    with pytest.raises(RuntimeError, match="resumed tool failed"):
        await invoke(None)
    assert get_sandbox_lease_manager(provider).binding_for(sandbox_lease_owner(context)) is None
    assert clients[0].id in provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("isolated", [False, True])
async def test_shielded_admission_cannot_bind_after_graph_cleanup(lazy_aio_env, monkeypatch, isolated):
    provider = lazy_aio_env.provider
    manager = get_sandbox_lease_manager(provider)
    started, finish = asyncio.Event(), asyncio.Event()
    admissions, ids = [], []
    context = {"thread_id": "shielded-admission", "user_id": "alice"}
    acquire = provider.acquire_async

    async def delayed(*args, **kwargs):
        started.set()
        await finish.wait()
        result = await acquire(*args, **kwargs)
        ids.append(result)
        return result

    async def use(runtime: ToolRuntime) -> str:
        task = asyncio.create_task(ensure_sandbox_initialized_async(runtime))
        admissions.append(task)
        return (await asyncio.shield(task)).id

    monkeypatch.setattr(provider, "acquire_async", delayed)
    middleware = SandboxMiddleware(lazy_init=True, available_skills={"public-allowed"} if isolated else None, isolate_skill_files=isolated)
    graph = _agent_calling_tool(StructuredTool.from_function(coroutine=use, description="Open the sandbox."), runtime_middlewares=[middleware])
    run = asyncio.create_task(graph.ainvoke({"messages": [HumanMessage(content="Open.")]}, context=context))
    try:
        await asyncio.wait_for(started.wait(), 5)
        owner = sandbox_lease_owner(context)
        run.cancel()
        done, _ = await asyncio.wait([run], timeout=0.15)
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(run, 5)
        await asyncio.gather(*admissions, return_exceptions=True)
        assert manager.binding_for(owner) is None
        assert ids and ids[0] in provider._warm_pool
        assert not done
    finally:
        finish.set()
        run.cancel()
        await asyncio.gather(run, *admissions, return_exceptions=True)


@pytest.mark.anyio
@pytest.mark.parametrize("isolated", [False, True])
async def test_copied_resume_contexts_do_not_share_manager_ownership(lazy_aio_env, isolated):
    from langgraph.checkpoint.memory import InMemorySaver

    provider = lazy_aio_env.provider
    context = {"thread_id": "copied", "user_id": "alice"}
    config = {"configurable": {"thread_id": "copied"}}
    between_tools, finish = asyncio.Event(), asyncio.Event()
    owners, clients = [], []

    async def use(runtime: ToolRuntime) -> str:
        clients.append(await ensure_sandbox_initialized_async(runtime))
        owners.append(sandbox_lease_owner(runtime.context))
        return clients[-1].id

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        async def _agenerate(self, messages, *args, **kwargs):
            if isinstance(messages[-1], ToolMessage) and not between_tools.is_set():
                between_tools.set()
                await finish.wait()
            return self._generate(messages, *args, **kwargs)

    call = AIMessage(content="", tool_calls=[{"name": "use", "args": {}, "id": "use"}])
    model = Model(responses=[call, AIMessage(content="done"), AIMessage(content="done")])
    middleware = SandboxMiddleware(lazy_init=True, available_skills={"public-allowed"} if isolated else None, isolate_skill_files=isolated)
    tool = StructuredTool.from_function(coroutine=use, description="Open the sandbox.")
    graph = create_agent(model, tools=[tool], middleware=[middleware], checkpointer=InMemorySaver(), interrupt_before=["tools"])
    await graph.ainvoke({"messages": [HumanMessage(content="Open.")]}, config=config, context=context)
    snapshot = await graph.aget_state(config)
    assert snapshot.next == ("tools",)
    graph.interrupt_before_nodes = None
    active = asyncio.create_task(graph.ainvoke(None, config=snapshot.config, context=dict(context)))
    try:
        await asyncio.wait_for(between_tools.wait(), 5)
        await asyncio.wait_for(graph.ainvoke(None, config=snapshot.config, context=dict(context)), 5)
        assert clients[0] is clients[1]
        assert provider.get(clients[0].id) is clients[0]
        assert owners[0] != owners[1]
    finally:
        finish.set()
        await active
    assert clients[0].id in provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("isolated", [False, True])
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("local", [False, True])
async def test_standalone_tool_after_direct_graph_owns_a_new_lease(lazy_aio_env, monkeypatch, use_async, isolated, local):
    provider = _install_local_provider(monkeypatch) if local else lazy_aio_env.provider
    manager = get_sandbox_lease_manager(provider)
    middleware = SandboxMiddleware(lazy_init=True, available_skills={"public-allowed"} if isolated else None, isolate_skill_files=isolated)
    context = {"thread_id": "done", "user_id": "alice"}
    config = {"configurable": {"thread_id": "done"}}
    clients = []

    def use(runtime: ToolRuntime) -> str:
        clients.append(ensure_sandbox_initialized(runtime))
        return clients[-1].id

    tool = StructuredTool.from_function(use, description="Use the sandbox.")
    graph = _agent_calling_tool(tool, runtime_middlewares=[middleware])
    await graph.ainvoke({"messages": [HumanMessage(content="Read.")]}, config=config, context=context)
    owner = sandbox_lease_owner(context)
    assert owner and manager.binding_for(owner) is None
    runtime = _tool_runtime({}, context)
    runtime.config = config
    request = SimpleNamespace(runtime=runtime, tool_call={"name": "use", "id": "call"})

    def sync_handler(_request):
        return ToolMessage(use(runtime), name="use", tool_call_id="call")

    async def async_handler(_request):
        clients.append(await ensure_sandbox_initialized_async(runtime))
        return ToolMessage(clients[-1].id, name="use", tool_call_id="call")

    for invocation in (1, 2):
        if use_async:
            await middleware.awrap_tool_call(request, async_handler)
        else:
            await asyncio.to_thread(middleware.wrap_tool_call, request, sync_handler)
        assert len(clients) == invocation + 1
        assert sandbox_lease_owner(context) == owner
        assert manager.binding_for(owner) is None
        assert not manager._bindings_by_owner
        if not local:
            assert clients[-1].id in provider._warm_pool


@pytest.mark.anyio
@pytest.mark.parametrize("after_agent", [False, True])
async def test_tool_release_does_not_starve_same_thread_admission(lazy_aio_env, monkeypatch, after_agent):
    """The next admission may need the last worker while it holds the serializer."""
    from deerflow.sandbox.tool_lease import sandbox_tool_lease_scope_async

    loop = asyncio.get_running_loop()
    manager = get_sandbox_lease_manager(lazy_aio_env.provider)
    pool = ThreadPoolExecutor(max_workers=1)
    submit = loop.run_in_executor
    monkeypatch.setattr(loop, "run_in_executor", lambda executor, fn, *args: submit(executor or pool, fn, *args))
    admitted, finish, releasing = asyncio.Event(), asyncio.Event(), asyncio.Event()
    release = type(manager).release

    def observe(self, owner_id):
        if self is manager:
            loop.call_soon_threadsafe(releasing.set)
        release(self, owner_id)

    monkeypatch.setattr(type(manager), "release", observe)

    async def first_tool():
        if after_agent:
            context = UserDict({"thread_id": "shared-thread", "sandbox_lease_owner_id": "owner"})
            runtime = _tool_runtime({}, context)
            runtime.config["configurable"]["thread_id"] = "shared-thread"
            await ensure_sandbox_initialized_async(runtime)
            admitted.set()
            await finish.wait()
            await SandboxMiddleware(lazy_init=True).aafter_agent(runtime.state, runtime)
            return

        runtime = _tool_runtime({}, None)
        runtime.config["configurable"]["thread_id"] = "shared-thread"
        async with sandbox_tool_lease_scope_async(runtime):
            await ensure_sandbox_initialized_async(runtime)
            admitted.set()
            await finish.wait()

    first = asyncio.create_task(first_tool())
    try:
        await asyncio.wait_for(admitted.wait(), 5)
        with manager._metadata_lock:
            key = next(iter(manager._bindings_by_owner.values())).thread_key
        async with manager._serializer.hold_async(key):
            finish.set()
            await asyncio.wait_for(releasing.wait(), 5)
            # AIO acquisition offloads work under this same lock. Bound the
            # wait here so a regression also releases the serializer.
            await asyncio.wait_for(asyncio.to_thread(lambda: None), 2)
    finally:
        finish.set()
        await asyncio.wait_for(first, 5)
        pool.shutdown(wait=False)

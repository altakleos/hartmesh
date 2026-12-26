"""Tests for custom MCP tool interceptors loaded via extensions_config.json."""

import asyncio
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from support.mcp_endpoint_stubs import EndpointStub
from support.mcp_fake_client import listing_of

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.tools import get_mcp_tools


@contextmanager
def _listing(client):
    """Discover the servers through *client*; yields the mock that was asked for one."""
    made = MagicMock(return_value=client)
    with patch("deerflow.mcp.tools._list_server_tools", listing_of(made)):
        yield made


def _make_patches(*, interceptor_paths=None):
    """Set up mocks for get_mcp_tools() with optional custom interceptors.

    Returns a dict of patch context managers.
    """
    mock_client = MagicMock()
    mock_client.get_tools = AsyncMock(return_value=[])

    config_payload = {
        "mcpServers": {
            "test-server": {
                "type": "http",
                "url": "https://example.test/mcp",
            }
        }
    }
    if interceptor_paths is not None:
        config_payload["mcpInterceptors"] = interceptor_paths
    extensions_config = ExtensionsConfig.model_validate(config_payload)

    return {
        "client_cls": _listing(mock_client),
        "from_file": patch(
            "deerflow.config.extensions_config.ExtensionsConfig.from_file",
            return_value=extensions_config,
        ),
        "build_servers": patch(
            "deerflow.mcp.tools.build_servers_config",
            return_value={"test-server": {}},
        ),
        "oauth_headers": patch(
            "deerflow.mcp.tools.get_initial_oauth_headers",
            new_callable=AsyncMock,
            return_value={},
        ),
        "oauth_interceptor": patch(
            "deerflow.mcp.tools.build_oauth_tool_interceptor",
            return_value=None,
        ),
    }


def _get_interceptors(mock_cls):
    """The interceptors that the server's tools were discovered with."""
    kw = mock_cls.call_args
    return kw.kwargs.get("tool_interceptors") or kw[1].get("tool_interceptors", [])


def test_custom_interceptor_loaded_and_appended():
    """A valid interceptor builder path is resolved, called, and appended to tool_interceptors."""

    async def fake_interceptor(request, handler):
        return await handler(request)

    def fake_builder():
        return fake_interceptor

    p = _make_patches(interceptor_paths=["my_package.auth:build_interceptor"])

    with (
        p["client_cls"] as mock_cls,
        p["from_file"],
        p["build_servers"],
        p["oauth_headers"],
        p["oauth_interceptor"],
        patch("deerflow.mcp.tools.resolve_variable", return_value=fake_builder),
    ):
        asyncio.run(get_mcp_tools())

        interceptors = _get_interceptors(mock_cls)
        assert len(interceptors) == 2
        assert interceptors[0].__name__ == "agent_auth_interceptor"
        assert interceptors[1] is fake_interceptor


def test_multiple_custom_interceptors():
    """Multiple interceptor paths are all loaded in order."""

    async def interceptor_a(request, handler):
        return await handler(request)

    async def interceptor_b(request, handler):
        return await handler(request)

    builders = {
        "pkg.a:build_a": lambda: interceptor_a,
        "pkg.b:build_b": lambda: interceptor_b,
    }

    p = _make_patches(interceptor_paths=["pkg.a:build_a", "pkg.b:build_b"])

    with (
        p["client_cls"] as mock_cls,
        p["from_file"],
        p["build_servers"],
        p["oauth_headers"],
        p["oauth_interceptor"],
        patch("deerflow.mcp.tools.resolve_variable", side_effect=lambda path: builders[path]),
    ):
        asyncio.run(get_mcp_tools())

        interceptors = _get_interceptors(mock_cls)
        assert len(interceptors) == 3
        assert interceptors[1] is interceptor_a
        assert interceptors[2] is interceptor_b


def test_custom_interceptor_builder_returning_none_is_skipped():
    """If a builder returns None, it is not appended to the interceptor list."""
    p = _make_patches(interceptor_paths=["pkg.noop:build_noop"])

    with (
        p["client_cls"] as mock_cls,
        p["from_file"],
        p["build_servers"],
        p["oauth_headers"],
        p["oauth_interceptor"],
        patch("deerflow.mcp.tools.resolve_variable", return_value=lambda: None),
    ):
        asyncio.run(get_mcp_tools())

        assert [i.__name__ for i in _get_interceptors(mock_cls)] == ["agent_auth_interceptor"]


def test_no_mcp_interceptors_field_is_safe():
    """Without custom builders, the live protection guard remains installed."""
    p = _make_patches(interceptor_paths=None)

    with (
        p["client_cls"] as mock_cls,
        p["from_file"],
        p["build_servers"],
        p["oauth_headers"],
        p["oauth_interceptor"],
    ):
        asyncio.run(get_mcp_tools())

        assert [i.__name__ for i in _get_interceptors(mock_cls)] == ["agent_auth_interceptor"]


def test_custom_interceptor_coexists_with_oauth_interceptor():
    """Custom interceptors are appended after the OAuth interceptor."""

    async def oauth_fn(request, handler):
        return await handler(request)

    async def custom_fn(request, handler):
        return await handler(request)

    p = _make_patches(interceptor_paths=["pkg.custom:build_custom"])

    with (
        p["client_cls"] as mock_cls,
        p["from_file"],
        p["build_servers"],
        p["oauth_headers"],
        patch("deerflow.mcp.tools.build_oauth_tool_interceptor", return_value=oauth_fn),
        patch("deerflow.mcp.tools.resolve_variable", return_value=lambda: custom_fn),
    ):
        asyncio.run(get_mcp_tools())

        interceptors = _get_interceptors(mock_cls)
        assert len(interceptors) == 3
        assert interceptors[0] is oauth_fn
        assert interceptors[2] is custom_fn


def test_mcp_interceptors_single_string_is_normalized():
    """A single string value for mcpInterceptors is normalized to a list."""

    async def fake_interceptor(request, handler):
        return await handler(request)

    p = _make_patches(interceptor_paths="pkg.single:build_it")

    with (
        p["client_cls"] as mock_cls,
        p["from_file"],
        p["build_servers"],
        p["oauth_headers"],
        p["oauth_interceptor"],
        patch("deerflow.mcp.tools.resolve_variable", return_value=lambda: fake_interceptor),
    ):
        asyncio.run(get_mcp_tools())

        assert len(_get_interceptors(mock_cls)) == 2
        assert _get_interceptors(mock_cls)[-1] is fake_interceptor


def test_custom_interceptor_builder_runs_once_per_enabled_server():
    """Builders are per server, so instances are never shared across servers.

    Locks the F1 lifecycle contract (see ``docs/MCP_SERVER.md``): server-scoped
    discovery builds interceptors from a single-server config view. If this ever
    regresses to one shared instance per discovery, the F2 server-scoped cache
    would hand a server a foreign interceptor instance.
    """
    built: list = []

    def fake_builder():
        async def interceptor(request, handler):
            return await handler(request)

        built.append(interceptor)
        return interceptor

    config = ExtensionsConfig.model_validate(
        {
            "mcpInterceptors": ["my_package.auth:build_interceptor"],
            "mcpServers": {
                "alpha": {"type": "http", "url": "https://alpha.example/mcp"},
                "beta": {"type": "http", "url": "https://beta.example/mcp"},
            },
        }
    )
    clients: list[tuple[set[str], list]] = []

    def make_client(connections, **kwargs):
        client = MagicMock()
        client.get_tools = AsyncMock(return_value=[])
        clients.append((set(connections), kwargs.get("tool_interceptors") or []))
        return client

    with (
        patch("deerflow.config.extensions_config.ExtensionsConfig.from_file", return_value=config),
        patch("deerflow.mcp.tools._list_server_tools", listing_of(make_client)),
        patch("deerflow.mcp.tools.get_initial_oauth_headers", new_callable=AsyncMock, return_value={}),
        patch("deerflow.mcp.tools.build_oauth_tool_interceptor", return_value=None),
        patch("deerflow.mcp.tools.resolve_variable", return_value=fake_builder),
    ):
        asyncio.run(get_mcp_tools())

    assert len(built) == 2, f"builder ran {len(built)} times, expected once per server"
    assert len(clients) == 2
    per_client = [interceptors[-1] for _names, interceptors in clients]
    assert per_client[0] is built[0]
    assert per_client[1] is built[1]
    assert per_client[0] is not per_client[1]


# An interceptor may check calls or add a sign-in. Where one does not load, no call may go out without it.


def _module(tmp_path, monkeypatch, text, name="operator_interceptor"):
    (tmp_path / f"{name}.py").write_text(text, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, name, raising=False)
    return f"{name}:build"


_FAULTS = {
    "the removed package": "from langchain_mcp_adapters.interceptors import MCPToolCallRequest\n\n\ndef build():\n    return None\n",
    "another missing package": "import a_package_that_is_not_installed\n",
    "no such builder": "",
    "a failing builder": "def build():\n    raise RuntimeError('no key')\n",
    "not callable": "def build():\n    return 'text'\n",
}


@pytest.mark.parametrize("fault", [*_FAULTS, "no such module", "not a list"])
def test_no_server_gives_tools_while_an_interceptor_does_not_load(tmp_path, monkeypatch, caplog, fault):
    if fault == "not a list":
        paths, named = 42, "int"
    elif fault == "no such module":
        paths = named = "a_module_that_is_not_there:build"
    else:
        paths = named = _module(tmp_path, monkeypatch, _FAULTS[fault])
    p = _make_patches(interceptor_paths=paths)

    with p["client_cls"] as asked, p["from_file"], p["build_servers"], p["oauth_headers"], p["oauth_interceptor"]:
        assert asyncio.run(get_mcp_tools()) == []

    asked.assert_not_called()  # Not even the listing goes out without the check.
    [line] = [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    assert str(named) in line and "mcpInterceptors" in line and "test-server" in line
    assert ("deerflow.mcp.tool_call" in line and "ToolCall" in line) == (fault == "the removed package")
    assert "pip install" not in line or fault != "the removed package"


_WRONG_SHAPES = {
    "object": {"path": "x:y"},
    "empty object": {},
    "number": 42,
    "zero": 0,
    "false": False,
    "text": "not a path",
    "empty text": "",
    "null entry": [None],
    "nested list": [["x:y"]],
    "object entry": [{"path": "x:y"}],
    "number entry": [42],
    "empty entry": [""],
}


@pytest.fixture
def running_gateway(tmp_path, monkeypatch):
    """A configuration file whose one server serves tools from the cache."""
    from deerflow.mcp.cache import get_cached_mcp_tools, reset_mcp_tools_cache

    file = tmp_path / "extensions.json"
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))

    def configure(**interceptors):
        file.write_text(json.dumps({"mcpServers": {"notes": {"type": "http", "url": stub.url("/mcp")}}, **interceptors}), encoding="utf-8")

    with EndpointStub() as stub:
        configure()
        reset_mcp_tools_cache()
        assert [tool.name for tool in get_cached_mcp_tools()] == ["notes_echo"]
        try:
            yield configure, get_cached_mcp_tools, stub
        finally:
            reset_mcp_tools_cache()


@pytest.mark.parametrize("value", _WRONG_SHAPES.values(), ids=[*_WRONG_SHAPES])
def test_a_wrong_value_added_to_a_running_gateway_withholds_the_tools(running_gateway, caplog, value):
    configure, tools, stub = running_gateway
    asked = len(stub.requests)
    configure(mcpInterceptors=value)

    assert tools() == []
    assert len(stub.requests) == asked
    lines = [record.getMessage() for record in caplog.records if record.levelname == "ERROR"]
    assert any("'notes' gives no tools" in line and "mcpInterceptors" in line for line in lines)
    assert "x:y" not in caplog.text  # A value of the wrong shape can hold anything, a key too.

    configure(mcpInterceptors=[])
    assert [tool.name for tool in tools()] == ["notes_echo"]


@pytest.mark.parametrize("value", [None, []], ids=["null", "empty list"])
def test_no_interceptor_written_out_changes_nothing(running_gateway, value):
    configure, tools, stub = running_gateway
    asked = len(stub.requests)
    configure(mcpInterceptors=value)
    assert [tool.name for tool in tools()] == ["notes_echo"] and len(stub.requests) == asked


@pytest.mark.parametrize("value", [value for value in _WRONG_SHAPES.values() if not isinstance(value, str)], ids=[name for name, value in _WRONG_SHAPES.items() if not isinstance(value, str)])
def test_a_wrong_value_is_a_change_for_durable_tasks_too(monkeypatch, value):
    from deerflow.mcp.tasks import runtime

    def config(**interceptors):
        return ExtensionsConfig.model_validate(
            {"mcpServers": {"reports": {"type": "http", "url": "https://example.test/mcp", "task_toolsets": [{"name": "reports", "submit_tool": "submit", "status_tool": "status", "cancel_tool": "cancel"}]}}, **interceptors}
        )

    monkeypatch.setattr(runtime, "_task_server_config_snapshot", runtime._task_server_configs(config()))
    with pytest.raises(runtime.McpTaskConfigurationError, match="mcpInterceptors"):
        runtime.validate_mcp_task_config_snapshot(config(mcpInterceptors=value))


def test_the_line_of_the_example_file_is_no_interceptor():
    """Installations copied it from there; it never loaded."""
    p = _make_patches(interceptor_paths=["my_package.mcp.auth:build_auth_interceptor"])
    with p["client_cls"] as asked, p["from_file"], p["build_servers"], p["oauth_headers"], p["oauth_interceptor"]:
        asyncio.run(get_mcp_tools())
    asked.assert_called_once()


def test_a_real_interceptor_of_that_name_counts(tmp_path, monkeypatch):
    package = tmp_path / "my_package" / "mcp"
    package.mkdir(parents=True)
    (package / "auth.py").write_text("raise RuntimeError('no key')\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    p = _make_patches(interceptor_paths=["my_package.mcp.auth:build_auth_interceptor"])
    with p["client_cls"] as asked, p["from_file"], p["build_servers"], p["oauth_headers"], p["oauth_interceptor"]:
        assert asyncio.run(get_mcp_tools()) == []
    asked.assert_not_called()


def test_the_example_file_configures_no_interceptor():
    example = json.loads((Path(__file__).resolve().parents[2] / "extensions_config.example.json").read_text(encoding="utf-8"))
    assert example["mcpInterceptors"] == []


@pytest.mark.asyncio
async def test_the_connection_check_says_that_an_interceptor_is_the_reason(tmp_path, monkeypatch):
    from deerflow.mcp.cache import get_company_server_tools

    path = _module(tmp_path, monkeypatch, _FAULTS["the removed package"])
    file = tmp_path / "extensions.json"
    file.write_text(json.dumps({"mcpInterceptors": [path], "mcpServers": {"notes": {"type": "http", "url": "https://example.test/mcp"}}}), encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    server = ExtensionsConfig.from_file().mcp_servers["notes"]
    result = await get_company_server_tools("notes", expected_definition=server, fresh=True)
    assert (result.reason, result.tools) == ("interceptor-unavailable", ())


@pytest.mark.asyncio
async def test_a_stored_task_is_not_asked_for_and_not_given_up(tmp_path, monkeypatch):
    """The Gateway starts; the task's next question fails in the way that is tried again."""
    from deerflow.mcp.task_tool_caller import McpTaskToolCaller
    from deerflow.mcp.tasks.ordinary import McpTaskConnectionUnavailableError, McpTaskProtocolError

    path = _module(tmp_path, monkeypatch, _FAULTS["the removed package"])
    config = ExtensionsConfig.model_validate({"mcpInterceptors": [path], "mcpServers": {"reports": {"type": "http", "url": "https://example.test/mcp"}}})
    asked = AsyncMock()
    monkeypatch.setattr("deerflow.mcp.wire.call_remote_tool", asked)
    caller = McpTaskToolCaller(config)
    for request_scoped in (True, False):
        with pytest.raises(Exception, match=f"{path}.*restart the Gateway") as refused:
            await caller.call_tool(server_name="reports", tool_name="poll", arguments={}, user_id="user", thread_id="thread", request_scoped_headers=request_scoped)
        assert not isinstance(refused.value, McpTaskConnectionUnavailableError | McpTaskProtocolError)
    asked.assert_not_called()

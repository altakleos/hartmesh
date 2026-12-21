"""Nobody lists or names the entry of a single company key; what goes by a model goes by its row.

The configuration is the product's own, built from a configuration file with
the company's keys held as the Gateway holds them (see ``test_company_keys``).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage
from test_company_keys import PROVIDER_KEY, key, lists, models_route  # noqa: F401 - fixture

from deerflow.config.app_config import get_app_config

ROWS = ["large", "large-precise", "small", "openai:gpt-4.1-nano"]


@pytest.fixture
def held(lists):  # noqa: F811 - the imported fixture
    """Keys that reach two rows of the lists, one used first, and a model no row is."""
    lists.hold(key("one", 1, "gpt-4.1", first=True), key("two", 2, "gpt-4.1", "gpt-4.1-nano"))
    config = get_app_config()
    entries = [model.name for model in config.models if model.name not in ROWS]
    assert entries == ["large~provider", "large~two", "large-precise~provider", "large-precise~two"]
    return SimpleNamespace(config=config, entries=entries, hold=lists.hold)


def test_the_models_routes(held, monkeypatch):
    with models_route(monkeypatch) as client:
        assert [model["name"] for model in client.get("/api/models").json()["models"]] == ROWS
        assert client.get("/api/models/large").status_code == 200
        for entry in held.entries:
            assert client.get(f"/api/models/{entry}").status_code == 404
            resolved = client.post("/api/models/resolve", json={"text": f"from now on use {entry}", "model_name": entry}).json()
            assert resolved["status"] != "resolved" and entry not in [c["name"] for c in resolved["candidates"]]


def test_an_agent_and_the_lead_agent(held):
    from app.gateway.routers.agents import _validate_model_exists
    from deerflow.agents.lead_agent.agent import _resolve_model_name
    from deerflow.models.selection import authorize_selected_model

    _validate_model_exists("large-precise")
    assert _resolve_model_name("large-precise", app_config=held.config) == "large-precise"
    for entry in held.entries:
        with pytest.raises(HTTPException) as refused:
            _validate_model_exists(entry)
        assert refused.value.status_code == 422
        # The lead agent counts it as a model that is not there: the default runs.
        assert _resolve_model_name(entry, app_config=held.config) == "large"
        with pytest.raises(ValueError, match="not configured"):
            authorize_selected_model(entry, context={}, app_config=held.config)


def test_a_subagent_and_its_route(held):
    from app.gateway.routers.subagents import _validate_model
    from deerflow.subagents.config import SubagentConfig, resolve_subagent_model_name

    _validate_model("large-precise", held.config)
    for entry in held.entries:
        with pytest.raises(HTTPException) as refused:
            _validate_model(entry, held.config)
        assert refused.value.status_code == 422
        named = SubagentConfig(name="helper", description="Helps.", system_prompt="Help.", model=entry)
        assert resolve_subagent_model_name(named, None, app_config=held.config) == "large"
        inheriting = SubagentConfig(name="helper", description="Helps.", system_prompt="Help.")
        assert resolve_subagent_model_name(inheriting, entry, app_config=held.config) == "large"


def test_the_update_agent_tool(held, tmp_path):
    from test_update_agent_tool import _make_paths_mock, _runtime, _seed_agent

    from deerflow.tools.builtins.update_agent_tool import update_agent

    _seed_agent(tmp_path)
    paths = _make_paths_mock(tmp_path)
    with patch("deerflow.tools.builtins.update_agent_tool.get_paths", return_value=paths), patch("deerflow.config.agents_config.get_paths", return_value=paths):
        for entry in held.entries:
            result = update_agent.func(runtime=_runtime(), model=entry)
            assert "Unknown model" in result.update["messages"][0].content


@pytest.mark.asyncio
async def test_a_run_request(held):
    from test_gateway_services import _make_start_run_request

    from app.gateway.run_models import RunCreateRequest
    from app.gateway.services import start_run
    from deerflow.runtime import RunManager
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    for entry in held.entries:
        request = _make_start_run_request(RunManager(store=MemoryRunStore()), auth_source="session")
        body = RunCreateRequest(input={"messages": [{"role": "user", "content": "hello"}]}, context={"model_name": entry})
        with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", new_callable=AsyncMock) as worker:
            with pytest.raises(HTTPException) as refused:
                await start_run(body, "thread-1", request)
        worker.assert_not_awaited()
        assert refused.value.status_code == 400 and "allowlist" in refused.value.detail


@pytest.mark.asyncio
async def test_an_extension_call(held, monkeypatch):
    from deerflow_extension_api import ModelInvocationRequest, ModelInvocationUnavailable, ModelMessage

    from deerflow.extensions import model_invocation
    from deerflow.extensions.gateway import start_services
    from deerflow.extensions.loader import ExtensionSpec, load_extensions

    model = SimpleNamespace(ainvoke=AsyncMock(return_value=AIMessage(content="answer")))
    factory = Mock(return_value=model)
    monkeypatch.setattr(model_invocation, "create_chat_model", factory)
    services = []

    class Service:
        async def start(self, deps):
            self.deps = deps

        async def stop(self):
            pass

    def install(registry, config):
        services.append(Service())
        registry.service(services[-1])

    monkeypatch.setattr("deerflow.extensions.loader.resolve_variable", lambda _: install)
    grants = [{"roles": {"default": name}} for name in ["large", *held.entries]]
    loaded, diagnostics = load_extensions([ExtensionSpec(use="example:install", host_access={"model_invocation": grant}) for grant in grants])
    assert not diagnostics
    assert not await start_services(loaded, get_app_config(), None)
    request = ModelInvocationRequest(messages=[ModelMessage("user", "Say something")])

    assert (await services[0].deps.model_invoker.invoke(request)).content == "answer"
    for service in services[1:]:
        with pytest.raises(ModelInvocationUnavailable):
            await service.deps.model_invoker.invoke(request)
    assert [call.args[0] for call in factory.call_args_list] == ["large"]
    # The call is made with the keys as they are now, not as the host started.
    assert factory.call_args.kwargs["app_config"].get_model_config("large").model_extra["api_key"] == "one-stand-in"


def test_the_embedded_client(held):
    from deerflow.client import DeerFlowClient
    from deerflow.client import _resolve_model_name as resolve

    client = DeerFlowClient()
    assert [model["name"] for model in client.list_models()["models"]] == ROWS
    assert client.get_model("large")["name"] == "large"
    for entry in held.entries:
        assert client.get_model(entry) is None
        assert resolve(entry, app_config=client._app_config) == "large"


def test_a_chat_apps_model_command(held, monkeypatch):
    from app.channels.manager import ChannelManager
    from app.channels.message_bus import InboundMessage, InboundMessageType, MessageBus
    from app.channels.store import JsonChannelStore

    with models_route(monkeypatch) as gateway:

        async def go(tmp):
            store = JsonChannelStore(path=tmp)
            await store.set_thread_id("test", "chat1", "thread-1")
            manager = ChannelManager(bus=MessageBus(), store=store)
            manager._client = SimpleNamespace(threads=SimpleNamespace(update=AsyncMock()))

            async def fetch(path, *, msg):
                return gateway.get(path).json()

            manager._fetch_gateway_json = fetch
            for entry in held.entries:
                msg = InboundMessage(channel_name="test", chat_id="chat1", user_id="someone", text=f"/model {entry}", msg_type=InboundMessageType.COMMAND)
                reply = await manager._handle_model_command(msg, entry)
                assert reply.startswith(f"Unknown model '{entry}'.") and "~" not in reply.split("\n", 1)[1]
            manager._client.threads.update.assert_not_awaited()

        import tempfile
        from pathlib import Path

        asyncio.run(go(Path(tempfile.mkdtemp()) / "store.json"))


def test_voice_notes(held):
    from app.telegram_bots import voice
    from app.telegram_bots.config import TelegramBotsConfig

    # The company's key is asked first for the row, and the row's entry carries it;
    # voice notes go by the lists' own rows, as they did.
    assert held.config.get_model_config("large").model_extra["api_key"] == "one-stand-in"
    transcriber = voice.resolve_transcriber(TelegramBotsConfig(voice={"provider": "openai"}))
    assert isinstance(transcriber, voice.OpenAITranscriber) and transcriber.api_key == PROVIDER_KEY


@pytest.mark.parametrize("pacing", ["requests_per_minute: 60", "requests_per_minute: 60\n      group: shared-quota"])
def test_pacing_is_by_key(lists, pacing):  # noqa: F811
    """Adding a key to a paced model builds without error, and every key has a budget of its own in any order, in a group too."""
    from deerflow.models import request_admission
    from deerflow.models.factory import create_chat_model

    text = lists.path.read_text(encoding="utf-8")
    lists.path.write_text(text.replace("    fallbacks: [small]\n", f"    fallbacks: [small]\n    request_admission:\n      {pacing}\n"), encoding="utf-8")

    def limiter(name):
        # The entry of a single key is built as what it only ever is: a stand-in.
        return create_chat_model(name, app_config=get_app_config(), attach_tracing=False, stand_in_for="large").rate_limiter

    with patch.object(request_admission, "_registry", {}):
        provider = limiter("large")
        lists.hold(key("one", 1, "gpt-4.1"))
        assert limiter("large") is provider
        one = limiter("large~one")
        assert one is not provider
        lists.hold(key("one", 1, "gpt-4.1", first=True), key("two", 2, "gpt-4.1"))
        assert limiter("large") is one
        assert limiter("large~provider") is provider
        assert limiter("large~two") not in (one, provider)


def test_a_stand_in_is_authorised_by_its_row(held, monkeypatch):
    from deerflow.authz.provider import AuthzDecision
    from deerflow.config.authorization_config import AuthorizationConfig
    from deerflow.models import fallbacks
    from deerflow.models.fallbacks import resolve_model_fallbacks

    checked = []

    class Policy:
        def authorize(self, request):
            checked.append(request.target)
            return AuthzDecision(allow=request.target == "large")

    monkeypatch.setattr(fallbacks, "create_chat_model", lambda name, **kwargs: object())
    config = held.config.model_copy(update={"authorization": AuthorizationConfig(enabled=True)})
    chain = resolve_model_fallbacks("large", app_config=config, authorization_provider=Policy())
    # The other models of the line are asked for by their rows' names, and left out for this person.
    assert [fallback.name for fallback in chain] == ["large~provider", "large~two"]
    assert checked == [config.row_of(name) for name in config.get_model_config("large").fallbacks]
    assert checked[:2] == ["large", "large"] and {"large-precise", "small"} <= set(checked)


def test_a_keys_own_entry_is_built_only_as_its_rows_stand_in(held):
    """No name a caller chooses picks one key: whatever route takes a model name, the factory refuses it."""
    from deerflow.models.factory import create_chat_model

    rows = [model.name for model in held.config.rows()]
    refused = 0
    for entry in held.entries:
        with pytest.raises(ValueError, match="not found"):
            create_chat_model(entry, app_config=held.config, attach_tracing=False)
        for row in rows:
            # Built for its own row, and for another only as a place in that row's line.
            if row == held.config.row_of(entry) or entry in held.config.get_model_config(row).fallbacks:
                assert create_chat_model(entry, app_config=held.config, attach_tracing=False, stand_in_for=row) is not None
            else:
                refused += 1
                with pytest.raises(ValueError, match="not found"):
                    create_chat_model(entry, app_config=held.config, attach_tracing=False, stand_in_for=row)
    assert refused


@pytest.fixture
def denied_large(held, monkeypatch):
    """The suggestions route, for a role that may use every model but ``large``."""
    from fastapi import FastAPI, Request
    from fastapi.testclient import TestClient

    from app.gateway import authz
    from app.gateway.deps import get_config
    from app.gateway.routers import suggestions
    from deerflow.authz.rbac import RbacAuthorizationProvider
    from deerflow.config.authorization_config import AuthorizationConfig
    from deerflow.utils import oneshot_llm

    config = held.config.model_copy(update={"authorization": AuthorizationConfig(enabled=True, fail_closed=True)})
    for attr in ("_models_by_name", "_managed_model_names", "_listed_models", "_key_entries", "_entry_keys", "_company_base"):
        setattr(config, attr, getattr(held.config, attr))
    user = SimpleNamespace(id="user-123", system_role="user", oauth_provider=None, oauth_id=None)
    provider = RbacAuthorizationProvider(roles={"user": {"models": {"allow": "*", "deny": ["large"]}}})
    monkeypatch.setattr(authz, "_get_route_authorization_config", lambda: config.authorization)
    monkeypatch.setattr(authz, "_get_cached_route_provider", lambda _config: provider)
    built = []

    def create_model(**kwargs):
        built.append(kwargs["name"])
        return SimpleNamespace(ainvoke=AsyncMock(return_value=SimpleNamespace(content='["What next?"]')))

    monkeypatch.setattr(oneshot_llm, "create_chat_model", create_model)
    app = FastAPI()

    @app.middleware("http")
    async def authenticate(request: Request, call_next):
        request.state.user = user
        request.state.auth_source = "session"
        request.state.auth = authz.AuthContext(user, ["threads:read", "runs:create"])
        return await call_next(request)

    app.state.thread_store = SimpleNamespace(check_access=AsyncMock(return_value=True))
    app.dependency_overrides[get_config] = lambda: config
    app.include_router(suggestions.router)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, built=built, entries=held.entries)


def test_a_denied_model_is_denied_by_every_name(denied_large):
    def suggest(name):
        return denied_large.client.post("/api/threads/thread-1/suggestions", json={"messages": [{"role": "user", "content": "Hello"}], "model_name": name})

    assert suggest("small").status_code == 200
    assert denied_large.built == ["small"]
    for name in ["large", *(entry for entry in denied_large.entries if entry.startswith("large~"))]:
        assert suggest(name).status_code == 403, name
    assert denied_large.built == ["small"]


def test_manual_compaction_runs_a_row(held):
    from deerflow.runtime.context_compaction import _aresolve_thread_model_name

    for entry in held.entries:
        assert asyncio.run(_aresolve_thread_model_name(entry, None, None, held.config)) == "large"
    assert asyncio.run(_aresolve_thread_model_name("large-precise", None, None, held.config)) == "large-precise"


def test_run_metadata_names_rows(held, monkeypatch):
    import deerflow.tools as tools_module
    from deerflow.agents.lead_agent import agent as lead_agent_module
    from deerflow.models import fallbacks

    monkeypatch.setattr(tools_module, "get_available_tools", lambda **kwargs: [])
    monkeypatch.setattr(lead_agent_module, "build_middlewares", lambda *args, **kwargs: [])
    monkeypatch.setattr(lead_agent_module, "create_chat_model", lambda **kwargs: object())
    monkeypatch.setattr(fallbacks, "create_chat_model", lambda name, **kwargs: object())
    monkeypatch.setattr(lead_agent_module, "create_agent", lambda **kwargs: kwargs)

    config: dict = {"configurable": {"model_name": "large"}}
    lead_agent_module._make_lead_agent(config, app_config=held.config)
    # The other models of its line, each once, by the names people know: its own model
    # through other keys is the same model, not a stand-in.
    assert config["metadata"]["model_fallbacks"] == ["large-precise", "small", "openai:gpt-4.1-nano"]
    assert "~" not in repr(config["metadata"])
    # Keys change, the line follows.
    held.hold(key("one", 1, "gpt-4.1-mini", first=True))
    config = {"configurable": {"model_name": "large"}}
    lead_agent_module._make_lead_agent(config, app_config=get_app_config())
    assert config["metadata"]["model_fallbacks"] == ["large-precise", "small"]


def test_the_embedded_clients_graph_follows_the_keys(held):
    from unittest.mock import MagicMock

    from deerflow.client import DeerFlowClient

    client = DeerFlowClient()
    config = client._get_runnable_config("t1")
    built = []

    def build(name=None, **kwargs):
        # As the factory reads it: the configuration given, or the live one.
        config = kwargs.get("app_config") or get_app_config()
        built.append(config.get_model_config(name).model_extra["api_key"])
        return MagicMock()

    with (
        patch("deerflow.client.create_chat_model", side_effect=build),
        patch("deerflow.client.create_agent", side_effect=lambda **kwargs: MagicMock()) as graphs,
        patch("deerflow.client.build_middlewares", return_value=[]),
        patch("deerflow.client.apply_prompt_template", return_value="prompt"),
        patch("deerflow.client.get_enabled_skills_for_config", return_value=[]),
        patch.object(client, "_get_tools", return_value=[]),
        patch("deerflow.runtime.checkpointer.get_checkpointer", return_value=None),
    ):
        client._ensure_agent(config, context={"user_id": "owner-1"})
        client._ensure_agent(config, context={"user_id": "owner-1"})
        assert graphs.call_count == 1
        # The key used first is switched: the same name, a new graph with the new key.
        held.hold(key("one", 1, "gpt-4.1"), key("two", 2, "gpt-4.1", "gpt-4.1-nano"))
        client._ensure_agent(config, context={"user_id": "owner-1"})
        assert graphs.call_count == 2
    assert built == ["one-stand-in", PROVIDER_KEY]


def test_approvals_survive_a_key_and_a_switch(lists):  # noqa: F811
    from deerflow.skills.mutations.scanner import CandidateScanner

    scanner = CandidateScanner(get_app_config)
    approved = scanner.policy_version_sync()
    lists.hold(key("one", 1, "gpt-4.1"))
    assert scanner.policy_version_sync() == approved
    lists.hold(key("one", 1, "gpt-4.1", first=True), key("two", 2, "gpt-4.1"))
    assert scanner.policy_version_sync() == approved
    # A key that also brings a model no row has undoes no approval either.
    lists.hold(key("one", 1, "gpt-4.1", "gpt-4.1-nano", first=True))
    assert "openai:gpt-4.1-nano" in [model.name for model in get_app_config().rows()]
    assert scanner.policy_version_sync() == approved
    lists.hold(key("one", 1, "gpt-4.1", "gpt-4.1-nano"), key("two", 2, "gpt-4.1-nano", first=True))
    assert scanner.policy_version_sync() == approved
    # Nor does the line a key changes, through which another row may answer for a run.
    lines = {row.name: list(row.fallbacks) for row in get_app_config().rows()}
    assert "small" in lines["large"] and "large" in lines["small"]
    lists.hold()
    assert {row.name: list(row.fallbacks) for row in get_app_config().rows()} != lines
    assert scanner.policy_version_sync() == approved
    # Nor do states, starting or ending: a key left out of the line, a row with no free key.
    from datetime import UTC, datetime

    from deerflow.config import key_states
    from deerflow.config.company_keys import KeyRef

    began = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    refused = key_states.KeyState(key=get_app_config().key_ref_of("large"), model=None, kind="refused", provider="openai", began_at=began, wait=60, due_at=began)
    assert key_states.hold_states([refused], version=1)
    assert not get_app_config().answers("large") and "large" not in get_app_config().get_model_config("small").fallbacks
    assert scanner.policy_version_sync() == approved
    lists.hold(key("one", 1, "gpt-4.1", first=True))
    gone = key_states.KeyState(key=KeyRef("company", "one"), model="gpt-4.1", kind="gone", provider="openai", began_at=began, wait=60, due_at=began)
    assert key_states.hold_states([refused, gone], version=2)
    assert scanner.policy_version_sync() == approved
    assert key_states.hold_states([], version=3)
    assert scanner.policy_version_sync() == approved
    # Nor do an administrator's choices: a row switched off, another default.
    from deerflow.config import model_choices

    chosen = model_choices.Choices({"small": model_choices.RowSwitch("small", True, "a", "admin", began)}, model_choices.DefaultChoice("large-precise", False, "a", "admin", began), 1)
    assert model_choices.hold_choices(chosen, version=1)
    assert [row.name for row in get_app_config().rows()] == ["large-precise", "large"]
    assert scanner.policy_version_sync() == approved

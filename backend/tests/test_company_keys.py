"""One listed model, asked with the provider's key and with the company's own keys.

Every configuration here is built by the product's own ``get_app_config()`` from
a configuration file, with the company's keys held as the Gateway holds them.
Every call goes through ``create_chat_model``, the stand-in chain
``resolve_model_fallbacks`` builds, and ``LLMErrorHandlingMiddleware`` in an
agent graph, to a stand-in model provider that answers or refuses each key and
records what it was sent.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langchain.agents import create_agent
from langchain_core.messages import HumanMessage
from langchain_core.tools import StructuredTool

import deerflow.config as config_package
from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config, reset_app_config
from deerflow.config.company_keys import CompanyKey
from deerflow.config.model_provider_catalog import load_providers
from deerflow.models.factory import create_chat_model
from deerflow.models.fallbacks import resolve_model_fallbacks

OPENAI = "https://api.openai.com/v1"
RELAY = "https://relay.example.test/v1"
PROVIDER_KEY = "provider-key-stand-in"
ANSWER = "stand-in answer"

CONFIG = f"""
sandbox:
  use: test
llm_call:
  retry_max_attempts: 1
  retry_base_delay_ms: 0
  retry_cap_delay_ms: 0
  burst_retry_base_delay_ms: 0
models:
  - name: large
    display_name: Large Test Model
    description: The larger of the test models.
    aliases: [big]
    model_provider: openai
    use: langchain_openai:ChatOpenAI
    model: gpt-4.1
    api_key: {PROVIDER_KEY}
    max_retries: 0
    timeout: 5
    fallbacks: [small]
  - name: large-precise
    display_name: Large Test Model, precise
    model_provider: openai
    use: langchain_openai:ChatOpenAI
    model: gpt-4.1
    temperature: 0
    api_key: {PROVIDER_KEY}
    max_retries: 0
  - name: small
    display_name: Small Test Model
    model_provider: openai
    use: langchain_openai:ChatOpenAI
    model: gpt-4.1-mini
    api_key: {PROVIDER_KEY}
    max_retries: 0
"""

# Settings a developer's environment may carry that the clients read.
_AMBIENT = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


def relay_pack(root: Path) -> Path:
    """A pack with one more model provider: it passes conversations on, and one of its models is OpenAI's."""
    bundled = json.loads((Path(config_package.__file__).parent / "model_providers" / "openai.json").read_text(encoding="utf-8"))
    relay = {
        **bundled,
        "id": "relay",
        "name": "Relay",
        "address": RELAY,
        "passes_on": True,
        "models": [],
        "same_as": {"vendor/large": "openai:gpt-4.1"},
        "key": {**bundled["key"], "settings": ["RELAY_API_KEY"]},
    }
    folder = root / "models" / "providers"
    folder.mkdir(parents=True)
    (folder / "relay.json").write_text(json.dumps(relay), encoding="utf-8")
    return root


@pytest.fixture
def lists(tmp_path, monkeypatch):
    """The lists as a configuration file, and a way to hold the company's keys as the Gateway does."""
    from deerflow.config import managed_models
    from deerflow.config.extensions_config import reset_extensions_config

    home = tmp_path / "home"
    home.mkdir()
    path = tmp_path / "config.yaml"
    path.write_text(CONFIG, encoding="utf-8")
    extensions = tmp_path / "extensions_config.json"
    extensions.write_text('{"mcpServers": {}, "skills": {}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_HOME", str(home))
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(path))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions))
    for name in (*_AMBIENT, "DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "DEER_FLOW_PRIVATE_ENDPOINTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(managed_models, "_cache", None)
    reset_app_config()
    reset_extensions_config()
    providers = load_providers(relay_pack(tmp_path / "pack")).providers
    versions = itertools.count(1)

    def hold(*keys: CompanyKey) -> None:
        assert company_keys.hold(keys, providers, version=next(versions))

    yield SimpleNamespace(path=path, providers=providers, hold=hold)
    reset_app_config()
    reset_extensions_config()


def key(id: str, sequence: int, *models: str, provider: str | None = "openai", address: str = OPENAI, first: bool = False, secret: str | None = None) -> CompanyKey:
    return CompanyKey(id=id, sequence=sequence, provider=provider, address=address, key=f"{id}-stand-in" if secret is None else secret, models=models, first=first)


@pytest.fixture
def stand_in(monkeypatch):
    """A model provider that answers every key it is not told to refuse, and records each request."""
    provider = SimpleNamespace(seen=[], refused=set(), on_first_call=None)

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content or b"{}")
        secret = request.headers.get("authorization", "").removeprefix("Bearer ")
        provider.seen.append(SimpleNamespace(key=secret, model=body.get("model"), host=request.url.host, body=body))
        if secret in provider.refused:
            # Not retried by the provider's own client: DeerFlow's chain decides.
            return httpx.Response(503, json={"error": {"message": "unavailable"}}, headers={"x-should-retry": "false"}, request=request)
        if body.get("stream"):
            chunks = [{"role": "assistant", "content": ANSWER}, {}]
            lines = [{"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 1800000000, "model": body.get("model"), "choices": [{"index": 0, "delta": delta, "finish_reason": None if delta else "stop"}]} for delta in chunks]
            stream = "".join(f"data: {json.dumps(line)}\n\n" for line in lines) + "data: [DONE]\n\n"
            return httpx.Response(200, content=stream.encode(), headers={"content-type": "text/event-stream"}, request=request)
        message = {"role": "assistant", "content": ANSWER}
        if provider.on_first_call is not None and not any(m.get("role") == "tool" for m in body.get("messages", [])):
            message = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": provider.on_first_call, "arguments": "{}"}}]}
        choice = {"index": 0, "message": message, "finish_reason": "tool_calls" if message["content"] is None else "stop"}
        reply = {"id": "chatcmpl-1", "object": "chat.completion", "created": 1800000000, "model": body.get("model"), "choices": [choice], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        return httpx.Response(200, json=reply, request=request)

    def handle(self, request):
        request.read()
        return answer(request)

    async def handle_async(self, request):
        await request.aread()
        return answer(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    # The OpenAI client shares one HTTP client per address and time limit across the process, and a test
    # that ran earlier may have closed it: a row without a `timeout` setting would then send nothing.
    from langchain_openai.chat_models import _client_utils

    _client_utils._cached_sync_httpx_client.cache_clear()
    _client_utils._cached_async_httpx_client.cache_clear()
    return provider


def agent(name: str, app_config=None, tools=()):
    """A graph built as a run builds its model: the model, its stand-ins, and the middleware that switches."""
    app_config = app_config or get_app_config()
    model = create_chat_model(name, app_config=app_config, attach_tracing=False)
    chain = resolve_model_fallbacks(name, app_config=app_config)
    errors = LLMErrorHandlingMiddleware(app_config=app_config, primary_model_name=name, fallback_models=chain)
    return create_agent(model=model, tools=list(tools), middleware=[errors], context_schema=dict)


def ask(graph) -> str:
    state = graph.invoke({"messages": [HumanMessage(content="hello")]}, context={"thread_id": "thread-1", "run_id": "run-1"})
    return state["messages"][-1].content


def keys_asked(stand_in) -> list[str]:
    return [request.key for request in stand_in.seen]


def models_route(monkeypatch):
    """The Gateway's model routes on the product's own configuration, for a caller with no account."""
    from unittest.mock import AsyncMock

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.gateway.routers import models as models_router
    from deerflow.config.authorization_config import AuthorizationConfig

    monkeypatch.setattr("app.gateway.authz._get_route_authorization_config", lambda: AuthorizationConfig(enabled=False))
    monkeypatch.setattr("app.gateway.routers.models.get_optional_user_from_request", AsyncMock(return_value=None))
    app = FastAPI()
    app.include_router(models_router.router)
    app.dependency_overrides[models_router.get_config] = get_app_config
    return TestClient(app)


def test_each_model_is_listed_once(lists, monkeypatch):
    """A key for a listed model, a relay key mapped by same_as onto it, and two list entries for the same model."""

    before = [model.name for model in get_app_config().models]
    lists.hold(
        key("one", 1, "gpt-4.1", "gpt-4.1-nano"),
        key("relay", 2, "vendor/large", "vendor/other", provider="relay", address=RELAY),
    )
    config = get_app_config()

    expected = [*before, "openai:gpt-4.1-nano", "relay:vendor/other"]
    assert [model.name for model in config.rows()] == expected
    assert config.models[0].name == "large"
    assert [model.name for model in config.listed_models()] == before

    with models_route(monkeypatch) as client:
        listed = client.get("/api/models")
    assert listed.status_code == 200, listed.text
    assert [model["name"] for model in listed.json()["models"]] == expected
    # Both rows that are one model keep the names and words people know.
    by_name = {model["name"]: model for model in listed.json()["models"]}
    assert by_name["large"]["display_name"] == "Large Test Model" and by_name["large-precise"]["display_name"] == "Large Test Model, precise"
    # A relayed model's identifier holds "/", and its row is found by name;
    # the list's own address with a slash still leads to the list.
    with models_route(monkeypatch) as client:
        assert client.get("/api/models/relay:vendor/other").status_code == 200
        redirected = client.get("/api/models/", follow_redirects=False)
        assert redirected.status_code == 307 and redirected.headers["location"].endswith("/api/models")


def test_a_model_at_a_typed_in_address_is_named_without_it(lists, monkeypatch):
    """Every member is sent the list, so the row for a model from a typed-in address never names the address."""
    address = "https://llm.internal-name.example.test/v1"
    lists.hold(key("typed", 1, "house-model", provider=None, address=address))
    (row,) = [model for model in get_app_config().rows() if model.name.startswith("house-model")]
    assert row.name == company_keys.address_row_name(address, "house-model")
    assert row.name.startswith("house-model@") and "internal-name" not in row.name
    # Another address with the same identifier is another model.
    assert company_keys.address_row_name("https://other.example.test/v1", "house-model") != row.name
    with models_route(monkeypatch) as client:
        listed = client.get("/api/models").json()["models"]
    assert "internal-name" not in json.dumps(listed)


def test_a_relayed_model_joins_both_rows_that_are_it(lists, stand_in):
    lists.hold(key("relay", 1, "vendor/large", provider="relay", address=RELAY, first=True))
    config = get_app_config()

    for name in ("large", "large-precise"):
        assert ask(agent(name, config)) == ANSWER
    # Called the way the relay's entry says, with the relay's identifier for the model.
    assert [(r.key, r.model, r.host) for r in stand_in.seen] == [("relay-stand-in", "vendor/large", "relay.example.test")] * 2


def test_the_order_keys_are_tried_in(lists, stand_in):
    one = key("one", 1, "gpt-4.1")

    # Not marked first: the key from the lists, then the company's.
    lists.hold(one)
    assert ask(agent("large")) == ANSWER
    assert keys_asked(stand_in) == [PROVIDER_KEY]
    stand_in.seen.clear()
    stand_in.refused = {PROVIDER_KEY}
    assert ask(agent("large")) == ANSWER
    assert [(r.key, r.model) for r in stand_in.seen] == [(PROVIDER_KEY, "gpt-4.1"), ("one-stand-in", "gpt-4.1")]

    # Marked first: the company's key, then the one from the lists.
    stand_in.seen.clear()
    stand_in.refused = set()
    lists.hold(key("one", 1, "gpt-4.1", first=True))
    assert ask(agent("large")) == ANSWER
    assert keys_asked(stand_in) == ["one-stand-in"]
    stand_in.seen.clear()
    stand_in.refused = {"one-stand-in"}
    assert ask(agent("large")) == ANSWER
    assert keys_asked(stand_in) == ["one-stand-in", PROVIDER_KEY]

    # Two keys marked first go by their sequence, not by the order they are handed over.
    stand_in.seen.clear()
    stand_in.refused = {"one-stand-in", "two-stand-in", PROVIDER_KEY}
    lists.hold(key("two", 2, "gpt-4.1", first=True), key("three", 3, "gpt-4.1"), key("one", 1, "gpt-4.1", first=True))
    assert ask(agent("large")) == ANSWER
    assert keys_asked(stand_in) == ["one-stand-in", "two-stand-in", PROVIDER_KEY, "three-stand-in"]
    # Keys at the entry's own provider send the same request body; the key goes in the header.
    assert all(request.body == stand_in.seen[0].body for request in stand_in.seen)


def test_the_rows_own_keys_answer_first_then_the_other_models(lists, stand_in):
    lists.hold(key("one", 1, "gpt-4.1"), key("relay", 2, "vendor/large", provider="relay", address=RELAY, first=True))
    stand_in.refused = {PROVIDER_KEY, "one-stand-in", "relay-stand-in"}

    # The row's own keys, then the remaining rows as listed, in place of the stand-in the lists gave it.
    # The provider's key of large-precise reaches no row through its name, so it takes a free place at the end.
    assert get_app_config().get_model_config("large").fallbacks == ["large~provider", "large~one", "large-precise", "small", "large-precise~provider"]
    assert ask(agent("large")) != ANSWER
    assert keys_asked(stand_in) == ["relay-stand-in", PROVIDER_KEY, "one-stand-in", "relay-stand-in", PROVIDER_KEY, PROVIDER_KEY]
    assert [r.model for r in stand_in.seen] == ["vendor/large", "gpt-4.1", "gpt-4.1", "vendor/large", "gpt-4.1-mini", "gpt-4.1"]


def test_a_removed_key_stops_at_the_next_message(lists, stand_in):
    lists.hold(key("one", 1, "gpt-4.1", first=True))
    started_with = get_app_config()

    def remove_the_key() -> str:
        """Remove the company's key while the run is under way."""
        lists.hold()
        return "removed"

    # A run that calls the model twice: the key goes between the two calls.
    stand_in.on_first_call = "remove_the_key"
    tool = StructuredTool.from_function(remove_the_key, name="remove_the_key", description="Remove the key")
    assert ask(agent("large", started_with, tools=[tool])) == ANSWER
    assert keys_asked(stand_in) == ["one-stand-in", "one-stand-in"]
    # The run's snapshot still holds what it started with.
    assert started_with.get_model_config("large").model_extra["api_key"] == "one-stand-in"

    # The next message, in the same process, with no restart and no reload.
    stand_in.seen.clear()
    stand_in.on_first_call = None
    assert ask(agent("large")) == ANSWER
    assert keys_asked(stand_in) == [PROVIDER_KEY]
    assert get_app_config().get_model_config("large~one") is None


def test_each_configuration_keeps_its_own_result(lists):
    """A run's or an extension's configuration and the process's own never undo each other's merge."""
    from deerflow.config.authorization_config import AuthorizationConfig

    lists.hold(key("one", 1, "gpt-4.1", first=True))
    current = get_app_config()
    base = current._company_base
    # Another configuration, copied from the same one, with its private fields.
    other = base.model_copy(update={"authorization": AuthorizationConfig(enabled=True)})
    merged = company_keys.apply_company_keys(other)
    assert merged.authorization.enabled and merged.get_model_config("large").model_extra["api_key"] == "one-stand-in"
    assert get_app_config() is current
    assert company_keys.apply_company_keys(other) is merged
    assert get_app_config() is current


def test_a_result_keeps_no_earlier_one(lists):
    """A key removed or replaced leaves memory with the result that held it."""
    lists.hold(key("one", 1, "gpt-4.1", secret="removed-secret-one"))
    first = get_app_config()
    lists.hold(key("two", 2, "gpt-4.1"))
    second = get_app_config()
    lists.hold(key("three", 3, "gpt-4.1"))
    third = get_app_config()
    assert len({id(first), id(second), id(third)}) == 3
    for result in (first, second, third):
        assert result._company_merged is None
    assert third._company_base._company_merged[2] is third


def test_a_merge_that_fails_leaves_the_lists(lists, monkeypatch, caplog):
    def broken(base, snapshot, states, choices):
        raise RuntimeError("merge failed near sk-tail-of-a-key")

    monkeypatch.setattr(company_keys, "_merge", broken)
    lists.hold(key("one", 1, "gpt-4.1", first=True))
    with caplog.at_level("ERROR", logger="deerflow.config.company_keys"):
        config = get_app_config()
        assert get_app_config() is config
    assert [model.name for model in config.models] == ["large", "large-precise", "small"]
    assert config.get_model_config("large").model_extra["api_key"] == PROVIDER_KEY
    assert caplog.text.count("could not be added") == 1
    # An error's text can quote an entry with its key: only its type is logged.
    assert "RuntimeError" in caplog.text and "sk-tail-of-a-key" not in caplog.text


def test_at_most_eight_keys_stand_in_for_a_model(lists, caplog):
    lists.hold(*(key(f"k{n}", n, "gpt-4.1", first=True) for n in range(1, 11)))
    with caplog.at_level("INFO", logger="deerflow.config.company_keys"):
        row = get_app_config().get_model_config("large")
    assert row.model_extra["api_key"] == "k1-stand-in"
    assert row.fallbacks == [f"large~k{n}" for n in range(2, 10)]
    assert "large: a key that reaches large finds no place" in caplog.text

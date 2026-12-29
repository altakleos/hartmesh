"""What the product's model handler does when a call fails, against a model provider over a socket.

Every configuration here is the product's own, read by ``get_app_config()``
from a configuration file. Company keys and provider entries are held the
way the Gateway holds them. The handler is the one
``build_lead_runtime_middlewares`` builds, in a graph with the model and the
stand-ins ``resolve_model_fallbacks`` builds. The model provider is
``support.model_provider_stand_in``: a loopback server that answers or fails
each key as a test says, and counts what it was sent.

Two model providers are held: ``signed``, whose entry tells apart the codes
``SIGNED_CODES`` lists (a spent limit, a disabled key, a retired model), and
``plain``, whose entry has none. The clients' own retries are off in these rows, so every call the stand-in
counts is one DeerFlow's handler made.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import random
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import openai
import pytest
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage
from support.model_provider_stand_in import ANSWER, LOOPBACK, ModelProviderStandIn, provider_message

import deerflow.config as config_package
from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.agents.middlewares.model_switch_middleware import ModelSwitchMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import build_lead_runtime_middlewares
from deerflow.config import company_keys
from deerflow.config.app_config import AppConfig, LlmCallConfig, get_app_config, reset_app_config
from deerflow.config.company_keys import CompanyKey
from deerflow.config.model_provider_catalog import load_providers
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.models.call_failures import UNANSWERED
from deerflow.models.factory import create_chat_model
from deerflow.models.fallbacks import resolve_model_fallbacks
from deerflow.runtime.runs.terminal import MODEL_REFUSED_ERROR_REASONS

MARKER = "marked-provider-words-4417"
SIGNED_KEY = "provider-key-signed-0001"
PLAIN_KEY = "provider-key-plain-0002"

SIGNED_CODES = {
    "limit_reached": [{"status": 429, "is": ["spend_limit_reached"], "where": "error.code"}],
    "key_refused": [{"status": 403, "is": ["key_disabled"], "where": "error.code"}],
    "model_gone": [{"status": 404, "is": ["model_retired"], "where": "error.code"}],
}
LIMIT_SIGN = {"status": 429, "body": provider_message(MARKER, code="spend_limit_reached")}
REFUSAL_SIGN = {"status": 403, "body": provider_message(MARKER, code="key_disabled")}

CONFIG = """
sandbox:
  use: test
llm_call:
  retry_max_attempts: {retries}
  retry_base_delay_ms: 0
  retry_cap_delay_ms: 0
  burst_retry_base_delay_ms: 0
models:
  - name: signed-model
    display_name: Signed Model
    model_provider: signed
    use: langchain_openai:ChatOpenAI
    model: model-a
    base_url: {base}
    api_key: {signed}
    max_retries: 0
    timeout: {timeout}
  - name: plain-model
    display_name: Plain Model
    model_provider: plain
    use: langchain_openai:ChatOpenAI
    model: model-b
    base_url: {base}
    api_key: {plain}
    max_retries: 0
    timeout: {timeout}
"""

_AMBIENT = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


def pack(root: Path) -> Path:
    """A pack with two more model providers, one with signs and one with none."""
    bundled = json.loads((Path(config_package.__file__).parent / "model_providers" / "openai.json").read_text(encoding="utf-8"))
    folder = root / "models" / "providers"
    folder.mkdir(parents=True)
    for provider_id, signs, model in (("signed", SIGNED_CODES, "model-a"), ("plain", {}, "model-b")):
        models = [{**bundled["models"][0], "id": model, "name": model}]
        entry = {**bundled, "id": provider_id, "name": provider_id.title(), "models": models, "signs": signs, "same_as": {}, "key": {**bundled["key"], "settings": [f"{provider_id.upper()}_API_KEY"]}}
        (folder / f"{provider_id}.json").write_text(json.dumps(entry), encoding="utf-8")
    return root


@pytest.fixture
def rows(tmp_path, monkeypatch):
    """The two rows as a configuration file, the model providers held, and the stand-in they call."""
    from deerflow.config import managed_models
    from deerflow.config.extensions_config import reset_extensions_config

    home = tmp_path / "home"
    home.mkdir()
    path = tmp_path / "config.yaml"
    extensions = tmp_path / "extensions_config.json"
    extensions.write_text('{"mcpServers": {}, "skills": {}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_HOME", str(home))
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(path))
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    for name in (*_AMBIENT, "DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "DEER_FLOW_PRIVATE_ENDPOINTS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(managed_models, "_cache", None)
    catalog = load_providers(pack(tmp_path / "pack"))
    assert catalog.problems == [] and {"signed", "plain"} <= set(catalog.providers)
    providers = catalog.providers
    versions = itertools.count(1)

    with ModelProviderStandIn() as stand_in:

        def configure(*, retries: int = 3, timeout: float = 5, only: str | None = None) -> None:
            text = CONFIG.format(retries=retries, timeout=timeout, base=stand_in.base_url(), signed=SIGNED_KEY, plain=PLAIN_KEY)
            if only is not None:
                # One row alone: no other model stands in for it.
                head, *entries = text.split("\n  - name: ")
                text = "\n  - name: ".join([head, *(entry for entry in entries if entry.startswith(f"{only}\n"))])
            path.write_text(text, encoding="utf-8")
            reset_app_config()
            reset_extensions_config()

        def hold(*keys: CompanyKey) -> None:
            assert company_keys.hold(keys, providers, version=next(versions))

        configure()
        hold()
        yield SimpleNamespace(path=path, providers=providers, stand_in=stand_in, hold=hold, configure=configure)
    reset_app_config()
    reset_extensions_config()


def key(id: str, sequence: int, provider: str = "signed", model: str = "model-a") -> CompanyKey:
    return CompanyKey(id=id, sequence=sequence, provider=provider, address="https://api.openai.com/v1", key=secret(id), models=(model,))


def secret(id: str) -> str:
    return f"{id}-company-secret"


def built_handler(name: str, app_config) -> LLMErrorHandlingMiddleware:
    """The model handler the lead agent's builder builds for a run of *name*."""
    chain = resolve_model_fallbacks(name, app_config=app_config)
    built = build_lead_runtime_middlewares(app_config=app_config, model_fallbacks=chain, primary_model_name=name)
    (handler,) = [middleware for middleware in built if isinstance(middleware, LLMErrorHandlingMiddleware)]
    return handler


def graph(name: str, *, deerflow: bool = False):
    app_config = get_app_config()
    model = create_chat_model(name, app_config=app_config, attach_tracing=False)
    if deerflow:
        handler = LLMErrorHandlingMiddleware(app_config=app_config, primary_model_name=name, fallback_models=resolve_model_fallbacks(name, app_config=app_config))
    else:
        handler = built_handler(name, app_config)
    return create_agent(model=model, tools=[], middleware=[handler], context_schema=dict)


_RUNS = itertools.count(1)


@pytest.mark.parametrize("asynchronous", [True, False])
def test_unanswered_turns_keep_their_place_but_skip_the_failure_on_both_calls(rows, asynchronous):
    rows.hold(key("co", 1))
    rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
    built = graph("signed-model")
    notice = AIMessage(content="skip this", additional_kwargs={"error_type": "model_failure", "deerflow_error_fallback": True})
    messages = [HumanMessage(content="first"), notice, HumanMessage(content="second")]
    given = {"messages": messages}
    context = {"thread_id": "thread-1", "run_id": "run-new"}
    result = asyncio.run(built.ainvoke(given, context=context)) if asynchronous else built.invoke(given, context=context)
    assert result["messages"][1] == notice
    assert result["messages"][-1].content == ANSWER
    assert len(rows.stand_in.calls) == 2
    for call in rows.stand_in.calls:
        assert call.body["messages"] == [{"role": "user", "content": "first"}, {"role": "user", "content": "second"}]


def ask(built) -> tuple[AIMessage, list[dict]]:
    """The run's last message, and the custom events it streamed."""
    custom: list[dict] = []
    final = None
    # A run of its own each time: what one run found failing is not the next one's.
    context = {"thread_id": "thread-1", "run_id": f"run-{next(_RUNS)}"}
    for mode, chunk in built.stream({"messages": [HumanMessage(content="hello")]}, context=context, stream_mode=["values", "custom"]):
        if mode == "custom":
            custom.append(chunk)
        else:
            final = chunk
    return final["messages"][-1], custom


async def aask(built) -> tuple[AIMessage, list[dict]]:
    """``ask`` through the graph's async path, which calls the handler's ``awrap_model_call``."""
    custom: list[dict] = []
    final = None
    async for mode, chunk in built.astream({"messages": [HumanMessage(content="hello")]}, context={"thread_id": "thread-1", "run_id": "run-1"}, stream_mode=["values", "custom"]):
        if mode == "custom":
            custom.append(chunk)
        else:
            final = chunk
    return final["messages"][-1], custom


def assert_marked(message: AIMessage, cls: str, sentence: str) -> None:
    assert message.content == sentence
    kwargs = message.additional_kwargs
    assert kwargs["deerflow_error_fallback"] is True
    assert (kwargs["error_reason"], kwargs["error_detail"]) == (cls, sentence)
    assert kwargs["error_type"] == "model_failure"


def not_accepted(model: str) -> str:
    return f"{model} did not accept this message. Change it, choose another model, or start a new chat."


# --- A sign switches at once; no sign does not -----------------------------


def test_a_limit_sign_skips_to_the_rows_second_key(rows):
    rows.hold(key("co", 1))
    rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)

    message, custom = ask(graph("signed-model"))

    assert message.content == ANSWER
    # The first key is asked once: the sign skips DeerFlow's retries.
    assert rows.stand_in.keys_asked() == [SIGNED_KEY, secret("co")]
    # Nothing is said about it: no retry notice, no notice of a switch.
    assert custom == []


def test_signed_403_switches_unsigned_403_ends(rows):
    rows.hold(key("co", 1), key("co-plain", 2, "plain", "model-b"))
    rows.stand_in.fail(SIGNED_KEY, **REFUSAL_SIGN)
    message, custom = ask(graph("signed-model"))
    assert message.content == ANSWER and custom == []
    assert rows.stand_in.keys_asked() == [SIGNED_KEY, secret("co")]

    # The same status with no sign, from either model provider: no later entry is asked.
    for name, first_key in (("signed-model", SIGNED_KEY), ("plain-model", PLAIN_KEY)):
        rows.stand_in.calls.clear()
        rows.stand_in.fail(first_key, status=403, body=provider_message(MARKER, code="forbidden"))
        message, _ = ask(graph(name))
        assert_marked(message, "key_refused", UNANSWERED)
        assert rows.stand_in.keys_asked() == [first_key]


@pytest.mark.parametrize(
    ("failure", "cls"),
    [
        ({"status": 429, "body": provider_message(MARKER, code="insufficient_quota")}, "limit_reached"),
        ({"status": 402, "body": provider_message(MARKER, code="payment_required")}, "key_refused"),
    ],
    ids=["quota-429", "402"],
)
def test_unsigned_quota_429_and_402_end_on_the_first_key(rows, failure, cls):
    rows.hold(key("co-plain", 1, "plain", "model-b"))
    rows.stand_in.fail(PLAIN_KEY, **failure)

    message, custom = ask(graph("plain-model"))

    assert_marked(message, cls, UNANSWERED)
    assert rows.stand_in.keys_asked() == [PLAIN_KEY]
    assert custom == []


def test_a_rate_limit_without_a_code_is_retried_then_switched_as_before(rows):
    rows.hold(key("co-plain", 1, "plain", "model-b"))
    rows.stand_in.fail(PLAIN_KEY, status=429, body=provider_message(MARKER))

    message, custom = ask(graph("plain-model"))

    assert message.content == ANSWER
    assert rows.stand_in.keys_asked() == [PLAIN_KEY] * 3 + [secret("co-plain")]
    assert [event["type"] for event in custom] == ["llm_retry", "llm_retry"]


def test_a_gone_model_switches_at_once(rows):
    rows.hold(key("co", 1))
    rows.stand_in.fail(SIGNED_KEY, status=404, body=provider_message(MARKER, code="model_retired"))
    message, _ = ask(graph("signed-model"))
    assert message.content == ANSWER
    assert rows.stand_in.keys_asked() == [SIGNED_KEY, secret("co")]


# --- Refusals and rejections through the row's keys -------------------------


@pytest.mark.parametrize("status", [402, 403, 451])
@pytest.mark.parametrize("own_key", [True, False], ids=["own-key", "other-key"])
def test_unsigned_402_403_451_use_unanswered(rows, status, own_key):
    rows.hold(key("co-1", 1), key("co-2", 2))
    if own_key:
        failing, expected_keys = SIGNED_KEY, [SIGNED_KEY]
    else:
        rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
        failing, expected_keys = secret("co-1"), [SIGNED_KEY, secret("co-1")]
    rows.stand_in.fail(failing, status=status, body=provider_message(MARKER, code="refused"))

    message, _ = ask(graph("signed-model"))

    assert_marked(message, "key_refused", UNANSWERED)
    assert "did not accept" not in message.content
    # No later key is asked: the next one may share the refused account.
    assert rows.stand_in.keys_asked() == expected_keys


@pytest.mark.parametrize("status", [400, 413, 422])
def test_400_413_422_from_the_asked_row_name_its_model(rows, status):
    rows.hold(key("co-1", 1))
    rows.stand_in.fail(SIGNED_KEY, status=status, body=provider_message(MARKER, code="bad_request"))

    message, _ = ask(graph("signed-model"))

    assert_marked(message, "rejected_request", not_accepted("Signed Model"))
    assert message.additional_kwargs["error_model"] == "Signed Model"
    assert rows.stand_in.keys_asked() == [SIGNED_KEY]


@pytest.mark.parametrize(
    ("failure", "cls", "told"),
    [
        (LIMIT_SIGN, "limit_reached", UNANSWERED),
        ({"status": 400, "body": provider_message(MARKER, code="bad_request")}, "rejected_request", not_accepted("Signed Model")),
    ],
    ids=["limit-sign", "rejection"],
)
def test_a_handler_told_its_row_after_building_reads_that_rows_signs_and_name(rows, failure, cls, told):
    """With no chain DeerFlow's builder is not told the row; the lead agent names it with ``ask`` afterwards."""
    rows.stand_in.fail(SIGNED_KEY, **failure)
    app_config = get_app_config()
    (handler,) = _handlers_of(build_lead_runtime_middlewares(app_config=app_config))
    assert handler.asked_model is None

    handler.ask("signed-model")
    model = create_chat_model("signed-model", app_config=app_config, attach_tracing=False)
    message, _ = ask(create_agent(model=model, tools=[], middleware=[handler], context_schema=dict))

    assert_marked(message, cls, told)
    assert rows.stand_in.keys_asked() == [SIGNED_KEY]


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_the_journal_reads_a_stand_in_by_its_own_providers_signs(rows, mode):
    """A stand-in at another model provider: the run's journal reads each call by the provider of the entry called."""
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal

    configured = CONFIG.format(retries=3, timeout=5, base=rows.stand_in.base_url(), signed=SIGNED_KEY, plain=PLAIN_KEY)
    rows.path.write_text(configured.replace("    model: model-b\n", "    model: model-b\n    fallbacks: [signed-model]\n"), encoding="utf-8")
    reset_app_config()
    rows.stand_in.fail(PLAIN_KEY, status=404, body=provider_message(MARKER, code="model_not_found"))
    rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
    built = graph("plain-model")
    store = MemoryRunEventStore()
    journal = RunJournal("run-1", "thread-1", store, flush_threshold=100)
    inputs = {"messages": [HumanMessage(content="hello")]}
    options = {"config": {"callbacks": [journal]}, "context": {"thread_id": "thread-1", "run_id": "run-1"}}

    if mode == "async":

        async def go():
            answered = await built.ainvoke(inputs, **options)
            await journal.flush()
            return answered

        final = asyncio.run(go())
    else:
        final = built.invoke(inputs, **options)
        asyncio.run(journal.flush())

    assert rows.stand_in.keys_asked() == [PLAIN_KEY, SIGNED_KEY]
    assert final["messages"][-1].additional_kwargs["error_reason"] == "limit_reached"
    failed = [event for event in asyncio.run(store.list_events("thread-1", "run-1")) if event["event_type"] == "llm.error"]
    # The stand-in's limit sign is only in the signed provider's entry.
    assert [(event["content"], event["metadata"]["class_from"]) for event in failed] == [("no_longer_offered", "signs"), ("limit_reached", "signs")]


def _handlers_of(built) -> list:
    return [middleware for middleware in built if isinstance(middleware, LLMErrorHandlingMiddleware)]


@pytest.mark.parametrize("status", [400, 413, 422])
def test_a_rejection_through_the_rows_other_key_ends_the_message(rows, status):
    """Another key of the row, at the row's listed provider, calls that very model: its rejection is the asked model's, and nothing more is tried."""
    rows.hold(key("co-1", 1), key("co-2", 2))
    rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
    rows.stand_in.fail(secret("co-1"), status=status, body=provider_message(MARKER, code="bad_request"))

    message, _ = ask(graph("signed-model"))

    assert_marked(message, "rejected_request", not_accepted("Signed Model"))
    assert rows.stand_in.keys_asked() == [SIGNED_KEY, secret("co-1")]


def _hold_a_different_companys_key_for_the_model(rows, *, first: bool) -> None:
    """The row ``signed-model`` with a key at ``plain`` that ``same_as`` maps to the same model, and one more at ``signed``."""
    plain = rows.providers["plain"].model_copy(update={"same_as": {"model-a-alt": "signed:model-a"}})
    elsewhere = CompanyKey(id="co-plain", sequence=1, provider="plain", address=rows.stand_in.base_url(), key=secret("co-plain"), models=("model-a-alt",), first=first, own_address=False)
    assert company_keys.hold((elsewhere, key("co-2", 2)), {**rows.providers, "plain": plain}, version=900 + first)


@pytest.mark.parametrize("first", [False, True], ids=["asked-later", "asked-first"])
def test_a_different_companys_key_rejecting_asks_the_next(rows, first):
    """A key ``same_as`` joined from a different company answers to that company's rules: its rejection is a stand-in's, first in line or not."""
    _hold_a_different_companys_key_for_the_model(rows, first=first)
    if not first:
        rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
    rows.stand_in.fail(secret("co-plain"), status=400, body=provider_message(MARKER, code="bad_request"))

    message, _ = ask(graph("signed-model"))

    assert message.content == ANSWER
    assert rows.stand_in.keys_asked() == ([secret("co-plain"), SIGNED_KEY] if first else [SIGNED_KEY, secret("co-plain"), secret("co-2")])


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_stand_in_whose_window_is_too_small_asks_the_next(rows, mode):
    """The next place may hold a model with a larger window, so an overflow there ends no message."""
    _hold_a_different_companys_key_for_the_model(rows, first=True)
    rows.stand_in.fail(secret("co-plain"), status=400, body=provider_message("This model's maximum context length is 4096 tokens", code="context_length_exceeded"))

    built = graph("signed-model")
    message, _ = ask(built) if mode == "sync" else asyncio.run(aask(built))

    assert message.content == ANSWER
    assert rows.stand_in.keys_asked() == [secret("co-plain"), SIGNED_KEY]


def test_the_listed_providers_rejection_names_the_model_though_a_stand_in_rejected_first(rows):
    """The different company's key rejects first; then the listed provider's key rejects, which ends the call naming the model."""
    _hold_a_different_companys_key_for_the_model(rows, first=True)
    rows.stand_in.fail(secret("co-plain"), status=400, body=provider_message(MARKER, code="bad_request"))
    rows.stand_in.fail(SIGNED_KEY, status=422, body=provider_message(MARKER, code="unprocessable"))

    message, _ = ask(graph("signed-model"))

    assert_marked(message, "rejected_request", not_accepted("Signed Model"))
    # The listed provider's key rejected too: nothing after it is asked.
    assert rows.stand_in.keys_asked() == [secret("co-plain"), SIGNED_KEY]


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_stand_in_rows_rejection_after_the_asked_row_did_not_answer_names_no_model(rows, mode):
    """Plain does not answer, then Signed, standing in, rejects: that is not Plain's verdict, so no model is named."""
    rows.configure(retries=2)
    rows.stand_in.fail(PLAIN_KEY, status=503, body=None)
    rows.stand_in.fail(SIGNED_KEY, status=400, body=provider_message(MARKER, code="bad_request"))

    message, _ = ask(graph("plain-model")) if mode == "sync" else asyncio.run(aask(graph("plain-model")))

    # The class follows the sentence: Plain's own failure, never a rejection.
    assert_marked(message, "did_not_answer", UNANSWERED)
    assert rows.stand_in.keys_asked() == [PLAIN_KEY, PLAIN_KEY, SIGNED_KEY]


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_stand_in_rows_rejection_after_the_asked_rows_limit_keeps_the_limit(rows, mode):
    """Signed reaches its limit, then Plain, standing in, rejects: the message is Signed's, and so is the run's stop."""
    rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
    rows.stand_in.fail(PLAIN_KEY, status=400, body=provider_message(MARKER, code="bad_request"))

    message, _ = ask(graph("signed-model")) if mode == "sync" else asyncio.run(aask(graph("signed-model")))

    assert_marked(message, "limit_reached", UNANSWERED)
    # The sentence names no model, so the message carries none.
    assert "error_model" not in message.additional_kwargs
    assert rows.stand_in.keys_asked() == [SIGNED_KEY, PLAIN_KEY]


def _hold_a_row_no_list_offers(rows) -> None:
    """No list names ``model-z``, so its keys make up ``signed:model-z`` by themselves: two at ``signed``, and between them one at ``plain`` that ``same_as`` maps onto it."""
    plain = rows.providers["plain"].model_copy(update={"same_as": {"model-z-alt": "signed:model-z"}})

    def at_the_stand_in(id: str, sequence: int, provider: str, model: str) -> CompanyKey:
        return CompanyKey(id=id, sequence=sequence, provider=provider, address=rows.stand_in.base_url(), key=secret(id), models=(model,), own_address=False)

    keys = (at_the_stand_in("co-z1", 1, "signed", "model-z"), at_the_stand_in("co-z2", 2, "plain", "model-z-alt"), at_the_stand_in("co-z3", 3, "signed", "model-z"))
    assert company_keys.hold(keys, {**rows.providers, "plain": plain}, version=950)


def test_a_row_no_list_offers_takes_its_provider_from_its_first_key(rows):
    """The first key, at ``signed``, makes the row's own call: its rejection ends the message."""
    _hold_a_row_no_list_offers(rows)
    rows.stand_in.fail(secret("co-z1"), status=400, body=provider_message(MARKER, code="bad_request"))

    message, _ = ask(graph("signed:model-z"))

    assert_marked(message, "rejected_request", not_accepted("model-z"))
    assert rows.stand_in.keys_asked() == [secret("co-z1")]


def test_in_a_row_no_list_offers_another_companys_key_rejecting_asks_the_next(rows):
    _hold_a_row_no_list_offers(rows)
    # A refused key's sign: unlike a 429, a 403 gets no second try from the client itself.
    rows.stand_in.fail(secret("co-z1"), status=403, body=provider_message(MARKER, code="key_disabled"))
    rows.stand_in.fail(secret("co-z2"), status=400, body=provider_message(MARKER, code="bad_request"))

    message, _ = ask(graph("signed:model-z"))

    assert message.content == ANSWER
    assert rows.stand_in.keys_asked() == [secret("co-z1"), secret("co-z2"), secret("co-z3")]


# --- A single entry: DeerFlow's own calls, marked with the handler's class ---


KINDS = [
    ({"status": 401, "body": provider_message(MARKER, code="invalid_api_key")}, "key_refused", None),
    ({"status": 402, "body": provider_message(MARKER)}, "key_refused", None),
    ({"status": 403, "body": provider_message(MARKER)}, "key_refused", None),
    ({"status": 451, "body": provider_message(MARKER)}, "key_refused", None),
    ({"status": 404, "body": provider_message(MARKER)}, "no_longer_offered", None),
    ({"status": 400, "body": provider_message(MARKER)}, "rejected_request", "Plain Model"),
    ({"status": 413, "body": provider_message(MARKER)}, "rejected_request", "Plain Model"),
    ({"status": 422, "body": provider_message(MARKER)}, "rejected_request", "Plain Model"),
    ({"status": 429, "body": provider_message(MARKER, code="insufficient_quota")}, "limit_reached", None),
    ({"status": 429, "body": provider_message(MARKER)}, "did_not_answer", None),
    ({"status": 500, "body": provider_message(MARKER)}, "did_not_answer", None),
    ({"status": 503, "body": None}, "did_not_answer", None),
    (None, "did_not_answer", None),
]


@pytest.mark.parametrize(("failure", "cls", "rejected_by"), KINDS, ids=[f"{kind[0]['status'] if kind[0] else 'silence'}-{kind[1]}" for kind in KINDS])
def test_single_entry_failure_makes_deerflows_calls_and_marks_its_class(rows, failure, cls, rejected_by):
    rows.configure(timeout=0.3 if failure is None else 5, only="plain-model")
    if failure is None:
        rows.stand_in.silent(PLAIN_KEY)
    else:
        rows.stand_in.fail(PLAIN_KEY, **failure)

    before, _ = ask(graph("plain-model", deerflow=True))
    calls_before = rows.stand_in.keys_asked()
    rows.stand_in.calls.clear()
    message, _ = ask(graph("plain-model"))

    assert before.additional_kwargs["deerflow_error_fallback"] is True
    assert rows.stand_in.keys_asked() == calls_before
    assert_marked(message, cls, not_accepted(rejected_by) if rejected_by else UNANSWERED)


def test_single_entry_limit_sign_skips_retries(rows):
    rows.configure(only="signed-model")
    rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
    message, custom = ask(graph("signed-model"))
    assert_marked(message, "limit_reached", UNANSWERED)
    assert rows.stand_in.keys_asked() == [SIGNED_KEY]
    assert custom == []


# --- DeerFlow's retries are kept ---------------------------------------------


def _request() -> httpx.Request:
    return httpx.Request("POST", "http://127.0.0.1:1/v1/chat/completions")


def _status_error(cls, status: int, *, code: str | None = None, headers: dict | None = None):
    body = provider_message(MARKER, code=code)
    response = httpx.Response(status, json=body, headers=headers or {}, request=_request())
    return cls(MARKER, response=response, body=body["error"])


def _stream_chunk_timeout():
    from langchain_openai.chat_models._client_utils import StreamChunkTimeoutError

    return StreamChunkTimeoutError(1.0)


RETRIED = {
    "5xx-retry-after": lambda: _status_error(openai.InternalServerError, 500, headers={"retry-after": "2"}),
    "429": lambda: _status_error(openai.RateLimitError, 429),
    "429-rate-limit-code": lambda: _status_error(openai.RateLimitError, 429, code="rate_limit_exceeded"),
    "429-burst-rate": lambda: _status_error(openai.RateLimitError, 429, code="limit_burst_rate"),
    "503-retry-after-ms": lambda: _status_error(openai.APIStatusError, 503, headers={"retry-after-ms": "1500"}),
    "read-timeout": lambda: httpx.ReadTimeout(MARKER),
    "client-timeout": lambda: openai.APITimeoutError(request=_request()),
    "connection": lambda: openai.APIConnectionError(message=MARKER, request=_request()),
    "no-status": lambda: openai.APIError(MARKER, _request(), body=None),
    "stream-chunk-timeout": _stream_chunk_timeout,
    "timeout": lambda: TimeoutError(MARKER),
    # Not raised: the model answered nothing, which DeerFlow's loop turns into its own error.
    "empty-response": lambda: AIMessage(content="", response_metadata={"finish_reason": "stop"}),
}


def _attempts(middleware, make_error, monkeypatch) -> tuple[int, list[float], list[dict]]:
    calls = 0
    waits: list[float] = []
    events: list[dict] = []
    monkeypatch.setattr("time.sleep", waits.append)
    monkeypatch.setattr("langgraph.config.get_stream_writer", lambda: events.append)

    def handler(_request):
        nonlocal calls
        calls += 1
        outcome = make_error()
        if isinstance(outcome, AIMessage):
            return outcome
        raise outcome

    result = middleware.wrap_model_call(SimpleNamespace(), handler)
    assert result.additional_kwargs["deerflow_error_fallback"] is True
    return calls, waits, [(event["type"], event["attempt"], event["max_attempts"], event["reason"]) for event in events]


@pytest.mark.parametrize("kind", list(RETRIED))
def test_every_reason_deerflow_retries_keeps_its_attempts(kind, monkeypatch):
    monkeypatch.setattr(random, "randint", lambda low, high: high)
    app_config = AppConfig(sandbox=SandboxConfig(use="test"), llm_call=LlmCallConfig(retry_max_attempts=4, retry_base_delay_ms=100, retry_cap_delay_ms=900, burst_retry_base_delay_ms=300))

    expected = _attempts(LLMErrorHandlingMiddleware(app_config=app_config), RETRIED[kind], monkeypatch)
    observed = _attempts(ModelSwitchMiddleware(app_config=app_config), RETRIED[kind], monkeypatch)

    assert observed == expected
    assert expected[0] > 1


# --- Errors DeerFlow does not read as a refusal --------------------------------


def _unit_config() -> AppConfig:
    return AppConfig(sandbox=SandboxConfig(use="test"), llm_call=LlmCallConfig(retry_max_attempts=3, retry_base_delay_ms=0, retry_cap_delay_ms=0, burst_retry_base_delay_ms=0))


def _quiet(monkeypatch) -> None:
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    monkeypatch.setattr("langgraph.config.get_stream_writer", lambda: lambda _event: None)


def _raised_while(outer: BaseException, inner: BaseException, *, cause: bool) -> BaseException:
    try:
        try:
            raise inner
        except BaseException as handled:
            if cause:
                raise outer from handled
            raise outer
    except BaseException as raised:
        return raised


def _stream_error_after_200():
    """What a client raises for an error event inside a stream whose response was a 200."""
    import anthropic

    body = {"type": "error", "error": {"type": "overloaded_error", "message": MARKER}}
    return anthropic.Anthropic(api_key="stand-in-client-key")._make_status_error(f"{body}", body=body, response=httpx.Response(200, request=_request()))


NOT_REFUSALS = {
    "stream-error-after-200": _stream_error_after_200,
    "server-error-behind-a-wrapper": lambda: _raised_while(RuntimeError("wrapper"), _status_error(openai.InternalServerError, 503), cause=True),
    "timeout-while-handling-a-401": lambda: _raised_while(TimeoutError("read timed out"), _status_error(openai.AuthenticationError, 401), cause=False),
    # A client that wraps every error it gets (langchain_google_genai does): DeerFlow retries these statuses.
    "rate-limit-behind-a-wrapper": lambda: _raised_while(RuntimeError("wrapper"), _status_error(openai.RateLimitError, 429, code="RESOURCE_EXHAUSTED"), cause=True),
    "request-timeout-behind-a-wrapper": lambda: _raised_while(RuntimeError("wrapper"), _status_error(openai.APIStatusError, 408), cause=True),
    "conflict-behind-a-wrapper": lambda: _raised_while(RuntimeError("wrapper"), _status_error(openai.ConflictError, 409), cause=True),
}


@pytest.mark.parametrize("kind", list(NOT_REFUSALS))
def test_an_error_deerflow_does_not_read_as_a_refusal_ends_as_on_main(kind, monkeypatch):
    _quiet(monkeypatch)

    def attempts(middleware) -> tuple[int, dict]:
        calls = 0

        def handler(_request):
            nonlocal calls
            calls += 1
            raise NOT_REFUSALS[kind]()

        result = middleware.wrap_model_call(SimpleNamespace(), handler)
        return calls, result.additional_kwargs

    deerflow_calls, deerflows = attempts(LLMErrorHandlingMiddleware(app_config=_unit_config()))
    calls, ours = attempts(ModelSwitchMiddleware(app_config=_unit_config()))

    assert calls == deerflow_calls
    assert ours["error_reason"] == "did_not_answer"
    # The run's stop reason is main's: model_refused only for DeerFlow's quota or auth.
    assert (ours["error_reason"] in MODEL_REFUSED_ERROR_REASONS) == (deerflows["error_reason"] in {"quota", "auth"})


# --- One call's failure, read by the hook --------------------------------------


def _hook_request(model) -> SimpleNamespace:
    return SimpleNamespace(model=model, runtime=SimpleNamespace(context={}))


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
def test_the_hook_raises_its_own_error_with_nothing_of_the_original(rows, asynchronous, caplog):
    import asyncio

    from langchain_openai import ChatOpenAI

    from deerflow.models.call_failures import ModelCallFailed

    rows.hold(key("co", 1))
    app_config = get_app_config()
    handler = built_handler("signed-model", app_config)
    model = ChatOpenAI(model="model-a", api_key=SIGNED_KEY, base_url=rows.stand_in.base_url(), max_retries=0)
    body = provider_message(MARKER, code="spend_limit_reached")
    body["error"]["message"] = body["error"]["message"].replace("<the key sent>", SIGNED_KEY)
    response = httpx.Response(429, json=body, headers={"retry-after": "3"}, request=_request())

    def fail(_request):
        raise openai.RateLimitError(body["error"]["message"], response=response, body=body["error"])

    async def afail(_request):
        fail(_request)

    caplog.set_level("DEBUG")
    with pytest.raises(ModelCallFailed) as raised:
        if asynchronous:
            asyncio.run(handler._bounded_model_call(_hook_request(model), afail))
        else:
            handler._bounded_model_call_sync(_hook_request(model), fail)

    error = raised.value
    assert error.__cause__ is None and error.__context__ is None
    assert (error.entry, error.asked, error.cls, error.status_code, error.stand_in_left) == ("signed-model", True, "limit_reached", 429, True)
    assert error.failure.sign == "limit_reached"
    assert error.deerflow == (True, "transient")
    assert error.response.headers.get("retry-after") == "3"
    assert MARKER not in str(error) and MARKER not in repr(vars(error))
    (line,) = [record for record in caplog.records if record.name.endswith("model_switch_middleware")]
    text = line.getMessage()
    assert "signed-model" in text and "429" in text and "spend_limit_reached" in text and MARKER in text
    assert SIGNED_KEY not in text
    assert line.exc_info is None and line.stack_info is None


def test_a_bug_in_the_code_around_the_call_is_logged_with_its_type_and_traceback(monkeypatch, caplog):
    _quiet(monkeypatch)
    caplog.set_level(logging.DEBUG)

    def convert_messages():
        raise TypeError("unsupported content block at index 3")

    def handler(_request):
        convert_messages()

    result = ModelSwitchMiddleware(app_config=_unit_config()).wrap_model_call(SimpleNamespace(), handler)

    assert result.additional_kwargs["error_reason"] == "did_not_answer"
    (line,) = [record for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert "TypeError" in line.getMessage()
    # The traceback, formatted and scrubbed of the call's key, is part of the line.
    assert "convert_messages" in _logged([line])


@pytest.mark.parametrize("shape", ["raised-while-handling", "two-causes-down"])
def test_a_bug_over_a_refusal_logs_no_traceback_holding_the_providers_words(monkeypatch, caplog, shape):
    """The class is read from the error and its direct cause; the log keeps out every error a traceback would print."""
    _quiet(monkeypatch)
    caplog.set_level(logging.DEBUG)
    refused = _status_error(openai.PermissionDeniedError, 403, code="forbidden")
    if shape == "raised-while-handling":
        bug = _raised_while(TypeError("cleanup failed"), refused, cause=False)
    else:
        bug = _raised_while(TypeError("bad reply"), _raised_while(ValueError("parse"), refused, cause=True), cause=True)

    def handler(_request):
        raise bug

    result = ModelSwitchMiddleware(app_config=_unit_config()).wrap_model_call(SimpleNamespace(), handler)

    assert result.additional_kwargs["error_reason"] == "did_not_answer"
    lines = [record for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert lines
    for line in lines:
        told = line.getMessage() + ("".join(traceback.format_exception(*line.exc_info)) if line.exc_info else "")
        assert MARKER not in told
        assert line.getMessage().startswith("Model call to the model asked failed (TypeError, over a model provider's error: HTTP 403, code forbidden; stand-in left: no)")


def _logged(records) -> str:
    """Every line logged, each with its traceback as a log handler would print it."""
    return "\n".join(record.getMessage() + ("\n" + "".join(traceback.format_exception(*record.exc_info)) if record.exc_info else "") for record in records)


def test_a_database_error_around_the_call_keeps_its_type_and_traceback(monkeypatch, caplog):
    """A text ``code`` on an error no provider sent (every SQLAlchemy error has one) is not a provider's answer."""
    from sqlalchemy.exc import OperationalError

    _quiet(monkeypatch)
    caplog.set_level(logging.DEBUG)

    def write_usage_row():
        raise OperationalError("UPDATE usage SET n = n + 1", {}, Exception("database is locked"))

    def handler(_request):
        write_usage_row()

    result = ModelSwitchMiddleware(app_config=_unit_config()).wrap_model_call(SimpleNamespace(), handler)

    assert result.additional_kwargs["error_reason"] == "did_not_answer"
    told = _logged(caplog.records)
    assert "OperationalError" in told and "write_usage_row" in told


POOL_FULL = "QueuePool limit of size 5 overflow 10 reached, connection timed out"


def test_a_pool_timeout_around_the_call_keeps_its_type_and_frames(monkeypatch, caplog):
    """Silence is read from a type's name, which a database pool's ``TimeoutError`` shares: its type and frames are logged too."""
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    _quiet(monkeypatch)
    caplog.set_level(logging.DEBUG)

    def take_a_connection():
        # The text is named, so the frame's source line does not print it.
        raise PoolTimeout(POOL_FULL)

    def handler(_request):
        take_a_connection()

    result = ModelSwitchMiddleware(app_config=_unit_config(), asked_model="a").wrap_model_call(_Request(model=object(), runtime=SimpleNamespace(context={})), handler)

    assert result.additional_kwargs["error_reason"] == "did_not_answer"
    lines = [record.getMessage() for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert lines and all(line.startswith("Model call to a failed (no answer, no code, TimeoutError;") for line in lines)
    assert all("take_a_connection" in line and "QueuePool" not in line for line in lines)


def test_the_frames_logged_for_silence_alone_leave_out_the_calls_key(monkeypatch, caplog):
    """Frames print their source lines; one that holds the call's own key prints it removed."""
    from pydantic import SecretStr
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    _quiet(monkeypatch)
    caplog.set_level(logging.DEBUG)

    def take_a_connection():
        raise PoolTimeout(POOL_FULL)  # key pool-frame-key-0001 on this line

    def handler(_request):
        take_a_connection()

    model = SimpleNamespace(api_key=SecretStr("pool-frame-key-0001"))
    ModelSwitchMiddleware(app_config=_unit_config(), asked_model="a").wrap_model_call(_Request(model=model, runtime=SimpleNamespace(context={})), handler)

    lines = [record.getMessage() for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert lines and all("take_a_connection" in line for line in lines)
    assert not any("pool-frame-key-0001" in line for line in lines)


def test_an_error_object_in_a_200_answer_is_logged_without_the_key(monkeypatch, caplog):
    """``langchain_openai`` raises ``ValueError(response["error"])`` for an HTTP 200 carrying an error object."""
    from pydantic import SecretStr

    _quiet(monkeypatch)
    caplog.set_level(logging.DEBUG)
    sent = "provider-key-sent-0003"

    def read_reply():
        raise ValueError({"message": f"{MARKER}: upstream rejected the key {sent}", "code": 502})

    def handler(_request):
        read_reply()

    request = SimpleNamespace(model=SimpleNamespace(openai_api_key=SecretStr(sent)))
    result = ModelSwitchMiddleware(app_config=_unit_config()).wrap_model_call(request, handler)

    assert result.additional_kwargs["error_reason"] == "did_not_answer"
    told = _logged(caplog.records)
    assert sent not in told
    # The error object is the provider's answer: its code, and its words in the handler's line alone, with no traceback.
    (line,) = [record for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert "no HTTP status, code 502" in line.getMessage() and MARKER in line.getMessage()
    assert line.exc_info is None and "Traceback" not in line.getMessage()


@pytest.mark.parametrize("wrapped", [False, True], ids=["direct", "behind-a-wrapper"])
def test_deerflows_rate_limit_hints_read_the_handlers_error_as_the_clients(wrapped, monkeypatch):
    """DeerFlow shares a 429's wait with request admission, and waits itself, by the error it is given: as before."""
    from deerflow.agents.middlewares import llm_error_handling_middleware as deerflow
    from deerflow.models.call_failures import ModelCallFailed, failure_class

    _quiet(monkeypatch)

    def clients_error():
        limited = _status_error(openai.RateLimitError, 429, headers={"retry-after": "7"})
        return _raised_while(RuntimeError("wrapper"), limited, cause=True) if wrapped else limited

    def handler(_request):
        raise clients_error()

    with pytest.raises(ModelCallFailed) as raised:
        ModelSwitchMiddleware(app_config=_unit_config())._bounded_model_call_sync(_hook_request(None), handler)

    original = clients_error()
    assert deerflow._extract_status_code(raised.value) == deerflow._extract_status_code(original)
    assert deerflow._extract_retry_after_ms(raised.value) == deerflow._extract_retry_after_ms(original)
    # The status the handler read is kept for the run's records.
    assert raised.value.failure.status == 429 and failure_class(raised.value)[1] == 429


def test_a_bug_over_a_refusal_still_logs_where_it_was_raised(monkeypatch, caplog):
    """The traceback is withheld for the provider's text inside it; the bug's own frames are still logged."""
    _quiet(monkeypatch)
    caplog.set_level(logging.DEBUG)

    def convert_reply():
        raise KeyError("usage")

    def handler(_request):
        try:
            raise _status_error(openai.RateLimitError, 429, code="rate_limited")
        except openai.RateLimitError:
            convert_reply()

    ModelSwitchMiddleware(app_config=_unit_config()).wrap_model_call(SimpleNamespace(), handler)

    told = _logged(caplog.records)
    assert MARKER not in told
    assert "KeyError" in told and "convert_reply" in told


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_failure_raised_while_a_caller_handles_a_providers_error_does_not_carry_it(mode, monkeypatch, caplog):
    """The handler's own error carries no context, so a provider error its caller was handling is not printed with it."""
    _quiet(monkeypatch)
    caplog.set_level(logging.DEBUG)
    outer_words = "outer-provider-words-5531"
    outer_body = {"error": {"message": outer_words, "code": "invalid_api_key"}}
    outer = openai.AuthenticationError(outer_words, response=httpx.Response(401, json=outer_body, request=_request()), body=outer_body["error"])
    middleware = ModelSwitchMiddleware(app_config=_unit_config())

    def handler(_request):
        raise _status_error(openai.InternalServerError, 503)

    async def ahandler(_request):
        handler(_request)

    async def asleep(_seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", asleep)
    try:
        raise outer
    except openai.AuthenticationError:
        if mode == "async":
            asyncio.run(middleware.awrap_model_call(SimpleNamespace(), ahandler))
        else:
            middleware.wrap_model_call(SimpleNamespace(), handler)

    assert outer_words not in _logged(caplog.records)


class _Request(SimpleNamespace):
    def override(self, **changes):
        return _Request(**{**vars(self), **changes})


def _wrap(middleware: ModelSwitchMiddleware, mode: str, handler, request):
    """One model call through the handler's sync or async hook."""
    if mode == "sync":
        return middleware.wrap_model_call(request, handler)

    async def ahandler(called_request):
        return handler(called_request)

    return asyncio.run(middleware.awrap_model_call(request, ahandler))


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_stand_in_is_known_by_its_model_when_the_run_has_no_context(monkeypatch, caplog, mode):
    """Without a run context DeerFlow keeps the switch in its own loop: the hook knows each call by its model."""
    _quiet(monkeypatch)
    caplog.set_level(logging.WARNING)
    first, second = object(), object()
    fallbacks = (SimpleNamespace(name="b", model=first), SimpleNamespace(name="c", model=second))
    middleware = ModelSwitchMiddleware(app_config=_unit_config(), primary_model_name="a", fallback_models=fallbacks, asked_model="a")
    called = []

    def handler(request):
        called.append(request.model)
        if request.model == "asked-model":
            raise _status_error(openai.NotFoundError, 404)
        raise _status_error(openai.BadRequestError, 400)

    result = _wrap(middleware, mode, handler, _Request(model="asked-model", runtime=SimpleNamespace(context=None)))

    # Another row's rejection asks the next stand-in. The asked model was gone, so no rejection speaks for it,
    # and the message carries the asked model's own class.
    assert called == ["asked-model", first, second]
    assert_marked(result, "no_longer_offered", UNANSWERED)
    entries = [record.getMessage().split(" failed")[0] for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert entries == ["Model call to a", "Model call to b", "Model call to c"]


class _AskedRowFirstThroughAnotherCompany:
    """Row ``a`` is listed at the provider ``own``, yet its entry ``a`` is a key at ``relay``; ``b`` and ``c`` are rows of their own."""

    def __init__(self) -> None:
        self._base = _unit_config()

    def __getattr__(self, name: str):
        return getattr(self._base, name)

    def get_model_config(self, name: str):
        return SimpleNamespace(model_extra={"model_provider": "relay" if name == "a" else None}, display_name=name.upper())

    def row_of(self, name: str) -> str:
        return name

    def listed_models(self) -> list:
        return [SimpleNamespace(name="a", model_extra={"model_provider": "own"})]


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_when_every_place_in_the_line_rejects_the_first_rejection_names_its_model(monkeypatch, mode):
    """Each place rejects and none is the asked model's own call, so the earliest of them is told, not the last."""
    _quiet(monkeypatch)
    first, second = object(), object()
    fallbacks = (SimpleNamespace(name="b", model=first), SimpleNamespace(name="c", model=second))
    middleware = ModelSwitchMiddleware(app_config=_AskedRowFirstThroughAnotherCompany(), primary_model_name="a", fallback_models=fallbacks, asked_model="a")
    called = []

    def handler(request):
        called.append(request.model)
        raise _status_error(openai.BadRequestError, 400)

    result = _wrap(middleware, mode, handler, _Request(model="asked-model", runtime=SimpleNamespace(context=None)))

    assert called == ["asked-model", first, second]
    assert_marked(result, "rejected_request", not_accepted("A"))
    # The model the sentence names travels with it, for readers that tell it in their own words.
    assert result.additional_kwargs["error_model"] == "A"


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_after_an_empty_answer_in_the_line_a_rejection_names_no_model(monkeypatch, mode):
    """DeerFlow's loop raises the empty answer itself, past the hook: the line still learns of it, so ``b``, asked again, speaks for no one."""
    _quiet(monkeypatch)
    stand_in = object()
    middleware = ModelSwitchMiddleware(app_config=_AskedRowFirstThroughAnotherCompany(), primary_model_name="a", fallback_models=(SimpleNamespace(name="b", model=stand_in),), asked_model="a")
    called = []

    def handler(request):
        called.append(request.model)
        # ``b`` answers nothing once, then rejects on DeerFlow's retry: no place is passed over.
        if request.model is stand_in and called.count(stand_in) == 1:
            return AIMessage(content="")
        raise _status_error(openai.BadRequestError, 400)

    result = _wrap(middleware, mode, handler, _Request(model="asked-model", runtime=SimpleNamespace(context=None)))

    assert called == ["asked-model", stand_in, stand_in]
    # The asked model's own call (at its listed provider) never failed here, so its class is not known.
    assert_marked(result, "did_not_answer", UNANSWERED)


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_rejection_by_an_asked_model_with_no_name_ends_the_call(monkeypatch, mode):
    """A handler told no model name still knows the asked entry by its place: its rejection asks no stand-in."""
    _quiet(monkeypatch)
    stand_in = object()
    middleware = ModelSwitchMiddleware(app_config=_unit_config(), fallback_models=(SimpleNamespace(name="b", model=stand_in),))
    called = []

    def handler(request):
        called.append(request.model)
        raise _status_error(openai.BadRequestError, 400)

    result = _wrap(middleware, mode, handler, _Request(model="asked-model", runtime=SimpleNamespace(context=None)))

    assert called == ["asked-model"]
    # With no name to give, the sentence names no model, and the class agrees with it.
    assert_marked(result, "did_not_answer", UNANSWERED)


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_a_line_begun_past_the_asked_model_names_no_model(monkeypatch, mode):
    """The asked model's breaker is open, so the call begins at a stand-in: no rejection after that speaks for the asked model."""
    _quiet(monkeypatch)
    first, second = object(), object()
    fallbacks = (SimpleNamespace(name="b", model=first), SimpleNamespace(name="c", model=second))
    middleware = ModelSwitchMiddleware(app_config=_unit_config(), primary_model_name="a", fallback_models=fallbacks, asked_model="a")
    opened = iter([True])
    monkeypatch.setattr(middleware, "_check_circuit", lambda *_args, **_kwargs: next(opened, False))
    called = []

    def handler(request):
        called.append(request.model)
        raise _status_error(openai.BadRequestError, 400)

    result = _wrap(middleware, mode, handler, _Request(model="asked-model", runtime=SimpleNamespace(context=None)))

    assert called == [first, second]
    assert_marked(result, "did_not_answer", UNANSWERED)


@pytest.mark.parametrize(("status", "error"), [(402, openai.APIStatusError), (403, openai.PermissionDeniedError), (451, openai.APIStatusError)])
def test_an_unsigned_refusal_from_another_rows_entry_asks_no_further(status, error, monkeypatch):
    """A refusal is about the key, never the message: the next stand-in is not asked, and the sentence is unanswered."""
    _quiet(monkeypatch)
    first, second = object(), object()
    fallbacks = (SimpleNamespace(name="b", model=first), SimpleNamespace(name="c", model=second))
    middleware = ModelSwitchMiddleware(app_config=_unit_config(), primary_model_name="a", fallback_models=fallbacks, asked_model="a")
    called = []

    def handler(request):
        called.append(request.model)
        if request.model == "asked-model":
            raise _status_error(openai.NotFoundError, 404)
        raise _status_error(error, status, code="refused")

    result = middleware.wrap_model_call(_Request(model="asked-model", runtime=SimpleNamespace(context=None)), handler)

    assert called == ["asked-model", first]
    assert_marked(result, "key_refused", UNANSWERED)


# --- A client whose async calls go through aiohttp ------------------------------

AIOHTTP_KEY = "aiohttp-client-key-0005-abcdef"
_AIOHTTP_ANSWER: dict = {}


class _GoogleStyleErrors(BaseHTTPRequestHandler):
    """Answers every call with the error ``_AIOHTTP_ANSWER`` names, in the body shape that client reads.

    With ``html`` set, the answer is a page instead, as a gateway in front of
    the model provider may send: the client then keeps its text, not a body.
    """

    def do_POST(self):  # noqa: N802 - the server's own name
        self.rfile.read(int(self.headers.get("content-length") or 0))
        sent = self.headers.get("x-goog-api-key") or ""
        status, kind = _AIOHTTP_ANSWER["status"], _AIOHTTP_ANSWER["kind"]
        if _AIOHTTP_ANSWER.get("html"):
            body, kind_of_body = f"<html><body>{MARKER}: the gateway turned away {sent}</body></html>".encode(), "text/html"
        else:
            body, kind_of_body = json.dumps({"error": {"code": status, "message": f"{MARKER}: the key {sent} was not used", "status": kind}}).encode(), "application/json"
        self.send_response(status)
        self.send_header("content-type", kind_of_body)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


@pytest.fixture(scope="module")
def errors_over_aiohttp():
    server = ThreadingHTTPServer((LOOPBACK, 0), _GoogleStyleErrors)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://{LOOPBACK}:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _google_model(base_url: str, name: str, key: str):
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(model=name, google_api_key=key, base_url=base_url, max_retries=0, timeout=5)


@pytest.mark.parametrize(
    ("status", "kind", "html", "cls", "called_expected"),
    [
        (401, "UNAUTHENTICATED", False, "key_refused", ["model-x", "model-y"]),
        (404, "NOT_FOUND", False, "no_longer_offered", ["model-x", "model-y"]),
        (400, "INVALID_ARGUMENT", False, "rejected_request", ["model-x"]),
        # A page carries no body: the aiohttp response's status alone is read.
        (401, "UNAUTHENTICATED", True, "key_refused", ["model-x", "model-y"]),
        (502, "BAD_GATEWAY", True, "did_not_answer", ["model-x"] * 3 + ["model-y"] * 3),
    ],
    ids=["401", "404", "400", "401-page", "502-page"],
)
def test_an_error_read_over_aiohttp_is_read_by_its_status(errors_over_aiohttp, status, kind, html, cls, called_expected, monkeypatch, caplog):
    """The async client's error carries an aiohttp response (``status``, an async ``json``) and its body in ``details``."""
    _quiet(monkeypatch)

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_wait)
    caplog.set_level(logging.DEBUG)
    _AIOHTTP_ANSWER.update(status=status, kind=kind, html=html)
    asked, stand_in = _google_model(errors_over_aiohttp, "model-x", AIOHTTP_KEY), _google_model(errors_over_aiohttp, "model-y", AIOHTTP_KEY + "-b")
    middleware = ModelSwitchMiddleware(app_config=_unit_config(), primary_model_name="a", fallback_models=(SimpleNamespace(name="b", model=stand_in),), asked_model="a")
    called = []

    async def handler(request):
        called.append(request.model.model)
        chunks = [chunk async for chunk in request.model.astream([HumanMessage(content="hello")])]
        return chunks[-1]

    result = asyncio.run(middleware.awrap_model_call(_Request(model=asked, runtime=SimpleNamespace(context={})), handler))

    assert called == called_expected
    assert_marked(result, cls, not_accepted("a") if cls == "rejected_request" else UNANSWERED)
    handler_lines = [record.getMessage() for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert handler_lines and all(f"HTTP {status}" in line for line in handler_lines)
    for record in caplog.records:
        told = _logged([record])
        assert AIOHTTP_KEY not in told
        # The provider's words only in the handler's own line, never in a traceback.
        assert MARKER not in told or (record.name.endswith("model_switch_middleware") and record.exc_info is None and "Traceback" not in told)


def test_an_async_response_body_is_never_asked_for():
    """An async ``json`` would leave a coroutine nothing awaits: the body the error carries is read instead."""
    import inspect

    from deerflow.models.call_failures import read_failure

    asked = []

    def json():
        # Counts each call, as an async ``json`` would make a coroutine on each.
        asked.append("json")

        async def body():
            return {}

        return body()

    class AsyncResponse:
        status = 429
        headers: dict = {}

        def __init__(self):
            self.json = inspect.markcoroutinefunction(json)

    class ClientError(Exception):
        def __init__(self):
            super().__init__("rate limited")
            self.response = AsyncResponse()
            self.code = 429
            self.status = "RESOURCE_EXHAUSTED"
            self.details = {"error": {"code": 429, "message": MARKER, "status": "RESOURCE_EXHAUSTED"}}

    failure = read_failure(ClientError(), None)

    assert (failure.status, failure.code, failure.message) == (429, "429", MARKER)
    assert asked == []


def test_a_hook_lets_a_graph_signal_through():
    from langgraph.errors import GraphInterrupt

    handler = ModelSwitchMiddleware(app_config=AppConfig(sandbox=SandboxConfig(use="test")))

    def interrupt(_request):
        raise GraphInterrupt(())

    with pytest.raises(GraphInterrupt):
        handler._bounded_model_call_sync(_hook_request(None), interrupt)

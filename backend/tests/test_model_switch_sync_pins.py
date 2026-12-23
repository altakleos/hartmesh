"""Pins for the first four spots where the product's model handler departs from DeerFlow's files.

The December 16 upstream adoption plan lists each spot with its test; these
fail if a DeerFlow sync reverts one of the first four:

1. ``_build_runtime_middlewares`` builds the product's ``ModelSwitchMiddleware``;
2. the lead agent's ``build_middlewares`` names the row asked with ``ask``;
3. ``qualified_types`` in the lead agent lists the class;
4. ``RunJournal.on_llm_error`` stores a failure's class and HTTP status, not
   its text, read by the called provider's signs, which the handler names.

``test_failed_model_call_privacy.py`` and ``test_run_worker_rollback.py`` pin
the other three; the plan names the further places the line of stand-ins,
the key states and the probes depart, each with its own pin.

The class copies neither of DeerFlow's call loops: it overrides the methods
they call. The last tests break if a sync renames such a method, drops one of
the arguments the class hands it, or takes its call out of a loop, and when
DeerFlow's reading of ``Retry-After`` no longer reads the headers the class
keeps.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from uuid import uuid4

import httpx
import openai
import pytest
from test_output_inventory_profile import assemble_offline

from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.agents.middlewares.model_switch_middleware import ModelSwitchMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import build_lead_runtime_middlewares, build_subagent_runtime_middlewares
from deerflow.config.app_config import AppConfig
from deerflow.config.model_config import ModelConfig
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.models.call_failures import CLASSES
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.journal import RunJournal

MARKER = "marked-provider-words-3150"
KEY = "sent-key-stand-in-31ab"
# A spent limit's code, told apart by the model provider ``signed`` in the journal tests.
SPEND_LIMIT = {"limit_reached": [{"status": 429, "is": ["spend_limit_reached"], "where": "error.code"}]}


def _config() -> AppConfig:
    return AppConfig(models=[ModelConfig(name="large", display_name="Large", use="langchain_openai:ChatOpenAI", model="m")], sandbox=SandboxConfig(use="test"))


def _handlers(middlewares) -> list:
    return [middleware for middleware in middlewares if isinstance(middleware, LLMErrorHandlingMiddleware)]


# --- 1. _build_runtime_middlewares -------------------------------------------


@pytest.mark.parametrize("chain", [False, True], ids=["no-stand-in", "stand-ins"])
def test_the_handler_built_for_a_run_is_the_products(chain):
    config = _config()
    fallbacks = (SimpleNamespace(name="large~one", model=object()),) if chain else ()

    for built in (
        build_lead_runtime_middlewares(app_config=config, model_fallbacks=fallbacks, primary_model_name="large"),
        build_subagent_runtime_middlewares(app_config=config, model_name="large", model_fallbacks=fallbacks),
    ):
        (handler,) = _handlers(built)
        assert type(handler) is ModelSwitchMiddleware
        # It knows the row asked in both forms, for its sentence.
        assert handler.asked_model == "large"
        assert handler.fallback_models == fallbacks


def test_without_stand_ins_the_handlers_policy_is_deerflows():
    """With no stand-ins configured, the handler's policy parameters and breaker key are DeerFlow's."""
    config = _config()
    (handler,) = _handlers(build_lead_runtime_middlewares(app_config=config, primary_model_name="large"))
    deerflows = LLMErrorHandlingMiddleware(app_config=config)
    assert handler.release_policy_parameters() == deerflows.release_policy_parameters()
    assert handler.primary_model_name is None
    assert handler._legacy_circuit_key() == deerflows._legacy_circuit_key()


# --- 2. build_middlewares names the row asked ----------------------------------


def test_the_lead_agents_actual_assembly_builds_the_products_handler(monkeypatch):
    """With no chain DeerFlow's builder is not told the row: the lead agent names it after building."""
    assembly, built, _model = assemble_offline(monkeypatch)
    assert [type(handler) for handler in _handlers(built["middleware"])] == [ModelSwitchMiddleware]
    assert _handlers(built["middleware"])[0].asked_model == "offline-profile"


# --- 3. qualified_types ------------------------------------------------------


@pytest.mark.parametrize("custom", [False, True])
def test_a_run_holding_the_products_handler_still_qualifies_its_outputs(monkeypatch, custom):
    from deerflow.agents.output_inventory_profile import TerminalPresentationProfile

    assembly, built, _model = assemble_offline(monkeypatch, custom=custom)
    assert any(type(item) is ModelSwitchMiddleware for item in built["middleware"])
    assert type(assembly.inventory_profile) is TerminalPresentationProfile


def test_deerflows_own_handler_also_qualifies(monkeypatch):
    """DeerFlow's class is still listed, as DeerFlow's tests still construct it."""
    from deerflow.agents.output_inventory_profile import TerminalPresentationProfile

    def swap(middlewares):
        index = next(i for i, item in enumerate(middlewares) if type(item) is ModelSwitchMiddleware)
        middlewares[index] = LLMErrorHandlingMiddleware(app_config=_config())

    assembly, _built, _model = assemble_offline(monkeypatch, transform_middlewares=swap)
    assert type(assembly.inventory_profile) is TerminalPresentationProfile


# --- 4. RunJournal.on_llm_error ----------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("status", "body", "cls"),
    [
        (401, {"error": {"code": "invalid_api_key"}}, "key_refused"),
        (403, {"error": {"code": "forbidden"}}, "key_refused"),
        (404, {"error": {"code": "model_not_found"}}, "no_longer_offered"),
        (400, {"error": {"code": "bad_request"}}, "rejected_request"),
        (429, {"error": {"code": "insufficient_quota"}}, "limit_reached"),
        (429, {"error": {"code": "rate_limit_exceeded"}}, "did_not_answer"),
        (503, {"error": {}}, "did_not_answer"),
    ],
)
async def test_the_journal_records_a_failed_calls_class_and_status_never_its_text(status, body, cls):
    store = MemoryRunEventStore()
    journal = RunJournal("run-1", "thread-1", store, flush_threshold=100)
    body["error"]["message"] = f"{MARKER}: the key {KEY} cannot be used"
    request = httpx.Request("POST", "http://127.0.0.1:1/v1/chat/completions")
    error = openai.APIStatusError(f"Error code: {status} - {body}", response=httpx.Response(status, json=body, request=request), body=body["error"])

    journal.on_llm_error(error, run_id=uuid4(), tags=["lead_agent"])
    await journal.flush()

    (event,) = await store.list_events("thread-1", "run-1")
    assert event["event_type"] == "llm.error"
    assert event["content"] == cls and cls in CLASSES
    assert event["metadata"]["status_code"] == status
    # No model provider was named when the call started: the general rules alone.
    assert event["metadata"]["class_from"] == "general_rules"
    assert MARKER not in repr(event) and KEY not in repr(event)


@pytest.mark.anyio
@pytest.mark.parametrize(("named", "cls", "class_from"), [("signed", "limit_reached", "signs"), ("unheld", "did_not_answer", "general_rules"), (None, "did_not_answer", "general_rules")])
async def test_the_journal_reads_the_named_providers_signs(named, cls, class_from, monkeypatch):
    """The handler names the provider of the entry it is calling; the journal and the handler then read the same signs.

    Only the entry's configuration names the provider here: if the handler did not pass it on, the journal
    would read every call by the general rules.
    """
    import json
    from pathlib import Path

    from langchain_core.messages import HumanMessage

    import deerflow.config as config_package
    from deerflow.config import company_keys
    from deerflow.config.app_config import LlmCallConfig
    from deerflow.config.model_provider_catalog import Provider

    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    monkeypatch.setattr("langgraph.config.get_stream_writer", lambda: lambda _event: None)
    bundled = json.loads((Path(config_package.__file__).parent / "model_providers" / "openai.json").read_text(encoding="utf-8"))
    signed = Provider.model_validate({**bundled, "id": "signed", "signs": SPEND_LIMIT, "same_as": {}})
    company_keys.hold((), {"signed": signed}, version=1)
    row = ModelConfig(name="large", display_name="Large", use="langchain_openai:ChatOpenAI", model="m", **({} if named is None else {"model_provider": named}))
    config = AppConfig(models=[row], sandbox=SandboxConfig(use="test"), llm_call=LlmCallConfig(retry_max_attempts=1, retry_base_delay_ms=0, retry_cap_delay_ms=0, burst_retry_base_delay_ms=0))
    store = MemoryRunEventStore()
    journal = RunJournal("run-1", "thread-1", store, flush_threshold=100)
    body = {"error": {"code": "spend_limit_reached", "message": f"{MARKER}: the key {KEY} cannot be used"}}
    request = httpx.Request("POST", "http://127.0.0.1:1/v1/chat/completions")
    error = openai.RateLimitError(f"Error code: 429 - {body}", response=httpx.Response(429, json=body, request=request), body=body["error"])

    def model_call(_request):
        # What a chat model's callbacks do inside one attempt.
        run_id = uuid4()
        journal.on_chat_model_start({}, [[HumanMessage(content="hello")]], run_id=run_id, tags=["lead_agent"], metadata={})
        journal.on_llm_error(error, run_id=run_id, tags=["lead_agent"])
        raise error

    result = ModelSwitchMiddleware(app_config=config, asked_model="large").wrap_model_call(SimpleNamespace(), model_call)
    await journal.flush()

    (event,) = [event for event in await store.list_events("thread-1", "run-1") if event["event_type"] == "llm.error"]
    assert (event["content"], event["metadata"]["status_code"], event["metadata"]["class_from"]) == (cls, 429, class_from)
    # The journal's class is the message's.
    assert result.additional_kwargs["error_reason"] == cls
    assert MARKER not in repr(event) and KEY not in repr(event)


@pytest.mark.anyio
async def test_a_failed_call_that_escapes_the_run_has_one_class_in_both_events():
    """The run's error event reuses the class the call's own event read by its provider's signs."""
    import json
    from pathlib import Path

    from langchain_core.messages import HumanMessage

    import deerflow.config as config_package
    from deerflow.config import company_keys
    from deerflow.config.model_provider_catalog import Provider
    from deerflow.models.call_failures import CALLED_PROVIDER

    bundled = json.loads((Path(config_package.__file__).parent / "model_providers" / "openai.json").read_text(encoding="utf-8"))
    signed = Provider.model_validate({**bundled, "id": "signed", "signs": SPEND_LIMIT, "same_as": {}})
    company_keys.hold((), {"signed": signed}, version=1)
    store = MemoryRunEventStore()
    journal = RunJournal("run-1", "thread-1", store, flush_threshold=100)
    body = {"error": {"code": "spend_limit_reached", "message": f"{MARKER}: the key {KEY} cannot be used"}}
    request = httpx.Request("POST", "http://127.0.0.1:1/v1/chat/completions")
    error = openai.RateLimitError(f"Error code: 429 - {body}", response=httpx.Response(429, json=body, request=request), body=body["error"])
    call = uuid4()

    token = CALLED_PROVIDER.set("signed")
    try:
        journal.on_chat_model_start({}, [[HumanMessage(content="hello")]], run_id=call, tags=["lead_agent"], metadata={})
    finally:
        CALLED_PROVIDER.reset(token)
    journal.on_llm_error(error, run_id=call, tags=["lead_agent"])
    try:
        raise RuntimeError("step failed") from error
    except RuntimeError as escaped:
        journal.on_chain_error(escaped, run_id=uuid4())
    await journal.flush()

    events = await store.list_events("thread-1", "run-1")
    classes = {event["event_type"]: event["content"] for event in events if event["event_type"] in {"llm.error", "run.error"}}
    assert classes == {"llm.error": "limit_reached", "run.error": "limit_reached"}
    assert MARKER not in repr(events) and KEY not in repr(events)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "told, content, metadata",
    [
        (None, "rejected_request", {"error_type": "ModelCallFailed", "model": "Signed Model"}),
        # The message would tell no model can answer: the run's error says so too, not the call's rejection.
        (("limit_reached", None), "limit_reached", {"error_type": "ModelCallFailed"}),
    ],
)
async def test_the_handlers_escaping_error_records_the_class_its_message_tells(told, content, metadata):
    from deerflow.models.call_failures import ModelCallFailed, read_failure

    failure = read_failure(httpx.HTTPStatusError(MARKER, request=httpx.Request("POST", "http://127.0.0.1:1"), response=httpx.Response(400, request=httpx.Request("POST", "http://127.0.0.1:1"))), None)
    raised = ModelCallFailed(entry="signed-model", asked=False, model="Signed Model", failure=failure, deerflow=(False, "generic"), attempts=1, status_code=400, told=told)
    store = MemoryRunEventStore()
    journal = RunJournal("run-1", "thread-1", store, flush_threshold=100)
    try:
        raise RuntimeError("step failed") from raised
    except RuntimeError as escaped:
        journal.on_chain_error(escaped, run_id=uuid4())
    await journal.flush()

    (event,) = await store.list_events("thread-1", "run-1")
    assert (raised.cls, event["event_type"], event["content"], event["metadata"]) == ("rejected_request", "run.error", content, metadata)


@pytest.mark.anyio
async def test_the_journal_records_a_silent_call_as_did_not_answer():
    store = MemoryRunEventStore()
    journal = RunJournal("run-1", "thread-1", store, flush_threshold=100)
    journal.on_llm_error(httpx.ReadTimeout(f"{MARKER} {KEY}"), run_id=uuid4())
    await journal.flush()
    (event,) = await store.list_events("thread-1", "run-1")
    assert (event["content"], event["metadata"]["status_code"]) == ("did_not_answer", None)
    assert MARKER not in repr(event)


# --- The DeerFlow methods the class builds on --------------------------------

# Each DeerFlow method the class overrides, with the parameters it is called with.
OVERRIDDEN = {
    "__init__": ["app_config", "primary_model_name", "fallback_models"],
    "_bounded_model_call_sync": ["request", "handler"],
    "_bounded_model_call": ["request", "handler"],
    "_classify_error": ["exc"],
    "_can_fallback": ["reason"],
    "_reason_after_trimming": ["exc", "reason"],
    "_max_attempts_for": ["exc", "reason"],
    "_build_user_fallback_message": ["exc", "reason"],
    "_build_error_fallback_message": ["content", "error_type", "reason", "detail", "response_message"],
    "_build_circuit_breaker_message": [],
    "_emit_fallback_event": ["request", "to_model", "reason", "from_model"],
    "_aemit_fallback_event": ["request", "to_model", "reason", "from_model"],
    "_activate_next_fallback": ["request", "state", "reason"],
    "_build_retry_delay_ms": ["prev_delay_ms", "exc", "reason"],
    "wrap_model_call": ["request", "handler"],
    "awrap_model_call": ["request", "handler"],
    # While a key is in a state, the run is identified by its line with no state.
    "release_policy_parameters": [],
}
# Each DeerFlow method the class calls without overriding it.
CALLED: dict[str, list[str]] = {"_fallback_policy_entry": ["fallback"]}
# What each of DeerFlow's two call loops must still call, or the class is bypassed.
LOOP_CALLS = (
    "_bounded_model_call",
    "_classify_error",
    "_reason_after_trimming",
    "_max_attempts_for",
    "_build_retry_delay_ms",
    "_can_fallback",
    "_activate_next_fallback",
    "_build_user_fallback_message",
    "_build_error_fallback_message",
    "_build_circuit_breaker_message",
)
# The agent records the requested row and whether that selection was unavailable.
OWN: frozenset[str] = frozenset({"ask", "not_offered"})


@pytest.mark.parametrize("name", sorted({**OVERRIDDEN, **CALLED}))
def test_each_deerflow_method_the_class_relies_on_keeps_its_name_and_parameters(name):
    method = getattr(LLMErrorHandlingMiddleware, name, None)
    assert method is not None, f"DeerFlow's handler no longer has {name}"
    parameters = inspect.signature(method).parameters
    missing = [parameter for parameter in {**OVERRIDDEN, **CALLED}[name] if parameter not in parameters]
    assert missing == [], f"{name} lost {missing}"


def test_the_class_overrides_nothing_deerflow_does_not_have():
    defined = {name for name, value in vars(ModelSwitchMiddleware).items() if callable(value) or isinstance(value, staticmethod)}
    overridden = {name for name in defined if hasattr(LLMErrorHandlingMiddleware, name)}
    assert overridden == set(OVERRIDDEN)
    # The class's own helpers carry a prefix DeerFlow's file does not use.
    assert all(name.startswith("_switch_") or name in OWN for name in defined - overridden), sorted(defined - overridden)


def test_the_4xx_statuses_that_refuse_nothing_are_those_deerflow_retries():
    from deerflow.agents.middlewares import llm_error_handling_middleware as deerflow
    from deerflow.models.call_failures import RETRIED_4XX

    assert RETRIED_4XX == {status for status in deerflow._RETRIABLE_STATUS_CODES if 400 <= status < 500}


def test_deerflows_reading_of_a_wait_keeps_its_name_and_reads_the_kept_headers():
    """The class reads how long a model provider asks to be waited for with DeerFlow's own reading."""
    from deerflow.agents.middlewares import llm_error_handling_middleware
    from deerflow.models.call_failures import Failure, ModelCallFailed

    failed = ModelCallFailed(entry="large", asked=True, model="Large", failure=Failure(status=429), deerflow=(True, "transient"), attempts=3, headers={"Retry-After": "3600"})
    assert llm_error_handling_middleware._extract_retry_after_ms(failed) == 3_600_000


@pytest.mark.parametrize("loop", ["wrap_model_call", "awrap_model_call"])
def test_deerflows_call_loops_still_call_what_the_class_overrides(loop):
    source = inspect.getsource(getattr(LLMErrorHandlingMiddleware, loop))
    for hook in LOOP_CALLS:
        name = f"{hook}_sync" if hook == "_bounded_model_call" and loop == "wrap_model_call" else hook
        assert f"self.{name}(" in source, f"DeerFlow's {loop} no longer calls {name}"
    emit = "self._emit_fallback_event(" if loop == "wrap_model_call" else "self._aemit_fallback_event("
    assert emit in source

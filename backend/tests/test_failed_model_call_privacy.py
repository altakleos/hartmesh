"""Privacy of a failed model call: the error text and the request's key stay out of messages, stores and logs.

Here the stand-in fails a call with a body that quotes a marker and the very
key the call was sent with. Runs go through the real worker, stream bridge, run event store and
journal, with the handler the lead agent's builder builds (see
``test_model_switch_middleware`` for the configuration and the stand-in).
Background calls (title, summary, memory, goal evaluation, follow-up
suggestions, document summaries, the skill security scan) call a model with no
handler around it, so the provider's own exception reaches them: each failure
path is read here too, with what it logs and what it keeps. So is a run whose
exception escapes the graph.

The one place the provider's words may go is the handler's log line, scrubbed
of the key: an operator reads it to know what the model provider said.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import traceback
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from support.model_provider_stand_in import provider_message
from test_model_switch_middleware import _AIOHTTP_ANSWER, AIOHTTP_KEY, LIMIT_SIGN, MARKER, PLAIN_KEY, SIGNED_KEY, _google_model, errors_over_aiohttp, graph, key, rows, secret  # noqa: F401 - fixtures
from test_project_summaries import repos, text_file  # noqa: F401 - fixtures
from test_worker_stream_subgraph_namespace import _RecordingStreamBridge

from deerflow.config.app_config import get_app_config
from deerflow.config.title_config import TitleConfig
from deerflow.models.call_failures import UNANSWERED
from deerflow.models.factory import create_chat_model
from deerflow.runtime import RunManager
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs import worker
from deerflow.runtime.runs.schemas import RunStatus

THREAD = "thread-words"
KEYS = (SIGNED_KEY, PLAIN_KEY, secret("co"))
REJECTED = "Signed Model did not accept this message. Change it, choose another model, or start a new chat."


def _texts(value, seen=None) -> list[str]:
    """Every string and every byte string inside *value*, as text."""
    seen = set() if seen is None else seen
    if id(value) in seen:
        return []
    seen.add(id(value))
    if isinstance(value, str):
        return [value]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return [bytes(value).decode("utf-8", "replace")]
    if isinstance(value, dict):
        return [text for pair in value.items() for item in pair for text in _texts(item, seen)]
    if isinstance(value, (list, tuple, set, frozenset)):
        return [text for item in value for text in _texts(item, seen)]
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return [repr(value), *_texts(vars(value), seen)]
    return [repr(value)]


def assert_absent(where: str, value) -> None:
    joined = "\n".join(_texts(value))
    assert MARKER not in joined, f"the provider's words reached {where}"
    for sent in KEYS:
        assert sent not in joined, f"a key reached {where}"


def assert_logs_clean(records, *, words_allowed: bool, status: str, code: str | None) -> None:
    """No key in any line and no traceback holding the words or a key; the status and code are there."""
    lines = []
    for record in records:
        text = record.getMessage()
        lines.append(text)
        for sent in KEYS:
            assert sent not in text, f"a key reached the log: {record.name}"
        if not words_allowed:
            assert MARKER not in text, f"the provider's words reached the log: {record.name}"
        if record.exc_info:
            told = "".join(traceback.format_exception(*record.exc_info))
            assert MARKER not in told and all(sent not in told for sent in KEYS), f"a traceback in {record.name} holds the words or a key"
    joined = "\n".join(lines)
    assert status in joined
    if code is not None:
        assert code in joined


def assert_in_no_line(records, *fragments: str) -> None:
    """No captured line, of any logger, holds a fragment: a key that reached another logger fails too."""
    for record in records:
        told = record.getMessage() + ("".join(traceback.format_exception(*record.exc_info)) if record.exc_info else "")
        assert not [fragment for fragment in fragments if fragment in told], f"a key reached the log: {record.name}"


def run(built):
    bridge = _RecordingStreamBridge()
    events = MemoryRunEventStore()
    saver = InMemorySaver()

    async def go():
        manager = RunManager()
        record = await manager.create(THREAD)
        await worker.run_agent(
            bridge,
            manager,
            record,
            ctx=worker.RunContext(checkpointer=saver, event_store=events),
            agent_factory=lambda config: built,
            graph_input={"messages": [HumanMessage(content="hello")]},
            config={"configurable": {"thread_id": THREAD}},
            stream_modes=["values", "messages-tuple", "custom"],
            stream_subgraphs=False,
        )
        return record

    record = asyncio.run(go())
    values = [payload for event, payload in bridge.published if event == "values"]
    return SimpleNamespace(record=record, published=bridge.published, events=events, saver=saver, last=values[-1]["messages"][-1] if values else None)


@pytest.fixture(autouse=True)
def every_log_line(caplog):
    """Read every line the product logs, DEBUG included.

    Loading a configuration sets the ``deerflow`` and ``app`` loggers to its
    level (INFO by default) and leaves them there for the rest of the
    process. ``caplog.set_level`` on the root alone does not lower them.
    Only those two are lowered, and caplog puts their levels back after the
    test; the root logger is left as each test sets it.
    """
    for name in ("deerflow", "app"):
        caplog.set_level(logging.DEBUG, logger=name)


FAILURES = {
    "sign": ({"status": LIMIT_SIGN["status"], "body": provider_message(MARKER, code="spend_limit_reached")}, "limit_reached", UNANSWERED, "model_refused", "429", "spend_limit_reached"),
    "rejection": ({"status": 400, "body": provider_message(MARKER, code="invalid_request")}, "rejected_request", REJECTED, None, "400", "invalid_request"),
    "403": ({"status": 403, "body": provider_message(MARKER, code="forbidden")}, "key_refused", UNANSWERED, "model_refused", "403", "forbidden"),
    "silence": (None, "did_not_answer", UNANSWERED, None, "no answer", None),
}


@pytest.mark.parametrize("kind", list(FAILURES))
def test_a_run_whose_keys_all_fail_keeps_the_providers_words_private(rows, kind, caplog, real_executor):  # noqa: F811 - the imported fixture
    failure, cls, sentence, stop_reason, status, code = FAILURES[kind]
    # The row alone, so its two keys are every entry that can answer.
    rows.configure(timeout=0.3 if failure is None else 5, only="signed-model")
    rows.hold(key("co", 1))
    for sent in (SIGNED_KEY, secret("co")):
        if failure is None:
            rows.stand_in.silent(sent)
        else:
            rows.stand_in.fail(sent, **failure)
    caplog.set_level(logging.DEBUG)

    ran = run(graph("signed-model"))

    # What a person reads.
    assert ran.record.status == RunStatus.error
    assert ran.last["content"] == sentence
    assert ran.last["additional_kwargs"]["error_reason"] == cls
    assert ran.record.error == sentence
    assert getattr(ran.record, "stop_reason", None) == stop_reason
    # Where the words could have gone.
    assert_absent("the stream", ran.published)
    assert_absent("the run's events", ran.events._events)
    assert_absent("the run record", vars(ran.record))
    stored = (ran.saver.storage, ran.saver.writes, ran.saver.blobs)
    assert_absent("the stored thread state", stored)
    # The search reads what was stored: the sentence is there.
    assert sentence in "\n".join(_texts(stored))
    llm_errors = [event for event in ran.events._events[THREAD] if event["event_type"] == "llm.error"]
    # Each failed call's record has the message's class, read with the called provider's signs.
    assert llm_errors and {event["content"] for event in llm_errors} == {cls}
    assert {event["metadata"]["class_from"] for event in llm_errors} == {"signs"}
    # The run's own failure: the message's class, and the model a rejection names, for a chat app's words.
    named = {"model": "Signed Model"} if cls == "rejected_request" else {}
    assert [(event["content"], event["metadata"]) for event in ran.events._events[THREAD] if event["event_type"] == "run.error"] == [(cls, {"error_type": "ModelCallFailed", **named})]
    # Subagents and chat apps read the marked message's text.
    final = {"messages": [AIMessage(**{k: v for k, v in ran.last.items() if k in {"content", "additional_kwargs", "id"}})]}
    assert real_executor._extract_llm_error_fallback(final) == sentence
    from app.channels.manager import _extract_response_text

    assert _extract_response_text({"messages": [ran.last]}) == sentence
    # The log: the handler's line has the words without the key; nothing else has them.
    handler_lines = [record for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert handler_lines
    assert_logs_clean(handler_lines, words_allowed=True, status=status, code=code)
    assert_logs_clean([record for record in caplog.records if record not in handler_lines], words_allowed=False, status="", code=None)


def test_a_run_another_model_answered_keeps_the_providers_words_private(rows, caplog):  # noqa: F811
    """The event that another model answered names the two models, never what the first one's company said."""
    rows.hold(key("co", 1))
    for sent in (SIGNED_KEY, secret("co")):
        rows.stand_in.fail(sent, **LIMIT_SIGN)
    caplog.set_level(logging.DEBUG)

    ran = run(graph("signed-model"))

    assert ran.record.status == RunStatus.success
    (event,) = [event for event in ran.events._events[THREAD] if event["event_type"] == "llm.stand_in"]
    assert event["content"] == {
        "asked": "Signed Model",
        "asked_row": "signed-model",
        "answered": "Plain Model",
        "reason": "limit_reached",
        "message_id": ran.last["id"],
        "line": {"asked": "Signed Model", "answered": "Plain Model", "kind": "other_model"},
    }
    assert [payload for kind, payload in ran.published if kind == "custom" and payload.get("type") == "llm.stand_in"]
    assert_absent("the stream", ran.published)
    assert_absent("the run's events", ran.events._events)
    assert_absent("the run record", vars(ran.record))
    assert_absent("the stored thread state", (ran.saver.storage, ran.saver.writes, ran.saver.blobs))
    handler_lines = [record for record in caplog.records if record.name.endswith("model_switch_middleware")]
    assert handler_lines
    assert_logs_clean(handler_lines, words_allowed=True, status="429", code="spend_limit_reached")
    assert_logs_clean([record for record in caplog.records if record not in handler_lines], words_allowed=False, status="", code=None)


@pytest.mark.parametrize("kind", ["rejection", "403"])
def test_a_failure_that_ends_the_call_is_a_persons_to_read_though_another_key_was_next(rows, kind):  # noqa: F811
    """The asked model's own rejection, or a refusal no sign explains, ends the message at the row's first key.

    The row's next key is never asked, so that failure is the only one the message has: a person reads it.
    """
    from deerflow.models.call_failures import person_view_of_run_events

    rows.hold(key("co", 1))
    failure, cls = FAILURES[kind][:2]
    rows.stand_in.fail(SIGNED_KEY, **failure)

    ran = run(graph("signed-model"))

    assert ran.record.status == RunStatus.error
    assert rows.stand_in.keys_asked() == [SIGNED_KEY]
    stored = [event for event in ran.events._events[THREAD] if event["event_type"] == "llm.error"]
    assert [event["content"] for event in stored] == [cls]
    assert "administrators_only" not in stored[0]["metadata"]
    expected = "did_not_answer" if kind == "403" else "rejected_request"
    assert [event["content"] for event in person_view_of_run_events(stored, get_app_config())] == [expected]


def test_a_failure_the_rows_next_key_answered_for_is_an_administrators_alone(rows):  # noqa: F811
    from deerflow.models.call_failures import person_view_of_run_events

    rows.hold(key("co", 1))
    rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)

    ran = run(graph("signed-model"))

    assert ran.record.status == RunStatus.success
    assert rows.stand_in.keys_asked() == [SIGNED_KEY, secret("co")]
    stored = [event for event in ran.events._events[THREAD] if event["event_type"] == "llm.error"]
    assert [(event["content"], event["metadata"].get("administrators_only")) for event in stored] == [("limit_reached", True)]
    assert person_view_of_run_events(stored, get_app_config()) == []


@pytest.mark.parametrize("line", ["stand-in", "another-companys-key", "keys-alone"])
def test_a_person_reads_each_failed_calls_row_by_name_and_no_provider(rows, line):  # noqa: F811
    """What the run-events route gives a session other than an administrator's, read from a real run's events."""
    from test_model_switch_middleware import _hold_a_different_companys_key_for_the_model, _hold_a_row_no_list_offers

    from deerflow.models.call_failures import person_view_of_run_events

    rejection = {"status": 400, "body": provider_message(MARKER, code="bad_request")}
    if line == "stand-in":
        rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
        rows.stand_in.fail(PLAIN_KEY, **rejection)
        asked, named, ids = "signed-model", ["signed-model", "plain-model"], {"model-a", "model-b"}
    elif line == "another-companys-key":
        # Its key calls the model under that company's own id.
        _hold_a_different_companys_key_for_the_model(rows, first=True)
        for failing in (secret("co-plain"), SIGNED_KEY, secret("co-2")):
            rows.stand_in.fail(failing, **LIMIT_SIGN)
        asked, named, ids = "signed-model", None, {"model-a-alt", "model-a"}
    else:
        _hold_a_row_no_list_offers(rows)
        for failing in (secret("co-z1"), secret("co-z2"), secret("co-z3")):
            rows.stand_in.fail(failing, **LIMIT_SIGN)
        asked, named, ids = "signed:model-z", None, {"model-z", "model-z-alt"}

    ran = run(graph(asked))

    stored = [event for event in ran.events._events[THREAD] if event["event_type"] == "llm.error"]
    viewed = person_view_of_run_events(stored, get_app_config())
    # A call made while another key of its row was next is an administrator's to read alone.
    shown = [event for event in stored if not event["metadata"].get("administrators_only")]
    assert [event["metadata"].get("model") for event in viewed] == (named or [asked] * len(shown))
    # Every call of one row is named by that row, whichever key made it and under whichever id: read
    # here with the marks taken off, so each key's id is named.
    unmarked = [{**event, "metadata": {k: v for k, v in event["metadata"].items() if k != "administrators_only"}} for event in stored]
    assert [event["metadata"].get("model") for event in person_view_of_run_events(unmarked, get_app_config())] == (named or [asked] * len(stored))
    assert {event["metadata"]["model"] for event in stored} == ids
    assert not [event for event in viewed if "provider" in event["metadata"]]
    # The stored events keep both.
    assert all(event["metadata"].get("provider") and event["metadata"].get("model") for event in stored)


@pytest.mark.parametrize("asked_row", ["limit", "silence"])
def test_a_stand_ins_rejection_after_the_asked_row_failed_ends_the_run_by_the_asked_rows_class(rows, asked_row):  # noqa: F811
    """The run, its record and its ``run.error`` carry the asked row's own class, and its stop reason follows."""
    rejection = {"status": 400, "body": provider_message(MARKER, code="bad_request")}
    if asked_row == "limit":
        rows.stand_in.fail(SIGNED_KEY, **LIMIT_SIGN)
        rows.stand_in.fail(PLAIN_KEY, **rejection)
        asked, cls, stop_reason = "signed-model", "limit_reached", "model_refused"
    else:
        rows.configure(retries=2)
        rows.stand_in.fail(PLAIN_KEY, status=503, body=None)
        rows.stand_in.fail(SIGNED_KEY, **rejection)
        asked, cls, stop_reason = "plain-model", "did_not_answer", None

    ran = run(graph(asked))

    assert ran.record.status == RunStatus.error
    assert (ran.last["content"], ran.last["additional_kwargs"]["error_reason"], ran.record.error) == (UNANSWERED, cls, UNANSWERED)
    assert getattr(ran.record, "stop_reason", None) == stop_reason
    assert [(event["content"], event["metadata"]) for event in ran.events._events[THREAD] if event["event_type"] == "run.error"] == [(cls, {"error_type": "ModelCallFailed"})]


def test_a_run_whose_model_error_escapes_the_graph_records_the_sentence(rows, caplog):  # noqa: F811
    """A graph with no handler lets the provider's exception out of the run: the worker records the sentence."""
    rows.stand_in.fail(SIGNED_KEY, status=403, body=provider_message(MARKER, code="forbidden"))
    caplog.set_level(logging.DEBUG)
    model = create_chat_model("signed-model", app_config=get_app_config(), attach_tracing=False)

    ran = run(create_agent(model=model, tools=[], middleware=[], context_schema=dict))

    assert ran.record.status == RunStatus.error
    assert ran.record.error == UNANSWERED
    (frame,) = [payload for event, payload in ran.published if event == "error"]
    assert frame["message"] == UNANSWERED
    assert_absent("the stream", ran.published)
    assert_absent("the run's events", ran.events._events)
    assert_absent("the run record", vars(ran.record))
    # Each chain the error passed through records it by its class.
    run_errors = [event for event in ran.events._events[THREAD] if event["event_type"] == "run.error"]
    assert run_errors and {event["content"] for event in run_errors} == {"key_refused"}
    # Marked as a failed model call's class, as a run that ends on the handler's message is.
    assert all(event["metadata"] == {"error_type": "ModelCallFailed"} for event in run_errors)
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


def test_an_answer_streams_no_model_provider_id(rows):  # noqa: F811
    """Only the journal reads which provider a call named: the message stream never says which key's provider answered.

    The model is built by ``create_chat_model`` into a real graph, and the worker streams it in
    messages mode, whose frames carry the model's metadata whole.
    """
    ran = run(graph("signed-model"))

    assert ran.record.status == RunStatus.success
    metadata = [payload[1] for event, payload in ran.published if event.startswith("messages") and isinstance(payload, list | tuple) and len(payload) == 2]
    assert metadata, "the answer was not streamed as messages"
    assert all("signed" not in [value for value in meta.values() if isinstance(value, str)] for meta in metadata)


@pytest.mark.parametrize("shape", ["raised-while-handling", "two-causes-down"])
def test_a_model_error_escaping_inside_another_error_logs_its_status_and_code(rows, caplog, shape):  # noqa: F811
    """The worker finds the failed call anywhere in the escaping error, and logs that call's status and code."""
    from langchain.agents.middleware import AgentMiddleware

    class Wrapping(AgentMiddleware):
        async def awrap_model_call(self, request, handler):
            try:
                return await handler(request)
            except Exception as refused:
                if shape == "raised-while-handling":
                    raise RuntimeError("cleanup failed")  # noqa: B904 - the refusal stays as context only
                try:
                    raise ValueError("bad reply") from refused
                except ValueError as middle:
                    raise RuntimeError("step failed") from middle

    rows.stand_in.fail(SIGNED_KEY, status=403, body=provider_message(MARKER, code="forbidden"))
    caplog.set_level(logging.DEBUG)
    model = create_chat_model("signed-model", app_config=get_app_config(), attach_tracing=False)

    ran = run(create_agent(model=model, tools=[], middleware=[Wrapping()], context_schema=dict))

    assert ran.record.error == UNANSWERED
    assert_absent("the stream", ran.published)
    assert_absent("the run record", vars(ran.record))
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


# --- Calls outside the handler ------------------------------------------------


def test_a_failing_title_call_leaves_nothing_of_the_providers_words(rows, caplog):  # noqa: F811
    from deerflow.agents.middlewares.title_middleware import TitleMiddleware

    rows.stand_in.fail(PLAIN_KEY, status=403, body=provider_message(MARKER, code="forbidden"))
    caplog.set_level(logging.DEBUG)
    middleware = TitleMiddleware(app_config=get_app_config(), title_config=TitleConfig(enabled=True, model_name="plain-model"))
    state = {"messages": [HumanMessage(content="Plan the spring trip"), AIMessage(content="Here is a plan.")]}

    result = asyncio.run(middleware._agenerate_title_result(state))

    assert rows.stand_in.keys_asked() == [PLAIN_KEY]
    assert_absent("the title", result)
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
def test_a_failing_summary_call_leaves_nothing_of_the_providers_words(rows, caplog, asynchronous):  # noqa: F811
    from deerflow.agents.middlewares.summarization_middleware import DeerFlowSummarizationMiddleware

    rows.stand_in.fail(PLAIN_KEY, status=429, body=provider_message(MARKER, code="insufficient_quota"))
    caplog.set_level(logging.DEBUG)
    model = create_chat_model("plain-model", app_config=get_app_config(), attach_tracing=False)
    middleware = DeerFlowSummarizationMiddleware(model=model, trigger=("messages", 4), keep=("messages", 2), token_counter=len)

    for last in (False, True):
        summary = asyncio.run(middleware._ainvoke_summary(model, "summarize", last=last)) if asynchronous else middleware._invoke_summary(model, "summarize", last=last)
        assert summary is None

    assert rows.stand_in.keys_asked() == [PLAIN_KEY, PLAIN_KEY]
    assert_logs_clean(caplog.records, words_allowed=False, status="429", code="insufficient_quota")


def test_a_failing_memory_call_leaves_nothing_of_the_providers_words(rows, caplog):  # noqa: F811
    from test_memory_updater import _make_updater, _MemoryStorage

    rows.stand_in.fail(PLAIN_KEY, status=403, body=provider_message(MARKER, code="forbidden"))
    caplog.set_level(logging.DEBUG)
    storage = _MemoryStorage()
    updater = _make_updater(storage=storage, llm=create_chat_model("plain-model", app_config=get_app_config(), attach_tracing=False))

    assert updater.update_memory([HumanMessage(content="Remember I like tea."), AIMessage(content="Noted.")], thread_id=THREAD) is False

    assert rows.stand_in.keys_asked() == [PLAIN_KEY]
    assert storage.save_calls == []
    assert_absent("the memory", storage.memory)
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


@pytest.mark.parametrize("shape", ["raised-while-handling", "two-causes-down", "in-a-group"])
def test_memorys_own_log_keeps_out_a_refusal_inside_another_error(caplog, shape):
    """DeerMem logs through its own helper; a refusal anywhere a traceback would print is told by status and code."""
    import httpx
    import openai
    from test_model_call_failures import _over

    from deerflow.agents.memory.backends.deermem.deermem.core import updater as updater_module

    body = provider_message(MARKER, code="forbidden")
    response = httpx.Response(403, json=body, request=httpx.Request("POST", "http://127.0.0.1/v1/chat/completions"))
    refused = openai.PermissionDeniedError(f"{MARKER} {PLAIN_KEY}", response=response, body=body["error"])
    caplog.set_level(logging.DEBUG)

    updater_module._log_failure(logging.WARNING, "Memory update failed", _over(refused, shape))

    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


def _log_beside_a_conversation(logger_kind: str, error: BaseException) -> None:
    """Log *error* the way calls beside a conversation do: through ``log_failed_call``, or DeerMem's own helper."""
    from deerflow.agents.memory.backends.deermem.deermem.core import updater as updater_module
    from deerflow.models.call_failures import log_failed_call

    if logger_kind == "deermem":
        updater_module._log_failure(logging.WARNING, "Memory update failed", error)
    else:
        log_failed_call(logging.getLogger(BESIDE_A_CONVERSATION), logging.WARNING, "Failed to generate a title for %s", error, THREAD)


BESIDE_A_CONVERSATION = "test.beside_a_conversation"


def _logged_beside_a_conversation(logger_kind: str, records) -> list[logging.LogRecord]:
    """The records of the logger *logger_kind* writes to, so no other library's line is counted."""
    from deerflow.agents.memory.backends.deermem.deermem.core import updater as updater_module

    name = updater_module.logger.name if logger_kind == "deermem" else BESIDE_A_CONVERSATION
    return [record for record in records if record.name == name]


def _error_object_of_a_200_answer() -> BaseException:
    # A client that raises ``ValueError(response["error"])`` for an HTTP 200 carrying an error object.
    return ValueError({"message": f"{MARKER}: upstream rejected the key {PLAIN_KEY}", "code": 401})


def _stream_error_event() -> BaseException:
    # A client's error for an error event inside a stream: a body, and no status.
    import httpx
    import openai

    request = httpx.Request("POST", "http://127.0.0.1:1/v1/chat/completions")
    return openai.APIError(f"{MARKER}: the key {PLAIN_KEY} cannot be used", request, body={"message": f"{MARKER} {PLAIN_KEY}", "code": "stream_error"})


STATUSLESS_ANSWERS = {"error-object-of-a-200": (_error_object_of_a_200_answer, "401"), "stream-error-event": (_stream_error_event, "stream_error")}


@pytest.mark.parametrize("logger_kind", ["log_failed_call", "deermem"])
@pytest.mark.parametrize("shape", list(STATUSLESS_ANSWERS))
def test_a_providers_answer_without_a_status_is_logged_by_its_code(shape, logger_kind, caplog):
    make, code = STATUSLESS_ANSWERS[shape]
    caplog.set_level(logging.DEBUG)

    _log_beside_a_conversation(logger_kind, make())

    assert_logs_clean(caplog.records, words_allowed=False, status="no HTTP status", code=code)
    assert all(record.exc_info is None and "Traceback" not in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("logger_kind", ["log_failed_call", "deermem"])
def test_a_bug_beside_a_conversation_is_logged_as_text_without_a_masked_key(logger_kind, caplog):
    """The traceback is part of the line, so a key quoted masked inside it is removed."""
    masked = "sk-proj-abcd" + "*" * 24 + "WXYZ"

    def convert_reply():
        raise KeyError(f"no usage field beside {masked}")

    try:
        convert_reply()
    except KeyError as raised:
        bug = raised
    caplog.set_level(logging.DEBUG)

    _log_beside_a_conversation(logger_kind, bug)

    (record,) = _logged_beside_a_conversation(logger_kind, caplog.records)
    assert record.exc_info is None
    told = record.getMessage()
    assert "KeyError" in told and "convert_reply" in told
    assert masked not in told and "WXYZ" not in told
    assert_in_no_line(caplog.records, masked, "abcd****", "WXYZ")


@pytest.mark.parametrize("logger_kind", ["log_failed_call", "deermem"])
@pytest.mark.parametrize(("status", "html"), [(401, False), (401, True), (502, True)], ids=["401", "401-page", "502-page"])
def test_an_error_read_over_aiohttp_is_logged_beside_a_conversation_by_its_status(errors_over_aiohttp, logger_kind, status, html, caplog):  # noqa: F811
    """A page in place of a body leaves the aiohttp response's status as the only one to read."""
    _AIOHTTP_ANSWER.update(status=status, kind="UNAUTHENTICATED", html=html)
    model = _google_model(errors_over_aiohttp, "model-x", AIOHTTP_KEY)

    async def call():
        try:
            async for _chunk in model.astream([HumanMessage(content="hello")]):
                pass
        except Exception as failed:
            return failed

    error = asyncio.run(call())
    caplog.set_level(logging.DEBUG)

    _log_beside_a_conversation(logger_kind, error)

    told = "\n".join(record.getMessage() for record in caplog.records)
    assert f"HTTP {status}" in told and MARKER not in told and AIOHTTP_KEY not in told
    assert all(record.exc_info is None for record in caplog.records)


class _ClientErrorWithACode(Exception):
    """A client's error that keeps an integer ``code``, and, when given, the body it parsed in ``details``."""

    def __init__(self, code: int, details: dict | None) -> None:
        super().__init__("the call failed")
        self.code = code
        if details is not None:
            self.details = details


@pytest.mark.parametrize("logger_kind", ["log_failed_call", "deermem"])
def test_an_integer_code_that_is_no_http_status_is_not_read_as_one(logger_kind, caplog):
    """Beside a body, an integer ``code`` is the status only from 400 to 599: a gRPC code 3 is not."""
    caplog.set_level(logging.DEBUG)
    details = {"error": {"code": 3, "message": f"{MARKER} {PLAIN_KEY}", "status": "INVALID_ARGUMENT"}}

    _log_beside_a_conversation(logger_kind, _ClientErrorWithACode(3, details))

    assert_logs_clean(caplog.records, words_allowed=False, status="no HTTP status", code="3")


@pytest.mark.parametrize("logger_kind", ["log_failed_call", "deermem"])
def test_an_integer_code_without_a_body_is_the_codes_own_error(logger_kind, caplog):
    """An integer ``code`` alone, as an application's own errors carry, is no model provider's answer."""
    caplog.set_level(logging.DEBUG)
    masked = "sk-proj-abcd" + "*" * 24 + "WXYZ"

    def save_reply():
        error = _ClientErrorWithACode(409, None)
        # The application's own words, quoting a key masked: the traceback printed in the line holds them.
        error.args = (f"the call failed beside {masked}",)
        raise error

    try:
        save_reply()
    except _ClientErrorWithACode as error:
        _log_beside_a_conversation(logger_kind, error)

    (line,) = [record.getMessage() for record in _logged_beside_a_conversation(logger_kind, caplog.records)]
    assert "(_ClientErrorWithACode" in line and "Traceback" in line and "save_reply" in line
    assert "HTTP" not in line.splitlines()[0]
    assert_in_no_line(caplog.records, masked, "abcd****", "WXYZ")


@pytest.mark.parametrize("logger_kind", ["log_failed_call", "deermem"])
def test_a_providers_code_is_logged_without_a_masked_key_and_cut(logger_kind, caplog):
    masked = "sk-proj-abcd" + "*" * 24 + "WXYZ"
    caplog.set_level(logging.DEBUG)
    # The dots end the key-like run, so only the masked key itself is removed.
    body = {"error": {"message": MARKER, "code": f"bad.key.{masked}." + "z" * 100}}

    _log_beside_a_conversation(logger_kind, _ClientErrorWithACode(401, body))

    (line,) = [record.getMessage() for record in _logged_beside_a_conversation(logger_kind, caplog.records)]
    assert "HTTP 401" in line and "****" not in line and "abcd" not in line and "bad.key.[key removed].z" in line
    code = line.split("code ", 1)[1].rstrip(")")
    assert len(code) == 64
    assert_in_no_line(caplog.records, masked, "abcd****", "WXYZ")


def _refusing_model(configured):
    configured.stand_in.fail(PLAIN_KEY, status=403, body=provider_message(MARKER, code="forbidden"))
    return create_chat_model("plain-model", app_config=get_app_config(), attach_tracing=False)


def test_a_failing_goal_evaluation_leaves_nothing_of_the_providers_words(rows, caplog):  # noqa: F811
    from test_goal_worker import _CollectingBridge, _full_accessor, _seed_goal_thread

    model = _refusing_model(rows)
    caplog.set_level(logging.DEBUG)
    checkpointer = InMemorySaver()

    async def evaluate():
        await _seed_goal_thread(checkpointer, thread_id=THREAD, goal_text="Finish all tests")
        return await worker._prepare_goal_continuation_input(
            accessor=_full_accessor(checkpointer),
            bridge=_CollectingBridge(),
            checkpointer=checkpointer,
            thread_id=THREAD,
            run_id="run-goal",
            model_name="plain-model",
            app_config=None,
            evaluator_model_factory=lambda: model,
        )

    assert asyncio.run(evaluate()) is None
    assert rows.stand_in.keys_asked() == [PLAIN_KEY]
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


def test_failing_follow_up_suggestions_leave_nothing_of_the_providers_words(rows, caplog, monkeypatch):  # noqa: F811
    from app.gateway.routers import suggestions
    from deerflow.utils import oneshot_llm

    model = _refusing_model(rows)
    monkeypatch.setattr(oneshot_llm, "create_chat_model", lambda **kwargs: model)
    # Route authorization is not what this reads (see test_suggestions_router).
    monkeypatch.setattr(suggestions, "get_current_user_from_request", AsyncMock(return_value=SimpleNamespace()))
    monkeypatch.setattr(suggestions, "authorize_model_use", lambda *_args, **_kwargs: None)
    caplog.set_level(logging.DEBUG)
    request = suggestions.SuggestionsRequest(messages=[suggestions.SuggestionMessage(role="user", content="Plan the spring trip")], n=2, model_name=None)

    config = SimpleNamespace(suggestions=SimpleNamespace(enabled=True), default_row=lambda: "plain-model")
    result = asyncio.run(suggestions.generate_suggestions.__wrapped__("t1", request, request=None, config=config))

    assert result.suggestions == []
    assert rows.stand_in.keys_asked() == [PLAIN_KEY]
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


def test_a_failing_input_polish_leaves_nothing_of_the_providers_words(rows, caplog, monkeypatch):  # noqa: F811
    from fastapi import HTTPException

    from app.gateway.routers import input_polish
    from deerflow.utils import oneshot_llm

    model = _refusing_model(rows)
    monkeypatch.setattr(oneshot_llm, "create_chat_model", lambda **kwargs: model)
    # Route authorization is not what this reads (see test_input_polish_router).
    monkeypatch.setattr(input_polish, "get_current_user_from_request", AsyncMock(return_value=SimpleNamespace()))
    monkeypatch.setattr(input_polish, "authorize_model_use", lambda *_args, **_kwargs: None)
    caplog.set_level(logging.DEBUG)
    config = SimpleNamespace(input_polish=SimpleNamespace(enabled=True, max_chars=4000, model_name=None))

    with pytest.raises(HTTPException) as raised:
        asyncio.run(input_polish.polish_input.__wrapped__(input_polish.InputPolishRequest(text="make this clearer"), request=None, config=config))

    assert raised.value.status_code == 503
    assert_absent("the response", raised.value.detail)
    assert rows.stand_in.keys_asked() == [PLAIN_KEY]
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


def test_a_failing_goal_draft_from_a_chat_leaves_nothing_of_the_providers_words(rows, caplog, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    from test_goal_from_chat_route import _MESSAGES, _make_app

    from deerflow.utils import oneshot_llm

    model = _refusing_model(rows)
    monkeypatch.setattr(oneshot_llm, "create_chat_model", lambda **kwargs: model)
    app, _checkpointer = _make_app(monkeypatch, values={"messages": _MESSAGES}, seed_checkpoint=True)
    caplog.set_level(logging.DEBUG)

    with TestClient(app) as client:
        response = client.post("/api/threads/t-fc/goal/from-chat", json={})

    assert response.status_code == 502
    assert_absent("the response", response.text)
    assert rows.stand_in.keys_asked() == [PLAIN_KEY]
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


@pytest.mark.anyio
async def test_failing_document_summaries_leave_nothing_of_the_providers_words(rows, repos, text_file, caplog, monkeypatch):  # noqa: F811
    from test_project_summaries import _app_config, _drain, _patch_source, _shelf_row

    from deerflow.projects.summaries import SummaryGenerator
    from deerflow.utils import oneshot_llm

    model = _refusing_model(rows)
    try:
        await model.ainvoke("hello")
    except Exception as raised:
        refusal = raised
    monkeypatch.setattr(oneshot_llm, "create_chat_model", lambda **kwargs: model)
    caplog.set_level(logging.DEBUG)
    session_factory, projects, documents = repos
    project, _row = await _shelf_row(projects, documents)
    _patch_source(monkeypatch, (text_file, None))
    generator = SummaryGenerator(session_factory=session_factory, paths=None, app_config=_app_config())
    await generator.start()

    # The model call fails inside a job.
    assert generator.enqueue(document_id="doc-1", project_id=project["id"], user_id="u1")
    await _drain(generator)

    # A job fails as a whole with the same error.
    async def failing_job(*_job):
        raise refusal

    monkeypatch.setattr(generator, "_run_job", failing_job)
    assert generator.enqueue(document_id="doc-1", project_id=project["id"], user_id="u1")
    await _drain(generator)
    await generator.stop()

    assert generator.metrics()["failed"] == 2
    assert (await documents.get("doc-1", user_id="u1"))["summary"] is None
    assert rows.stand_in.keys_asked() == [PLAIN_KEY, PLAIN_KEY]
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


@pytest.mark.parametrize("redacted", [False, True], ids=["diagnostics", "redacted"])
def test_a_failing_skill_security_scan_leaves_nothing_of_the_providers_words(rows, caplog, monkeypatch, redacted):  # noqa: F811
    from deerflow.skills import security_scanner

    model = _refusing_model(rows)
    monkeypatch.setattr(security_scanner, "create_chat_model", lambda **kwargs: model)
    caplog.set_level(logging.DEBUG)
    config = SimpleNamespace(skill_evolution=SimpleNamespace(moderation_model_name=None))

    result = asyncio.run(security_scanner.scan_skill_content("---\nname: demo\n---\n", app_config=config, attach_tracing=False, redact_diagnostics=redacted))

    assert result.available is False
    assert rows.stand_in.keys_asked() == [PLAIN_KEY]
    assert_logs_clean(caplog.records, words_allowed=False, status="403", code="forbidden")


@pytest.fixture
def real_executor(monkeypatch):
    """The subagent executor itself, not the stand-in module the test configuration installs."""
    import deerflow.agents.lead_agent.agent  # noqa: F401 - the import chain the stand-in module breaks
    import deerflow.subagents as package

    monkeypatch.delitem(sys.modules, "deerflow.subagents.executor")
    monkeypatch.setattr(package, "executor", None, raising=False)
    return importlib.import_module("deerflow.subagents.executor")

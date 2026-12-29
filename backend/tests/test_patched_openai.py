"""Tests for deerflow.models.patched_openai.PatchedChatOpenAI.

They cover what is stored from whole and streamed replies for a signed call, in
``additional_kwargs["tool_calls"]``, and that each signature returns to a
stand-in service that requires it. They also cover how
``_restore_tool_call_signatures`` matches stored entries to the calls of a
request (by ``id``, else by position), whole raw calls among them, and that a
request carries a signature only to the address that made it.
"""

from __future__ import annotations

import hashlib
import json
from itertools import permutations

import httpx
import pytest
from langchain.agents.middleware.types import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.gateway import written_back
from deerflow.agents.memory.lookups import LOOKUPS_KEY, RunLookups
from deerflow.agents.memory.tools import memory_search_tool
from deerflow.agents.middlewares.llm_error_handling_middleware import LLMErrorHandlingMiddleware
from deerflow.config.app_config import AppConfig
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.models.call_failures import person_view_of_messages
from deerflow.models.fallbacks import ModelFallback
from deerflow.models.patched_openai import PatchedChatOpenAI, _restore_tool_call_signatures
from deerflow.models.response_view import serialize_for_stream, with_services_kept
from deerflow.utils.thinking import SHOWN_THINKING_KEY, THINKING_GONE_KEY, without_thinking

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

RAW_TC_SIGNED = {
    "id": "call_1",
    "type": "function",
    "function": {"name": "web_fetch", "arguments": '{"url":"http://example.com"}'},
    "thought_signature": "SIG_A==",
}

RAW_TC_UNSIGNED = {
    "id": "call_2",
    "type": "function",
    "function": {"name": "bash", "arguments": '{"cmd":"ls"}'},
}

PAYLOAD_TC_1 = {
    "type": "function",
    "id": "call_1",
    "function": {"name": "web_fetch", "arguments": '{"url":"http://example.com"}'},
}

PAYLOAD_TC_2 = {
    "type": "function",
    "id": "call_2",
    "function": {"name": "bash", "arguments": '{"cmd":"ls"}'},
}


def _ai_msg_with_raw_tool_calls(raw_tool_calls: list[dict]) -> AIMessage:
    return AIMessage(content="", additional_kwargs={"tool_calls": raw_tool_calls})


# ---------------------------------------------------------------------------
# Core: signed tool-call restoration
# ---------------------------------------------------------------------------


def test_tool_call_signature_restored_by_id():
    """thought_signature is copied to the payload tool-call matched by id."""
    payload_msg = {"role": "assistant", "content": None, "tool_calls": [PAYLOAD_TC_1.copy()]}
    orig = _ai_msg_with_raw_tool_calls([RAW_TC_SIGNED])

    _restore_tool_call_signatures(payload_msg, orig)

    assert payload_msg["tool_calls"][0]["thought_signature"] == "SIG_A=="


def test_tool_call_signature_for_parallel_calls():
    """For parallel function calls, only the first has a signature (per Gemini spec)."""
    payload_msg = {
        "role": "assistant",
        "content": None,
        "tool_calls": [PAYLOAD_TC_1.copy(), PAYLOAD_TC_2.copy()],
    }
    orig = _ai_msg_with_raw_tool_calls([RAW_TC_SIGNED, RAW_TC_UNSIGNED])

    _restore_tool_call_signatures(payload_msg, orig)

    assert payload_msg["tool_calls"][0]["thought_signature"] == "SIG_A=="
    assert "thought_signature" not in payload_msg["tool_calls"][1]


def test_tool_call_signature_camel_case():
    """thoughtSignature (camelCase) from some gateways is also handled."""
    raw_camel = {
        "id": "call_1",
        "type": "function",
        "function": {"name": "web_fetch", "arguments": "{}"},
        "thoughtSignature": "SIG_CAMEL==",
    }
    payload_msg = {"role": "assistant", "content": None, "tool_calls": [PAYLOAD_TC_1.copy()]}
    orig = _ai_msg_with_raw_tool_calls([raw_camel])

    _restore_tool_call_signatures(payload_msg, orig)

    assert payload_msg["tool_calls"][0]["thought_signature"] == "SIG_CAMEL=="


def test_tool_call_signature_positional_fallback():
    """When ids don't match, falls back to positional matching."""
    raw_no_id = {
        "type": "function",
        "function": {"name": "web_fetch", "arguments": "{}"},
        "thought_signature": "SIG_POS==",
    }
    payload_tc = {
        "type": "function",
        "id": "call_99",
        "function": {"name": "web_fetch", "arguments": "{}"},
    }
    payload_msg = {"role": "assistant", "content": None, "tool_calls": [payload_tc]}
    orig = _ai_msg_with_raw_tool_calls([raw_no_id])

    _restore_tool_call_signatures(payload_msg, orig)

    assert payload_tc["thought_signature"] == "SIG_POS=="


# ---------------------------------------------------------------------------
# Edge cases: no-op scenarios for tool-call signatures
# ---------------------------------------------------------------------------


def test_tool_call_no_raw_tool_calls_is_noop():
    """No change when additional_kwargs has no tool_calls."""
    payload_msg = {"role": "assistant", "content": None, "tool_calls": [PAYLOAD_TC_1.copy()]}
    orig = AIMessage(content="", additional_kwargs={})

    _restore_tool_call_signatures(payload_msg, orig)

    assert "thought_signature" not in payload_msg["tool_calls"][0]


def test_tool_call_no_payload_tool_calls_is_noop():
    """No change when payload has no tool_calls."""
    payload_msg = {"role": "assistant", "content": "just text"}
    orig = _ai_msg_with_raw_tool_calls([RAW_TC_SIGNED])

    _restore_tool_call_signatures(payload_msg, orig)

    assert "tool_calls" not in payload_msg


def test_tool_call_unsigned_raw_entries_is_noop():
    """No signature added when raw tool-calls have no thought_signature."""
    payload_msg = {"role": "assistant", "content": None, "tool_calls": [PAYLOAD_TC_2.copy()]}
    orig = _ai_msg_with_raw_tool_calls([RAW_TC_UNSIGNED])

    _restore_tool_call_signatures(payload_msg, orig)

    assert "thought_signature" not in payload_msg["tool_calls"][0]


def test_tool_call_multiple_sequential_signatures():
    """Sequential tool calls each carry their own signature."""
    raw_tc_a = {
        "id": "call_a",
        "type": "function",
        "function": {"name": "check_flight", "arguments": "{}"},
        "thought_signature": "SIG_STEP1==",
    }
    raw_tc_b = {
        "id": "call_b",
        "type": "function",
        "function": {"name": "book_taxi", "arguments": "{}"},
        "thought_signature": "SIG_STEP2==",
    }
    payload_tc_a = {"type": "function", "id": "call_a", "function": {"name": "check_flight", "arguments": "{}"}}
    payload_tc_b = {"type": "function", "id": "call_b", "function": {"name": "book_taxi", "arguments": "{}"}}
    payload_msg = {"role": "assistant", "content": None, "tool_calls": [payload_tc_a, payload_tc_b]}
    orig = _ai_msg_with_raw_tool_calls([raw_tc_a, raw_tc_b])

    _restore_tool_call_signatures(payload_msg, orig)

    assert payload_tc_a["thought_signature"] == "SIG_STEP1=="
    assert payload_tc_b["thought_signature"] == "SIG_STEP2=="


# ---------------------------------------------------------------------------
# A whole conversation against a service that requires the signature
# ---------------------------------------------------------------------------


#: What is stored for the address the models below are set up with.
SERVICE = hashlib.sha256(b"https://offline.invalid/v1/").hexdigest()[:16]


def _app_config() -> AppConfig:
    return AppConfig(sandbox=SandboxConfig(use="test"))


def _google(signature: str) -> dict:
    return {"extra_content": {"google": {"thought_signature": signature}}}


def _top_level(signature: str) -> dict:
    return {"thought_signature": signature}


def _call(number: int, signed: dict) -> dict:
    return {"id": f"call_{number}", "type": "function", "function": {"name": "lookup", "arguments": f'{{"n": {number}}}'}, **signed}


class _SigningService:
    """Answers with the given calls and refuses them back without their signatures."""

    def __init__(self, calls: list[dict], *, with_index: bool = True, split: bool = False, frames: list[list[dict]] | None = None):
        self.calls = calls
        self.frames = frames
        self.with_index = with_index
        self.split = split
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        replayed = [call for message in body["messages"] if message["role"] == "assistant" for call in message.get("tool_calls", [])]
        if replayed:
            # Without an index LangChain cannot join a continuation frame, and
            # replays it as a further, unsigned call.
            assert len(replayed) == len(self.calls) or (self.split and not self.with_index)
            for sent, made in zip(replayed, self.calls + [{}] * (len(replayed) - len(self.calls)), strict=True):
                if {key: sent[key] for key in ("extra_content", "thought_signature") if key in sent} != {key: made[key] for key in ("extra_content", "thought_signature") if key in made}:
                    return httpx.Response(400, json={"error": {"message": "function call is missing a thought_signature"}})
        calls = [] if replayed else self.calls
        finish = "tool_calls" if calls else "stop"
        content = None if calls else "done"
        base = {"id": "c", "created": 0, "model": "gemini"}
        if not body.get("stream"):
            message = {"role": "assistant", "content": content, **({"tool_calls": calls} if calls else {})}
            return httpx.Response(200, json={**base, "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": finish}]})
        deltas = []
        for index, call in enumerate(calls):
            entry = {**call, **({"index": index} if self.with_index else {})}
            if self.split:
                arguments = call["function"]["arguments"]
                deltas.append({"tool_calls": [{**entry, "function": {**call["function"], "arguments": arguments[:3]}}]})
                deltas.append({"tool_calls": [{**({"index": index} if self.with_index else {}), "function": {"arguments": arguments[3:]}}]})
            else:
                deltas.append({"tool_calls": [entry]})
        if calls and self.frames:
            deltas = [{"tool_calls": frame} for frame in self.frames]
        deltas = deltas or [{"content": content}]
        deltas[0]["role"] = "assistant"
        chunks = [{**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas]
        chunks.append({**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        text = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


def _model(service, name: str = "gemini", address: str = "https://offline.invalid/v1") -> PatchedChatOpenAI:
    client = httpx.Client(transport=httpx.MockTransport(service))
    return PatchedChatOpenAI(model=name, api_key="offline", base_url=address, http_client=client, max_retries=0)


def _ask(model, messages: list, *, streamed: bool) -> AIMessage:
    if not streamed:
        return model.invoke(messages)
    chunks = list(model.stream(messages))
    total = chunks[0]
    for chunk in chunks[1:]:
        total += chunk
    return total


def _round_trip(service: _SigningService, *, streamed: bool, **bound) -> AIMessage:
    model = _model(service).bind(**bound)
    question = HumanMessage(content="look both up")
    answer = _ask(model, [question], streamed=streamed)
    # Saved and loaded again, as between two steps of a run.
    answer = type(answer).model_validate(answer.model_dump())
    results = [ToolMessage(content="ok", tool_call_id=call["id"]) for call in answer.tool_calls]
    assert _ask(model, [question, answer, *results], streamed=streamed).content == "done"
    return answer


@pytest.mark.parametrize("streamed", [False, True], ids=["whole", "streamed"])
@pytest.mark.parametrize(
    "calls",
    [
        pytest.param([_call(1, _google("A=="))], id="one"),
        pytest.param([_call(1, _google("A==")), _call(2, {})], id="first-of-two-signed"),
        pytest.param([_call(1, {}), _call(2, _google("B==")), _call(3, {})], id="middle-signed"),
        pytest.param([_call(1, _google("A==")), _call(2, _google("B=="))], id="both-signed"),
        pytest.param([_call(1, _top_level("A==")), _call(2, {})], id="older-place"),
    ],
)
def test_signatures_go_back_where_they_were_found(calls, streamed):
    _round_trip(_SigningService(calls), streamed=streamed)


@pytest.mark.parametrize("with_index", [True, False], ids=["indexed", "unindexed"])
def test_streamed_call_split_over_frames_keeps_its_signature(with_index):
    _round_trip(_SigningService([_call(1, _google("A=="))], split=True, with_index=with_index), streamed=True)


@pytest.mark.parametrize("streamed", [False, True], ids=["whole", "streamed"])
def test_an_unsigned_reply_adds_nothing(streamed):
    service = _SigningService([_call(1, {"extra_content": {"other": {"note": "x"}}})])
    model = _model(service)
    answer = _ask(model, [HumanMessage(content="look")], streamed=streamed)
    assert "tool_calls" not in answer.additional_kwargs


def _frame(number: int, **fields) -> list[dict]:
    return [{"index": number - 1, **fields}]


def test_signature_in_a_later_frame_stays_with_its_call():
    calls = [_call(1, {}), _call(2, _google("B=="))]
    service = _SigningService(calls, frames=[_frame(1, **_call(1, {})), _frame(2, **_call(2, {})), _frame(2, **_google("B=="))])
    answer = _round_trip(service, streamed=True)
    assert answer.additional_kwargs["tool_calls"] == [{"id": "call_2", "index": 1, "service": SERVICE, **_google("B==")}]


def test_a_streamed_reply_stores_one_entry_for_each_signed_call():
    calls = [_call(1, _google("A==")), _call(2, _google("B=="))]
    frames = [_frame(number, **call) for number, call in enumerate(calls, 1)] + [_frame(number, **_top_level("T==")) for number in (1, 2)]
    service = _SigningService(calls, frames=frames)
    answer = _ask(_model(service), [HumanMessage(content="look")], streamed=True)
    assert answer.additional_kwargs["tool_calls"] == [
        {"id": "call_1", "index": 0, "service": SERVICE, **_google("A=="), **_top_level("T==")},
        {"id": "call_2", "index": 1, "service": SERVICE, **_google("B=="), **_top_level("T==")},
    ]


def test_only_the_signature_and_what_names_its_call_are_stored():
    calls = [_call(1, _google("A=="))]
    for streamed, service in ((False, _SigningService(calls)), (True, _SigningService(calls, split=True))):
        answer = _round_trip(service, streamed=streamed)
        assert answer.additional_kwargs["tool_calls"] == [{"id": "call_1", "index": 0, "service": SERVICE, **_google("A==")}]


@pytest.mark.parametrize("signed", [_google("A=="), _top_level("A==")], ids=["extra-content", "older-place"])
def test_a_signature_repeated_on_a_later_frame_is_kept_once(signed):
    service = _SigningService([_call(1, signed)], frames=[_frame(1, **_call(1, signed)), _frame(1, **signed)])
    _round_trip(service, streamed=True)


def test_streamed_reply_with_a_response_format_keeps_its_signature():
    # LangChain then reads the stream through the SDK's helper, which wraps each frame.
    service = _SigningService([_call(1, _google("A=="))])
    _round_trip(service, streamed=True, response_format={"type": "json_object"})


def test_an_entry_without_a_matching_id_goes_to_the_call_at_its_index():
    # The only signed call is the second one; the request names both anew.
    orig = _ai_msg_with_raw_tool_calls([{"id": "call_old", "index": 1, **_google("B==")}])
    payload = {"role": "assistant", "content": None, "tool_calls": [PAYLOAD_TC_1.copy(), PAYLOAD_TC_2.copy()]}
    _restore_tool_call_signatures(payload, orig)
    assert payload["tool_calls"] == [PAYLOAD_TC_1, {**PAYLOAD_TC_2, **_google("B==")}]


def test_a_removed_call_does_not_come_back_with_its_signature():
    removed, kept = _call(1, _top_level("A==")), _call(2, _google("B=="))
    orig = _ai_msg_with_raw_tool_calls([removed, kept])
    payload = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_2", "type": "function", "function": kept["function"]}]}
    _restore_tool_call_signatures(payload, orig)
    assert payload["tool_calls"] == [{"id": "call_2", "type": "function", "function": kept["function"], **_google("B==")}]


def _strict_service(request: httpx.Request) -> httpx.Response:
    """Another model's service: it refuses any field it does not know."""
    body = json.loads(request.content)
    for message in body["messages"]:
        if any(set(call) - {"id", "type", "function"} for call in message.get("tool_calls", [])):
            return httpx.Response(400, json={"error": {"message": "unknown field in tool_calls"}})
    message = {"role": "assistant", "content": "sure"}
    return httpx.Response(200, json={"id": "c", "created": 0, "model": "other", "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]})


ELSEWHERE = "https://elsewhere.invalid/v1"


@pytest.mark.parametrize("streamed", [False, True], ids=["whole", "streamed"])
def test_a_signature_goes_only_to_the_service_that_made_it(streamed):
    calls = [_call(1, {**_google("A=="), **_top_level("A==")}), _call(2, {})]
    # The frame that repeats the signature must not repeat what is stored beside it.
    frames = [_frame(number, **call) for number, call in enumerate(calls, 1)] + [_frame(1, **_google("A=="))]
    service = _SigningService(calls, frames=frames)
    signer = _model(service)
    conversation: list = [HumanMessage(content="look both up")]
    conversation.append(_ask(signer, conversation, streamed=streamed))
    conversation += [ToolMessage(content="ok", tool_call_id=call["id"]) for call in conversation[1].tool_calls]
    assert "offline.invalid" not in json.dumps(conversation[1].additional_kwargs)

    assert _model(_strict_service, "gemini", ELSEWHERE).invoke(conversation).content == "sure"
    # Back again, the signature is still there.
    assert _ask(signer, conversation, streamed=streamed).content == "done"


@pytest.mark.parametrize("streamed", [False, True], ids=["whole", "streamed"])
def test_a_stand_in_at_the_same_service_takes_over_an_open_tool_turn(streamed):
    calls = [_call(1, _google("A=="))]
    service = _SigningService(calls)

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["model"] == "first-choice" and body["messages"][-1]["role"] == "tool":
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        return service(request)

    first, stand_in = _model(answer, "first-choice"), _model(answer, "stand-in")
    middleware = LLMErrorHandlingMiddleware(app_config=_app_config(), primary_model_name="first-choice", fallback_models=[ModelFallback(name="stand-in", model=stand_in)])
    middleware.retry_max_attempts = 1
    conversation: list = [HumanMessage(content="look it up")]
    conversation.append(_ask(first, conversation, streamed=streamed))
    conversation.append(ToolMessage(content="ok", tool_call_id="call_1"))

    def ask(request: ModelRequest) -> ModelResponse:
        return ModelResponse(result=[_ask(request.model, request.messages, streamed=streamed)])

    reply = middleware.wrap_model_call(ModelRequest(model=first, messages=conversation, state={"messages": conversation}), ask)

    assert reply.result[-1].content == "done"
    assert service.requests[-1]["model"] == "stand-in"


def test_no_reader_is_given_the_address_digest_and_the_signature_still_goes_back():
    service = _SigningService([_call(1, _google("A=="))])
    signer = _model(service)
    question = HumanMessage(content="look it up")
    answer = _ask(signer, [question], streamed=True)
    answer.id = "a1"
    shown = [{"id": "call_1", "index": 0, **_google("A==")}]

    row = {"event_type": "llm.ai.response", "content": answer.model_dump(), "metadata": {}}
    assert person_view_of_messages(answer.model_dump())["additional_kwargs"]["tool_calls"] == shown
    assert person_view_of_messages(answer).additional_kwargs["tool_calls"] == shown
    assert person_view_of_messages([row])[0]["content"]["additional_kwargs"]["tool_calls"] == shown
    assert serialize_for_stream({"messages": [answer]}, mode="values")["messages"][0]["additional_kwargs"]["tool_calls"] == shown
    assert serialize_for_stream((answer, {}), mode="messages")[0]["additional_kwargs"]["tool_calls"] == shown

    # What is stored is untouched, so the next request is signed.
    assert answer.additional_kwargs["tool_calls"][0]["service"] == SERVICE
    assert _ask(signer, [question, answer, ToolMessage(content="ok", tool_call_id="call_1")], streamed=True).content == "done"


def _changed_name(call: dict) -> dict:
    return {**call, "name": "erase"}


def _changed_args(call: dict) -> dict:
    return {**call, "args": {"n": 9}}


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda calls: [_changed_name(calls[0]), calls[1]], id="name"),
        pytest.param(lambda calls: [_changed_args(calls[0]), calls[1]], id="arguments"),
        pytest.param(lambda calls: calls[:1], id="one-call-fewer"),
        pytest.param(None, id="stored-entries"),
    ],
)
def test_a_call_written_back_changed_loses_the_digest_and_its_signature(change):
    signer = _model(_SigningService([_call(1, _google("A==")), _call(2, _google("B=="))]))
    question = HumanMessage(content="look both up")
    stored = _ask(signer, [question], streamed=False)
    stored.id = "a1"
    shown = person_view_of_messages(stored)
    entries = shown.additional_kwargs["tool_calls"]
    calls = stored.tool_calls
    if change is None:
        entries = entries[:1]
    else:
        calls = change(calls)
    written = shown.model_copy(update={"tool_calls": calls, "additional_kwargs": {"tool_calls": entries}})

    kept = with_services_kept([written], [stored])[0]

    assert all("service" not in entry for entry in kept.additional_kwargs["tool_calls"])
    results = [ToolMessage(content="ok", tool_call_id=call["id"]) for call in calls]
    sent = signer._get_request_payload([question, kept, *results])["messages"][1]["tool_calls"]
    assert all(set(call) == {"id", "type", "function"} for call in sent)


def test_a_message_written_back_without_an_id_gets_no_digest():
    stored = AIMessage(content="", id="a1", additional_kwargs={"tool_calls": [{"id": "c1", "service": SERVICE, "thought_signature": "S"}]})
    nameless = AIMessage(content="", additional_kwargs={"tool_calls": [{"id": "c1", "thought_signature": "S"}]})
    assert with_services_kept([nameless], [stored]) == [nameless]


def _looked_up(*, shown: bool) -> tuple[RunLookups, list, AIMessage]:
    """A run's first step: a signed lookup, as the model made it and as it is saved."""
    call = {"id": "c1", "type": "function", "function": {"name": "memory_search", "arguments": '{"query": "the secret question"}'}, **_google("A==")}
    signer = _model(_SigningService([call]))
    question = HumanMessage(content="look it up")
    answer = _ask(signer, [question], streamed=True)
    answer.id = "a1"
    answer.additional_kwargs["reasoning_content"] = "the thinking"
    lookups = RunLookups(shown=shown)
    lookups.know([memory_search_tool])
    return lookups, [question], lookups.take(answer)


def test_a_lookup_leaves_its_signed_call_signed_in_the_run():
    lookups, conversation, saved = _looked_up(shown=True)
    assert saved.additional_kwargs["tool_calls"] == [{"id": "c1", "index": 0, "service": SERVICE}]
    conversation += [saved, lookups.found("c1", "found", name="memory_search")]
    sent = _model(_strict_service)._get_request_payload(lookups.restore(conversation))["messages"][1]["tool_calls"][0]
    assert sent["extra_content"] == _google("A==")["extra_content"]


@pytest.mark.parametrize("shown", [True, False], ids=["own-chat", "bot"])
def test_no_reader_of_a_lookup_is_given_its_question_or_a_digest(shown):
    _, _, saved = _looked_up(shown=shown)
    views = [
        person_view_of_messages(saved.model_dump()),
        serialize_for_stream({"messages": [saved]}, mode="values"),
        serialize_for_stream((saved, {}), mode="messages"),
    ]
    assert SERVICE not in json.dumps(views) and "secret question" not in json.dumps(views)


@pytest.mark.parametrize("shown", [True, False], ids=["own-chat", "bot"])
def test_a_streamed_lookup_sends_no_question_and_no_digest(shown):
    call = {"id": "c1", "type": "function", "function": {"name": "memory_search", "arguments": '{"query": "the secret question"}'}, **_google("A==")}
    lookups = RunLookups(shown=shown)
    lookups.know([memory_search_tool])
    chunks = list(_model(_SigningService([call], split=True)).stream([HumanMessage(content="look it up")]))
    assert any(chunk.additional_kwargs.get("tool_calls") for chunk in chunks)

    sent = json.dumps([serialize_for_stream(lookups.live((chunk, {})), mode="messages") for chunk in chunks])

    assert SERVICE not in sent and "secret" not in sent


@pytest.mark.parametrize("keepers", list(permutations(written_back._KEEPERS)), ids=lambda keepers: "-".join(keeper.__name__.split("_")[1] for keeper in keepers))
def test_a_written_back_answer_gets_all_it_kept_from_its_reader(monkeypatch, keepers):
    _, _, stored = _looked_up(shown=True)
    assert {LOOKUPS_KEY, THINKING_GONE_KEY, SHOWN_THINKING_KEY} <= stored.additional_kwargs.keys()
    shown = person_view_of_messages(stored)
    # A client reads the kept text as thinking and sends it back without the marks.
    back = shown.model_copy(update={"additional_kwargs": {"tool_calls": shown.additional_kwargs["tool_calls"], "reasoning_content": "the thinking"}})
    monkeypatch.setattr(written_back, "_KEEPERS", keepers)

    assert written_back.keep_stored_marks([back], [stored])[0].additional_kwargs == stored.additional_kwargs


def test_a_stored_call_that_names_no_service_is_not_sent():
    orig = AIMessage(
        content="",
        tool_calls=[{"name": "bash", "args": {}, "id": "call_1"}],
        additional_kwargs={"tool_calls": [RAW_TC_SIGNED]},
    )
    model = _model(_strict_service, "gemini-3-pro")
    payload = model._get_request_payload([HumanMessage(content="go"), orig, ToolMessage(content="ok", tool_call_id="call_1")])
    assert "thought_signature" not in payload["messages"][1]["tool_calls"][0]


def test_removing_thinking_removes_the_signature():
    answer = _ask(_model(_SigningService([_call(1, _google("A=="))])), [HumanMessage(content="look")], streamed=False)
    assert "A==" not in json.dumps(without_thinking(answer).additional_kwargs)

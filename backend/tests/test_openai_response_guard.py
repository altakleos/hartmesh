from __future__ import annotations

import asyncio
import json
from concurrent.futures import CancelledError as FutureCancelledError
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from deerflow.agents.middlewares.model_length_finish_reason_middleware import ModelLengthFinishReasonMiddleware
from deerflow.models.openai_response import GuardedAzureChatOpenAI, GuardedChatOpenAI
from deerflow.models.patched_deepseek import GuardedChatDeepSeek, PatchedChatDeepSeek
from deerflow.models.patched_mimo import PatchedChatMiMo
from deerflow.models.patched_minimax import PatchedChatMiniMax
from deerflow.models.patched_openai import PatchedChatOpenAI
from deerflow.models.patched_stepfun import PatchedChatStepFun
from deerflow.models.response_errors import EmptyModelResponseError
from deerflow.models.vllm_provider import VllmChatModel
from deerflow.subagents.status_contract import make_subagent_additional_kwargs


def test_http_200_with_empty_choices_raises_retryable_response_error():
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(
            200,
            json={
                "id": "chatcmpl-empty",
                "object": "chat.completion",
                "created": 1,
                "model": "test-model",
                "choices": [],
            },
        )
    )
    http_client = httpx.Client(transport=transport, trust_env=False)
    http_async_client = httpx.AsyncClient(transport=transport, trust_env=False)
    model = GuardedChatOpenAI(
        model="test-model",
        api_key="sk-test",
        base_url="https://provider.invalid/v1",
        max_retries=0,
        http_client=http_client,
        http_async_client=http_async_client,
    )

    try:
        with pytest.raises(EmptyModelResponseError, match="empty choices"):
            model.invoke("hello")
    finally:
        http_client.close()
        asyncio.run(http_async_client.aclose())


# A streamed tool call that ends with no finish reason must not run (bytedance/deer-flow#8900).
_ARGS = json.dumps({"path": "/mnt/user-data/workspace/billing.py", "content": 'RATES = {"basic": 12, "pro": 36}\n\ndef invoice(plan):\n    return RATES[plan]\n'})
# Cut right after the first "}" inside the new content, as in the issue.
_CUT_ARGS = _ARGS[: _ARGS.index("}") + 1]

_WRITE_FILE = {
    "type": "function",
    "function": {
        "name": "write_file",
        "description": "Write a file.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]},
    },
}


def _chunk(delta: dict | None, finish_reason: str | None = None, *, completion_id: str = "chatcmpl-1", choice: int = 0) -> str:
    body = {"id": completion_id, "object": "chat.completion.chunk", "created": 1, "model": "test-model", "choices": [{"index": choice, "delta": delta, "finish_reason": finish_reason}]}
    return f"data: {json.dumps(body)}\n\n"


def _tool_stream(shape: str) -> bytes:
    args = _ARGS if shape in ("full", "valid_nofinish") else _CUT_ARGS
    events = [_chunk({"role": "assistant", "content": None, "tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": {"name": "write_file", "arguments": ""}}]})]
    events += [_chunk({"tool_calls": [{"index": 0, "function": {"arguments": args[i : i + 40]}}]}) for i in range(0, len(args), 40)]
    if shape == "full":
        events += [_chunk({}, "tool_calls"), "data: [DONE]\n\n"]
    elif shape == "cut_length":
        events += [_chunk({}, "length"), "data: [DONE]\n\n"]
    # cut_nofinish: the body just ends, with no finish_reason chunk and no [DONE].
    return "".join(events).encode()


def _text_stream_no_finish() -> bytes:
    return (_chunk({"role": "assistant", "content": "Hello"}) + _chunk({"content": " there"})).encode()


class FailingStream(httpx.SyncByteStream, httpx.AsyncByteStream):
    def __init__(self, body: bytes, error: BaseException):
        self.body = body
        self.error = error
        self.closed = False

    def __iter__(self):
        yield self.body
        raise self.error

    async def __aiter__(self):
        yield self.body
        raise self.error

    def close(self):
        self.closed = True

    async def aclose(self):
        self.closed = True


def _stream_response(body: bytes | FailingStream):
    headers = {"content-type": "text/event-stream"}
    if isinstance(body, FailingStream):
        return httpx.Response(200, headers=headers, stream=body)
    return httpx.Response(200, headers=headers, content=body)


def _model(body: bytes | FailingStream, model_class: type = GuardedChatOpenAI) -> tuple[GuardedChatOpenAI | PatchedChatDeepSeek, httpx.Client, httpx.AsyncClient]:
    transport = httpx.MockTransport(lambda _request: _stream_response(body))
    http_client = httpx.Client(transport=transport, trust_env=False)
    http_async_client = httpx.AsyncClient(transport=transport, trust_env=False)
    # ChatDeepSeek reads its endpoint from ``api_base``; ChatOpenAI from ``base_url``.
    endpoint_key = "api_base" if issubclass(model_class, GuardedChatDeepSeek) else "base_url"
    endpoint = {"azure_endpoint": "https://provider.invalid", "api_version": "2024-10-21"} if model_class is GuardedAzureChatOpenAI else {endpoint_key: "https://provider.invalid/v1"}
    model = model_class(
        model="test-model",
        api_key="sk-test",
        max_retries=0,
        streaming=True,
        http_client=http_client,
        http_async_client=http_async_client,
        **endpoint,
    )
    return model, http_client, http_async_client


# PatchedChatDeepSeek is the OpenAI-compatible adapter of the DeepSeek, Doubao,
# Kimi and GLM presets; it subclasses BaseChatOpenAI, not ChatOpenAI.
_STREAMING_ADAPTERS = pytest.mark.parametrize("model_class", [GuardedChatOpenAI, GuardedChatDeepSeek, PatchedChatDeepSeek], ids=["openai", "deepseek", "patched-deepseek"])


def _invoke(body: bytes | FailingStream, *, use_async: bool = False, tools: bool = True, model_class: type = GuardedChatOpenAI):
    model, http_client, http_async_client = _model(body, model_class)
    runnable = model.bind_tools([_WRITE_FILE]) if tools else model
    try:
        if use_async:
            return asyncio.run(runnable.ainvoke("Raise the prices in billing.py"))
        return runnable.invoke("Raise the prices in billing.py")
    finally:
        http_client.close()
        asyncio.run(http_async_client.aclose())


def _after_model(message):
    runtime = MagicMock()
    runtime.context = {"thread_id": "thread-1", "run_id": "run-1"}
    return ModelLengthFinishReasonMiddleware()._apply({"messages": [message]}, runtime)


@_STREAMING_ADAPTERS
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("shape", ["cut_nofinish", "valid_nofinish"])
def test_cut_tool_call_stream_without_finish_reason_is_not_executed(use_async, model_class, shape):
    message = _invoke(_tool_stream(shape), use_async=use_async, model_class=model_class)

    # LangChain completes the partial JSON, so the call looks whole on its own.
    assert message.tool_calls and message.tool_calls[0]["name"] == "write_file"
    assert message.response_metadata.get("stream_truncated") is True

    result = _after_model(message)

    assert result is not None
    replacement = result["messages"][0]
    assert replacement.tool_calls == []
    assert replacement.additional_kwargs["model_length_termination"]["suppressed_tool_call_names"] == ["write_file"]
    assert replacement.additional_kwargs["model_length_termination"]["detector"] == "stream_truncated_tool_call"


@pytest.mark.parametrize("model_class", [PatchedChatOpenAI, PatchedChatMiMo, PatchedChatMiniMax, PatchedChatStepFun, VllmChatModel])
def test_compatible_adapters_only_permit_completed_calls(model_class):
    interrupted = _invoke(_tool_stream("valid_nofinish"), model_class=model_class)
    assert not _after_model(interrupted)["messages"][0].tool_calls
    completed = _invoke(_tool_stream("full"), model_class=model_class)
    assert completed.tool_calls
    assert _after_model(completed) is None


@pytest.mark.parametrize("finish", ["error", "content_filter", "incomplete"])
def test_unsuccessful_finish_without_a_safety_guard_cannot_authorize_calls(finish):
    message = _invoke(_tool_stream("valid_nofinish") + _chunk({}, finish).encode())
    assert not _after_model(message)["messages"][0].tool_calls


@pytest.mark.parametrize("signals", [("length", "stop"), ("content_filter", "tool_calls"), ("tool_calls", "length")])
def test_conflicting_finish_signals_cannot_authorize_partial_arguments(signals):
    body = _tool_stream("cut_nofinish") + b"".join(_chunk({}, finish).encode() for finish in signals)
    message = _invoke(body)
    assert message.tool_calls
    assert message.response_metadata.get("stream_truncated") is True
    assert not _after_model(message)["messages"][0].tool_calls


@pytest.mark.parametrize(
    ("signals", "expected"),
    [
        (("content_filter", "tool_calls"), "content_filter"),
        (("content_filter", 1), "content_filter"),
        ((1, "content_filter"), "content_filter"),
        (("content_filter", {}), "content_filter"),
        (("length", "CONTENT_FILTER"), "CONTENT_FILTER"),
        (("MAX_TOKENS", "SAFETY", "SAFETY"), "SAFETY"),
        (("SAFETY", "content_filter"), "content_filter"),  # First configured detector wins.
        (("sensitive", "length"), "sensitive"),
        (("content_", "filter"), None),
    ],
)
def test_conflicting_chat_signals_preserve_discrete_safety_evidence(signals, expected):
    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware
    from deerflow.agents.middlewares.safety_termination_detectors import OpenAICompatibleContentFilterDetector

    body = _tool_stream("valid_nofinish") + b"".join(_chunk({}, reason).encode() for reason in signals)
    message = _invoke(body)
    detectors = [OpenAICompatibleContentFilterDetector(finish_reasons=["sensitive"])] if expected == "sensitive" else None
    _assert_interruption_audit(message, SafetyFinishReasonMiddleware(detectors), expected)


def _assert_interruption_audit(message, safety, expected):
    journal = MagicMock()
    runtime = SimpleNamespace(context={"run_id": "run-1", "__run_journal": journal})
    state = {"messages": [message]}
    length = ModelLengthFinishReasonMiddleware()
    for guard in (safety, length, safety, length):
        state = guard.after_model(state, runtime) or state
    reply = state["messages"][0]
    assert runtime.context["stop_reason"] == "model_stream_interrupted"
    assert not reply.tool_calls and not reply.invalid_tool_calls
    assert "billing.py" not in repr(reply.model_dump())
    assert reply.additional_kwargs["model_length_termination"]["suppressed_tool_call_count"] == 1
    if expected is None:
        assert "safety_termination" not in reply.additional_kwargs
        journal.record_middleware.assert_not_called()
        return
    assert reply.additional_kwargs["safety_termination"]["reason_value"] == expected
    journal.record_middleware.assert_called_once()
    changes = journal.record_middleware.call_args.kwargs["changes"]
    assert changes["reason_value"] == expected
    assert changes["suppressed_tool_call_count"] == 1
    assert changes["suppressed_tool_call_names"] == ["write_file"]
    assert "billing.py" not in repr(changes)


@pytest.mark.parametrize("reason", ["tool_calls", "stop", "length", "max_tokens", "content_filter", "LENGTH", "MAX_TOKENS"])
@pytest.mark.parametrize("use_async", [False, True])
def test_premature_finish_reason_does_not_cover_later_tool_call_deltas(reason, use_async):
    from deerflow.runtime.runs.worker import _has_durable_goal_turn_receipt

    tail = _chunk({"tool_calls": [{"index": 0, "function": {"arguments": " "}}]})
    message = _invoke(_tool_stream("valid_nofinish") + (_chunk({}, reason) + tail).encode(), use_async=use_async)
    assert message.tool_calls
    assert message.response_metadata["stream_truncated"] is True
    runtime = MagicMock()
    runtime.context = {"run_id": "run-1"}
    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware

    result = {"messages": [message]}
    for middleware in (SafetyFinishReasonMiddleware(), ModelLengthFinishReasonMiddleware()):
        result = middleware.after_model(result, runtime) or result
    assert not result["messages"][0].tool_calls
    if reason == "content_filter":
        assert result["messages"][0].additional_kwargs["safety_termination"]["suppressed_tool_call_count"] == 1
    assert runtime.context["stop_reason"] == "model_stream_interrupted"
    assert not _has_durable_goal_turn_receipt(SimpleNamespace(checkpoint={"id": "checkpoint-1"}), result["messages"])


@_STREAMING_ADAPTERS
def test_complete_tool_call_stream_still_runs(model_class):
    message = _invoke(_tool_stream("full"), model_class=model_class)

    assert message.response_metadata.get("finish_reason") == "tool_calls"
    assert "stream_truncated" not in message.response_metadata
    assert json.loads(_ARGS) == message.tool_calls[0]["args"]
    assert _after_model(message) is None


@_STREAMING_ADAPTERS
@pytest.mark.parametrize(("finish", "detector"), [("length", "openai_compatible_length"), ("LENGTH", "openai_compatible_length"), ("MAX_TOKENS", "gemini_max_tokens"), ("Max_Tokens", "gemini_max_tokens")])
def test_cut_tool_call_stream_with_length_is_handled_as_before(model_class, finish, detector):
    message = _invoke(_tool_stream("cut_nofinish") + _chunk({}, finish).encode() + b"data: [DONE]\n\n", model_class=model_class)

    assert "stream_truncated" not in message.response_metadata
    runtime = SimpleNamespace(context={"run_id": "run-1"})
    result = ModelLengthFinishReasonMiddleware().after_model({"messages": [message]}, runtime)
    assert runtime.context["stop_reason"] == "model_length_capped"
    assert result["messages"][0].tool_calls == []
    marker = result["messages"][0].additional_kwargs["model_length_termination"]
    assert marker["detector"] == detector
    assert marker["reason_value"] == finish


@_STREAMING_ADAPTERS
def test_text_stream_without_finish_reason_is_not_marked(model_class):
    message = _invoke(_text_stream_no_finish(), tools=False, model_class=model_class)

    assert message.content == "Hello there"
    assert "stream_truncated" not in message.response_metadata
    assert _after_model(message) is None


# The Responses API ends a reply with response.completed, not finish_reason.
def _responses_payload(*, cut: bool, response_id: str = "resp_1", status: str = "completed", reason: str | None = None) -> dict:
    args = _CUT_ARGS if cut else _ARGS
    item = {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "write_file", "arguments": args, "status": "completed"}
    return {
        "id": response_id,
        "object": "response",
        "created_at": 1,
        "model": "test-model",
        "status": status,
        "error": None,
        "incomplete_details": {"reason": reason} if reason else None,
        "output": [item],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
        "usage": {"input_tokens": 1, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 1, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 2},
    }


def _responses_stream(*, cut: bool, response_id: str = "resp_1", status: str = "completed", reason: str | None = None) -> bytes:
    response = _responses_payload(cut=cut, response_id=response_id, status=status, reason=reason)
    item = response["output"][0]
    args = item["arguments"]
    events = [
        {"type": "response.created", "response": {**response, "status": "in_progress", "output": [], "usage": None}},
        {"type": "response.output_item.added", "output_index": 0, "item": {**item, "arguments": "", "status": "in_progress"}},
    ]
    events += [{"type": "response.function_call_arguments.delta", "output_index": 0, "item_id": "fc_1", "delta": args[i : i + 40]} for i in range(0, len(args), 40)]
    if not cut:
        events += [{"type": "response.output_item.done", "output_index": 0, "item": item}, {"type": "response.completed" if status == "completed" else "response.incomplete", "response": response}]
    for sequence_number, event in enumerate(events):
        event["sequence_number"] = sequence_number
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()


def _invoke_responses(body: bytes | FailingStream, *, use_async: bool = False, headers: bool = False):
    transport = httpx.MockTransport(lambda _request: _stream_response(body))
    http_client = httpx.Client(transport=transport, trust_env=False)
    http_async_client = httpx.AsyncClient(transport=transport, trust_env=False)
    model = GuardedChatOpenAI(
        model="test-model",
        api_key="sk-test",
        base_url="https://provider.invalid/v1",
        max_retries=0,
        streaming=True,
        use_responses_api=True,
        include_response_headers=headers,
        http_client=http_client,
        http_async_client=http_async_client,
    ).bind_tools([_WRITE_FILE])
    try:
        if use_async:
            return asyncio.run(model.ainvoke("Raise the prices in billing.py"))
        return model.invoke("Raise the prices in billing.py")
    finally:
        http_client.close()
        asyncio.run(http_async_client.aclose())


@pytest.mark.parametrize(
    ("first", "second_status", "expected"),
    [
        ("max_output_tokens", "incomplete", "content_filter"),
        ("content_filter", "incomplete", "content_filter"),
        ("max_output_tokens", "failed", None),
    ],
)
def test_conflicting_responses_signals_preserve_discrete_safety_evidence(first, second_status, expected):
    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware

    body = _responses_stream(cut=False, status="incomplete", reason=first)
    second = _responses_payload(cut=False, status=second_status, reason="content_filter")
    event = {"type": "response.incomplete", "response": second, "sequence_number": body.count(b"data:")}
    message = _invoke_responses(body + f"data: {json.dumps(event)}\n\n".encode(), use_async=True)
    _assert_interruption_audit(message, SafetyFinishReasonMiddleware(), expected)


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("malformed", [{"status": 1}, {"incomplete_details": {"reason": 1}}])
@pytest.mark.parametrize("first", ["max_output_tokens", "content_filter"])
def test_malformed_responses_terminal_cannot_hide_a_prior_guard(use_async, malformed, first):
    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware

    body = _responses_stream(cut=False, status="incomplete", reason=first)
    second = {**_responses_payload(cut=False, status="incomplete", reason="max_output_tokens"), **malformed}
    event = {"type": "response.incomplete", "response": second, "sequence_number": body.count(b"data:")}
    message = _invoke_responses(body + f"data: {json.dumps(event)}\n\n".encode(), use_async=use_async)
    _assert_interruption_audit(message, SafetyFinishReasonMiddleware(), "content_filter" if first == "content_filter" else None)


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("headers", [False, True])
def test_completed_responses_tool_call_stream_still_runs(use_async, headers):
    message = _invoke_responses(_responses_stream(cut=False), use_async=use_async, headers=headers)

    assert message.response_metadata.get("status") == "completed"
    assert "stream_truncated" not in message.response_metadata
    assert json.loads(_ARGS) == message.tool_calls[0]["args"]
    assert _after_model(message) is None


@pytest.mark.parametrize("use_async", [False, True])
def test_responses_tool_call_stream_cut_before_completion_is_not_executed(use_async):
    message = _invoke_responses(_responses_stream(cut=True), use_async=use_async)

    assert message.response_metadata.get("stream_truncated") is True
    result = _after_model(message)
    assert result is not None
    assert result["messages"][0].tool_calls == []


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("model_class", [GuardedChatOpenAI, GuardedAzureChatOpenAI, GuardedChatDeepSeek, PatchedChatDeepSeek, PatchedChatOpenAI, PatchedChatMiMo, PatchedChatMiniMax, PatchedChatStepFun, VllmChatModel])
def test_failed_stream_after_tool_data_is_guarded(model_class, use_async):
    stream = FailingStream(_tool_stream("valid_nofinish"), httpx.ReadError("private read failure"))
    message = _invoke(stream, use_async=use_async, model_class=model_class)
    assert stream.closed
    assert "private read failure" not in repr(message.model_dump())
    assert message.response_metadata["stream_truncated"] is True
    guarded = _after_model(message)["messages"][0]
    assert not guarded.tool_calls and not guarded.invalid_tool_calls
    assert guarded.additional_kwargs["model_length_termination"]["detector"] == "stream_truncated_tool_call"


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("responses", [False, True])
@pytest.mark.parametrize("failure", ["protocol", "provider", "malformed"])
def test_failed_stream_guards_partial_tool_arguments(use_async, responses, failure):
    body = _responses_stream(cut=True) if responses else _tool_stream("cut_nofinish")
    invoke = _invoke_responses if responses else _invoke
    if failure == "malformed":
        message = invoke(body + b'data: {"invalid":\n\n', use_async=use_async)
    else:
        stream = FailingStream(body, httpx.RemoteProtocolError("broken") if failure == "protocol" else RuntimeError("provider stream failed"))
        message = invoke(stream, use_async=use_async)
        assert stream.closed
    assert message.response_metadata["stream_truncated"] is True
    guarded = _after_model(message)["messages"][0]
    assert not guarded.tool_calls and not guarded.invalid_tool_calls
    assert "billing.py" not in repr(guarded.model_dump())


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("with_tool", [False, True])
@pytest.mark.parametrize(
    ("api", "reason", "expected"),
    [
        ("chat", "length", "model_length_capped"),
        ("chat", "MAX_TOKENS", "model_length_capped"),
        ("chat", "content_filter", "safety_capped"),
        ("chat", "SAFETY", "safety_capped"),
        ("responses", "max_output_tokens", "model_length_capped"),
        ("responses", "content_filter", "safety_capped"),
    ],
)
def test_failed_stream_preserves_confirmed_guard(use_async, with_tool, api, reason, expected):
    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware

    if api == "chat":
        body = (_tool_stream("cut_nofinish") if with_tool else _text_stream_no_finish()) + _chunk({}, reason).encode()
        invoke = _invoke
    else:
        invoke = _invoke_responses
        if with_tool:
            body = _responses_stream(cut=False, status="incomplete", reason=reason)
        else:
            response = {**_responses_payload(cut=False, status="incomplete", reason=reason), "output": []}
            events = [
                {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_1", "delta": "Partial", "sequence_number": 0},
                {"type": "response.incomplete", "response": response, "sequence_number": 1},
            ]
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()
    stream = FailingStream(body, httpx.ReadError("failed after terminal"))
    message = invoke(stream, use_async=use_async)
    assert stream.closed
    assert bool(message.tool_calls) == with_tool
    if api == "chat" and expected == "model_length_capped":
        assert "stream_truncated" not in message.response_metadata
    runtime = SimpleNamespace(context={"run_id": "guard"})
    state = {"messages": [message]}
    for guard in (SafetyFinishReasonMiddleware(), ModelLengthFinishReasonMiddleware()):
        state = guard.after_model(state, runtime) or state
    reply = state["messages"][0]
    assert runtime.context["stop_reason"] == expected
    assert not reply.tool_calls and not reply.invalid_tool_calls
    assert "billing.py" not in repr(reply.model_dump())
    assert "interrupted" not in str(reply.content)


@pytest.mark.parametrize("use_async", [False, True])
def test_failed_stream_uses_active_safety_detector_only_for_unsuccessful_endings(use_async):
    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware
    from deerflow.agents.middlewares.safety_termination_detectors import OpenAICompatibleContentFilterDetector

    guard = SafetyFinishReasonMiddleware([OpenAICompatibleContentFilterDetector(finish_reasons=["sensitive", "tool_calls"])])

    def invoke(reason):
        body = (_tool_stream("valid_nofinish") if reason == "tool_calls" else _text_stream_no_finish()) + _chunk({}, reason).encode()
        return _invoke(FailingStream(body, httpx.ReadError("dropped after finish")), use_async=use_async)

    reply = guard.wrap_model_call(None, lambda _: invoke("sensitive"))
    assert guard.detects_termination(reply)
    for reason in ("tool_calls", "content_filter"):
        with pytest.raises(httpx.ReadError):
            guard.wrap_model_call(None, lambda _, reason=reason: invoke(reason))
    with pytest.raises(httpx.ReadError):
        invoke("sensitive")


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("stage", ["before", "text", "unknown", "conflicting", "completed", "responses-completed"])
def test_failed_stream_preserves_unrelated_errors(use_async, stage):
    bodies = {
        "before": b"",
        "text": _text_stream_no_finish(),
        "unknown": _text_stream_no_finish() + _chunk({}, "unknown").encode(),
        "conflicting": _text_stream_no_finish() + (_chunk({}, "length") + _chunk({}, "stop")).encode(),
        "completed": _tool_stream("full").split(b"data: [DONE]")[0],
        "responses-completed": _responses_stream(cut=False),
    }
    error = httpx.ReadError("ordinary error")
    stream = FailingStream(bodies[stage], error)
    invoke = _invoke_responses if stage == "responses-completed" else _invoke
    with pytest.raises(type(error)) as raised:
        invoke(stream, use_async=use_async)
    assert raised.value is error
    assert stream.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("cancel", [asyncio.CancelledError, FutureCancelledError])
@pytest.mark.parametrize("cap", [False, True])
async def test_failed_stream_propagates_cancellation_after_tool_data(use_async, cancel, cap):
    body = _tool_stream("cut_nofinish") + (_chunk({}, "length").encode() if cap else b"")
    stream = FailingStream(body, cancel())
    model, client, async_client = _model(stream)
    runnable = model.bind_tools([_WRITE_FILE])
    try:
        with pytest.raises(cancel):
            if use_async:
                _ = [chunk async for chunk in runnable.astream("write")]
            else:
                list(runnable.stream("write"))
        assert stream.closed
    finally:
        client.close()
        await async_client.aclose()


def _chained_requests(*turns: bytes) -> list[dict]:
    """Run one turn per body with chaining on, through the length guard; return the outgoing request bodies."""
    requests: list[dict] = []
    bodies = [*turns, _responses_stream(cut=False)]

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=bodies[len(requests) - 1])

    with httpx.Client(transport=httpx.MockTransport(handle), trust_env=False) as http_client:
        model = GuardedChatOpenAI(
            model="test-model",
            api_key="sk-test",
            base_url="https://provider.invalid/v1",
            max_retries=0,
            streaming=True,
            use_responses_api=True,
            use_previous_response_id=True,
            http_client=http_client,
        ).bind_tools([_WRITE_FILE])
        history: list = []
        for number in range(len(bodies)):
            history.append(HumanMessage(content=f"turn {number + 1}"))
            reply = model.invoke(history)
            replaced = _after_model(reply)
            reply = replaced["messages"][0] if replaced else reply
            history.append(reply)
            history += [ToolMessage(content="ok", tool_call_id=call["id"]) for call in reply.tool_calls]
    return requests


def test_interrupted_responses_stream_is_not_chained_to():
    second = _chained_requests(_responses_stream(cut=True))[1]

    assert "previous_response_id" not in second
    # With no usable response id the whole sanitized history is replayed.
    assert "turn 1" in json.dumps(second["input"])
    assert not [item for item in second["input"] if item.get("type") == "function_call"]


def test_interrupted_responses_stream_chains_to_the_last_completed_response():
    third = _chained_requests(_responses_stream(cut=False), _responses_stream(cut=True, response_id="resp_2"))[2]

    assert third["previous_response_id"] == "resp_1"
    assert "turn 2" in json.dumps(third["input"])
    assert not [item for item in third["input"] if item.get("type") == "function_call"]


def test_interrupted_stream_is_reported_as_interrupted_not_as_length_cap():
    middleware = ModelLengthFinishReasonMiddleware()
    runtime = MagicMock()
    runtime.context = {"thread_id": "thread-1", "run_id": "run-1"}

    replacement = middleware._apply({"messages": [_invoke(_tool_stream("cut_nofinish"))]}, runtime)["messages"][0]

    assert "interrupted" in replacement.content
    assert "output limit" not in replacement.content
    assert runtime.context["stop_reason"] == "model_stream_interrupted"
    assert middleware.consume_stop_reason("run-1") == "model_stream_interrupted"
    assert make_subagent_additional_kwargs("completed", result="partial", stop_reason="model_stream_interrupted")["subagent_stop_reason"] == "model_stream_interrupted"


def test_length_capped_stream_keeps_the_length_notice():
    runtime = MagicMock()
    runtime.context = {"thread_id": "thread-1", "run_id": "run-1"}

    replacement = ModelLengthFinishReasonMiddleware()._apply({"messages": [_invoke(_tool_stream("cut_length"))]}, runtime)["messages"][0]

    assert "output limit" in replacement.content
    assert runtime.context["stop_reason"] == "model_length_capped"


@pytest.mark.parametrize("status", ["in_progress", "queued", "cancelled", "failed", "incomplete"])
def test_responses_status_other_than_completed_cannot_authorize_a_call(status):
    body = _responses_stream(cut=False, status=status)
    message = _invoke_responses(body)
    assert message.tool_calls[0]["args"] == json.loads(_ARGS)

    replacement = _after_model(message)["messages"][0]

    assert not replacement.tool_calls
    assert replacement.additional_kwargs["model_length_termination"]["detector"] == "stream_truncated_tool_call"
    assert replacement.response_metadata["status"] == status
    assert "id" not in replacement.response_metadata
    assert replacement.usage_metadata["total_tokens"] == 2
    assert "previous_response_id" not in _chained_requests(body)[1]


@pytest.mark.parametrize(("reason", "expected"), [("max_output_tokens", "model_length_capped"), ("content_filter", "safety_capped")])
def test_interrupted_responses_stream_preserves_specific_guard_provenance(reason, expected):
    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware

    message = _invoke_responses(_responses_stream(cut=False, status="incomplete", reason=reason))
    runtime = MagicMock()
    runtime.context = {"run_id": "run-1"}
    state = {"messages": [message]}
    for middleware in (SafetyFinishReasonMiddleware(), ModelLengthFinishReasonMiddleware()):
        state = middleware.after_model(state, runtime) or state

    replacement = state["messages"][0]
    assert not replacement.tool_calls
    assert "id" not in replacement.response_metadata
    assert replacement.response_metadata["incomplete_details"]["reason"] == reason
    assert runtime.context["stop_reason"] == expected
    assert "interrupted" not in str(replacement.content)
    if reason == "content_filter":
        assert "model_length_termination" not in replacement.additional_kwargs


@pytest.mark.parametrize("use", ["langchain_openai:AzureChatOpenAI", "langchain_openai.chat_models:ChatOpenAI", "langchain_deepseek.chat_models:ChatDeepSeek"])
def test_factory_routes_builtin_compatible_adapters_through_the_guard(use):
    from deerflow.config.app_config import AppConfig
    from deerflow.models.factory import create_chat_model

    transport = httpx.MockTransport(lambda _request: httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_tool_stream("valid_nofinish")))
    config = AppConfig.model_validate({"models": [{"use": use, "name": "test", "model": "test"}], "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}})
    options = {"azure_endpoint": "https://provider.invalid", "api_version": "2024-10-21"} if "Azure" in use else {("api_base" if "DeepSeek" in use else "base_url"): "https://provider.invalid/v1"}
    with httpx.Client(transport=transport, trust_env=False) as client:
        model = create_chat_model("test", app_config=config, attach_tracing=False, http_client=client, api_key="offline", streaming=True, max_retries=0, **options)
        message = model.bind_tools([_WRITE_FILE]).invoke("Update billing.py")
    assert message.tool_calls[0]["args"] == json.loads(_ARGS)
    assert _after_model(message)["messages"][0].tool_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("max_tokens", [1000, 2000])
@pytest.mark.parametrize("read_error", [False, True])
async def test_lead_graph_drops_interrupted_call_and_charges_usage_once(max_tokens, read_error):
    from langchain.agents import create_agent
    from langchain.tools import tool

    from deerflow.agents.middlewares.token_budget_middleware import TokenBudgetMiddleware
    from deerflow.config.token_budget_config import TokenBudgetConfig

    executed = []
    requests = []

    @tool
    def write_file(path: str, content: str) -> str:
        """Write a file."""
        executed.append((path, content))
        return "written"

    def handle(request):
        requests.append(request)
        if len(requests) == 1:
            events = [json.loads(line.removeprefix("data: ")) for line in _tool_stream("valid_nofinish").decode().splitlines() if line]
            for index, event in enumerate(events):
                event["usage"] = {"prompt_tokens": 1000, "completion_tokens": index + 1, "total_tokens": 1001 + index}
            body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
            if read_error:
                return _stream_response(FailingStream(body.encode(), httpx.ReadTimeout("stream timed out")))
        else:
            body = _chunk({"role": "assistant", "content": "unexpected"}, "stop")
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    budget = TokenBudgetMiddleware.from_config(TokenBudgetConfig(enabled=True, max_tokens=max_tokens))
    context = {"run_id": "lead", "stop_reason": "model_length_capped", "locale": "zh-CN"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), trust_env=False) as client:
        model = PatchedChatDeepSeek(model="test", api_key="offline", api_base="https://provider.invalid/v1", max_retries=0, streaming=True, http_async_client=client)
        graph = create_agent(model, tools=[write_file], middleware=[budget, ModelLengthFinishReasonMiddleware()], context_schema=dict)
        result = await graph.ainvoke({"messages": [HumanMessage(content="Update billing.py")]}, context=context)
    assert not executed
    assert len(requests) == 1
    last = result["messages"][-1]
    assert not last.tool_calls
    assert "中断" in last.content
    assert context["stop_reason"] == "model_stream_interrupted"
    assert budget._cumulative_usage["lead"].total == last.usage_metadata["total_tokens"] == 1000 + _tool_stream("valid_nofinish").count(b"data: ")


@pytest.mark.parametrize("use_async", [False, True])
def test_cut_responses_stream_reusing_historical_message_id_cannot_bypass_guards(use_async):
    from langchain.agents import create_agent
    from langchain.tools import tool

    requests = []
    writes = []

    @tool
    def write_file(path: str, content: str) -> str:
        """Record a synthetic write."""
        writes.append((path, content))
        return "ok"

    def handle(request):
        requests.append(request)
        if len(requests) > 1:
            raise AssertionError("An interrupted call must not trigger another model turn")
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_responses_stream(cut=True))

    transport = httpx.MockTransport(handle)
    with httpx.Client(transport=transport, trust_env=False) as client:
        async_client = httpx.AsyncClient(transport=transport, trust_env=False)
        try:
            model = GuardedChatOpenAI(model="test", api_key="offline", base_url="https://provider.invalid/v1", use_responses_api=True, streaming=True, http_client=client, http_async_client=async_client, max_retries=0)
            graph = create_agent(model, tools=[write_file], middleware=[ModelLengthFinishReasonMiddleware()], context_schema=dict)
            state = {"messages": [HumanMessage("before"), AIMessage(id="resp_1", content="previous reply"), HumanMessage("now")]}
            context = {"run_id": "lead"}
            result = asyncio.run(graph.ainvoke(state, context=context)) if use_async else graph.invoke(state, context=context)
        finally:
            asyncio.run(async_client.aclose())
    assert not writes
    assert len(requests) == 1
    assert result["messages"][1].content == "previous reply"
    last = result["messages"][-1]
    assert last.id != "resp_1"
    assert not last.tool_calls
    assert context["stop_reason"] == "model_stream_interrupted"


@pytest.mark.asyncio
async def test_cut_bound_responses_stream_preserves_each_clients_sampling_policy():
    from openai import AsyncOpenAI

    from deerflow.config.app_config import AppConfig
    from deerflow.models.factory import create_chat_model

    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_responses_stream(cut=True))

    config = AppConfig.model_validate(
        {
            "models": [{"use": "langchain_openai.chat_models.base:ChatOpenAI", "name": "test", "model": "gpt-6-sol", "base_url": "https://api.openai.com/v1", "use_responses_api": True, "temperature": 0.4}],
            "sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"},
        }
    )
    transport = httpx.MockTransport(handle)
    with httpx.Client(transport=transport, trust_env=False) as client:
        async with AsyncOpenAI(api_key="offline", base_url="https://provider.invalid/v1", http_client=httpx.AsyncClient(transport=transport, trust_env=False)) as custom:
            model = create_chat_model("test", app_config=config, attach_tracing=False, http_client=client, root_async_client=custom, async_client=custom.chat.completions, api_key="offline", streaming=True, max_retries=0)
            bound = model.bind_tools([_WRITE_FILE])
            replies = [await bound.ainvoke("Update billing.py"), bound.invoke("Update billing.py")]

    custom_request, official_request = requests
    assert custom_request.url.host == "provider.invalid"
    assert json.loads(custom_request.content)["temperature"] == 0.4
    assert official_request.url.host == "api.openai.com"
    assert "temperature" not in json.loads(official_request.content)
    for request, reply in zip(requests, replies, strict=True):
        assert json.loads(request.content)["tools"][0]["name"] == "write_file"
        assert reply.tool_calls and reply.response_metadata.get("stream_truncated") is True
        assert not _after_model(reply)["messages"][0].tool_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("switch", "streaming", "reason", "expected", "late_delta"),
    [
        (False, True, None, "model_stream_interrupted", False),
        (True, True, None, "model_stream_interrupted", False),
        (False, True, "content_filter", "safety_capped", False),
        (False, False, "content_filter", "safety_capped", False),
        (False, True, "max_output_tokens", "model_length_capped", False),
        (False, True, "max_output_tokens", "model_stream_interrupted", True),
        (False, True, "content_filter", "model_stream_interrupted", True),
    ],
    ids=["direct", "stand-in-reusing-ids", "safety", "non-streaming-safety", "length", "late-length", "late-safety"],
)
async def test_interrupted_lead_reply_in_history_matches_the_guarded_turn(monkeypatch, switch, streaming, reason, expected, late_delta):
    from types import SimpleNamespace
    from uuid import uuid4

    from langchain.agents import create_agent
    from langchain.tools import tool

    from deerflow.agents.middlewares import model_switch_middleware, service_question_middleware
    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware
    from deerflow.config.app_config import AppConfig
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal
    from deerflow.runtime.runs.output_capture import OutputCaptureObserver
    from deerflow.runtime.runs.schemas import RunStatus

    store = MemoryRunEventStore()
    root = uuid4()
    capture = OutputCaptureObserver(owner_user_id="owner", thread_id="t", run_id="r") if not switch else None
    journal = RunJournal("r", "t", store, flush_threshold=1, output_capture=capture)
    calls = []

    @tool
    def write_file(path: str, content: str) -> str:
        """Record a synthetic write."""
        calls.append(path)
        return "ok"

    def handle(request):
        if request.url.host == "first.invalid":
            return httpx.Response(404, json={"error": {"message": "unavailable", "type": "not_found"}})
        if not streaming:
            return httpx.Response(200, json=_responses_payload(cut=False, status="incomplete", reason=reason))
        body = _responses_stream(cut=not reason, status="incomplete", reason=reason)
        if late_delta:
            event = {"type": "response.function_call_arguments.delta", "output_index": 0, "item_id": "fc_1", "delta": " ", "sequence_number": body.count(b"data:")}
            body += f"data: {json.dumps(event)}\n\n".encode()
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    monkeypatch.setattr(service_question_middleware, "_repository", lambda: None)
    messages = []
    context = {"run_id": "r", "thread_id": "t", "locale": "zh-CN" if switch else "en-US", "__run_journal": journal}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), trust_env=False) as client:

        def model(name):
            return GuardedChatOpenAI(model=name, api_key="offline", base_url=f"https://{name}.invalid/v1", use_responses_api=True, streaming=streaming, http_async_client=client, max_retries=0)

        primary = "first" if switch else "answer"
        if switch:
            # An old approval and the new write share a provider call ID.
            card = {"kind": "human_input_request", "source": "service_question", "request_id": "old", "vendor": "records"}
            messages.extend(
                [
                    HumanMessage("before"),
                    AIMessage(id="resp_1", content="", tool_calls=[{"name": "records", "args": {}, "id": "call_1"}]),
                    ToolMessage(id="service-question:old", name="records", tool_call_id="call_1", content="The person was asked for permission", artifact={"human_input": card}),
                ]
            )
        messages.append(HumanMessage("now", id="now"))
        if capture:
            capture.begin_epoch(root, {"messages": messages}, pre_existing_ids=set())
        config = AppConfig.model_validate({"sandbox": {"use": "test"}})
        fallbacks = (SimpleNamespace(name="answer", model=model("answer")),) if switch else ()
        switcher = model_switch_middleware.ModelSwitchMiddleware(app_config=config, primary_model_name=primary, fallback_models=fallbacks)
        graph = create_agent(model(primary), tools=[write_file], middleware=[switcher, service_question_middleware.ServiceQuestionMiddleware(), ModelLengthFinishReasonMiddleware(), SafetyFinishReasonMiddleware()], context_schema=dict)
        run_config = {"callbacks": [journal], "run_id": root}
        if streaming:
            async for mode, value in graph.astream({"messages": messages}, context=context, config=run_config, stream_mode=["messages", "values"]):
                if mode == "values":
                    result = value
        else:
            result = await graph.ainvoke({"messages": messages}, context=context, config=run_config)
    # Cancellation recovery may see a fragment under the provider's original ID.
    assert journal.record_interrupted_ai_responses([AIMessage(id="resp_1", content="streamed text")]) == 0
    await journal.flush()
    completion = journal.get_completion_data()
    if capture:
        assert capture.receipt(status=RunStatus.success, cancelled=False).kind == "unavailable"
    await journal.close(flush=True)
    last = result["messages"][-1]
    assert not calls
    assert context["stop_reason"] == expected
    assert "id" not in last.response_metadata
    assert not last.tool_calls
    trace = await store.list_events("t", "r")
    stand_ins = [row["content"] for row in trace if row["event_type"] == "llm.stand_in"]
    if switch:
        assert last.id != "resp_1"
        assert [event["message_id"] for event in stand_ins] == [last.id]
        assert "中断" in str(last.content)
    else:
        assert not stand_ins
        assert ("interrupted" in str(last.content)) is (reason is None or late_delta)
    if late_delta:
        from deerflow.runtime.runs.worker import _has_durable_goal_turn_receipt

        assert not _has_durable_goal_turn_receipt(SimpleNamespace(checkpoint={"id": "checkpoint"}), result["messages"])
        if reason == "content_filter":
            assert last.additional_kwargs["safety_termination"]["suppressed_tool_call_count"] == 1
    rows = await store.list_messages("t")
    assert [row["event_type"] for row in rows] == ["llm.human.input", "llm.ai.response"]
    assert rows[-1]["content"] == last.model_dump()
    if late_delta and reason == "content_filter":
        assert "safety-related signal" in last.content[-2]["text"]
        assert completion["last_ai_message"] == last.content[-2]["text"].strip() + "\n\n" + last.content[-1]["text"].strip()
    else:
        assert completion["last_ai_message"] == last.content[-1]["text"].strip()


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("prefix", ["", "One receipt matched. "])
def test_interruption_notice_is_visible_after_unfinished_reasoning(use_async, prefix):
    from deerflow.utils.visible_message import visible_text

    body = _chunk({"role": "assistant", "content": prefix + "<think>pending"}).encode() + _tool_stream("cut_nofinish")
    guarded = _after_model(_invoke(body, use_async=use_async))["messages"][0]
    assert not guarded.tool_calls
    for reply in (guarded.model_dump(), json.loads(guarded.model_dump_json())):
        text = visible_text(reply)
        assert "interrupted" in text
        assert text.startswith(prefix.strip())
        assert "pending" not in text


@pytest.mark.asyncio
async def test_interrupted_reasoning_notice_survives_the_live_turn_and_journal():
    from deerflow.utils.visible_message import visible_text

    body = _chunk({"role": "assistant", "content": "One receipt matched. <think>pending"}).encode() + _tool_stream("cut_nofinish")
    saved = await _assert_interrupted_history(body, responses=False)
    text = visible_text(saved)
    assert text.startswith("One receipt matched.") and "interrupted" in text and "pending" not in text


@pytest.mark.asyncio
@pytest.mark.parametrize("responses", [False, True])
@pytest.mark.parametrize(
    ("parts", "answer"),
    [
        (["<think>show `<thi", "nk>literal</thi", "nk>`", " PRIVATE_ONLY"], ""),
        (["<think>a stray ` mark</thi", "nk>Use `", "run`, or `<thi", "nk>`", ".<think>PRIVATE_ONLY"], "Use `run`, or `<think>`."),
    ],
    ids=["quoted-closer", "stray-backtick"],
)
async def test_interrupted_inline_code_keeps_reasoning_out_of_every_record(responses, parts, answer):
    from deerflow.agents.middlewares.model_length_finish_reason_middleware import interrupted_reply_notice
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.goal import format_visible_conversation, visible_assistant_text
    from deerflow.runtime.journal import RunJournal
    from deerflow.utils.visible_message import visible_text

    if responses:
        events = [json.loads(line[6:]) for line in _responses_stream(cut=True).splitlines() if line]
        for event in events[1:]:
            event["output_index"] = 1
        events[1:1] = [{"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_1", "delta": part} for part in parts]
        body = "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()
    else:
        body = "".join(_chunk({"role": "assistant", "content": part}) for part in parts).encode() + _tool_stream("cut_nofinish")
    saved = await _assert_interrupted_history(body, responses=responses)
    assert "PRIVATE_ONLY" not in json.dumps(saved)
    reply = AIMessage.model_validate(saved)
    evidence = format_visible_conversation([HumanMessage("Check the receipts"), reply])
    summary = RunJournal("r", "t", MemoryRunEventStore())._message_summary_text(reply)
    for text in (visible_text(saved), visible_assistant_text(reply), summary, evidence.partition("Assistant: ")[2]):
        assert text.partition(interrupted_reply_notice("en-US"))[0].strip() == answer


def test_interrupted_reply_keeps_a_split_quoted_tag_but_removes_split_reasoning():
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal

    parts = ["Write `<thi", "nk>` first.\n<thi", "nk>private</th", "ink>Result."]
    message = AIMessage(
        content=[{"type": "text", "text": part} for part in parts],
        tool_calls=[{"id": "call", "name": "check", "args": {}}],
        response_metadata={"stream_truncated": True},
    )
    guarded = _after_model(message)["messages"][0]
    assert [part["text"] for part in guarded.content[:-1]] == [parts[0], "nk>` first.\n", "", "Result."]
    journal = RunJournal("r", "t", MemoryRunEventStore())
    assert journal._message_summary_text(guarded) == "Write `<think>` first.\nResult." + guarded.content[-1]["text"]
    assert not guarded.tool_calls


async def _assert_interrupted_history(body: bytes, *, responses: bool, reuse: bool = False):
    from uuid import uuid4

    from langchain.agents import create_agent
    from langchain.tools import tool

    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal

    @tool
    def write_file(path: str, content: str) -> str:
        """Record an attempted write."""
        pytest.fail("An unfinished call cannot run")

    store = MemoryRunEventStore()
    journal = RunJournal("r", "t", store, flush_threshold=1)
    context = {"run_id": "r", "thread_id": "t", "__run_journal": journal}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: _stream_response(body)), trust_env=False) as client:
        model = GuardedChatOpenAI(model="offline", api_key="offline", base_url="https://provider.invalid/v1", max_retries=0, use_responses_api=responses, streaming=True, http_async_client=client)
        graph = create_agent(model, tools=[write_file], middleware=[ModelLengthFinishReasonMiddleware()], context_schema=dict)
        history = [HumanMessage("Earlier", id="old"), AIMessage("Earlier reply", id="resp_1")] if reuse else []
        async for values in graph.astream({"messages": [*history, HumanMessage("Check the receipts", id="now")]}, context=context, config={"callbacks": [journal], "run_id": uuid4()}, stream_mode="values"):
            last = values["messages"][-1]
    await journal.close(flush=True)
    if reuse:
        assert values["messages"][1].content == "Earlier reply"
        assert last.id != "resp_1"
    saved = (await store.list_messages("t"))[-1]["content"]
    assert saved == last.model_dump()
    assert context["stop_reason"] == "model_stream_interrupted"
    assert "id" not in last.response_metadata
    return saved


@pytest.mark.parametrize("responses", [False, True])
@pytest.mark.parametrize(
    "partial",
    ['\ufeff<think class="reasoning">private', 'Visible. <think class="reasoning">private', 'Visible. <THINK class="pending', "Visible. <think", "<think>private", "Visible. <think>private", '<THINK class="reasoning">private', "<think"],
)
def test_guard_notice_and_summary_exclude_unfinished_reasoning(responses, partial):
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal
    from deerflow.utils.visible_message import visible_text

    if responses:
        events = [json.loads(line[6:]) for line in _responses_stream(cut=True).splitlines() if line]
        for event in events[1:]:
            event["output_index"] = 1
        events.insert(1, {"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_1", "delta": partial})
        body = "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()
        message = _invoke_responses(body)
    else:
        message = _invoke(_chunk({"role": "assistant", "content": partial}).encode() + _tool_stream("cut_nofinish"), use_async=False)
    guarded = _after_model(message)["messages"][0]
    assert not guarded.tool_calls
    journal = RunJournal("r", "t", MemoryRunEventStore())
    for text in (visible_text(guarded.model_dump()), journal._message_summary_text(guarded)):
        assert text and "interrupted" in text
        assert "private" not in text and "<think" not in text.lower()
        assert text.startswith("Visible.") == partial.startswith("Visible.")


@pytest.mark.parametrize("suffix", ["<think>private", "See <thinker>."])
def test_interrupted_responses_keeps_citations_before_reasoning(suffix):
    events = [json.loads(line[6:]) for line in _responses_stream(cut=True).splitlines() if line]
    for event in events[1:]:
        event["output_index"] = 1
    fields = {"output_index": 0, "content_index": 0, "item_id": "msg_1"}
    citation = {"type": "url_citation", "url": "https://example.invalid", "title": "source article", "start_index": 0, "end_index": 6}
    events[1:1] = [
        {"type": "response.output_text.delta", **fields, "delta": "Source. " + suffix},
        {"type": "response.output_text.annotation.added", **fields, "annotation_index": 0, "annotation": citation},
    ]
    body = "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()
    message = _invoke_responses(body)
    original = message.content[0]
    assert original["annotations"] and "index" in original
    guarded = _after_model(message)["messages"][0]
    block = guarded.content[0]
    assert block["annotations"] == original["annotations"] and block["index"] == original["index"]
    assert block["text"].strip() == ("Source." if "private" in suffix else "Source. " + suffix)


def test_interrupted_response_rebases_citations_across_split_reasoning():
    message = _invoke_responses(_responses_stream(cut=True))
    image = {"type": "image_url", "image_url": {"url": "https://example.invalid/image"}}
    hidden = "nk>private</think>"
    before = {"type": "text", "text": "Before. <thi", "index": 0}
    after = {"type": "text", "text": hidden + "After.", "index": 2, "annotations": [{"start_index": 3, "end_index": 10}, {"start_index": len(hidden), "end_index": len(hidden) + 5}]}
    message = message.model_copy(update={"content": [before, image, after, *message.content]})
    guarded = _after_model(message)["messages"][0]
    assert guarded.content[:3] == [{**before, "text": "Before. "}, image, {**after, "text": "After.", "annotations": [{"start_index": 0, "end_index": 5}]}]
    assert message.content[2]["text"] == hidden + "After."


def _terminal_stream(shape: str) -> bytes:
    if shape == "null_chat":
        return _tool_stream("cut_nofinish") + (_chunk({}, "tool_calls") + _chunk(None, "content_filter")).encode()
    if shape == "complete":
        return _responses_stream(cut=False)
    body = _responses_stream(cut=True)
    final = _responses_payload(cut=shape != "longer")
    item = final["output"][0]
    done = {"type": "response.output_item.done", "item": item, "output_index": 0}
    completed = {"type": "response.completed", "response": final}
    events = [done, completed]
    if shape in ("failed", "failed_first"):
        failed = {**_responses_payload(cut=True, status="failed"), "error": {"code": "server_error", "message": "interrupted"}}
        events = [completed, {"type": "response.failed", "response": failed}]
        if shape == "failed_first":
            events.reverse()
    elif shape == "contradictory":
        completed["type"] = "response.incomplete"
    elif shape == "unfinished":
        item["status"] = "incomplete"
    elif shape == "done_status":
        done["item"] = {**item, "status": "incomplete"}
    elif shape == "done_only":
        done["item"] = _responses_payload(cut=False)["output"][0]
    elif shape == "late":
        events.reverse()
    for event in events:
        event["sequence_number"] = body.count(b"data:")
        body += f"data: {json.dumps(event)}\n\n".encode()
    return body


@pytest.mark.parametrize("adapter", [GuardedChatOpenAI, GuardedAzureChatOpenAI])
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("shape", ["null_chat", "failed", "failed_first", "contradictory", "longer", "late", "unfinished", "done_only", "done_status", "complete"])
def test_unconverted_terminal_must_not_release_a_partial_write(adapter, use_async, shape):
    _assert_streamed_write(adapter, use_async, _terminal_stream(shape), responses=shape != "null_chat", complete=shape == "complete")


_CHAT_ADAPTERS = pytest.mark.parametrize("model_class", [GuardedChatOpenAI, GuardedAzureChatOpenAI, GuardedChatDeepSeek, PatchedChatDeepSeek, PatchedChatOpenAI, PatchedChatMiMo, PatchedChatMiniMax, PatchedChatStepFun, VllmChatModel])


@_CHAT_ADAPTERS
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize(
    "shape", ["null_index", "conflicting_ids", "duplicate_index", "missing_id", "duplicate_id", "custom_type", "custom_payload", "nameless_sibling", "blank_sibling", "other_completion", "other_choice", "late_name", "complete"]
)
def test_chat_finish_must_cover_one_complete_write(model_class, use_async, shape):
    if shape in ("other_completion", "other_choice"):
        finish = _chunk({}, "tool_calls", completion_id="chatcmpl-2") if shape == "other_completion" else _chunk({}, "tool_calls", choice=1)
        body = _tool_stream("valid_nofinish") + finish.encode()
    else:
        index = None if shape == "null_index" else 0
        first = {"index": index, "id": "call_1", "type": "function", "function": {"name": "write_file", "arguments": _CUT_ARGS}}
        rest = {"index": index, "function": {"arguments": _ARGS[len(_CUT_ARGS) :]}}
        if shape == "conflicting_ids":
            rest["id"] = "call_2"
        if shape == "missing_id":
            del first["id"]
        frames = [[first, rest]] if shape == "duplicate_index" else [[first], [rest]]
        if shape == "duplicate_id":
            frames[0].append({**first, "index": 1, "function": {"name": "write_file", "arguments": _ARGS}})
        # The converter reads just the function payload, whatever the call says it is.
        if shape == "custom_type":
            first["type"] = "custom"
        if shape == "custom_payload":
            rest["custom"] = {"input": "other"}
        if shape == "late_name":
            rest["function"]["name"] = first["function"].pop("name")
        if shape in ("nameless_sibling", "blank_sibling"):
            frames[0].append({**first, "index": 1, "id": "call_2", "function": {"arguments": _ARGS, **({"name": " "} if shape == "blank_sibling" else {})}})
        body = ("".join(_chunk({"role": "assistant", "tool_calls": calls}) for calls in frames) + _chunk({}, "tool_calls")).encode()
    _assert_streamed_write(model_class, use_async, body, responses=False, complete=shape in ("complete", "late_name", "duplicate_index"))


@_CHAT_ADAPTERS
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize(
    ("shape", "complete"),
    [("missing", True), ("null", True), ("second_call", False), ("second_frame", False), ("indexed_call", False), ("cut", False), ("no_id", False)],
)
def test_one_whole_chat_call_needs_no_index(model_class, use_async, shape, complete):
    call = {"id": "call_1", "type": "function", "function": {"name": "write_file", "arguments": _CUT_ARGS if shape == "cut" else _ARGS}}
    if shape == "null":
        call["index"] = None
    if shape == "no_id":
        del call["id"]
    frames = [[call]]
    if shape == "second_call":
        frames[0].append({**call, "id": "call_2"})
    if shape == "second_frame":
        frames.append([{"function": {"arguments": " "}}])
    if shape == "indexed_call":
        frames.append([{**call, "id": "call_2", "index": 0}])
    body = "".join(_chunk({"role": "assistant", "tool_calls": calls}) for calls in frames) + _chunk({}, "tool_calls")
    _assert_streamed_write(model_class, use_async, body.encode(), responses=False, complete=complete)


@_CHAT_ADAPTERS
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize(
    ("function", "rest", "complete"),
    [
        ({"arguments": None}, None, True),
        ({"arguments": None}, {"arguments": None}, True),
        ({"arguments": None}, {"arguments": "{}"}, True),
        ({"arguments": None}, {"arguments": '{"zone": '}, False),
        ({}, None, True),  # The SDK reads a missing field as null.
    ],
)
def test_null_arguments_mean_none(model_class, use_async, function, rest, complete):
    from langchain.agents import create_agent
    from langchain.tools import tool

    ran = []

    @tool
    def now() -> str:
        """Tell the time."""
        ran.append(True)
        return "noon"

    call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "now", **function}}
    frames = [call, *([{"index": 0, "function": rest}] if rest else [])]
    body = "".join(_chunk({"role": "assistant", "tool_calls": [frame]}) for frame in frames) + _chunk({}, "tool_calls")
    replies = iter([body.encode(), _text_stream_no_finish()])
    model, client, async_client = _model(b"", model_class)
    transport = httpx.MockTransport(lambda _request: _stream_response(next(replies)))
    client._transport = async_client._transport = transport
    graph = create_agent(model, tools=[now], middleware=[ModelLengthFinishReasonMiddleware()], context_schema=dict)
    state, context = {"messages": [HumanMessage("Time?")]}, {"run_id": "r", "thread_id": "t"}
    asyncio.run(graph.ainvoke(state, context=context)) if use_async else graph.invoke(state, context=context)
    assert bool(ran) is complete


@_CHAT_ADAPTERS
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize(
    ("completions", "calls", "complete"),
    [
        (["", "chatcmpl-1", "chatcmpl-1"], ["call_1", None], True),
        (["chatcmpl-1", "", "chatcmpl-1"], ["call_1", None], True),
        (["", "chatcmpl-1", "chatcmpl-2"], ["call_1", None], False),
        (["chatcmpl-1", "", "chatcmpl-2"], ["call_1", None], False),
        (["chatcmpl-1"] * 3, ["", "call_1"], True),
        (["chatcmpl-1"] * 3, ["call_1", ""], True),
        (["chatcmpl-1"] * 3, ["", ""], False),
        (["chatcmpl-1"] * 3, ["call_1", "call_2"], False),
    ],
)
def test_an_empty_chat_id_is_not_known_yet(model_class, use_async, completions, calls, complete):
    pieces = [{"name": "write_file", "arguments": _CUT_ARGS}, {"arguments": _ARGS[len(_CUT_ARGS) :]}]
    deltas = [{"tool_calls": [{"index": 0, "id": identity, "type": "function", "function": piece}]} for identity, piece in zip(calls, pieces)]
    body = "".join(_chunk(delta, reason, completion_id=identity) for delta, reason, identity in zip([*deltas, {}], [None, None, "tool_calls"], completions))
    _assert_streamed_write(model_class, use_async, body.encode(), responses=False, complete=complete)


@_CHAT_ADAPTERS
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize(("reason", "complete"), [("STOP", True), ("Tool_Calls", True), ("eos", False), ("ERROR", False), ("", False)])
def test_a_known_finish_reason_matches_in_any_case(model_class, use_async, reason, complete):
    _assert_streamed_write(model_class, use_async, _tool_stream("valid_nofinish") + _chunk({}, reason).encode(), responses=False, complete=complete)


@_CHAT_ADAPTERS
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize(("shape", "complete"), [("same", True), ("usage", True), ("different", False), ("late_tool", False)])
def test_a_repeated_chat_ending_counts_once(model_class, use_async, shape, complete):
    ending = _chunk({}, "tool_calls")
    again = {"same": ending, "usage": ending, "different": _chunk({}, "stop"), "late_tool": _chunk({"tool_calls": [{"index": 0, "function": {"arguments": " "}}]}, "tool_calls")}[shape]
    if shape == "usage":
        again = again.replace('"model"', '"usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}, "model"')
    _assert_streamed_write(model_class, use_async, _tool_stream("valid_nofinish") + (ending + again).encode(), responses=False, complete=complete)


@pytest.mark.parametrize("reasons", [("length", "length"), ("length", "LENGTH")])
def test_a_repeated_length_cap_stays_a_length_cap(reasons):
    message = _invoke(_tool_stream("cut_nofinish") + "".join(_chunk({}, reason) for reason in reasons).encode())
    assert message.response_metadata["finish_reason"] == "length"
    guarded = _after_model(message)["messages"][0]
    assert not guarded.tool_calls and guarded.additional_kwargs["model_length_termination"]["detector"] == "openai_compatible_length"


@pytest.mark.parametrize("change", [{"type": "custom"}, {"function": {"arguments": _CUT_ARGS}}])
def test_length_cap_on_a_malformed_chat_call_stays_a_length_cap(change):
    call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "write_file", "arguments": _CUT_ARGS}, **change}
    message = _invoke((_chunk({"role": "assistant", "tool_calls": [call]}) + _chunk({}, "length")).encode())
    guarded = _after_model(message)["messages"][0]
    assert not guarded.tool_calls and "RATES" not in guarded.model_dump_json()
    assert guarded.additional_kwargs["model_length_termination"]["detector"] == "openai_compatible_length"


@pytest.mark.parametrize("name", [None, " ", "write_file"])
def test_legacy_function_call_needs_a_name(name):
    call = {"arguments": _ARGS, **({"name": name} if name else {})}
    message = _invoke((_chunk({"role": "assistant", "function_call": call}) + _chunk({}, "function_call")).encode())
    if name == "write_file":
        assert _after_model(message) is None
    else:
        assert "RATES" not in _after_model(message)["messages"][0].model_dump_json()


@pytest.mark.parametrize("use_async", [False, True])
def test_parallel_chat_arguments_stay_with_their_own_call(use_async):
    calls = [{"index": i, "id": f"call_{i}", "type": "function", "function": {"name": "write_file", "arguments": _CUT_ARGS}} for i in range(2)]
    rest = [{"index": i, "id": f"call_{i}", "function": {"arguments": _ARGS[len(_CUT_ARGS) :]}} for i in (1, 0)]
    body = (_chunk({"role": "assistant", "tool_calls": calls}) + _chunk({"tool_calls": rest}, "tool_calls")).encode()
    message = _invoke(body, use_async=use_async)
    assert _after_model(message) is None
    assert [(call["id"], call["args"]) for call in message.tool_calls] == [("call_0", json.loads(_ARGS)), ("call_1", json.loads(_ARGS))]


def _assert_streamed_write(adapter, use_async, body, *, responses, complete):
    from langchain.agents import create_agent
    from langchain.tools import tool

    from deerflow.agents.middlewares.safety_finish_reason_middleware import SafetyFinishReasonMiddleware

    writes = []
    calls = []

    @tool
    def write_file(path: str, content: str) -> str:
        """Record an attempted write."""
        writes.append(content)
        return "saved"

    def handle(request):
        calls.append(request.url.path)
        if len(calls) > 1:
            return _stream_response(_responses_stream(cut=False, status="incomplete", reason="content_filter") if responses else _text_stream_no_finish())
        return _stream_response(body)

    transport = httpx.MockTransport(handle)
    endpoint_key = "api_base" if issubclass(adapter, GuardedChatDeepSeek) else "base_url"
    endpoint = {"azure_endpoint": "https://provider.invalid", "api_version": "2024-10-21"} if adapter is GuardedAzureChatOpenAI else {endpoint_key: "https://provider.invalid/v1"}
    with httpx.Client(transport=transport, trust_env=False) as sync_client:
        async_client = httpx.AsyncClient(transport=transport, trust_env=False)
        try:
            model = adapter(model="test-model", api_key="offline", http_client=sync_client, http_async_client=async_client, max_retries=0, streaming=True, use_responses_api=responses, include_response_headers=use_async, **endpoint)
            graph = create_agent(model, tools=[write_file], middleware=[ModelLengthFinishReasonMiddleware(), SafetyFinishReasonMiddleware()], context_schema=dict)
            state = {"messages": [HumanMessage("Write the file")]}
            context = {"run_id": "r", "thread_id": "t"}
            result = asyncio.run(graph.ainvoke(state, context=context)) if use_async else graph.invoke(state, context=context)
        finally:
            asyncio.run(async_client.aclose())
    if complete:
        assert writes == [json.loads(_ARGS)["content"]] and len(calls) == 2
        return
    assert not writes and len(calls) == 1
    reply = result["messages"][-1]
    assert not reply.tool_calls and not reply.invalid_tool_calls
    assert "RATES" not in str(reply.content)
    assert "tool_calls" not in reply.additional_kwargs
    assert context["stop_reason"] == "model_stream_interrupted"


@_CHAT_ADAPTERS
@pytest.mark.parametrize("use_async", [False, True])
def test_finish_only_chat_deltas_keep_both_success_and_conflict(model_class, use_async):
    body = _tool_stream("valid_nofinish") + _chunk(None, "tool_calls").encode()
    completed = _invoke(body, model_class=model_class, use_async=use_async)
    assert completed.tool_calls and _after_model(completed) is None
    interrupted = _invoke(_terminal_stream("null_chat"), model_class=model_class, use_async=use_async)
    assert not _after_model(interrupted)["messages"][0].tool_calls


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("interleave", [False, True])
def test_responses_must_keep_each_converted_call_together(use_async, interleave):
    events = [json.loads(line[6:]) for line in _responses_stream(cut=True).splitlines() if line]
    final = _responses_payload(cut=False)
    first = final["output"][0]
    second = {**first, "id": "fc_2", "call_id": "call_2"}
    final["output"].append(second)
    finish_first = [
        {"type": "response.function_call_arguments.delta", "output_index": 0, "item_id": "fc_1", "delta": _ARGS[len(_CUT_ARGS) :]},
        {"type": "response.output_item.done", "output_index": 0, "item": first},
    ]
    other = [
        {"type": "response.output_item.added", "output_index": 1, "item": {**second, "arguments": "", "status": "in_progress"}},
        {"type": "response.function_call_arguments.delta", "output_index": 1, "item_id": "fc_2", "delta": _ARGS},
        {"type": "response.output_item.done", "output_index": 1, "item": second},
    ]
    events.extend(other + finish_first if interleave else finish_first + other)
    events.append({"type": "response.completed", "response": final})
    body = "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()
    reply = _invoke_responses(body, use_async=use_async)
    if interleave:
        assert not _after_model(reply)["messages"][0].tool_calls
    else:
        assert _after_model(reply) is None
        assert [call["args"] for call in reply.tool_calls] == [json.loads(_ARGS)] * 2


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("case", ["null_success", "short_snapshot", "failed_creation", "switched_id", "changed_name"])
def test_success_must_cover_the_same_complete_function_call(use_async, case):
    if case == "null_success":
        message = _invoke(_tool_stream("cut_nofinish") + _chunk(None, "tool_calls").encode(), use_async=use_async)
    else:
        events = [json.loads(line[6:]) for line in _responses_stream(cut=False).splitlines() if line]
        if case == "short_snapshot":
            events = [json.loads(line[6:]) for line in _responses_stream(cut=True).splitlines() if line]
            events.append({"type": "response.completed", "response": _responses_payload(cut=True)})
        if case == "failed_creation":
            events[0]["response"]["status"] = "failed"
        if case == "switched_id":
            events[-1]["response"]["id"] = "resp_other"
        if case == "changed_name":
            events.insert(-2, {"type": "response.function_call_arguments.done", "output_index": 0, "item_id": "fc_1", "name": "different", "arguments": _ARGS})
        body = "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()
        message = _invoke_responses(body, use_async=use_async)
    assert not _after_model(message)["messages"][0].tool_calls


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("snapshot", ["same", "longer", "omitted"])
def test_responses_custom_tool_input_must_match_completion(use_async, snapshot):
    final = _responses_payload(cut=False)
    call = {"type": "custom_tool_call", "id": "ct_1", "call_id": "call_1", "name": "write_file", "input": "partial"}
    final["output"] = [] if snapshot == "omitted" else [{**call, "input": "partial answer" if snapshot == "longer" else "partial"}]
    events = [
        {"type": "response.created", "response": {**final, "status": "in_progress", "output": [], "usage": None}},
        {"type": "response.output_item.done", "output_index": 0, "item": call},
        {"type": "response.completed", "response": final},
    ]
    body = "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()
    reply = _invoke_responses(body, use_async=use_async)
    assert reply.tool_calls
    if snapshot == "same":
        assert _after_model(reply) is None
    else:
        guarded = _after_model(reply)["messages"][0]
        assert not guarded.tool_calls and "partial" not in str(guarded.content)


@pytest.mark.asyncio
async def test_recovered_overflow_does_not_authorize_an_interrupted_write():
    from langchain.agents import create_agent
    from langchain.tools import tool

    from deerflow.agents.middlewares.context_budget_middleware import ContextBudgetMiddleware
    from deerflow.agents.middlewares.model_switch_middleware import ModelSwitchMiddleware
    from deerflow.config.app_config import AppConfig

    attempts = []
    writes = []

    @tool
    def write_file(path: str, content: str) -> str:
        """Record a synthetic write."""
        writes.append(path)
        return "ok"

    def handle(request):
        attempts.append(json.loads(request.content)["messages"])
        if len(attempts) == 1:
            return httpx.Response(400, json={"error": {"message": "maximum context length is 1000 tokens", "code": "context_length_exceeded"}})
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=_tool_stream("valid_nofinish"))

    config = AppConfig.model_validate({"sandbox": {"use": "test"}})
    context = {"run_id": "r", "thread_id": "t"}
    middleware = [ModelSwitchMiddleware(app_config=config, asked_model="test-model"), ContextBudgetMiddleware(2000, output_reserve_tokens=500), ModelLengthFinishReasonMiddleware()]
    history = [HumanMessage(content="old " * 900), AIMessage(content="before"), HumanMessage(content="now")]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), trust_env=False) as client:
        model = GuardedChatOpenAI(model="test-model", api_key="offline", base_url="https://provider.invalid/v1", streaming=True, http_async_client=client, max_retries=0)
        graph = create_agent(model, tools=[write_file], middleware=middleware, context_schema=dict)
        result = await graph.ainvoke({"messages": history}, context=context)
    assert len(attempts) == 2
    assert len(attempts[1]) < len(attempts[0])
    assert attempts[1][-1]["content"] == "now"
    assert not writes
    assert context["stop_reason"] == "model_stream_interrupted"
    assert not result["messages"][-1].tool_calls
    assert result["messages"][0].content == history[0].content


@pytest.mark.parametrize(("arguments", "legacy"), [*((value, legacy) for value in ({"content": "unfinished"}, {}, False, 0, []) for legacy in (False, True)), (None, True)])
def test_malformed_function_arguments_never_count_as_a_success(arguments, legacy):
    call = {"name": "write_file", "arguments": arguments}
    delta = {"function_call": call} if legacy else {"tool_calls": [{"index": 0, "type": "function", "id": "bad", "function": call}]}
    body = (_chunk({"role": "assistant", "content": None, **delta}) + _chunk(None, "function_call" if legacy else "tool_calls")).encode()
    reply = _invoke(body)
    assert reply.response_metadata.get("stream_truncated") is True
    guarded = _after_model(reply)["messages"][0]
    assert not guarded.tool_calls and not guarded.invalid_tool_calls and "function_call" not in guarded.additional_kwargs


def _snapshot_only_stream(terminal, text):
    final = _responses_payload(cut=False)
    events = [{"type": "response.created", "response": {**final, "status": "in_progress", "output": [], "usage": None}}]
    if text:
        events.append({"type": "response.output_text.delta", "output_index": 0, "content_index": 0, "item_id": "msg_1", "delta": "I will check."})
    if terminal == "done":
        events.append({"type": "response.output_item.done", "output_index": int(text), "item": final["output"][0]})
    else:
        events.append({"type": "response.completed", "response": final})
    return "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()


@pytest.mark.parametrize("terminal", ["done", "completed"])
@pytest.mark.parametrize("text", [False, True])
def test_snapshot_only_tool_call_marks_interrupted_even_without_converted_text(terminal, text):
    from deerflow.agents.middlewares.model_response import is_empty_stop_response

    body = _snapshot_only_stream(terminal, text)
    message = _invoke_responses(body, use_async=True)
    assert message.response_metadata.get("stream_truncated") is True
    assert not is_empty_stop_response(message)
    assert _after_model(message)["messages"][0].additional_kwargs["model_length_termination"]["detector"] == "stream_truncated_tool_call"


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", ["done", "completed"])
@pytest.mark.parametrize("text", [False, True])
@pytest.mark.parametrize("reuse", [False, True])
async def test_snapshot_only_interruption_matches_saved_history(terminal, text, reuse):
    from deerflow.utils.visible_message import visible_text

    body = _snapshot_only_stream(terminal, text)
    saved = await _assert_interrupted_history(body, responses=True, reuse=reuse)
    answer = visible_text(saved)
    assert "interrupted" in answer
    assert answer.startswith("I will check.") == text


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("case", ["consistent", "no_deltas", "deltas_only", "late", "mismatch", "wrong_item", "wrong_index", "extra_delta", "added_changed", "added_id", "added_missing", "added_late", "delta_eof", "done_eof"])
def test_custom_input_events_must_agree_with_dispatched_tool(use_async, case):
    final = _responses_payload(cut=False)
    call = {"type": "custom_tool_call", "id": "ct_1", "call_id": "call_1", "name": "write_file", "input": "partial"}
    final["output"] = [call]
    created = {"type": "response.created", "response": {**final, "status": "in_progress", "output": [], "usage": None}}
    source = {"item_id": "ct_1", "output_index": 0}
    delta = {**source, "type": "response.custom_tool_call_input.delta", "delta": "part"}
    done = {**source, "type": "response.custom_tool_call_input.done", "input": "partial"}
    events = [created, {"type": "response.output_item.added", "output_index": 0, "item": {**call, "input": "", "name": "other" if case == "added_changed" else "write_file"}}]
    if case != "no_deltas":
        events.extend([delta, {**delta, "delta": "ial" if case != "extra_delta" else "ial answer"}])
    if case != "deltas_only":
        events.append({**done, "input": "partial answer" if case == "mismatch" else "partial", "item_id": "ct_2" if case == "wrong_item" else "ct_1", "output_index": int(case == "wrong_index")})
    events.extend([{"type": "response.output_item.done", "output_index": 0, "item": call}, {"type": "response.completed", "response": final}])
    if case == "late":
        events.append({**delta, "delta": " and more"})
    elif case == "added_id":
        events[1]["item"]["call_id"] = "different"
    elif case in ("added_missing", "added_late"):
        events.insert(-1 if case == "added_missing" else len(events), {"type": "response.output_item.added", "output_index": 1, "item": {**call, "id": "ct_2", "call_id": "call_2", "input": ""}})
    elif case.endswith("_eof"):
        events = [created, done if case == "done_eof" else delta]
    body = "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()
    reply = _invoke_responses(body, use_async=use_async)
    if case in {"consistent", "no_deltas", "deltas_only"}:
        assert reply.tool_calls[0]["args"] == {"__arg1": "partial"}
        assert _after_model(reply) is None
    else:
        assert reply.response_metadata.get("stream_truncated") is True
        guarded = _after_model(reply)["messages"][0]
        assert not guarded.tool_calls and "partial" not in str(guarded.content)


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("kinds", [("function", "function"), ("custom", "custom"), ("function", "custom")])
@pytest.mark.parametrize("second_id", [None, "", " ", "call_1", "call_2"])
def test_parallel_responses_calls_require_distinct_ids(use_async, kinds, second_id):
    final = _responses_payload(cut=False)
    template = final["output"][0]
    final["output"] = []
    events = [{"type": "response.created", "response": {**final, "status": "in_progress", "output": [], "usage": None}}]
    for index, kind in enumerate(kinds):
        identity = {"call_id": second_id if index else "call_1", "id": f"item_{index}"}
        if kind == "function":
            item = {**template, **identity}
            start = {**item, "arguments": "", "status": "in_progress"}
        else:
            item = {**identity, "type": "custom_tool_call", "name": "write_file", "input": "partial"}
            start = {**item, "input": ""}
        final["output"].append(item)
        events.append({"type": "response.output_item.added", "output_index": index, "item": start})
        if kind == "function":
            events.append({"type": "response.function_call_arguments.delta", "output_index": index, "item_id": item["id"], "delta": item["arguments"]})
        events.append({"type": "response.output_item.done", "output_index": index, "item": item})
    events.append({"type": "response.completed", "response": final})
    body = "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()
    reply = _invoke_responses(body, use_async=use_async)
    if second_id == "call_2":
        assert _after_model(reply) is None
        assert [call["id"] for call in reply.tool_calls] == ["call_1", "call_2"]
    else:
        assert reply.response_metadata.get("stream_truncated") is True
        assert not _after_model(reply)["messages"][0].tool_calls
        if kinds == ("function", "function"):
            _assert_streamed_write(GuardedChatOpenAI, use_async, body, responses=True, complete=False)


_CLIENT_CALL_ITEMS = [
    {"type": "computer_call", "id": "cu_1", "call_id": "call_2", "action": {"type": "type", "text": "unconfirmed"}, "pending_safety_checks": [], "status": "completed"},
    {"type": "mcp_approval_request", "id": "mcpr_1", "name": "remove", "arguments": "unconfirmed", "server_label": "files"},
    {"type": "tool_search_call", "id": "ts_1", "call_id": "call_3", "arguments": {"query": "unconfirmed"}, "execution": "client", "status": "completed"},
]


def _interrupted_custom_stream(ending: str) -> bytes:
    """One reply with an answer, history items and calls. Only the calls are unconfirmed."""
    final = {**_responses_payload(cut=False), "output": []}
    message = {"output_index": 1, "content_index": 0, "item_id": "msg_1"}
    citation = {"type": "url_citation", "url": "https://example.invalid", "title": "source", "start_index": 0, "end_index": 6}
    items = [
        {"type": "web_search_call", "id": "ws_1", "status": "completed", "action": {"type": "search", "query": "receipts"}},
        {"type": "compaction", "id": "cmp_1", "encrypted_content": "earlier turns"},
        {"type": "custom_tool_call", "id": "ct_1", "call_id": "call_1", "name": "write_file", "input": "unconfirmed"},
        *_CLIENT_CALL_ITEMS,
    ]
    events = [
        {"type": "response.created", "response": {**final, "status": "in_progress", "usage": None}},
        {"type": "response.output_item.added", "output_index": 0, "item": {"type": "reasoning", "id": "rs_1", "summary": []}},
        {"type": "response.reasoning_summary_part.added", "output_index": 0, "item_id": "rs_1", "summary_index": 0, "part": {"type": "summary_text", "text": ""}},
        {"type": "response.reasoning_summary_text.delta", "output_index": 0, "item_id": "rs_1", "summary_index": 0, "delta": "Compared both receipts."},
        {"type": "response.output_text.delta", **message, "delta": "Source. One receipt matched."},
        {"type": "response.output_text.annotation.added", **message, "annotation_index": 0, "annotation": citation},
        *({"type": "response.output_item.done", "output_index": index, "item": item} for index, item in enumerate(items, start=2)),
    ]
    if ending == "conflict":
        events.append({"type": "response.completed", "response": final})
    return "".join(f"data: {json.dumps(dict(event, sequence_number=i))}\n\n" for i, event in enumerate(events)).encode()


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("output_version", ["v0", "responses/v1", "v1"])
@pytest.mark.parametrize("ending", ["eof", "conflict"])
@pytest.mark.parametrize("chained", [False, True])
def test_suppressed_responses_calls_are_neither_saved_nor_sent_again(use_async, output_version, ending, chained):
    from langchain.agents import create_agent
    from langchain.tools import tool

    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal

    @tool
    def write_file(path: str = "", content: str = "") -> str:
        """Record an attempted write."""
        pytest.fail("An unfinished call cannot run")

    requests = []

    def handle(request):
        requests.append(json.loads(request.content))
        return _stream_response(_interrupted_custom_stream(ending))

    async def run():
        journal = RunJournal("r", "t", store, flush_threshold=1)
        transport = httpx.MockTransport(handle)
        async with httpx.AsyncClient(transport=transport, trust_env=False) as async_client:
            with httpx.Client(transport=transport, trust_env=False) as client:
                model = GuardedChatOpenAI(
                    model="offline",
                    api_key="offline",
                    base_url="https://provider.invalid/v1",
                    max_retries=0,
                    streaming=True,
                    use_responses_api=True,
                    use_previous_response_id=chained,
                    output_version=output_version,
                    http_client=client,
                    http_async_client=async_client,
                )
                graph = create_agent(model, tools=[write_file], middleware=[ModelLengthFinishReasonMiddleware()], context_schema=dict)
                history = []
                for turn in ("Check the receipts", "Go on"):
                    state = {"messages": [*history, HumanMessage(turn)]}
                    options = {"context": {"run_id": "r", "thread_id": "t"}, "config": {"callbacks": [journal]}}
                    history = (await graph.ainvoke(state, **options) if use_async else await asyncio.to_thread(graph.invoke, state, **options))["messages"]
        await journal.close(flush=True)
        return history

    store = MemoryRunEventStore()
    history = asyncio.run(run())
    reply = history[1]
    assert not reply.tool_calls and "unconfirmed" not in reply.model_dump_json()
    saved = [event["content"] for event in asyncio.run(store.list_messages("t")) if event["content"].get("type") == "ai"]
    assert saved[0] == reply.model_dump()

    second = requests[1]
    assert "previous_response_id" not in second and len(requests) == 2
    assert "unconfirmed" not in json.dumps(second["input"])
    sent = {item["type"]: item for item in second["input"]}
    assert not [kind for kind in sent if kind.endswith("_call") and kind != "web_search_call"]
    assert sent["web_search_call"]["action"]["query"] == "receipts"
    assert sent["compaction"]["encrypted_content"] == "earlier turns"
    assert sent["reasoning"]["summary"][0]["text"] == "Compared both receipts."
    text = next(part for item in second["input"] if item.get("role") == "assistant" for part in item["content"])
    assert text["text"] == "Source. One receipt matched."
    assert text["annotations"][0]["url"] == "https://example.invalid"

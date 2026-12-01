"""Usage accounting through the real OpenAI SDK and LangChain streaming callbacks."""

import json
from functools import reduce
from operator import add
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, BaseCallbackHandler, CallbackManagerForLLMRun
from langchain_core.messages import HumanMessage
from langchain_core.messages.ai import add_usage

from deerflow.models.patched_deepseek import PatchedChatDeepSeek

_MODEL = "deepseek-v4-flash"


def _usage(input_tokens, output_tokens, *, cache_details=True):
    result = {
        "prompt_tokens": input_tokens,
        "completion_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
    }
    if cache_details:
        result["prompt_tokens_details"] = {"cached_tokens": 100, "cache_write_tokens": 256}
    return result


def _wire_response(snapshots, *, completion_id="reused-completion", usage_only_last=False):
    chunks = []
    for index, usage in enumerate(snapshots):
        last = index == len(snapshots) - 1
        delta = {"content": "a"}
        if index == 0:
            delta.update(role="assistant", reasoning_content="reasoned")
        chunk = {
            "object": "chat.completion.chunk",
            "created": 0,
            "model": _MODEL,
            "choices": [] if last and usage_only_last else [{"index": 0, "delta": delta, "finish_reason": "stop" if last else None}],
            "usage": usage,
        }
        if completion_id is not None:
            chunk["id"] = completion_id
        chunks.append(chunk)
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})


class _RecordUsage(BaseCallbackHandler):
    def __init__(self):
        self.chunks = []
        self.ended = None

    def on_llm_new_token(self, token, *, chunk, **kwargs):
        self.chunks.append(chunk.message.usage_metadata)

    def on_llm_end(self, response, **kwargs):
        self.ended = response.generations[0][0].message.usage_metadata


@pytest_asyncio.fixture
async def offline_model():
    requests = {}

    def handle(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["model"] == _MODEL
        return _wire_response(**requests[body["messages"][-1]["content"]])

    transport = httpx.MockTransport(handle)
    with httpx.Client(transport=transport, trust_env=False) as sync_client:
        async with httpx.AsyncClient(transport=transport, trust_env=False) as async_client:
            model = PatchedChatDeepSeek(
                model=_MODEL,
                api_key="offline-key",
                api_base="https://offline.invalid/v1",
                max_retries=0,
                stream_usage=True,
                http_client=sync_client,
                http_async_client=async_client,
            )
            yield model, requests


def _assert_usage(chunks, callbacks, input_tokens, output_tokens):
    merged = reduce(add, chunks)
    expected = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "input_token_details": {"cache_read": 100, "cache_creation": 256},
        "output_token_details": {},
    }
    assert merged.usage_metadata == expected
    assert reduce(add_usage, callbacks.chunks, None) == expected
    assert callbacks.ended == expected
    assert merged.additional_kwargs["reasoning_content"] == "reasoned"


@pytest.mark.asyncio
@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(
    ("snapshots", "usage_only_last"),
    [
        ([80 * i // 46 for i in range(1, 47)], False),
        ([10, 35, 80, 80], True),
        ([None, None, 80], False),
        ([None, None, 80], True),
    ],
    ids=["running", "repeated-usage-only", "final-content-only", "final-usage-only"],
)
async def test_public_stream_reports_total_once(offline_model, async_mode, snapshots, usage_only_last):
    model, requests = offline_model
    requests["chat"] = {
        "snapshots": [_usage(10_293, output) if output is not None else None for output in snapshots],
        "usage_only_last": usage_only_last,
    }
    callbacks = _RecordUsage()
    config = {"callbacks": [callbacks]}
    if async_mode:
        chunks = [chunk async for chunk in model.astream("chat", config=config)]
    else:
        chunks = list(model.stream("chat", config=config))

    _assert_usage(chunks, callbacks, 10_293, 80)


@pytest.mark.asyncio
@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize("completion_id", ["reused-completion", None], ids=["same-id", "no-id"])
async def test_interleaved_and_later_streams_keep_independent_usage(offline_model, async_mode, completion_id):
    model, requests = offline_model
    for prompt, inputs, outputs in (("first", 10_293, 80), ("second", 10_554, 100), ("later", 10_732, 120)):
        requests[prompt] = {
            "snapshots": [_usage(inputs, outputs // 2), _usage(inputs, outputs)],
            "completion_id": completion_id,
        }
    first, second, later = _RecordUsage(), _RecordUsage(), _RecordUsage()
    if async_mode:
        left = model.astream("first", config={"callbacks": [first]})
        right = model.astream("second", config={"callbacks": [second]})
        first_chunk = await anext(left)
        second_chunk = await anext(right)
        left_chunks = [first_chunk, *[chunk async for chunk in left]]
        right_chunks = [second_chunk, *[chunk async for chunk in right]]
        later_chunks = [chunk async for chunk in model.astream("later", config={"callbacks": [later]})]
    else:
        left = model.stream("first", config={"callbacks": [first]})
        right = model.stream("second", config={"callbacks": [second]})
        first_chunk = next(left)
        second_chunk = next(right)
        left_chunks = [first_chunk, *left]
        right_chunks = [second_chunk, *right]
        later_chunks = list(model.stream("later", config={"callbacks": [later]}))

    _assert_usage(left_chunks, first, 10_293, 80)
    _assert_usage(right_chunks, second, 10_554, 100)
    _assert_usage(later_chunks, later, 10_732, 120)


@pytest.mark.asyncio
async def test_sparse_cache_details_are_counted_once(offline_model):
    model, requests = offline_model
    requests["chat"] = {"snapshots": [_usage(10_293, 10), _usage(10_293, 40, cache_details=False), _usage(10_293, 80)]}
    callbacks = _RecordUsage()
    chunks = [chunk async for chunk in model.astream("chat", config={"callbacks": [callbacks]})]

    _assert_usage(chunks, callbacks, 10_293, 80)


@pytest.mark.asyncio
@pytest.mark.parametrize("async_mode", [False, True], ids=["sync", "async"])
async def test_provider_callbacks_receive_deltas_before_stream_yields(offline_model, async_mode):
    model, requests = offline_model
    requests["chat"] = {"snapshots": [_usage(10_293, 10), _usage(10_293, 80)]}
    messages = [HumanMessage(content="chat")]
    callbacks = _RecordUsage()
    if async_mode:
        manager = AsyncCallbackManagerForLLMRun(run_id=uuid4(), handlers=[callbacks], inheritable_handlers=[])
        async for chunk in model._astream(messages, run_manager=manager):
            assert callbacks.chunks[-1] == chunk.message.usage_metadata
    else:
        manager = CallbackManagerForLLMRun(run_id=uuid4(), handlers=[callbacks], inheritable_handlers=[])
        for chunk in model._stream(messages, run_manager=manager):
            assert callbacks.chunks[-1] == chunk.message.usage_metadata

    assert [(usage["input_tokens"], usage["output_tokens"]) for usage in callbacks.chunks] == [(10_293, 10), (0, 70)]

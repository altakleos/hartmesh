"""Streamed Chat Completions calls: merging split entries, judging the result and naming the fault."""

from __future__ import annotations

import asyncio
import json
import logging
import random
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage
from test_openai_response_guard import (
    _ARGS,
    _CUT_ARGS,
    GuardedAzureChatOpenAI,
    GuardedChatDeepSeek,
    GuardedChatOpenAI,
    ModelLengthFinishReasonMiddleware,
    PatchedChatDeepSeek,
    PatchedChatMiMo,
    PatchedChatMiniMax,
    PatchedChatOpenAI,
    PatchedChatStepFun,
    VllmChatModel,
    _after_model,
    _assert_streamed_write,
    _chunk,
    _invoke,
    _invoke_responses,
    _model,
    _stream_response,
    _terminal_stream,
    _tool_stream,
)

from deerflow.models.mindie_provider import MindIEChatModel

_ADAPTERS = [GuardedChatOpenAI, GuardedAzureChatOpenAI, GuardedChatDeepSeek, PatchedChatDeepSeek, PatchedChatOpenAI, PatchedChatMiMo, PatchedChatMiniMax, PatchedChatStepFun, VllmChatModel, MindIEChatModel]
_STREAMS = json.loads((Path(__file__).parent / "fixtures" / "chat_tool_streams.json").read_text(encoding="utf-8"))
_LOGGER = "deerflow.models.openai_response"


def _entry(index=0, *, id=None, name=None, args=None) -> dict:
    function = {key: value for key, value in (("name", name), ("arguments", args)) if value is not None}
    return {"index": index, **({"id": id} if id is not None else {}), "function": function}


def _body(frames: list[list[dict]], finish: str | None = "tool_calls") -> bytes:
    return ("".join(_chunk({"tool_calls": calls}) for calls in frames) + (_chunk({}, finish) if finish else "")).encode()


def _calls(message) -> list[dict]:
    return [{key: call[key] for key in ("id", "name", "args")} for call in message.tool_calls]


def _whole(calls: list[dict]) -> bytes:
    return _body([[_entry(i, id=call["id"], name=call["name"], args=json.dumps(call["args"])) for i, call in enumerate(calls)]])


def _assert_write(model_class, use_async, body: bytes, *, complete: bool) -> None:
    if model_class is not MindIEChatModel:
        _assert_streamed_write(model_class, use_async, body, responses=False, complete=complete)
        return
    # MindIE does not stream once tools are bound, so no graph can run its
    # native streams. Judge the reply and what the guard makes of it.
    message = _invoke(body, use_async=use_async, tools=False, model_class=model_class)
    guarded = _after_model(message)
    if complete:
        assert guarded is None
        assert _calls(message) == [{"id": "call_1", "name": "write_file", "args": json.loads(_ARGS)}]
        return
    reply = guarded["messages"][0]
    assert not reply.tool_calls and not reply.invalid_tool_calls
    assert "RATES" not in reply.model_dump_json()


# The stream shapes in the fixture file.


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("model_class", _ADAPTERS)
@pytest.mark.parametrize("stream", _STREAMS, ids=[stream["name"] for stream in _STREAMS])
def test_provider_shaped_streams_give_their_whole_calls(stream, model_class, use_async):
    body = ""
    for frame in stream["frames"]:
        event = json.loads(_chunk(frame.get("delta"), frame.get("finish_reason"))[6:])
        if "usage" in frame:
            event |= {"choices": [], "usage": frame["usage"]}
        body += f"data: {json.dumps(event)}\n\n"
    # MindIE streams natively only when no tools are bound.
    message = _invoke(body.encode() + b"data: [DONE]\n\n", use_async=use_async, tools=False, model_class=model_class)
    assert _calls(message) == stream["calls"]
    assert not message.invalid_tool_calls and "stream_truncated" not in message.response_metadata
    assert _after_model(message) is None


def _doubled_write(*, first_frame: bool) -> list[list[dict]]:
    pieces = [_ARGS[i : i + 9] for i in range(0, len(_ARGS), 9)]
    opening = _entry(id="call_1", name="write_file")
    entries = [_entry(args=piece) for piece in pieces]
    frames = [entries[i : i + 2] for i in range(0, len(entries), 2)]
    return [[opening, *frames[0]], *frames[1:]] if first_frame else [[opening], *frames]


@pytest.mark.parametrize("model_class", _ADAPTERS)
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("first_frame", [False, True])
def test_a_call_in_doubled_fragments_runs(model_class, use_async, first_frame):
    _assert_write(model_class, use_async, _body(_doubled_write(first_frame=first_frame)), complete=True)


# Cutting at random.


def _random_calls(rng: random.Random) -> list[dict]:
    words = ["plain", "Käse", "早餐", "🙂 done", 'say "hi"', "back\\slash", "line\nbreak", "{}", "]", ""]
    return [
        {"id": f"call_{rng.randrange(10**6)}_{i}", "name": rng.choice(["bash", "write_file", "str_replace"]), "args": {rng.choice(["path", "text", "ключ"]) + str(k): rng.choice(words) for k in range(rng.randint(0, 4))}}
        for i in range(rng.randint(1, 3))
    ]


def _pieces(rng: random.Random, text: str, limit: int) -> list[str]:
    cuts = sorted(rng.choices(range(len(text) + 1), k=rng.randint(0, limit)))
    return [text[a:b] for a, b in zip([0, *cuts], [*cuts, len(text)])]


def _random_entries(rng: random.Random, index: int, call: dict) -> list[dict]:
    args = _pieces(rng, json.dumps(call["args"], ensure_ascii=rng.random() < 0.5), 8)
    if rng.random() < 0.3:  # The name arrives in fragments.
        opening = [_entry(index, id=call["id"] if not i else "", name=piece) for i, piece in enumerate(_pieces(rng, call["name"], 2))]
    elif rng.random() < 0.3:  # The ID and the name come after the first arguments.
        opening = [_entry(index, id="", name="", args=args.pop(0)), _entry(index, id=call["id"], name=call["name"])]
    else:
        opening = [_entry(index, id=call["id"], name=call["name"], args=args.pop(0))]
    says_again = rng.random() < 0.3
    return opening + [_entry(index, id=call["id"], name=call["name"], args=piece) if says_again else _entry(index, id=rng.choice([None, ""]), args=piece) for piece in args]


def _random_frames(rng: random.Random, calls: list[dict]) -> list[list[dict]]:
    queues = [_random_entries(rng, i, call) for i, call in enumerate(calls)]
    entries = []
    opened = 0
    while any(queues):
        ready = [i for i, queue in enumerate(queues) if queue and i <= opened]  # Calls open in order.
        i = rng.choice(ready)
        entries.append(queues[i].pop(0))
        opened = max(opened, i + 1)
    frames = []
    size = rng.randint(1, 4)  # The opening frame often splits a call, too.
    while entries:
        frames.append(entries[:size])
        entries = entries[size:]
        size = rng.randint(1, 4)
    return frames


@pytest.mark.parametrize("block", range(6))
def test_a_randomly_split_reply_gives_the_same_calls(block):
    rng = random.Random(20261227 + block)
    several_in_first_frame = 0
    for number in range(50):
        calls = _random_calls(rng)
        frames = _random_frames(rng, calls)
        several_in_first_frame += sum(entry["index"] == 0 for entry in frames[0]) > 1
        model_class = _ADAPTERS[number % len(_ADAPTERS)]
        options = {"model_class": model_class, "use_async": bool(number % 2), "tools": False}
        cut = _invoke(_body(frames), **options)
        assert _calls(cut) == _calls(_invoke(_whole(calls), **options)) == calls, frames
        assert _after_model(cut) is None

        # The same cut never lets a damaged reply through.
        last = [[*frame] for frame in frames]
        last[-1].append(_entry(0, id="call_other", args=""))
        damaged = {
            "no_finish": _body(frames, None),
            "tool_data_after_finish": _body(frames) + _body([[_entry(args=" "), _entry(args=" ")]], None),
            "call_id_conflict": _body(last),
        }
        broken = json.loads(json.dumps(frames))
        entry = [entry for frame in broken for entry in frame if entry["index"] == 0 and entry["function"].get("arguments")][-1]
        entry["function"]["arguments"] = entry["function"]["arguments"][:-1]
        damaged["arguments_incomplete"] = _body(broken)
        for reason, body in damaged.items():
            message = _invoke(body, **options)
            assert message.response_metadata.get("stream_rejection_reason") == reason
            assert not _after_model(message)["messages"][0].tool_calls
    assert several_in_first_frame > 5


# What one entry says about its call.


@pytest.mark.parametrize("together", [True, False], ids=["same-frame", "later-frame"])
@pytest.mark.parametrize(
    ("entries", "name"),
    [
        ([_entry(id="c", name="bash"), _entry(id="c", args="{}")], "bash"),
        ([_entry(id="c", name="bash"), _entry(id="c", name="bash", args="{}")], "bash"),
        ([_entry(id="c", name="bash"), _entry(id="c", name="bash"), _entry(id="c", name="bash", args="{}")], "bash"),
        ([_entry(id="c", name="ba"), _entry(name="sh"), _entry(id="c", name="bash", args="{}")], "bash"),
        ([_entry(id="", name=""), _entry(id="c", name="bash", args="{}"), _entry(id="", name="")], "bash"),
        ([_entry(name="bash", args="{"), _entry(id="c", args="}")], "bash"),
        ([_entry(args="{"), _entry(id="c", name="bash", args="}")], "bash"),
        ([_entry(id="c", name="ba"), _entry(name="sh", args="{}")], "bash"),
        ([_entry(id="c", name="ba"), _entry(id="c", name="sh", args="{}")], "bash"),
        # Only the repeated ID tells a name said again from its next fragment.
        ([_entry(id="c", name="bon"), _entry(name="bon", args="{}")], "bonbon"),
        # Both readings fit here. The ID decides: the name was said again.
        ([_entry(id="c", name="bon"), _entry(id="c", name="bon", args="{}")], "bon"),
        # The ID is new, not repeated, so this is a fragment.
        ([_entry(name="bon"), _entry(id="c", name="bon", args="{}")], "bonbon"),
    ],
)
def test_a_name_said_again_counts_once_and_fragments_join(entries, name, together):
    message = _invoke(_body([entries] if together else [[entry] for entry in entries]))
    assert _calls(message) == [{"id": "c", "name": name, "args": {}}]
    assert _after_model(message) is None


def test_joining_leaves_the_providers_frame_alone_and_keeps_extra_fields():
    from deerflow.models.tool_call_fragments import ToolCallFragments

    frame = [{**_entry(id="c", name="bash", args="{"), "type": "function", "extra_content": {"signature": "s"}}, {**_entry(1, id="d", name="now")}, {**_entry(args="}"), "type": None}]
    before = json.dumps(frame)
    joined, fault = ToolCallFragments().join(frame)
    assert fault is None and json.dumps(frame) == before
    assert joined == [
        {"index": 0, "id": "c", "type": "function", "extra_content": {"signature": "s"}, "function": {"name": "bash", "arguments": "{}"}},
        {"index": 1, "id": "d", "function": {"name": "now", "arguments": None}},
    ]


def test_only_the_first_of_several_choices_counts():
    event = json.loads(_chunk({"tool_calls": [_entry(id="c", name="bash", args="{}")]})[6:])
    event["choices"].append({"index": 1, "delta": {"tool_calls": [_entry(id="other", name="now", args="[")]}, "finish_reason": None})
    message = _invoke(f"data: {json.dumps(event)}\n\n".encode() + _chunk({}, "tool_calls").encode())
    assert _calls(message) == [{"id": "c", "name": "bash", "args": {}}]
    assert _after_model(message) is None


# Damaged replies. Each also splits a call inside a frame.

_HALVES = (_CUT_ARGS, _ARGS[len(_CUT_ARGS) :])
_CALL = [_entry(id="call_1", name="write_file", args=_HALVES[0]), _entry(args=_HALVES[1])]
_TWIN = [_entry(1, id="call_2", name="write_file", args=_HALVES[0]), _entry(1, args=_HALVES[1])]
_TAIL = _entry(args="")

_REJECTED = {
    "no_finish": _body([_CALL], None),
    "finish_unsuccessful": _body([_CALL], "error"),
    "finish_conflict": _body([_CALL]) + _chunk({}, "stop").encode(),
    "tool_data_after_finish": _body([_CALL]) + _body([[_TAIL, _TAIL]], None),
    "completion_conflict": _body([_CALL], None) + _chunk({}, "tool_calls", completion_id="chatcmpl-2").encode(),
    "choice_conflict": _body([_CALL], None) + _chunk({}, "tool_calls", choice=1).encode(),
    "call_id_conflict": _body([[*_CALL, _entry(id="call_2", args="")]]),
    "call_id_duplicate": _body([[*_CALL, {**_TWIN[0], "id": "call_1"}, _TWIN[1]]]),
    "call_id_missing": _body([[_entry(name="write_file", args=_HALVES[0]), _CALL[1]]]),
    "name_missing": _body([[*_CALL, _entry(1, id="call_2", args=_HALVES[0]), _TWIN[1]]]),
    "index_missing": _body([[{**entry, "index": None} for entry in _CALL]]),
    "index_invalid": _body([[*_CALL, {**_TWIN[0], "index": -1}]]),
    "custom_call": _body([[*_CALL, {**_TAIL, "custom": {"input": "other"}}]]),
    "arguments_incomplete": _body([[_CALL[0], _entry(args=_HALVES[1][:-1])]]),
    "malformed_payload": _body([[*_CALL, {"index": 0, "function": {"arguments": 5}}]]),
}


@pytest.mark.parametrize("model_class", _ADAPTERS)
@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("reason", _REJECTED)
def test_nothing_of_a_damaged_reply_runs(model_class, use_async, reason):
    _assert_write(model_class, use_async, _REJECTED[reason], complete=False)


@pytest.mark.parametrize("model_class", _ADAPTERS)
def test_another_id_at_the_index_stays_out_of_the_first_calls_live_entry(model_class):
    frames = [[_entry(id="a", name="bash", args="{"), _entry(id="b", name="now", args="OTHER"), _entry(args="}")], [_entry(id="b", args="MORE")]]
    assert _streamed(frames, model_class) == [[(0, "a", "bash", "{}"), (0, "b", "now", "OTHER")], [(0, "b", None, "MORE")]]


@pytest.mark.parametrize("entry", ["text", 5, None, {"index": 0, "id": 7, "function": {}}, {"index": 0, "function": "text"}])
def test_an_entry_of_the_wrong_type_rules_the_reply_out(entry):
    from deerflow.models.tool_call_fragments import ToolCallFragments

    assert ToolCallFragments().join([entry])[1] == "malformed_payload"
    assert ToolCallFragments().join({"index": 0}) == ([], "malformed_payload")


# The reason.


def test_every_reason_has_a_case():
    from deerflow.models.response_errors import StreamRejection

    assert {*_REJECTED, "response_inconsistent"} == set(StreamRejection)


@pytest.mark.parametrize("use_async", [False, True])
@pytest.mark.parametrize("reason", [*_REJECTED, "response_inconsistent"])
def test_a_rejection_says_why_and_nothing_else(reason, use_async, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOGGER)
    if reason == "response_inconsistent":
        message = _invoke_responses(_terminal_stream("longer"), use_async=use_async)
        completion = "resp_1"
    else:
        words = _chunk({"role": "assistant", "content": "Private words"}).encode()
        message = _invoke(words + _REJECTED[reason], use_async=use_async)
        completion = "chatcmpl-1"
    assert message.response_metadata["stream_rejection_reason"] == reason
    assert type(message.response_metadata["stream_rejection_reason"]) is str  # A checkpoint stores it.
    [record] = [record for record in caplog.records if record.name == _LOGGER]
    assert record.getMessage() == f"Rejected a streamed tool reply: reason={reason} model=test-model completion_id='{completion}'"
    saved = _after_model(message)["messages"][0]
    assert saved.response_metadata["stream_rejection_reason"] == reason
    assert "interrupted" in str(saved.content) and reason not in str(saved.content)
    for text in (record.getMessage(), json.dumps(message.response_metadata), json.dumps(saved.response_metadata)):
        assert not any(private in text for private in ("Private words", "billing", "RATES", "write_file", "call_1"))


@pytest.mark.parametrize(
    ("shape", "reason"),
    [
        ("failed", "finish_unsuccessful"),
        ("failed_first", "finish_unsuccessful"),
        ("late", "tool_data_after_finish"),
        ("contradictory", "response_inconsistent"),
        ("unfinished", "response_inconsistent"),
        ("done_only", "response_inconsistent"),
    ],
)
def test_a_rejected_responses_reply_has_a_reason(shape, reason):
    assert _invoke_responses(_terminal_stream(shape)).response_metadata["stream_rejection_reason"] == reason


def test_a_long_completion_id_cannot_flood_or_split_the_log(caplog):
    body = _chunk({"tool_calls": _CALL}, completion_id="x\n" + "y" * 5000)
    _invoke(body.encode())
    [record] = [record for record in caplog.records if record.name == _LOGGER]
    assert "\n" not in record.getMessage() and len(record.getMessage()) < 300


@pytest.mark.parametrize("body", [_tool_stream("full"), _tool_stream("cut_length"), _chunk({"content": "Hello"}).encode()], ids=["complete", "length", "text"])
def test_other_replies_have_no_reason(body, caplog):
    message = _invoke(body)
    assert "stream_rejection_reason" not in message.response_metadata
    assert not [record for record in caplog.records if record.name == _LOGGER]


# State belongs to one stream.


def test_concurrent_streams_of_one_client_stay_apart():
    class Slow(httpx.AsyncByteStream):
        def __init__(self, body):
            self.frames = body.split(b"\n\n")

        async def __aiter__(self):
            for frame in self.frames:
                await asyncio.sleep(0)
                yield frame + b"\n\n"

    def turn(number):
        name = f"tool_{number}"
        # The same ID in every stream: leaked state would drop or double names.
        return _body([[_entry(id="same", name=name[:3])], [_entry(name=name[3:]), _entry(args='{"n": ')], [_entry(args=str(number)), _entry(args="}")]])

    async def run():
        numbers = iter(range(8))
        transport = httpx.MockTransport(lambda _request: httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Slow(turn(next(numbers)))))
        async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
            model = GuardedChatOpenAI(model="test-model", api_key="offline", base_url="https://provider.invalid/v1", max_retries=0, streaming=True, http_async_client=client)
            return await asyncio.gather(*(model.ainvoke("go") for _ in range(8)))

    replies = asyncio.run(run())
    assert sorted((call["name"], call["args"]["n"]) for reply in replies for call in reply.tool_calls) == [(f"tool_{n}", n) for n in range(8)]
    assert all(_after_model(reply) is None for reply in replies)


def test_a_new_attempt_starts_without_the_broken_one():
    model, client, async_client = _model(b"")
    bodies = iter([_body([[_entry(id="c", name="ba", args='{"a')]], None), _body([[_entry(id="c", name="ba"), _entry(name="sh", args="{}")]])])
    client._transport = httpx.MockTransport(lambda _request: _stream_response(next(bodies)))
    try:
        assert model.invoke("go").response_metadata["stream_rejection_reason"] == "no_finish"
        assert _calls(model.invoke("go")) == [{"id": "c", "name": "bash", "args": {}}]
    finally:
        client.close()
        asyncio.run(async_client.aclose())


# One form for every consumer.


def _streamed(frames: list[list[dict]], model_class) -> list[list[tuple]]:
    """The tool entries of each chunk, as a consumer of the live stream gets them."""
    model, client, async_client = _model(_body(frames), model_class)
    try:
        chunks = [chunk.tool_call_chunks for chunk in model.stream("go") if isinstance(chunk, AIMessageChunk) and chunk.tool_call_chunks]
    finally:
        client.close()
        asyncio.run(async_client.aclose())
    return [[(entry["index"], entry["id"], entry["name"], entry["args"]) for entry in entries] for entries in chunks]


@pytest.mark.parametrize("model_class", _ADAPTERS)
def test_no_frame_is_held_back(model_class):
    frames = [[_entry(id="c", name="bash")], [_entry(args="{"), _entry(args='"a"')], [_entry(args=": 1"), _entry(args="}")]]
    assert _streamed(frames, model_class) == [[(0, "c", "bash", None)], [(0, None, None, '{"a"')], [(0, None, None, ": 1}")]]


def _without_ids(value):
    """Drop what differs between any two runs: message IDs and measured times."""
    if isinstance(value, dict):
        return {key: _without_ids(item) for key, item in value.items() if key not in ("id", "created_at", "latency_ms", "run_id") or str(item).startswith("call_")}
    return [_without_ids(item) for item in value] if isinstance(value, list) else value


async def _live(frames: list[list[dict]], model_class):
    """Run a turn as the worker does: graph, journal, file batching, stream bridge and Telegram's progress."""
    from uuid import uuid4

    from langchain.agents import create_agent
    from langchain.tools import tool

    from app.telegram_bots.progress import RunObserver
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal
    from deerflow.runtime.runs.worker import _LargeFileToolChunkBatcher, _publish_stream_item
    from deerflow.runtime.stream_bridge import END_SENTINEL, MemoryStreamBridge

    ran = []

    @tool
    def write_file(path: str, content: str) -> str:
        """Record a write."""
        ran.append({"path": path, "content": content})
        return "saved"

    replies = iter([_body(frames), (_chunk({"content": "Done."}) + _chunk({}, "stop")).encode()])
    store = MemoryRunEventStore()
    journal = RunJournal("r", "t", store, flush_threshold=1)
    bridge, batcher = MemoryStreamBridge(queue_maxsize=10_000), _LargeFileToolChunkBatcher()
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: _stream_response(next(replies))), trust_env=False) as client:
        model = model_class(model="offline", api_key="offline", base_url="https://provider.invalid/v1", max_retries=0, streaming=True, http_async_client=client)
        graph = create_agent(model, tools=[write_file], middleware=[ModelLengthFinishReasonMiddleware()], context_schema=dict)
        state = {"messages": [HumanMessage("Write it", id="now")]}
        final = {}
        config = {"callbacks": [journal], "run_id": uuid4()}
        async for mode, chunk in graph.astream(state, context={"run_id": "r", "thread_id": "t"}, config=config, stream_mode=["messages", "values"]):
            if mode == "values":
                final = chunk
            await _publish_stream_item(bridge=bridge, run_id="r", mode=mode, chunk=chunk, namespace=(), file_tool_chunk_batcher=batcher, subagent_events=None)
    await journal.close(flush=True)
    await bridge.publish_end("r")
    live = [event.data async for event in bridge.subscribe("r") if event is not END_SENTINEL and event.event == "messages"]
    observer = object.__new__(RunObserver)
    activity = SimpleNamespace(tool_chunks={}, activities={})
    # Leave the results out: the two tools may finish in either order.
    lines = [line for data in live if data[0]["type"] != "tool" for line in observer._activity(activity, (data[0], data[1]))]
    saved = next(message for message in final["messages"] if getattr(message, "tool_calls", None))
    rows = await store.list_messages("t")
    recorded = next(row["content"] for row in rows if isinstance(row["content"], dict) and row["content"].get("tool_calls"))
    journaled = sorted(json.dumps(_without_ids(row["content"]), sort_keys=True) for row in rows)
    ran.sort(key=lambda call: call["path"])
    return SimpleNamespace(ran=ran, entries=[data[0]["tool_call_chunks"] for data in live if data[0].get("tool_call_chunks")], lines=lines, saved=saved, recorded=recorded, journaled=journaled)


@pytest.mark.asyncio
@pytest.mark.parametrize("model_class", [GuardedChatOpenAI, VllmChatModel])  # LangChain's converter and an adapter's own.
@pytest.mark.parametrize(("size", "interleaved"), [(40, True), (4000, False)], ids=["short-interleaved", "large-in-turn"])
async def test_every_consumer_reads_doubled_fragments_as_single_ones(model_class, size, interleaved):
    expected = [{"path": f"notes_{i}.txt", "content": "Käse " * (size // 5)} for i in range(2)]
    step = max(4, size // 200)
    doubled_frames, single_frames = [], []
    for i, call in enumerate(expected):
        args = json.dumps(call, ensure_ascii=False)
        pieces = [args[k : k + step] for k in range(0, len(args), step)]
        pairs = [pieces[k : k + 2] for k in range(0, len(pieces), 2)]
        opening = [_entry(i, id=f"call_{i}", name="write_file")]
        doubled_frames.append([opening, *([_entry(i, args=piece) for piece in pair] for pair in pairs)])
        single_frames.append([opening, *([_entry(i, args="".join(pair))] for pair in pairs)])
    if interleaved:  # Both calls in each frame, their entries taking turns.
        doubled_frames = [[entry for pair in zip(*frames, strict=True) for entry in pair] for frames in zip(*doubled_frames, strict=True)]
        single_frames = [[*a, *b] for a, b in zip(*single_frames, strict=True)]
    else:
        doubled_frames, single_frames = sum(doubled_frames, []), sum(single_frames, [])
    doubled, single = await _live(doubled_frames, model_class), await _live(single_frames, model_class)

    assert doubled.ran == single.ran == expected
    assert doubled.entries == single.entries
    assert all([entry["index"] for entry in entries] == ([0, 1] if interleaved else [entries[0]["index"]]) for entries in doubled.entries)
    assert doubled.lines == single.lines
    if interleaved:
        assert ("activity.write", {"file": "notes_1.txt"}) in doubled.lines
    else:
        assert len(doubled.entries) < len(doubled_frames) / 10  # Batched, not sent frame by frame.
    assert _calls(doubled.saved) == [{"id": f"call_{i}", "name": "write_file", "args": call} for i, call in enumerate(expected)]
    assert doubled.recorded["tool_calls"] == doubled.saved.tool_calls
    assert len(doubled.journaled) >= 4 and doubled.journaled == single.journaled

"""What is saved, sent and given to a model of a lookup in memory, in every provider's form."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from langchain.agents.middleware.types import ExtendedModelResponse, ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage, messages_from_dict, messages_to_dict
from langchain_core.tools import tool
from test_thinking_gone import ADAPTERS, _given, _payload, _saved
from test_thinking_gone import adapter as adapter  # noqa: F401 -- fixture

from deerflow.agents.memory import tools
from deerflow.agents.memory.lookups import LOOKUPS_KEY, RUN_LOOKUPS_CONTEXT_KEY, RunLookups, quiet_old_lookups, quiet_old_message, run_lookups, with_lookups_kept, without_lookups
from deerflow.agents.memory.manager import MemoryReadError
from deerflow.agents.memory.tools import memory_get_tool, memory_search_tool
from deerflow.agents.middlewares.memory_lookup_middleware import MemoryLookupMiddleware
from deerflow.utils.thinking import SHOWN_THINKING_KEY, THINKING_GONE_KEY, past_calls_as_text, without_thinking

ASKED, FOUND = "zebrafish", "quilmebrookish"  # The thinking of ``_saved`` has the first in it.


def fresh(*, shown=False) -> RunLookups:
    lookups = RunLookups(shown=shown)
    lookups.know([memory_search_tool, memory_get_tool])
    return lookups


def result(message, index, text) -> ToolMessage:
    call = message.tool_calls[index]
    return ToolMessage(text, tool_call_id=call["id"], name=call["name"])


def a_run(form) -> tuple[list, list, RunLookups]:
    """One run that looks beside another tool, goes on and answers: as it was, and as it is saved."""
    lookups = fresh()
    first = _saved(form, 1, "I'll look.", ("memory_search", {"query": f"{ASKED} tank"}), ("timetable", {"line": "12"}))
    second = _saved(form, 2, "", ("timetable", {"line": "14"}))
    third = _saved(form, 3, "Bus 12, every hour.")
    originals = [SystemMessage("You plan trips."), HumanMessage("Which bus?"), first, result(first, 0, FOUND), result(first, 1, "hourly"), second, result(second, 0, "never"), third]
    saved = []
    for message in originals:
        if isinstance(message, AIMessage):
            saved.append(lookups.take(copy.deepcopy(message)))
        elif isinstance(message, ToolMessage) and message.name == "memory_search":
            saved.append(lookups.found(saved[-1].tool_calls[0]["id"], message.content, name=message.name))
        else:
            saved.append(message)
    return originals, saved, lookups


# ── What is saved ─────────────────────────────────────────────────────────


def test_no_form_keeps_the_question_the_result_or_the_thinking(adapter) -> None:  # noqa: F811
    originals, saved, _ = a_run(adapter.form)
    text = json.dumps(messages_to_dict(saved), default=str)
    assert ASKED not in text and FOUND not in text
    assert ASKED in json.dumps(messages_to_dict(originals), default=str)
    asked, _, _, second, _, third = saved[2:]
    assert asked.additional_kwargs[LOOKUPS_KEY] == [asked.tool_calls[0]["id"]]
    # The other tool beside it is as it was, and what looked nothing up has no mark.
    assert asked.tool_calls[1]["args"] == {"line": "12"}
    assert LOOKUPS_KEY not in second.additional_kwargs and LOOKUPS_KEY not in third.additional_kwargs
    # Later steps lose their thinking too, which is about what was found.
    assert all(message.additional_kwargs[THINKING_GONE_KEY] is True for message in (asked, second, third))


def test_a_run_that_looks_nothing_up_is_saved_as_it_was() -> None:
    lookups = fresh()
    message = _saved("plain", 1, "Hello", ("timetable", {"line": "12"}))
    assert lookups.take(message) is message
    messages = [HumanMessage("Hi"), message]
    assert lookups.restore(messages) is messages
    assert not lookups.apart


def test_without_the_hosts_tools_nothing_is_a_lookup() -> None:
    @tool("memory_search")
    def theirs(query: str) -> str:
        """Search the archive."""
        return query

    lookups = RunLookups()
    lookups.know([theirs])
    message = _saved("plain", 1, "", ("memory_search", {"query": ASKED}))
    assert lookups.take(message) is message
    frame = (AIMessageChunk("", tool_call_chunks=[{"name": "memory_search", "args": ASKED, "id": "a", "index": 0}]), {})
    assert lookups.live(frame) is frame


def test_a_step_without_thinking_is_marked_once_some_was_removed() -> None:
    lookups = fresh()
    lookups.take(_saved("responses", 1, "", ("memory_search", {"query": ASKED})))
    bare = AIMessage("", id="run-2", tool_calls=[{"name": "timetable", "args": {"line": "1"}, "id": "c2", "type": "tool_call"}])
    assert lookups.take(bare).additional_kwargs[THINKING_GONE_KEY] is True
    # A model that never thinks keeps its calls as calls.
    lookups = fresh()
    asked = lookups.take(AIMessage("", id="run-1", tool_calls=[{"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}]))
    assert THINKING_GONE_KEY not in asked.additional_kwargs


@pytest.mark.parametrize("shown", [True, False])
def test_only_a_persons_reader_keeps_the_thinking(shown) -> None:
    saved = fresh(shown=shown).take(_saved("plain", 1, "", ("memory_search", {"query": "tank"})))
    assert saved.additional_kwargs.get(SHOWN_THINKING_KEY) == (f"{ASKED} 1" if shown else None)
    assert "reasoning_content" not in saved.additional_kwargs


def test_both_who_save_an_answer_get_the_same() -> None:
    lookups = fresh()
    message = _saved("plain", 1, "", ("memory_search", {"query": ASKED}))
    first = lookups.take(message)
    assert lookups.take(message) is first and lookups.take(first) is first
    assert lookups.take(copy.deepcopy(message)) == first


def test_tokens_that_are_counted_late_are_saved() -> None:
    lookups = fresh()
    message = _saved("plain", 1, "", ("memory_search", {"query": ASKED}))
    lookups.take(message)
    message.usage_metadata = {"input_tokens": 7, "output_tokens": 2, "total_tokens": 9}
    saved = lookups.take(message)
    assert saved.usage_metadata == message.usage_metadata and ASKED not in repr(saved)


def test_a_chain_the_service_keeps_is_not_gone_on_with() -> None:
    lookups = fresh()
    saved = lookups.take(_saved("responses", 1, "", ("memory_search", {"query": ASKED})))
    later = lookups.take(_saved("responses", 2, "Done."))
    assert not [message for message in (saved, later) if str(message.response_metadata.get("id", "")).startswith("resp_")]


def test_arguments_that_cannot_be_read_are_not_saved_either() -> None:
    lookups = fresh()
    broken = {"name": "memory_search", "args": f'{{"query": "{ASKED}', "id": "c1", "error": f"cannot read {ASKED}", "type": "invalid_tool_call"}
    message = AIMessage("", id="run-1", invalid_tool_calls=[broken], additional_kwargs={"tool_calls": [{"id": "c1", "type": "function", "function": {"name": "memory_search", "arguments": broken["args"]}}]})
    saved = lookups.take(message)
    assert ASKED not in repr(saved)
    assert lookups.question("c1") is None
    assert ASKED in repr(lookups.restore([saved]))


@pytest.mark.parametrize("block", ["non_standard", "extras", "partial_json", "input"])
def test_every_place_in_a_content_block(block) -> None:
    said = json.dumps({"query": ASKED})
    call = {
        "non_standard": {"type": "non_standard", "value": {"type": "function_call", "call_id": "c1", "name": "memory_search", "arguments": said}},
        "extras": {"type": "tool_call", "id": "c1", "name": "memory_search", "args": {"query": ASKED}, "extras": {"arguments": said}},
        "partial_json": {"type": "tool_use", "id": "c1", "name": "memory_search", "input": {}, "partial_json": said},
        "input": {"type": "tool_use", "id": "c1", "name": "memory_search", "input": {"query": ASKED}},
    }[block]
    message = AIMessage([call], id="run-1", tool_calls=[{"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}])
    assert ASKED not in repr(fresh().take(message))


def test_the_oldest_form_of_a_call() -> None:
    message = AIMessage(
        "", id="run-1", tool_calls=[{"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}], additional_kwargs={"function_call": {"name": "memory_search", "arguments": json.dumps({"query": ASKED})}}
    )
    lookups = fresh()
    saved = lookups.take(message)
    assert ASKED not in repr(saved) and lookups.restore([saved])[0].additional_kwargs == message.additional_kwargs


@pytest.mark.parametrize("shown", [True, False])
def test_the_part_of_an_answer_that_was_stopped(shown) -> None:
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal

    lookups = fresh(shown=shown)
    lookups.take(_saved("plain", 1, "", ("memory_search", {"query": "tank"})))

    async def record() -> tuple[int, list]:
        store = MemoryRunEventStore()
        journal = RunJournal("run", "thread", store, lookups=lookups)
        parts = [AIMessage(f"<think>{ASKED}</think>Bus 12", id="a"), AIMessage(f"<think>{ASKED}", id="b")]
        recorded = journal.record_interrupted_ai_responses(parts)
        await journal.flush()
        return recorded, [event["content"] for event in await store.list_events("thread", "run")]

    recorded, contents = asyncio.run(record())
    # A part with nothing but thinking is worth an event only to somebody who may read it.
    assert recorded == len(contents) == (2 if shown else 1)
    assert contents[0]["content"] == "Bus 12"
    assert [content["additional_kwargs"].get(SHOWN_THINKING_KEY) for content in contents] == ([ASKED, ASKED] if shown else [None])


def test_calls_that_share_an_id_get_one_each() -> None:
    lookups = fresh()
    twice = AIMessage("", id="run-1", tool_calls=[{"name": "memory_search", "args": {"query": question}, "id": given, "type": "tool_call"} for question, given in (("one", "0"), ("two", "0"), ("three", ""), ("four", ""))])
    again = AIMessage("", id="run-2", tool_calls=[{"name": "memory_search", "args": {"query": "five"}, "id": "0", "type": "tool_call"}])
    ids = [call["id"] for message in (lookups.take(twice), lookups.take(again)) for call in message.tool_calls]
    assert len(set(ids)) == 5 and "" not in ids
    assert [lookups.question(one)["query"] for one in ids] == ["one", "two", "three", "four", "five"]


# ── The run's own requests ────────────────────────────────────────────────


def test_the_run_sends_what_it_would_have_sent(adapter) -> None:  # noqa: F811
    originals, saved, lookups = a_run(adapter.form)
    # As the state gives them back.
    state = messages_from_dict(json.loads(json.dumps(messages_to_dict(saved), default=str)))
    for upto in (5, 7):
        given = _given(adapter.model, lookups.restore(state[:upto]))
        expected = _given(adapter.model, originals[:upto])
        assert _payload(adapter.model, given) == _payload(adapter.model, expected)


def test_what_the_run_did_to_a_saved_answer_holds_for_the_original() -> None:
    _, saved, lookups = a_run("claude")
    asked = saved[2]
    kept = asked.model_copy(
        update={"tool_calls": asked.tool_calls[:1], "content": [*(block for block in asked.content if block.get("name") != "timetable"), {"type": "text", "text": "Held back."}], "additional_kwargs": {**asked.additional_kwargs, "noted": 1}}
    )
    (back,) = lookups.restore([kept])
    assert [call["name"] for call in back.tool_calls] == ["memory_search"]
    assert back.tool_calls[0]["args"] == {"query": f"{ASKED} tank"}
    assert "timetable" not in repr(back) and "Held back." in repr(back.content) and back.additional_kwargs["noted"] == 1
    assert LOOKUPS_KEY not in back.additional_kwargs and THINKING_GONE_KEY not in back.additional_kwargs


def test_restoring_changes_nothing_saved() -> None:
    _, saved, lookups = a_run("claude")
    before = copy.deepcopy(saved)
    lookups.restore(saved)
    assert saved == before


# ── Later runs ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("upto", [3, 4, 5, 7, 8], ids=["killed before the result", "killed beside another", "killed after it", "killed later", "ended"])
def test_every_service_takes_the_next_runs_request(adapter, upto) -> None:  # noqa: F811
    _, saved, _ = a_run(adapter.form)
    messages = saved[:upto]
    # ``DanglingToolCallMiddleware`` stands before this and answers what was left open.
    answered = {message.tool_call_id for message in messages if isinstance(message, ToolMessage)}
    messages += [ToolMessage("Interrupted.", tool_call_id=call["id"], name=call["name"], status="error") for call in messages[2].tool_calls if call["id"] not in answered]
    given = fresh().restore([*messages, HumanMessage("Sure?")])
    payload = _payload(adapter.model, _given(adapter.model, given))
    adapter.check(payload)
    sent = json.dumps(payload, default=str)
    assert ASKED not in sent and FOUND not in sent and "memory_search" not in sent and LOOKUPS_KEY not in sent
    # Gemini's adapter never sends words that stand beside a call.
    assert "timetable" in sent and ("I'll look." in sent or adapter.name == "gemini")


def test_an_old_lookup_reads_the_same_in_every_later_request(adapter) -> None:  # noqa: F811
    _, saved, _ = a_run(adapter.form)
    first = _given(adapter.model, without_lookups([*saved, HumanMessage("Sure?")]))
    later = _given(adapter.model, without_lookups([*saved, HumanMessage("Sure?"), _saved(adapter.form, 6, "Yes."), HumanMessage("Thanks")]))
    assert later[: len(first)] == first


def looked(text="", call_id="c1", *others) -> AIMessage:
    calls = [{"name": "memory_search", "args": {"query": "0"}, "id": call_id, "type": "tool_call"}, *others]
    return AIMessage(text, tool_calls=calls, additional_kwargs={LOOKUPS_KEY: [call_id]})


def empty(call_id="c1") -> ToolMessage:
    return ToolMessage("", tool_call_id=call_id, additional_kwargs={LOOKUPS_KEY: [call_id]})


def test_what_is_left_of_a_lookup() -> None:
    say = [HumanMessage("Hi"), AIMessage("There.")]
    assert without_lookups(say) is say
    # Nothing said beside it: nothing is left.
    assert without_lookups([say[0], looked(), empty(), say[1]]) == say
    # Words beside it go to the answer; to nobody if a person spoke next.
    assert [m.content for m in without_lookups([say[0], looked("Let me see."), empty(), say[1]])] == ["Hi", "Let me see.\n\nThere."]
    assert [m.content for m in without_lookups([looked("Let me see."), empty(), HumanMessage("Stop")])] == ["Let me see.", "Stop"]
    # Two in a row, a result without its call, and one with a call of the same id in a later answer.
    assert [m.content for m in without_lookups([looked("A"), empty(), looked("B"), empty(), say[1]])] == ["A\n\nB\n\nThere."]
    assert without_lookups([empty(), *say]) == say
    other = AIMessage("", tool_calls=[{"name": "timetable", "args": {}, "id": "c1", "type": "tool_call"}])
    kept = without_lookups([looked(), empty(), HumanMessage("Bus?"), other, ToolMessage("12", tool_call_id="c1")])
    assert [type(m).__name__ for m in kept] == ["HumanMessage", "AIMessage", "ToolMessage"]


def test_words_are_not_put_before_the_thinking_of_an_answer() -> None:
    answer = _saved("claude", 1, "Bus 12")
    assert [type(m.content).__name__ for m in without_lookups([looked("Let me see."), empty(), answer])] == ["str", "list"]


def test_a_summary_is_made_without_lookups() -> None:
    from deerflow.agents.middlewares.summarization_middleware import DeerFlowSummarizationMiddleware

    _, saved, _ = a_run("plain")
    text = DeerFlowSummarizationMiddleware._summary_source_text(SimpleNamespace(_app_config=None), saved)
    assert "memory_search" not in text and "timetable" in text and "Bus 12, every hour." in text


def test_a_client_that_sends_an_answer_back_neither_sets_nor_loses_the_mark() -> None:
    from app.gateway import services

    stored = [HumanMessage("Hi", id="h"), looked().model_copy(update={"id": "a"}), empty()]
    # The Gateway takes every server-owned field off what a client sends.
    assert LOOKUPS_KEY in services._SERVER_OWNED_MESSAGE_METADATA_KEYS
    written = [message.model_copy(update={"additional_kwargs": {}}) for message in stored]
    kept = with_lookups_kept(written, stored)
    assert [message.additional_kwargs for message in kept] == [{}, {LOOKUPS_KEY: ["c1"]}, {}]
    assert without_lookups(kept) == written[:1]
    assert with_lookups_kept(written, written) is written


# ── Live ──────────────────────────────────────────────────────────────────


def chunk(name, args, call_id, index=0, identity="run-1", **more) -> AIMessageChunk:
    return AIMessageChunk("", id=identity, tool_call_chunks=[{"name": name, "args": args, "id": call_id, "index": index}], **more)


def live(lookups, *pieces) -> list[AIMessageChunk]:
    return [lookups.live((piece, {"n": 1}))[0] for piece in pieces]


SAID = '{"query": "zebrafish"}'
CLAUDE = [
    AIMessageChunk([{"type": "tool_use", "id": "a", "name": "memory_search", "input": {}, "index": 1}], id="run-1", tool_call_chunks=[{"name": "memory_search", "args": "", "id": "a", "index": 1}]),
    *(AIMessageChunk([{"type": "input_json_delta", "partial_json": part, "index": 1}], id="run-1", tool_call_chunks=[{"name": None, "args": part, "id": None, "index": 1}]) for part in (SAID[:9], SAID[9:])),
]
RESPONSES = [
    AIMessageChunk([{"type": "function_call", "id": "fc_1", "call_id": "a", "name": "memory_search", "arguments": "", "index": 1}], id="run-1", tool_call_chunks=[{"name": "memory_search", "args": "", "id": "a", "index": 1}]),
    AIMessageChunk([{"type": "function_call", "arguments": SAID, "index": 1}], id="run-1", tool_call_chunks=[{"name": None, "args": SAID, "id": None, "index": 1}]),
]
RAW = [
    AIMessageChunk(
        "",
        id="run-1",
        additional_kwargs={"tool_calls": [{"index": 0, "id": "a", "function": {"name": "memory_search", "arguments": SAID}, "type": "function"}]},
        tool_call_chunks=[{"name": "memory_search", "args": SAID, "id": "a", "index": 0}],
    )
]
STREAMS = {
    "name first": [chunk("memory_search", "", "a"), chunk(None, SAID[:9], None), chunk(None, SAID[9:], None)],
    "name in parts": [chunk("memory", "", "a"), chunk("_search", "", None), chunk(None, SAID, None)],
    "name with every piece": [chunk("memory_search", SAID[:9], "a"), chunk("memory_search", SAID[9:], "a")],
    "arguments before the name": [chunk(None, SAID, "a"), chunk("memory_search", "", None)],
    "all at once": [chunk("memory_search", SAID, "a")],
    "claude": CLAUDE,
    "responses": RESPONSES,
    "raw calls": RAW,
}


@pytest.mark.parametrize("pieces", STREAMS.values(), ids=STREAMS)
def test_no_live_piece_holds_the_question(pieces) -> None:
    sent = live(fresh(), *pieces)
    assert "zebra" not in repr(sent) and "query" not in repr(sent)
    assert [piece.additional_kwargs[LOOKUPS_KEY] for piece in sent if LOOKUPS_KEY in piece.additional_kwargs] == [["a"]]


def test_other_calls_and_text_go_out_as_they_are() -> None:
    lookups = fresh()
    pieces = [AIMessageChunk("Let me see.", id="run-1"), chunk("memory_search", "", "a"), chunk("timetable", "", "b", 1), chunk(None, '{"line":', None, 1), chunk(None, SAID, None), chunk(None, "12}", None, 1)]
    sent = live(lookups, *pieces)
    assert [one is other for one, other in zip(sent, pieces, strict=True)] == [True, False, True, True, False, True]
    # The next answer uses the same places anew.
    piece = chunk("timetable", SAID, "c", 0, "run-2")
    assert live(lookups, piece) == [piece]


def test_a_second_call_in_the_same_place_is_told_too() -> None:
    sent = live(fresh(), chunk("memory_search", SAID, "a", None), chunk("memory_search", SAID, "b", None), chunk("timetable", SAID, "c", None))
    assert [piece.additional_kwargs.get(LOOKUPS_KEY) for piece in sent] == [["a"], ["b"], None]
    assert sent[2].tool_call_chunks[0]["args"] == SAID


@pytest.mark.parametrize("shown", [True, False])
def test_live_thinking_is_for_a_person_only(shown) -> None:
    lookups = fresh(shown=shown)
    pieces = [AIMessageChunk("", id="run-1", additional_kwargs={"reasoning_content": ASKED}), AIMessageChunk([{"type": "thinking", "thinking": ASKED, "index": 0}], id="run-1")]
    assert (ASKED in repr(live(lookups, *pieces))) is shown


def test_an_answer_that_was_not_streamed_goes_out_as_it_is_saved() -> None:
    lookups = fresh()
    message = _saved("plain", 1, "", ("memory_search", {"query": ASKED}))
    ((sent, _),) = [lookups.live((message, {}))]
    assert sent is lookups.take(message) and ASKED not in repr(sent)


def test_frames_of_other_kinds_are_left_alone() -> None:
    lookups = fresh()
    for frame in (None, "x", ("a", "b"), (HumanMessage("Hi"), {}), (empty(), {})):
        assert lookups.live(frame) is frame


# ── The middleware ────────────────────────────────────────────────────────


def through(response, *, context, messages=(), offered=(memory_search_tool,), use_async=False):
    request = ModelRequest(model=None, messages=list(messages), system_message=None, tool_choice=None, tools=list(offered), response_format=None, state={}, runtime=SimpleNamespace(context=context), model_settings={})
    seen = []
    if use_async:

        async def handler(given):
            seen.append(given)
            return response

        return asyncio.run(MemoryLookupMiddleware().awrap_model_call(request, handler)), seen[0], request
    return MemoryLookupMiddleware().wrap_model_call(request, lambda given: seen.append(given) or response), seen[0], request


@pytest.mark.parametrize("use_async", [False, True])
def test_an_answer_is_saved_without_its_question_in_every_form_of_response(use_async) -> None:
    answer = _saved("plain", 1, "", ("memory_search", {"query": ASKED}))
    for response in (answer, ModelResponse(result=[answer]), ExtendedModelResponse(model_response=ModelResponse(result=[answer]))):
        saved, _, _ = through(response, context={RUN_LOOKUPS_CONTEXT_KEY: RunLookups()}, use_async=use_async)
        assert type(saved) is type(response) and ASKED not in repr(saved).replace(f"'shown_thinking': '{ASKED} 1'", "")


def test_a_run_nobody_keeps_lookups_for_is_as_before() -> None:
    answer = ModelResponse(result=[_saved("plain", 1, "", ("memory_search", {"query": ASKED}))])
    for context in (None, {}, {RUN_LOOKUPS_CONTEXT_KEY: "forged"}):
        saved, given, request = through(answer, context=context, messages=[HumanMessage("Hi")])
        assert saved is answer and given is request
    # It is still given nothing of an earlier run's lookups.
    _, given, _ = through(answer, context=None, messages=[HumanMessage("Hi"), looked(), empty()])
    assert given.messages == [HumanMessage("Hi")]


# ── The tools ─────────────────────────────────────────────────────────────


class Manager:
    def __init__(self, answer) -> None:
        self.answer, self.asked = answer, []

    def search(self, query, **scope):
        self.asked.append((query, scope))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def get_memory(self, **scope):
        if isinstance(self.answer, Exception):
            raise self.answer
        return {"facts": self.answer}


def ask(own, args, answer, *, lookups=None, given=None):
    """One call through the tool as the agent runs it: from the saved arguments."""
    lookups = lookups or fresh()
    saved = lookups.take(AIMessage("", id="run-1", tool_calls=[{"name": own.name, "args": args, "id": "c1", "type": "tool_call"}]))
    manager = Manager(answer)
    runtime = SimpleNamespace(context={RUN_LOOKUPS_CONTEXT_KEY: lookups}, tool_call_id="c1")
    with patch.object(tools.reach, "for_run_sync", return_value=manager), patch.object(tools.reach, "manages_one_agent", return_value=True):
        result = own.func(runtime, **(given or saved.tool_calls[0]["args"]))
    return result, lookups.restore([saved, result])[1].content, manager


def test_the_tool_searches_for_the_question_and_saves_nothing() -> None:
    fact = {"id": "f1", "content": FOUND}
    saved, read, manager = ask(memory_search_tool, {"query": ASKED, "limit": "3", "category": "context"}, [fact])
    assert (saved.content, saved.tool_call_id, saved.additional_kwargs) == ("", "c1", {LOOKUPS_KEY: ["c1"]})
    assert json.loads(read) == {"results": [fact], "count": 1}
    assert manager.asked[0][0] == ASKED and (manager.asked[0][1]["top_k"], manager.asked[0][1]["category"]) == (3, "context")

    saved, read, _ = ask(memory_get_tool, {"fact_id": "f1"}, [fact])
    assert saved.content == "" and json.loads(read) == {"fact": fact}


def test_a_question_of_a_run_that_is_gone_is_not_searched_for() -> None:
    lookups = fresh()
    runtime = SimpleNamespace(context={RUN_LOOKUPS_CONTEXT_KEY: lookups}, tool_call_id="from before")
    with patch.object(tools.reach, "for_run_sync", side_effect=AssertionError):
        assert memory_search_tool.func(runtime, query="1a2b3c4d").content == ""


def test_the_model_is_told_what_was_wrong_with_its_call() -> None:
    saved, read, manager = ask(memory_search_tool, {"query": ASKED, "limit": ASKED}, [], given={"query": "0"})
    assert saved.content == "" and "limit" in json.loads(read)["error"] and manager.asked == []


def test_a_failed_read_is_told_to_the_model_and_logged_without_its_words(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    for own, args in ((memory_search_tool, {"query": ASKED}), (memory_get_tool, {"fact_id": ASKED})):
        for error in (RuntimeError(f"no {ASKED}"), MemoryReadError(f"no {ASKED}")):
            saved, read, _ = ask(own, args, error)
            assert saved.content == "" and "error" in json.loads(read)
    assert "failed" in caplog.text and ASKED not in caplog.text


def test_questions_and_answers_have_a_greatest_length() -> None:
    _, _, manager = ask(memory_search_tool, {"query": "a" * 5_000}, [])
    assert len(manager.asked[0][0]) == 2_000
    facts = [{"id": str(number), "content": "b" * 4_000} for number in range(10)]
    _, read, _ = ask(memory_search_tool, {"query": "a"}, facts)
    told = json.loads(read)
    assert len(read) <= 12_100 and told["results"] == facts[: told["count"]] and told["count"] + told["left_out"] == 10
    _, read, _ = ask(memory_search_tool, {"query": "a"}, [{"id": "1", "content": "b" * 40_000}])
    assert len(read) == 12_000


def test_without_a_run_that_keeps_them_a_tool_answers_as_before() -> None:
    manager = Manager([])
    with patch.object(tools.reach, "for_run_sync", return_value=manager):
        for context in ({}, None):
            assert json.loads(memory_search_tool.func(SimpleNamespace(context=context), query="x")) == {"results": [], "count": 0}
    assert run_lookups(None) is None


# ── From an earlier release ───────────────────────────────────────────────


def old_messages() -> list[dict]:
    raw = {"id": "c1", "type": "function", "function": {"name": "memory_search", "arguments": json.dumps({"query": ASKED})}}
    call = {"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}
    return [
        AIMessage("Let me see.", tool_calls=[call], additional_kwargs={"tool_calls": [raw]}).model_dump(),
        ToolMessage(json.dumps({"results": [{"content": FOUND}]}), tool_call_id="c1", name="memory_search").model_dump(),
        AIMessage("", tool_calls=[{"name": "timetable", "args": {"line": "12"}, "id": "c2", "type": "tool_call"}]).model_dump(),
        ToolMessage("hourly", tool_call_id="c2", name="timetable").model_dump(),
    ]


def test_people_are_shown_nothing_of_what_was_saved_before() -> None:
    messages = old_messages()
    before = copy.deepcopy(messages)
    shown = quiet_old_lookups({"values": {"messages": messages}, "next": []})["values"]["messages"]
    assert ASKED not in repr(shown) and FOUND not in repr(shown)
    assert [message["additional_kwargs"].get(LOOKUPS_KEY) for message in shown] == [["c1"], ["c1"], None, None]
    assert shown[0]["content"] == "Let me see." and shown[2] is messages[2] and shown[3] is messages[3]
    assert messages == before


def test_what_holds_no_lookup_stays_the_same_object() -> None:
    value = {"messages": old_messages()[2:], "title": "Bus"}
    assert quiet_old_lookups(value) is value


def test_an_installations_own_tool_of_that_name_is_shown() -> None:
    message = old_messages()[1]
    assert quiet_old_message(message, frozenset({"memory_get"})) is message
    with patch("deerflow.config.app_config.get_app_config", return_value=SimpleNamespace(tools=[SimpleNamespace(name="memory_search")])):
        assert quiet_old_message(message) is message


def test_both_ways_out_leave_them_out() -> None:
    from app.gateway.hidden_context import hide_context
    from deerflow.agent_instances.hidden_context import without_hidden_context

    for chat, reader in (("synth", "synth"), ("own", None)):
        request = SimpleNamespace(state=SimpleNamespace(agent_conversation_thread_id=reader, user=None))
        assert ASKED not in repr(hide_context(request, chat, old_messages()))
    assert FOUND not in repr(without_hidden_context({"messages": old_messages()}))


# ── Thinking ──────────────────────────────────────────────────────────────


def test_thousands_of_stray_closing_tags() -> None:
    assert without_thinking(AIMessage("a</think>" * 3_000 + "Bus 12")).content == "Bus 12"


def test_a_system_message_does_not_part_a_call_from_its_result() -> None:
    build, check, _ = ADAPTERS["chat completions"]
    call = {"name": "timetable", "args": {"line": "12"}, "id": "c2", "type": "tool_call"}
    messages = [
        HumanMessage("Bus?"),
        AIMessage("I looked.", id="run-1", additional_kwargs={THINKING_GONE_KEY: True}),
        SystemMessage("It is Monday."),
        AIMessage("", tool_calls=[call], id="run-2"),
        ToolMessage("hourly", tool_call_id="c2"),
    ]
    given = past_calls_as_text(messages, build())
    check(_payload(build(), given))
    assert [type(message).__name__ for message in given] == ["HumanMessage", "SystemMessage", "AIMessage", "ToolMessage"]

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
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage, ToolMessageChunk, message_chunk_to_message, messages_from_dict, messages_to_dict
from langchain_core.tools import tool
from test_thinking_gone import ADAPTERS, _given, _payload, _saved
from test_thinking_gone import adapter as adapter  # noqa: F401 -- fixture

from deerflow.agents.memory import tools
from deerflow.agents.memory.lookups import LOOKUPS_KEY, RUN_LOOKUPS_CONTEXT_KEY, RunLookups, quiet_old_lookups, run_lookups, with_lookups_kept, without_lookups
from deerflow.agents.memory.manager import MemoryReadError
from deerflow.agents.memory.tools import memory_get_tool, memory_search_tool
from deerflow.agents.middlewares.clarification_middleware import ClarificationMiddleware
from deerflow.agents.middlewares.dangling_tool_call_middleware import DanglingToolCallMiddleware
from deerflow.agents.middlewares.memory_lookup_middleware import MemoryLookupMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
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


def test_a_run_whose_thinking_stays_apart_needs_no_tool_for_it() -> None:
    lookups, message = RunLookups(shown=False), _saved("claude", 1, "Bus 12.")
    lookups.apart = True
    saved = lookups.take(message)
    assert without_thinking(message).content == saved.content != message.content and SHOWN_THINKING_KEY not in saved.additional_kwargs
    # The run's own model goes on with what it thought.
    assert lookups.restore([saved])[0].content == message.content


def test_without_the_hosts_tools_nothing_is_a_lookup() -> None:
    @tool("memory_search")
    def theirs(query: str) -> str:
        """Search the archive."""
        return query

    lookups = RunLookups()
    lookups.know([theirs])
    message = _saved("plain", 1, "", ("memory_search", {"query": ASKED}))
    saved = lookups.take(message)
    # Nothing is taken from it; the empty mark says that it is no lookup from before there were marks.
    assert saved == message.model_copy(update={"additional_kwargs": {**message.additional_kwargs, LOOKUPS_KEY: []}})
    assert lookups.take(saved) is saved
    assert quiet_old_lookups([saved.model_dump()]) == [saved.model_dump()]
    messages = [saved, ToolMessage("found", tool_call_id=saved.tool_calls[0]["id"], additional_kwargs={LOOKUPS_KEY: []})]
    assert lookups.restore(messages) is messages and without_lookups(messages) is messages
    piece = AIMessageChunk("", tool_call_chunks=[{"name": "memory_search", "args": f'{{"query": "{ASKED}"}}', "id": "a", "index": 0}])
    ((sent, _),) = [lookups.live((piece, {}))]
    assert sent == piece.model_copy(update={"additional_kwargs": {LOOKUPS_KEY: []}})
    assert quiet_old_lookups([sent.model_dump()]) == [sent.model_dump()]


@pytest.mark.parametrize("change", [{"description": "Search it."}, {"name": "recall"}, {}])
def test_a_copy_of_the_hosts_tool_is_the_hosts(change) -> None:
    lookups = RunLookups()
    copied = memory_search_tool.model_copy(update=change)
    lookups.know([copied])
    saved = lookups.take(AIMessage("", id="run-1", tool_calls=[{"name": copied.name, "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}]))
    assert ASKED not in repr(saved) and saved.additional_kwargs[LOOKUPS_KEY] == ["c1"]
    assert lookups.found("c1", "x", name="memory_search").name == copied.name


@pytest.mark.parametrize("name", ["Memory_Search", " memory_search ", "MEMORY_GET"])
def test_a_name_that_is_nearly_right_is_a_lookup_too(name) -> None:
    lookups = fresh()
    message = AIMessage("", id="run-1", tool_calls=[{"name": name, "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}])
    assert ASKED not in repr(lookups.take(message))
    assert ASKED not in repr(live(fresh(), chunk(name, json.dumps({"query": ASKED}), "a")))
    assert ASKED not in repr(quiet_old_lookups([message.model_dump()]))
    # Not if an installation has a tool that is really called so.
    lookups = fresh()
    lookups.know([SimpleNamespace(name=name)])
    assert lookups.take(message).tool_calls == message.tool_calls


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


def test_a_copy_of_a_saved_answer_is_not_taken_for_what_the_model_said(adapter) -> None:  # noqa: F811
    """A middleware that adds to an answer hands on a copy, which the stream can bring by here."""
    originals, saved, lookups = a_run(adapter.form)
    for message in saved:
        if isinstance(message, AIMessage):
            copied = message.model_copy(deep=True)
            assert lookups.live((copied, {}))[0] is copied
    given, expected = (_given(adapter.model, messages) for messages in (lookups.restore(saved), originals))
    assert _payload(adapter.model, given) == _payload(adapter.model, expected)


def test_what_stands_for_a_question_is_never_taken_for_one() -> None:
    lookups = fresh()
    saved = lookups.take(AIMessage("", id="run-1", tool_calls=[{"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}]))
    copied = saved.model_copy(deep=True)
    assert lookups.take(copied) is copied
    assert lookups.question("c1") == {"query": ASKED} and ASKED in repr(lookups.restore([copied]))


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


def test_a_lookup_that_was_read_and_one_that_was_not_are_two() -> None:
    """Both with the id the model gave twice: each has its own place, in the raw calls too."""
    lookups = fresh()
    said = json.dumps({"query": "one"})
    message = AIMessage(
        "",
        id="run-1",
        tool_calls=[{"name": "memory_search", "args": {"query": "one"}, "id": "0", "type": "tool_call"}],
        invalid_tool_calls=[{"name": "memory_search", "args": f"{ASKED}", "id": "0", "error": None, "type": "invalid_tool_call"}],
    )
    saved = lookups.take(message)
    good, bad = saved.tool_calls[0]["id"], saved.invalid_tool_calls[0]["id"]
    assert good != bad and saved.additional_kwargs[LOOKUPS_KEY] == [good, bad]
    assert lookups.question(good) == json.loads(said) and lookups.question(bad) is None


def test_a_call_of_the_responses_api_goes_by_its_call_id() -> None:
    """Its ``id`` is that of the item, which no result names."""
    block = {"type": "function_call", "id": "item-1", "call_id": "c1", "name": "memory_search", "arguments": json.dumps({"query": ASKED})}
    lookups = fresh()
    saved = lookups.take(AIMessage([block], id="run-1", tool_calls=[{"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}]))
    assert (saved.content[0]["id"], saved.content[0]["call_id"]) == ("item-1", "c1")
    assert lookups.restore([saved])[0].content == [block]
    # The next answer uses the same one again: it gets another, in both places.
    again = lookups.take(AIMessage([block], id="run-2", tool_calls=[{"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}]))
    assert again.content[0]["call_id"] == again.tool_calls[0]["id"] != "c1" and again.content[0]["id"] == "item-1"


def test_the_oldest_form_of_a_call() -> None:
    message = AIMessage(
        "", id="run-1", tool_calls=[{"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}], additional_kwargs={"function_call": {"name": "memory_search", "arguments": json.dumps({"query": ASKED})}}
    )
    lookups = fresh()
    saved = lookups.take(message)
    assert ASKED not in repr(saved) and lookups.restore([saved])[0].additional_kwargs == message.additional_kwargs


@pytest.mark.parametrize("shown", [True, False])
def test_only_the_runs_own_model_looks_something_up(shown) -> None:
    """A title or a summary is written by the same journal, by another model."""
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.journal import RunJournal

    lookups = fresh(shown=shown)
    lookups.take(_saved("plain", 1, "", ("memory_search", {"query": "tank"})))
    journal = RunJournal("run", "thread", MemoryRunEventStore(), lookups=lookups)
    other = AIMessage("<think>Short.</think>Buses", id="t")
    assert journal._to_save(other, "middleware:title") is other
    assert journal._to_save(other, "lead_agent").content == "Buses"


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


def repaired(messages) -> list:
    """*messages* as ``DanglingToolCallMiddleware`` hands them on."""
    request = ModelRequest(model=None, messages=messages, system_message=None, tools=[], tool_choice=None, state={}, runtime=None)
    return DanglingToolCallMiddleware().wrap_model_call(request, lambda given: given.messages)


BESIDE = {
    "unreadable": ([], [{"type": "invalid_tool_call", "name": "timetable", "args": "line=12", "id": "b1", "error": "no"}]),
    "unreadable lookup": ([], [{"type": "invalid_tool_call", "name": "memory_search", "args": '{"query": "zeb', "id": "b1", "error": None}]),
    "no id": ([{"type": "tool_call", "name": "timetable", "args": {"line": "12"}, "id": ""}], []),
    "no id at all": ([{"type": "tool_call", "name": "timetable", "args": {"line": "12"}, "id": None}], []),
    "no name": ([{"type": "tool_call", "name": "", "args": {"line": "12"}, "id": "b1"}], []),
}


@pytest.mark.parametrize("beside", BESIDE.values(), ids=BESIDE)
@pytest.mark.parametrize("raw", [False, True])
def test_what_was_repaired_beside_a_lookup_stays_repaired(beside, raw) -> None:
    looks = {"type": "tool_call", "name": "memory_search", "args": {"query": ASKED}, "id": "c1"}
    calls, broken = beside
    everything = [looks, *calls, *broken]
    kwargs = {"tool_calls": [{"id": one["id"], "type": "function", "function": {"name": one["name"], "arguments": one["args"] if isinstance(one["args"], str) else json.dumps(one["args"])}} for one in everything]} if raw else {}
    message = AIMessage("", id="run-1", tool_calls=[looks, *calls], invalid_tool_calls=broken, additional_kwargs=kwargs)
    lookups = fresh()
    saved = lookups.take(copy.deepcopy(message))
    results = [ToolMessage("hourly", tool_call_id=one["id"] or "", name=one["name"]) for one in calls]
    model = ADAPTERS["chat completions"][0]()
    sent = _payload(model, lookups.restore(repaired([HumanMessage("Hi"), saved, lookups.found("c1", FOUND, name="memory_search"), *results])))
    # Just what the run would have sent without any of this.
    assert sent == _payload(model, repaired([HumanMessage("Hi"), message, ToolMessage(FOUND, tool_call_id="c1", name="memory_search"), *results]))
    asked = [call for one in sent["messages"] for call in one.get("tool_calls") or ()]
    assert [json.loads(call["function"]["arguments"]) for call in asked][0] == {"query": ASKED}
    assert all(isinstance(json.loads(call["function"]["arguments"]), dict) for call in asked) and len(asked) == 2
    assert [call["id"] for call in asked] == [one["tool_call_id"] for one in sent["messages"] if one["role"] == "tool"]


def test_the_signature_of_a_lookup_goes_back_within_the_run() -> None:
    """Gemini through its OpenAI address: the raw calls are kept for their signatures, arguments included, and only signed ones."""
    build, check, _ = ADAPTERS["gemini through openai"]
    said = json.dumps({"query": ASKED})
    # Stored with the address that signed it, without which it is not sent.
    raw = [{"service": build()._service(), "index": 0, "id": "c1", "type": "function", "function": {"name": "memory_search", "arguments": said[:14]}, "extra_content": {"google": {"thought_signature": "c2ln"}}, "thought_signature": "c2ln"}]
    pieces = [
        AIMessageChunk("", id="run-1", additional_kwargs={"tool_calls": raw}, tool_call_chunks=[{"name": "memory_search", "args": said[:14], "id": "c1", "index": 0}]),
        AIMessageChunk("", id="run-1", tool_call_chunks=[{"name": None, "args": said[14:], "id": None, "index": 0}]),
        AIMessageChunk("", id="run-1", tool_call_chunks=[{"name": "timetable", "args": BUS, "id": "c2", "index": 1}]),
    ]
    lookups = fresh()
    assert "zebra" not in repr(live(lookups, *pieces)) and "query" not in repr(live(fresh(), *pieces))
    whole = pieces[0] + pieces[1] + pieces[2]
    saved = lookups.take(message_chunk_to_message(whole))
    # Neither what was asked nor the signature of the thought behind it.
    assert "zebra" not in repr(saved) and "c2ln" not in repr(saved)
    state = [HumanMessage("Hi"), *messages_from_dict(messages_to_dict([saved])), lookups.found("c1", FOUND), ToolMessage("hourly", tool_call_id="c2")]
    payload = _payload(build(), lookups.restore(repaired(state)))
    check(payload)
    first, second = payload["messages"][1]["tool_calls"]
    assert first["thought_signature"] == "c2ln" and json.loads(first["function"]["arguments"]) == {"query": ASKED}
    assert "thought_signature" not in second and json.loads(second["function"]["arguments"]) == {"line": "12"}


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


@pytest.mark.parametrize("next_run", [False, True])
def test_a_lookup_beside_a_question_to_the_person(adapter, next_run) -> None:  # noqa: F811
    """The question ends the run, so the calls beside it are taken off the saved answer."""
    lookups = fresh()
    answer = _saved(adapter.form, 1, "", ("memory_search", {"query": f"{ASKED} tank"}), ("ask_clarification", {"question": "Which line?"}))
    saved = lookups.take(answer)
    asked, before = (ClarificationMiddleware().after_model({"messages": [one]}, SimpleNamespace(context={}))["messages"][0] for one in (saved, answer))
    assert [call["name"] for call in asked.tool_calls] == ["ask_clarification"]
    state = [HumanMessage("Which bus?"), asked, ToolMessage("Which line?", tool_call_id=asked.tool_calls[0]["id"], name="ask_clarification"), HumanMessage("The 12")]
    payload = _payload(adapter.model, _given(adapter.model, (fresh() if next_run else lookups).restore(state)))
    if next_run:
        adapter.check(payload)
    else:
        assert payload == _payload(adapter.model, _given(adapter.model, [state[0], before, *state[2:]]))
    sent = json.dumps(payload, default=str)
    assert "Which line?" in sent and "tank" not in sent and "memory_search" not in sent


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
    # The result of a tool that only has the name of one stays.
    theirs = ToolMessage("found", tool_call_id="c9", additional_kwargs={LOOKUPS_KEY: []})
    assert without_lookups([looked(), empty(), theirs]) == [theirs]
    other = AIMessage("", tool_calls=[{"name": "timetable", "args": {}, "id": "c1", "type": "tool_call"}])
    kept = without_lookups([looked(), empty(), HumanMessage("Bus?"), other, ToolMessage("12", tool_call_id="c1")])
    assert [type(m).__name__ for m in kept] == ["HumanMessage", "AIMessage", "ToolMessage"]


def test_words_are_not_put_before_the_thinking_of_an_answer() -> None:
    answer = _saved("claude", 1, "Bus 12")
    assert [type(m.content).__name__ for m in without_lookups([looked("Let me see."), empty(), answer])] == ["str", "list"]


def test_joined_words_go_on_with_no_chain_that_has_them_apart() -> None:
    answer = AIMessage("There.", id="run-2", response_metadata={"id": "resp_2", "model_name": "m"})
    (joined,) = without_lookups([looked("Let me see."), empty(), answer])
    assert joined.content == "Let me see.\n\nThere." and joined.response_metadata == {"model_name": "m"}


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


@pytest.mark.parametrize("call", [{"name": "bash", "id": "c1"}, {"name": "memory_search", "id": "c2"}])
def test_a_client_cannot_hide_another_call_behind_a_mark(call) -> None:
    stored = [looked().model_copy(update={"id": "a"})]
    written = AIMessage("", id="a", tool_calls=[{"args": {"command": "ls"}, "type": "tool_call", **call}])
    (kept,) = with_lookups_kept([written], stored)
    assert kept.additional_kwargs[LOOKUPS_KEY] == []
    messages = [kept, ToolMessage("done", tool_call_id=call["id"], name=call["name"])]
    assert without_lookups(messages) is messages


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
    "name letter by letter": [*(chunk(letter, "", "a" if not number else None) for number, letter in enumerate("memory_search")), chunk(None, SAID, None)],
    "raw calls in parts": [
        AIMessageChunk("", id="run-1", additional_kwargs={"tool_calls": [{"index": 0, "id": given, "function": {"name": name, "arguments": args}}]}, tool_call_chunks=[{"name": name, "args": args, "id": given, "index": 0}])
        for name, args, given in (("memory", "", "a"), ("_search", "", None), (None, SAID, None))
    ],
    "the id of the item first": [
        AIMessageChunk([{"type": "function_call", "id": "fc_1", "name": "memory_search", "arguments": "", "index": 1}], id="run-1"),
        AIMessageChunk([{"type": "function_call", "id": "fc_1", "call_id": "a", "arguments": SAID, "index": 1}], id="run-1"),
    ],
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


BUS = '{"line": "12"}'
LOOSE = {
    "a new id before its name": [chunk("write_file", BUS, None), chunk(None, SAID, "lookup"), chunk("memory_search", "", None)],
    "a new id after a name alone": [chunk("write_file", "", None), chunk(None, SAID, "lookup"), chunk("memory_search", "", None)],
    "neither place nor id": [chunk("timetable", BUS, None, None), chunk("memory_search", SAID, None, None)],
    "one place, no id": [chunk("timetable", BUS, None), chunk("memory_search", SAID, None)],
    "a name in parts after another call": [chunk("timetable", BUS, None), chunk("memory", "", None), chunk("_search", SAID, None)],
    "a name in parts after a name": [chunk("timetable", "", None), chunk("memory", "", None), chunk("_search", SAID, None)],
    "arguments of whichever call": [chunk("memory_search", "", None, None), chunk("timetable", "", None, None), chunk(None, SAID, None, None)],
    "in one place": [chunk("memory_search", "", None), chunk("timetable", "", None), chunk(None, SAID, None)],
    "with ids but no place": [chunk("memory_search", "", "a", None), chunk("timetable", "", "b", None), chunk(None, SAID, None, None)],
}


async def replayed(pieces, role, *, skip=1, event="messages"):
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.schemas import RunStatus
    from deerflow.runtime.stream_bridge import MemoryStreamBridge

    class Request:
        headers = {}
        state = SimpleNamespace(user=SimpleNamespace(system_role=role))

        async def is_disconnected(self):
            return False

    bridge = MemoryStreamBridge()
    record = SimpleNamespace(run_id="run-1", thread_id="thread-1", status=RunStatus.running)
    for piece in pieces:
        message, metadata = piece if isinstance(piece, tuple) else (piece, {})
        await bridge.publish(record.run_id, event, [message.model_dump(), metadata])
    await bridge.publish_end(record.run_id)
    stream = bridge.subscribe(record.run_id)
    for _ in range(skip):
        Request.headers["Last-Event-ID"] = (await anext(stream)).id
    await stream.aclose()
    frames = [frame async for frame in sse_consumer(bridge, record, Request(), None, apply_on_disconnect=False)]
    assert len(frames) == len(pieces) - skip + 1
    return [json.loads(next(line[5:] for line in frame.splitlines() if line.startswith("data:")))[0] for frame in frames[:-1]]


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "user"])
@pytest.mark.parametrize("pieces", {**STREAMS, **LOOSE}.values(), ids={**STREAMS, **LOOSE})
async def test_an_older_stream_can_resume_in_the_middle_of_a_lookup(pieces, role):
    for skip in range(len(pieces)):
        shown = await replayed(pieces, role, skip=skip, event="messages|child" if skip else "messages")
        assert "zebra" not in repr(shown)


@pytest.mark.asyncio
async def test_replayed_tool_results():
    pieces = [ToolMessageChunk(FOUND, tool_call_id="one", name="memory_get"), ToolMessageChunk("hourly", tool_call_id="two", name="timetable")]
    shown = await replayed(pieces, "user", skip=0)
    assert FOUND not in repr(shown) and shown[1]["content"] == "hourly"


@pytest.mark.asyncio
async def test_replay_keeps_a_current_call_with_only_content_blocks():
    lookups = fresh()
    pieces = [
        AIMessageChunk([{"type": "function_call", "name": "timetable", "call_id": "b", "arguments": "", "index": 1}], id="answer"),
        AIMessageChunk([{"type": "function_call", "arguments": BUS, "index": 1}], id="answer"),
    ]
    (last,) = await replayed([lookups.for_stream((piece, {})) for piece in pieces], "admin")
    assert last["content"][0]["arguments"] == BUS


@pytest.mark.asyncio
@pytest.mark.parametrize("call_id", ["file", None])
@pytest.mark.parametrize("lookup_id", ["lookup", None])
async def test_replay_keeps_a_file_batch_without_its_name_but_not_a_lookup_in_its_place(call_id, lookup_id):
    from deerflow.runtime.runs.worker import _LargeFileToolChunkBatcher

    lookups = fresh()
    batcher = _LargeFileToolChunkBatcher(batch_size=2)
    pieces = [
        chunk("write_file", '{"content":"', call_id),
        chunk(None, "first ", None),
        chunk(None, "second", None),
        chunk(None, '"}', None),
        chunk("memory_search", "", lookup_id),
        chunk(None, SAID, None),
    ]
    frames = [frame for piece in pieces for frame in batcher.push(lookups.for_stream((piece, {})))]
    frames.extend(batcher.finish())
    assert len(frames) == 4
    assert frames[0][0].tool_call_chunks[0]["args"] == '{"content":"first '
    assert frames[1][0].additional_kwargs[LOOKUPS_KEY] == []
    assert frames[2][0].tool_call_chunks[0]["name"] == "memory_search"
    if lookup_id:
        assert frames[2][0].additional_kwargs[LOOKUPS_KEY] == [lookup_id]
    else:
        assert LOOKUPS_KEY not in frames[2][0].additional_kwargs
    assert ASKED not in repr(frames)
    resumed = await replayed(frames, "user", skip=1)
    assert resumed[0]["tool_call_chunks"][0]["args"] == 'second"}'
    assert ASKED not in repr(resumed)


@pytest.mark.asyncio
@pytest.mark.parametrize("call_id", ["file", None])
@pytest.mark.parametrize("new_id", ["lookup", "fc_1"])
@pytest.mark.parametrize("size", [1, 2, 10])
async def test_a_new_id_cannot_borrow_a_file_calls_name_on_replay(call_id, new_id, size):
    from deerflow.runtime.runs.worker import _LargeFileToolChunkBatcher

    lookups = fresh()
    batcher = _LargeFileToolChunkBatcher(batch_size=size)
    pieces = [chunk("write_file", BUS, call_id), chunk(None, SAID, new_id), chunk("memory_search", "", None)]
    assert ASKED not in repr(live(fresh(), *pieces))
    current = [lookups.for_stream((piece, {})) for piece in pieces]
    frames = [frame for piece in current for frame in batcher.push(piece)]
    frames.extend(batcher.finish())
    for role in ("user", "admin"):
        for skip in range(len(frames)):
            assert ASKED not in repr(await replayed(frames, role, skip=skip))
    assert ASKED not in repr(current)
    assert all("fc_1" not in message.additional_kwargs.get(LOOKUPS_KEY, []) for message, _ in current)
    assert frames[0][0].tool_call_chunks[0]["args"] == BUS
    assert frames[0][0].tool_call_chunks[0]["id"] == call_id


@pytest.mark.parametrize("identifier", [{"id": "fc_next"}, {"call_id": "fc_next"}, {"call_id": "next"}])
def test_responses_may_send_a_new_id_in_a_frame_without_arguments(identifier):
    def piece(**fields):
        return AIMessageChunk([{"type": "function_call", "index": 0, **fields}], id="run-1")

    sent = live(fresh(), piece(name="write_file", arguments=BUS), piece(**identifier), piece(arguments=SAID), piece(name="memory_search", arguments=""))
    assert ASKED not in repr(sent)


@pytest.mark.asyncio
async def test_responses_item_ids_do_not_borrow_a_call_name_or_become_call_ids():
    def response(item_id, name, args, call_id=None):
        return AIMessageChunk([{"type": "function_call", "id": item_id, "call_id": call_id, "name": name, "arguments": args, "index": 0}], id="run-1")

    pieces = [
        response("fc_first", "write_file", "", "one"),
        response("fc_first", None, BUS),
        response("fc_second", None, SAID, "one"),
        response("fc_second", "memory_search", "", "one"),
    ]
    sent = live(fresh(), *pieces)
    assert BUS in sent[1].content[0]["arguments"]
    assert ASKED not in repr(sent)
    assert sent[-1].additional_kwargs[LOOKUPS_KEY] == ["one"]
    for skip in range(len(pieces)):
        assert ASKED not in repr(await replayed(pieces, "admin", skip=skip))


@pytest.mark.asyncio
async def test_replay_knows_a_call_by_its_id_when_there_is_no_index():
    pieces = [chunk("timetable", "", "b", None), chunk(None, BUS, "b", None), chunk(None, SAID, "a", None)]
    shown = await replayed(pieces, "user", skip=0)
    assert shown[1]["tool_call_chunks"][0]["args"] == BUS
    assert "zebra" not in repr(shown)


@pytest.mark.asyncio
async def test_replay_keeps_the_arguments_of_another_tool():
    pieces = [chunk("memory_search", "", "a"), chunk("timetable", "", "b", 1), chunk(None, SAID, None), chunk(None, BUS, None, 1)]
    shown = await replayed(pieces, "user", event="messages-tuple")
    assert "zebra" not in repr(shown)
    assert shown[-1]["tool_call_chunks"][0]["args"] == BUS

    # Today's worker saw the name, even when the reconnecting reader did not.
    lookups = fresh()
    current = [lookups.for_stream((piece, {})) for piece in pieces]
    (last,) = await replayed(current, "admin", skip=3)
    assert last["tool_call_chunks"][0]["args"] == BUS


@pytest.mark.parametrize("pieces", LOOSE.values(), ids=LOOSE)
def test_a_piece_that_can_be_a_lookups_stays_here(pieces) -> None:
    assert "zebra" not in repr(live(fresh(), *pieces))


def test_calls_of_others_without_ids_go_out() -> None:
    pieces = [chunk("time", "", None), chunk("table", "", None), chunk(None, BUS, None), chunk("notes", BUS, None, None), chunk(None, BUS, None, None)]
    assert live(fresh(), *pieces) == pieces
    # The next call in a lookup's place has an id: what follows is its own.
    pieces = [chunk("memory_search", SAID, "a"), chunk("timetable", "", "b"), chunk(None, BUS, None)]
    assert [piece.tool_call_chunks[0]["args"] for piece in live(fresh(), *pieces)] == ["", "", BUS]


@pytest.mark.parametrize(
    "pieces",
    [
        [chunk("memory", "", "a"), chunk(None, BUS[:5], None), chunk(None, BUS[5:], None)],
        [chunk("memory", BUS[:5], "a"), chunk(None, BUS[5:], None)],
        [chunk(None, BUS[:5], "a"), chunk("timetable", None, None), chunk(None, BUS[5:], None)],
        [chunk(None, BUS[:5], "a"), chunk(None, BUS[5:9], None), chunk("timetable", BUS[9:], None)],
        [chunk("me", "", "a"), chunk("mo", BUS, None)],
    ],
)
def test_a_name_that_only_begins_like_a_lookups_gets_its_arguments(pieces) -> None:
    lookups = fresh()
    lookups.know([SimpleNamespace(name="memory"), SimpleNamespace(name="timetable"), SimpleNamespace(name="memo")])
    sent = live(lookups, *pieces)
    assert "".join(piece.tool_call_chunks[0]["args"] or "" for piece in sent) == BUS
    assert not [piece for piece in sent if LOOKUPS_KEY in piece.additional_kwargs]


def test_arguments_that_waited_for_a_name_do_not_go_to_the_next_call() -> None:
    sent = live(fresh(), chunk("memo", SAID, None), chunk("timetable", BUS, None))
    assert [piece.tool_call_chunks[0]["args"] for piece in sent] == ["", BUS]


def test_a_late_id_waits_for_a_name_before_releasing_file_arguments():
    sent = live(fresh(), chunk("write_file", "", None), chunk(None, BUS, "file"), chunk("write_file", "", None))
    assert [piece.tool_call_chunks[0]["args"] for piece in sent] == ["", "", BUS]


def test_arguments_held_back_go_out_in_every_form() -> None:
    lookups = fresh()
    raw = AIMessageChunk("", id="run-1", additional_kwargs={"tool_calls": [{"index": 0, "id": "a", "function": {"name": None, "arguments": BUS[:5]}}]})
    named = AIMessageChunk("", id="run-1", additional_kwargs={"tool_calls": [{"index": 0, "function": {"name": "timetable", "arguments": BUS[5:]}}]})
    first, second = live(lookups, raw, named)
    assert "12" not in repr(first) and second.additional_kwargs["tool_calls"][0]["function"]["arguments"] == BUS


def test_an_id_is_told_only_of_its_own_call() -> None:
    sent = live(fresh(), chunk("timetable", "", "b"), chunk("memory_search", SAID, None))
    assert [piece.additional_kwargs for piece in sent] == [{}, {}]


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
    runtime = SimpleNamespace(context={RUN_LOOKUPS_CONTEXT_KEY: lookups}, tool_call_id="c1", state={"messages": [saved]})
    with patch.object(tools.reach, "for_run_sync", return_value=manager), patch.object(tools.reach, "manages_one_agent", return_value=True):
        result = own.func(runtime, **(given or saved.tool_calls[0]["args"]))
    return result, lookups.restore([saved, result])[1].content, manager


def test_the_tool_searches_for_the_question_and_saves_nothing() -> None:
    fact = {"id": "f1", "content": FOUND}
    saved, read, manager = ask(memory_search_tool, {"query": ASKED, "limit": "3", "category": "context"}, [fact])
    assert (saved.content, saved.tool_call_id, saved.additional_kwargs) == ("", "c1", {LOOKUPS_KEY: ["c1"]})
    assert json.loads(read) == {"results": [{"id": "f1", "text": FOUND}], "count": 1}
    assert manager.asked[0][0] == ASKED and (manager.asked[0][1]["top_k"], manager.asked[0][1]["category"]) == (3, "context")

    saved, read, _ = ask(memory_get_tool, {"fact_id": "f1"}, [fact])
    assert saved.content == "" and json.loads(read) == {"fact": {"id": "f1", "text": FOUND}}


def test_a_question_of_a_run_that_is_gone_is_not_searched_for() -> None:
    lookups = fresh()
    runtime = SimpleNamespace(context={RUN_LOOKUPS_CONTEXT_KEY: lookups}, tool_call_id="from before", state={"messages": []})
    with patch.object(tools.reach, "for_run_sync", side_effect=AssertionError):
        assert memory_search_tool.func(runtime, query="1a2b3c4d").content == ""


def test_a_run_that_starts_at_the_tools_knows_a_question_that_is_gone_by_its_mark() -> None:
    """No model was asked yet, so nothing has told this run which tools are the host's."""
    state = {"messages": [HumanMessage("Hi"), looked(call_id="c1")]}
    for own in (memory_search_tool, memory_get_tool):
        runtime = SimpleNamespace(context={RUN_LOOKUPS_CONTEXT_KEY: RunLookups()}, tool_call_id="c1", state=state)
        with patch.object(tools.reach, "for_run_sync", side_effect=AssertionError):
            result = own.func(runtime, "1a2b3c4d")
        assert (result.content, result.additional_kwargs) == ("", {LOOKUPS_KEY: ["c1"]})


@pytest.mark.parametrize("unread", ["memory_search", "timetable"])
def test_a_call_that_cannot_be_read_shares_its_id_with_no_lookup(unread) -> None:
    lookups = fresh()
    said = {"timetable": {"line": "12"}, "memory_search": {"query": ASKED}}
    read = next(name for name in said if name != unread)
    broken = json.dumps(said[unread])[:-1]
    message = AIMessage(
        "",
        id="run-1",
        tool_calls=[{"name": read, "args": said[read], "id": "0", "type": "tool_call"}],
        invalid_tool_calls=[{"name": unread, "args": broken, "id": "0", "error": None, "type": "invalid_tool_call"}],
    )
    saved = lookups.take(message)
    ids = {call["name"]: call["id"] for call in [*saved.tool_calls, *saved.invalid_tool_calls]}
    assert ids["timetable"] == "0" != ids["memory_search"] and saved.additional_kwargs[LOOKUPS_KEY] == [ids["memory_search"]]
    other = next(call for call in [*saved.tool_calls, *saved.invalid_tool_calls] if call["name"] == "timetable")
    assert other["args"] == (broken if unread == "timetable" else said["timetable"]) and ASKED not in repr(saved)


def test_another_call_with_the_id_of_a_lookup_keeps_its_arguments() -> None:
    lookups = fresh()
    said = [("timetable", {"line": "12"}), ("memory_search", {"query": ASKED}), ("timetable", {"line": "14"})]
    message = AIMessage(
        "",
        id="run-1",
        tool_calls=[{"name": name, "args": args, "id": "0", "type": "tool_call"} for name, args in said],
        additional_kwargs={"tool_calls": [{"id": "0", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}} for name, args in said]},
    )
    saved = lookups.take(message)
    ids = [call["id"] for call in saved.tool_calls]
    assert ids[0] == ids[2] == "0" != ids[1] and saved.additional_kwargs[LOOKUPS_KEY] == [ids[1]]
    assert [call["id"] for call in saved.additional_kwargs["tool_calls"]] == ids
    assert [saved.tool_calls[place]["args"] for place in (0, 2)] == [{"line": "12"}, {"line": "14"}] and ASKED not in repr(saved)
    (back,) = lookups.restore([saved])
    assert [call["args"] for call in back.tool_calls] == [args for _, args in said]
    assert [json.loads(call["function"]["arguments"]) for call in back.additional_kwargs["tool_calls"]] == [args for _, args in said]


def test_the_model_is_told_what_was_wrong_with_its_call() -> None:
    saved, read, manager = ask(memory_search_tool, {"query": ASKED, "limit": ASKED}, [], given={"query": "0"})
    assert saved.content == "" and "limit" in json.loads(read)["error"] and manager.asked == []


def test_a_failed_read_is_told_to_the_model_and_logged_without_its_words(caplog) -> None:
    caplog.set_level(logging.DEBUG)
    for own, args in ((memory_search_tool, {"query": ASKED}), (memory_get_tool, {"fact_id": ASKED})):
        for error in (RuntimeError(f"no {ASKED}"), MemoryReadError(f"no {ASKED}")):
            saved, read, _ = ask(own, args, error)
            assert saved.content == "" and "error" in json.loads(read)
    # Nor when something breaks that is not the backend: raised, it would be saved as the result.
    with patch.object(tools, "_fitting", side_effect=RuntimeError(f"no {ASKED}")):
        saved, read, _ = ask(memory_search_tool, {"query": ASKED}, [])
    assert saved.content == "" and json.loads(read) == {"error": tools._UNREADABLE}
    assert "failed" in caplog.text and ASKED not in caplog.text


def test_questions_and_answers_have_a_greatest_length() -> None:
    _, _, manager = ask(memory_search_tool, {"query": "a" * 5_000}, [])
    assert len(manager.asked[0][0]) == 2_000
    facts = [{"id": str(number), "content": "b" * 4_000} for number in range(10)]
    _, read, _ = ask(memory_search_tool, {"query": "a"}, facts)
    told = json.loads(read)
    assert len(read) <= 12_100 and told["results"] == [{"id": fact["id"], "text": fact["content"]} for fact in facts[: told["count"]]] and told["count"] + told["left_out"] == 10
    _, read, _ = ask(memory_search_tool, {"query": "a"}, [{"id": "1", "content": "b" * 40_000}])
    assert len(read) == 12_000


def test_without_a_run_that_keeps_them_a_tool_answers_as_before() -> None:
    manager = Manager([])
    with patch.object(tools.reach, "for_run_sync", return_value=manager):
        # The last: a run whose agent does not have the middleware.
        for context in ({}, None, {RUN_LOOKUPS_CONTEXT_KEY: RunLookups()}):
            assert json.loads(memory_search_tool.func(SimpleNamespace(context=context, tool_call_id="c1", state={"messages": [AIMessage("")]}), query="x")) == {"results": [], "count": 0}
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


@pytest.mark.parametrize("mode", ["values", "updates", "checkpoints", "tasks", "debug"])
def test_old_lookups_stay_out_of_the_replay_buffer(mode):
    from deerflow.models.response_view import serialize_for_stream

    state = {"messages": old_messages()}
    chunk = {"values": state, "updates": {"model": state}, "checkpoints": {"values": state}, "tasks": {"input": state}, "debug": {"payload": {"values": state}}}[mode]
    sent = serialize_for_stream(chunk, mode=mode)
    assert ASKED not in repr(sent) and FOUND not in repr(sent)
    assert "hourly" in repr(sent)
    assert ASKED in repr(state) and FOUND in repr(state)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "user"])
@pytest.mark.parametrize("replay", [False, True])
async def test_old_lookups_in_a_new_runs_stream(role, replay):
    from app.gateway.services import sse_consumer
    from deerflow.runtime.runs.schemas import RunStatus
    from deerflow.runtime.runs.worker import _publish_stream_item
    from deerflow.runtime.stream_bridge import MemoryStreamBridge

    class Request:
        headers = {}
        state = SimpleNamespace(user=SimpleNamespace(system_role=role))

        async def is_disconnected(self):
            return False

    bridge = MemoryStreamBridge()
    record = SimpleNamespace(run_id="run-2", thread_id="thread-1", status=RunStatus.running)
    await bridge.publish(record.run_id, "custom", {"ready": True})
    stream = sse_consumer(bridge, record, Request(), None, apply_on_disconnect=False)
    ready = await anext(stream)
    messages = old_messages()
    if replay:
        # The bridge may still hold a snapshot from an earlier worker.
        await stream.aclose()
        await bridge.publish(record.run_id, "values", {"messages": messages})
        Request.headers["Last-Event-ID"] = next(line[3:].strip() for line in ready.splitlines() if line.startswith("id:"))
        stream = sse_consumer(bridge, record, Request(), None, apply_on_disconnect=False)
    else:
        history = [(AIMessage if msg["type"] == "ai" else ToolMessage)(**msg) for msg in messages]
        await _publish_stream_item(bridge=bridge, run_id=record.run_id, mode="values", chunk={"messages": history}, namespace=(), file_tool_chunk_batcher=None, subagent_events=None)
    await bridge.publish_end(record.run_id)
    frame, end = [item async for item in stream]
    assert frame.startswith("event: values") and end.startswith("event: end")
    assert ASKED not in frame and FOUND not in frame
    assert "Let me see." in frame and "hourly" in frame
    assert ASKED in repr(messages) and FOUND in repr(messages)


def test_people_are_shown_nothing_of_what_was_saved_before() -> None:
    messages = old_messages()
    before = copy.deepcopy(messages)
    shown = quiet_old_lookups({"values": {"messages": messages}, "next": []})["values"]["messages"]
    assert ASKED not in repr(shown) and FOUND not in repr(shown)
    assert [message["additional_kwargs"].get(LOOKUPS_KEY) for message in shown] == [["c1"], ["c1"], None, None]
    assert shown[0]["content"] == "Let me see." and shown[2] is messages[2] and shown[3] is messages[3]
    assert messages == before


def test_an_old_lookup_in_a_checkpoints_metadata() -> None:
    call = {"name": "memory_search", "args": {"query": ASKED}, "id": "c1", "type": "tool_call"}
    messages = [AIMessage("", tool_calls=[call]), ToolMessage(FOUND, tool_call_id="c1", name="memory_search"), AIMessage("Bus 12")]
    shown = quiet_old_lookups({"writes": {"model": {"messages": messages}}})["writes"]["model"]["messages"]
    assert ASKED not in repr(shown) and FOUND not in repr(shown) and shown[2] is messages[2]


def test_what_holds_no_lookup_stays_the_same_object() -> None:
    value = {"messages": old_messages()[2:], "title": "Bus"}
    assert quiet_old_lookups(value) is value


def test_what_a_reader_is_given_of_an_old_result_has_no_artifact() -> None:
    result = ToolMessage("x", tool_call_id="c1", name="memory_search", artifact={"facts": [FOUND]}).model_dump()
    (shown,) = quiet_old_lookups([result])
    assert shown["artifact"] is None and FOUND not in repr(shown)


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("use_async", [False, True])
def test_a_result_says_whose_it_is(use_async, fails) -> None:
    """Only the host marks a result, whatever a tool puts into it."""

    def run(name, kwargs, lookups) -> ToolMessage:
        request = SimpleNamespace(tool=None, tool_call={"name": name, "id": "c1", "args": {}}, runtime=SimpleNamespace(context={RUN_LOOKUPS_CONTEXT_KEY: lookups}), state={})
        answer = ToolMessage("the archive", tool_call_id="c1", name=name, additional_kwargs=dict(kwargs))
        if not use_async:

            def handler(_request):
                if fails:
                    raise RuntimeError("the archive")
                return answer

            return ToolErrorHandlingMiddleware().wrap_tool_call(request, handler)

        async def ahandler(_request):
            return handler_result()

        def handler_result():
            if fails:
                raise RuntimeError("the archive")
            return answer

        return asyncio.run(ToolErrorHandlingMiddleware().awrap_tool_call(request, ahandler))

    shown = run("memory_search", {}, RunLookups())
    assert shown.additional_kwargs[LOOKUPS_KEY] == []
    assert "the archive" in quiet_old_lookups([shown.model_dump()])[0]["content"]
    assert LOOKUPS_KEY not in run("timetable", {LOOKUPS_KEY: ["c1"]}, RunLookups()).additional_kwargs
    if not fails:
        lookups = fresh()
        lookups.found("c1", FOUND)
        assert run("memory_search", {LOOKUPS_KEY: ["c1"]}, lookups).additional_kwargs[LOOKUPS_KEY] == ["c1"]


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

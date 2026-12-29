"""Each message of a run's input is marked as coming from a person, the host or a stranger, and only the host marks it."""

import asyncio
import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import BOB
from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import empty_checkpoint, uuid6
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph.message import add_messages
from langgraph.types import Command
from starlette.testclient import TestClient
from test_agent_instances import instances as instances  # noqa: F401
from test_message_senders import case, one, send, stamp, turn  # noqa: F401
from test_message_times import Gateway, gateway, human, openai_payload, test_no_provider_is_sent_the_time, working_run  # noqa: F401
from test_threads_router import _build_thread_app, _write_checkpoint

from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_PAT, AUTH_SOURCE_SESSION
from app.gateway.internal_auth import INTERNAL_OWNER_USER_ID_HEADER_NAME, INTERNAL_SYSTEM_ROLE
from app.gateway.message_times import without_admission_stamps
from app.gateway.routers import thread_runs
from app.gateway.run_models import RunCreateRequest
from app.gateway.sender_kinds import sender_kind
from app.gateway.services import launch_scheduled_thread_run, start_run
from deerflow.agents.thread_state import merge_message_writes
from deerflow.knowledge_scope import KNOWLEDGE_SCOPE_KEY
from deerflow.runtime.checkpoint_state import CheckpointStateAccessor, build_state_mutation_graph
from deerflow.runtime.context_keys import CHECKPOINT_AGENT_NAME_METADATA_KEY
from deerflow.runtime.run_origin import DEERFLOW_ORIGIN_KEY, make_origin
from deerflow.runtime.runs.input_control import RunInputControl
from deerflow.utils.messages import SENDER_KIND_KEY
from deerflow.utils.thinking import SHOWN_THINKING_KEY, THINKING_GONE_KEY, without_thinking

PAYLOADS = next(mark for mark in test_no_provider_is_sent_the_time.pytestmark if mark.name == "parametrize")


def kind_of(message):
    return message.additional_kwargs.get(SENDER_KIND_KEY)


class Kinds:
    """The real admission of a run; keeps what the run is handed."""

    def __init__(self, admission):
        self.gateway, self.configs, self.inputs = admission, [], []

    def internal(self, *, owner=None, **state):
        headers = {INTERNAL_OWNER_USER_ID_HEADER_NAME: owner} if owner else {}
        return self.gateway.request(source=AUTH_SOURCE_INTERNAL, headers=headers, user=SimpleNamespace(id="internal", system_role=INTERNAL_SYSTEM_ROLE), **state)

    async def send(self, *messages, request=None, key=None, command=None, thread_id="desk", **body):
        async def run_agent(*_args, graph_input, config, **_options):
            self.inputs.append(graph_input)
            self.configs.append(config)

        run_input = body.pop("input", None if command is not None or not messages else {"messages": list(messages)})
        with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", side_effect=run_agent):
            record = await start_run(RunCreateRequest(input=run_input, command=command, **body), thread_id, request or self.gateway.request(), idempotency_key=key)
            if record.task is not None:
                await record.task
        self.record = record
        graph_input = self.inputs[-1]
        return graph_input.get("messages", []) if isinstance(graph_input, dict) else []

    @property
    def context(self):
        return self.configs[-1]["context"].get(SENDER_KIND_KEY)


@pytest.fixture
def kinds(gateway):  # noqa: F811
    return Kinds(gateway)


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [AUTH_SOURCE_SESSION, AUTH_SOURCE_PAT, AUTH_SOURCE_AUTH_DISABLED])
async def test_what_a_signed_in_caller_sends_is_a_persons(kinds, source):
    [message] = await kinds.send(human(), request=kinds.gateway.request(source=source))
    assert kind_of(message) == "person" == kinds.context
    [recorded] = kinds.record.kwargs["input"]["messages"]
    assert recorded["additional_kwargs"][SENDER_KIND_KEY] == "person"


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [AUTH_SOURCE_SESSION, AUTH_SOURCE_PAT, AUTH_SOURCE_INTERNAL, None])
@pytest.mark.parametrize("forged", ["person", "stranger", None, 7])
async def test_no_caller_says_who_sent_a_message_in_any_field(kinds, source, forged):
    claim = {SENDER_KIND_KEY: forged}
    request = kinds.internal(run_origin=make_origin("schedule")) if source == AUTH_SOURCE_INTERNAL else kinds.gateway.request(source=source)
    shown, answer = await kinds.send(
        human(**claim),
        {"type": "ai", "content": "old answer", "additional_kwargs": dict(claim)},
        request=request,
        context=dict(claim),
        config={"context": dict(claim), "configurable": dict(claim)},
        metadata=dict(claim),
    )
    expected = {AUTH_SOURCE_INTERNAL: "host", None: "unknown"}.get(source, "person")
    assert kind_of(shown) == expected == kinds.context
    assert SENDER_KIND_KEY not in answer.additional_kwargs
    assert SENDER_KIND_KEY not in kinds.configs[-1].get("configurable", {})


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["schedule", "extension", "mcp_notification", "subagent_batch"])
async def test_what_the_host_starts_is_the_hosts(kinds, origin):
    [message] = await kinds.send(human(), request=kinds.internal(owner="bob", run_origin=make_origin(origin)))
    assert kind_of(message) == "host" == kinds.context


@pytest.mark.asyncio
@pytest.mark.parametrize(("provider", "owner", "expected"), [("github", "bob", "stranger"), ("github", None, "stranger"), ("telegram", "bob", "person"), ("slack", None, "unknown")])
async def test_a_chat_apps_message_and_a_comment(kinds, provider, owner, expected):
    origin = make_origin("github" if provider == "github" else "im_channel", provider=provider)
    [message] = await kinds.send(human(), request=kinds.internal(owner=owner), metadata={DEERFLOW_ORIGIN_KEY: origin})
    assert kind_of(message) == expected == kinds.context


@pytest.mark.asyncio
async def test_an_internal_caller_that_says_nothing_is_not_a_person(kinds):
    [message] = await kinds.send(human(), request=kinds.internal(owner="bob"))
    assert kind_of(message) == "unknown" == kinds.context


def test_the_start_of_an_assignment_is_the_hosts_and_a_linked_bot_chat_a_persons(kinds):
    person = kinds.gateway.request()
    assert sender_kind(person, None, work=True, publication=False) == "host"
    assert sender_kind(kinds.internal(owner="bob"), None, work=False, publication=True) == "person"


@pytest.mark.asyncio
async def test_a_hidden_note_is_not_a_persons_own_words_and_a_hidden_card_answer_is(kinds):
    reply = {"version": 1, "kind": "human_input_response", "source": "ask_clarification", "request_id": "r", "response_kind": "text", "value": "Friday"}
    note, answer, summary = await kinds.send(
        human("quoted context", hide_from_ui=True),
        human("Friday", hide_from_ui=True, human_input_response=reply),
        {**human("a summary"), "name": "summary"},
    )
    assert [kind_of(note), kind_of(answer), kind_of(summary)] == ["unknown", "person", "unknown"]
    assert kinds.context == "person"


@pytest.mark.asyncio
async def test_the_note_the_gateway_adds_to_a_persons_run_is_the_hosts(kinds, monkeypatch):
    monkeypatch.setattr("app.gateway.conversation_access.prepare_conversation_reader", lambda *_args, **_kwargs: (object(), ["other"]))
    said, note = await kinds.send(human(), conversation_references=["other"])
    assert [kind_of(said), kind_of(note)] == ["person", "host"]


# -- the same message again ---------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "expected"), [("person", "person"), ("host", "host"), ("stranger", "stranger"), ("unknown", "unknown"), (None, None), ("robot", None)])
async def test_another_answer_keeps_who_sent_the_message(kinds, stored, expected):
    source = HumanMessage(id="q", content="What is on today?", additional_kwargs={SENDER_KIND_KEY: stored} if stored else {})
    async with kinds.gateway.history(source, AIMessage(id="answer", content="Nothing")):
        [message] = await kinds.send({**human(), "id": "q"}, metadata={"regenerate_from_message_id": "answer"})
    # A message from before the stamp stays one; its run is not known to be anybody's.
    assert (kind_of(message), kinds.context) == (expected, expected or "unknown")
    assert (SENDER_KIND_KEY in message.additional_kwargs) == (expected is not None)


@pytest.mark.asyncio
async def test_the_host_does_not_make_a_persons_message_its_own_words_a_persons(kinds):
    source = HumanMessage(id="q", content="x", additional_kwargs={SENDER_KIND_KEY: "person"})
    async with kinds.gateway.history(source, AIMessage(id="answer", content="y")):
        [message] = await kinds.send({**human(), "id": "q"}, request=kinds.internal(run_origin=make_origin("schedule")), metadata={"regenerate_from_message_id": "answer"})
    assert kind_of(message) == "host" == kinds.context


@pytest.mark.asyncio
async def test_an_edited_message_is_the_persons(kinds):
    source = HumanMessage(id="q", content="x", additional_kwargs={SENDER_KIND_KEY: "stranger"})
    async with kinds.gateway.history(source, AIMessage(id="answer", content="y")):
        [message] = await kinds.send({**human("new words"), "id": "q2"}, metadata={"regenerate_from_message_id": "answer", "replay_kind": "edit"})
    assert kind_of(message) == "person" == kinds.context


@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "expected"), [("stranger", "stranger"), ("host", "host"), (None, None)])
async def test_a_message_sent_again_keeps_who_sent_it(kinds, stored, expected):
    kwargs = {SENDER_KIND_KEY: stored} if stored else {}
    source = HumanMessage(id="q", content="x", additional_kwargs=kwargs)
    notice = AIMessage(id="refusal", content="Not answered", additional_kwargs={"error_reason": "rejected_request", "error_type": "model_failure"})
    async with kinds.gateway.history(source, notice):
        [message] = await kinds.send(human("x", resend_of="refusal"))
    assert (kind_of(message), kinds.context) == (expected, expected or "unknown")
    assert (SENDER_KIND_KEY in message.additional_kwargs) == (expected is not None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "expected"), [("stranger", "stranger"), ("host", "host"), ("person", "person"), (None, "unknown")])
async def test_work_that_is_picked_up_again_runs_for_the_same_sender(kinds, stored, expected):
    source = HumanMessage(id="q", content="x", additional_kwargs={SENDER_KIND_KEY: stored} if stored else {})
    async with kinds.gateway.history(source):
        await kinds.send()
    assert kinds.context == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "expected"), [("stranger", "stranger"), ("host", "person"), (None, "person")])
async def test_an_answer_that_resumes_a_strangers_run_stays_a_strangers(kinds, stored, expected):
    source = HumanMessage(id="q", content="x", additional_kwargs={SENDER_KIND_KEY: stored} if stored else {})
    async with kinds.gateway.history(source):
        await kinds.send(command={"resume": "yes"})
    assert isinstance(kinds.inputs[-1], Command)
    assert kinds.context == expected


@pytest.mark.asyncio
async def test_a_new_answer_to_a_card_is_the_persons_whoever_asked(kinds):
    reply = {"version": 1, "kind": "human_input_response", "source": "ask_clarification", "request_id": "r", "response_kind": "text", "value": "Friday"}
    async with kinds.gateway.history(HumanMessage(id="q", content="x", additional_kwargs={SENDER_KIND_KEY: "stranger"})):
        [message] = await kinds.send(human("Friday", hide_from_ui=True, human_input_response=reply))
    assert kind_of(message) == "person" == kinds.context


# -- messages that come with their ids ----------------------------------------


def stored_message(identifier, kind, content="x", **kwargs):
    return HumanMessage(id=identifier, content=content, additional_kwargs=kwargs | ({SENDER_KIND_KEY: kind} if kind else {}))


def given(identifier, content="x", **kwargs):
    return {**human(content, **kwargs), "id": identifier}


REDUCERS = [add_messages, lambda state, writes: merge_message_writes(state, [writes])]


@pytest.mark.asyncio
@pytest.mark.parametrize("reduce", REDUCERS, ids=["add_messages", "merge_message_writes"])
@pytest.mark.parametrize("metadata", [{}, {"regenerate_from_message_id": "answer"}], ids=["plain", "replay"])
@pytest.mark.parametrize("stored", ["stranger", "host", "unknown", None, "person"])
async def test_history_that_is_sent_back_keeps_who_sent_it(kinds, reduce, metadata, stored):
    state = [stored_message("old", stored), stored_message("q__user", "host", "y"), AIMessage(id="answer", content="z")]
    async with kinds.gateway.history(*state):
        sent = await kinds.send(given("old"), given("q__user", "y"), human("and tomorrow?"), metadata=metadata)
    merged = {message.id: message for message in reduce(state, sent)}
    assert [kind_of(merged["old"]), kind_of(merged["q__user"])] == [stored, "host"]
    assert (SENDER_KIND_KEY in merged["old"].additional_kwargs) == (stored is not None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "content", "message", "context"),
    [
        ("stranger", "x", "stranger", "stranger"),
        ("stranger", "other words", "stranger", "stranger"),
        ("host", "x", "host", "host"),
        ("host", "other words", "unknown", "unknown"),
        ("person", "x", "person", "person"),
        ("person", "other words", "unknown", "unknown"),
        ("unknown", "x", "unknown", "unknown"),
        (None, "x", None, "unknown"),
        (None, "other words", "unknown", "unknown"),
    ],
)
async def test_a_message_given_again_runs_as_what_it_was(kinds, stored, content, message, context):
    async with kinds.gateway.history(stored_message("q", stored)):
        [sent] = await kinds.send(given("q", content))
    assert (kind_of(sent), kinds.context) == (message, context)


@pytest.mark.asyncio
async def test_the_words_a_person_typed_are_the_same_words_as_the_framed_ones(kinds):
    framed = stored_message("q", "host", "<uploaded_files>a</uploaded_files>\n\nx", original_user_content="x")
    async with kinds.gateway.history(framed):
        [sent] = await kinds.send(given("q"))
    assert kind_of(sent) == "host"


@pytest.mark.asyncio
async def test_a_picture_added_to_the_same_words_is_not_the_same_message(kinds):
    async with kinds.gateway.history(stored_message("q", "person")):
        [sent] = await kinds.send(given("q", [{"type": "text", "text": "x"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]))
    assert kind_of(sent) == "unknown"


@pytest.mark.asyncio
async def test_only_a_message_with_an_id_costs_a_read(kinds):
    async with kinds.gateway.history(stored_message("q", "stranger")) as read:
        await kinds.send(human(), human("and this"))
        assert read.await_count == 0
        await kinds.send(given("fresh"), thread_id="other")
        assert (read.await_count, kinds.context) == (1, "person")


@pytest.mark.asyncio
async def test_a_message_is_looked_for_where_the_run_starts_as_well(kinds, monkeypatch):
    def build(_request, *, thread_id, checkpoint_id=None, **_kwargs):
        messages = [stored_message("q", "stranger")] if checkpoint_id == "earlier" else []
        state = SimpleNamespace(values={"messages": messages}, config={"configurable": {"thread_id": thread_id}}, parent_config=None)
        return SimpleNamespace(aget=AsyncMock(return_value=state)), {}

    async def started_earlier(config, **_kwargs):
        config["configurable"]["checkpoint_id"] = "earlier"

    monkeypatch.setattr("app.gateway.services.apply_checkpoint_to_run_config", started_earlier)
    monkeypatch.setattr("app.gateway.services.build_thread_checkpoint_state_accessor", AsyncMock(side_effect=build))
    [sent] = await kinds.send(given("q"))
    assert (kind_of(sent), kinds.context) == ("stranger", "stranger")
    await kinds.send(input={}, thread_id="other")
    assert kinds.context == "stranger"


@pytest.mark.asyncio
async def test_the_first_message_is_found_under_the_id_it_was_sent_with(kinds):
    async with kinds.gateway.history(stored_message("q__user", "stranger")):
        [sent] = await kinds.send(given("q"))
    assert kind_of(sent) == "stranger" == kinds.context


@pytest.mark.asyncio
async def test_a_strangers_other_words_under_a_stored_id_stay_a_strangers(kinds):
    origin = make_origin("github", provider="github")
    async with kinds.gateway.history(stored_message("q", "person")):
        [sent] = await kinds.send(given("q", "other words"), request=kinds.internal(), metadata={DEERFLOW_ORIGIN_KEY: origin})
    assert kind_of(sent) == "stranger" == kinds.context


@pytest.mark.asyncio
async def test_a_queued_message_is_new_and_costs_no_read(kinds):
    async with kinds.gateway.history() as read:
        await kinds.send(given("made-by-the-host"), request=kinds.gateway.request(queued_accepted_at="2026-01-01T00:00:00+00:00"))
    assert (read.await_count, kinds.context) == (0, "person")


@pytest.mark.asyncio
async def test_the_host_repeating_an_old_message_does_not_leave_it_a_persons(kinds):
    async with kinds.gateway.history(stored_message("q", None), AIMessage(id="answer", content="y")):
        [message] = await kinds.send(given("q"), request=kinds.internal(run_origin=make_origin("schedule")), metadata={"regenerate_from_message_id": "answer"})
    assert kind_of(message) == "host" == kinds.context


@pytest.mark.asyncio
async def test_the_host_giving_a_strangers_message_runs_for_the_stranger(kinds):
    async with kinds.gateway.history(stored_message("q", "stranger")):
        [sent] = await kinds.send(given("q"), request=kinds.internal(run_origin=make_origin("schedule")))
    assert kind_of(sent) == "stranger" == kinds.context


# -- a run that says nothing new ----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("run_input", [{}, {"messages": []}, {"messages": [{"type": "ai", "content": "a"}]}], ids=["empty", "no-messages", "no-human"])
@pytest.mark.parametrize(("stored", "expected"), [("stranger", "stranger"), ("host", "host"), ("person", "person"), (None, "unknown")])
async def test_an_input_without_a_message_runs_for_the_last_sender(kinds, run_input, stored, expected):
    async with kinds.gateway.history(stored_message("q", stored), AIMessage(id="answer", content="y")):
        await kinds.send(input=run_input)
    assert kinds.context == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state", "messages"),
    [
        ([stored_message("s", "stranger")], [human("a note", hide_from_ui=True)]),
        ([stored_message("s", "stranger"), AIMessage(id="a", content="y")], [given("s"), human("a note", hide_from_ui=True)]),
        ([stored_message("p", "person"), stored_message("s", "stranger")], [given("s"), given("p")]),
        ([stored_message("s", "stranger"), stored_message("p", "person")], [{"type": "remove", "id": "p", "content": ""}]),
    ],
    ids=["a-note", "an-old-one-and-a-note", "old-ones-reordered", "the-last-one-removed"],
)
async def test_the_run_is_for_whoever_sent_the_last_message_after_the_merge(kinds, state, messages):
    async with kinds.gateway.history(*state):
        await kinds.send(*messages)
    assert kinds.context == "stranger"


@pytest.mark.asyncio
@pytest.mark.parametrize("origin", ["mcp_notification", "subagent_batch"])
@pytest.mark.parametrize(("stored", "expected"), [("person", "host"), ("host", "host"), ("stranger", "stranger"), ("unknown", "unknown"), (None, "unknown"), ("gone", "unknown")])
async def test_the_hosts_follow_up_is_worth_no_more_than_whom_it_answers(kinds, origin, stored, expected):
    history = [] if stored == "gone" else [stored_message("q", stored)]
    async with kinds.gateway.history(*history, AIMessage(id="answer", content="y")):
        [note] = await kinds.send(human("The work is done", hide_from_ui=True), request=kinds.internal(owner="bob", run_origin=make_origin(origin)))
    assert (kind_of(note), kinds.context) == ("host", expected)


@pytest.mark.asyncio
async def test_a_note_over_a_persons_message_runs_for_that_person(kinds):
    async with kinds.gateway.history(stored_message("p", "person")):
        await kinds.send(human("a note", hide_from_ui=True), {"type": "remove", "id": "never-there", "content": ""})
    assert kinds.context == "person"


@pytest.mark.asyncio
async def test_looking_for_ids_elsewhere_compares_no_messages(kinds, monkeypatch):
    ids = {None: [f"head-{n}" for n in range(30)], "earlier": [f"earlier-{n}" for n in range(30)]}

    def build(_request, *, thread_id, checkpoint_id=None, **_kwargs):
        state = SimpleNamespace(values={"messages": [stored_message(identifier, "host") for identifier in ids[checkpoint_id]]}, config={}, parent_config=None)
        return SimpleNamespace(aget=AsyncMock(return_value=state)), {}

    async def started_earlier(config, **_kwargs):
        config["configurable"]["checkpoint_id"] = "earlier"

    compared = []
    equal = HumanMessage.__eq__

    def counting(message, other):
        compared.append(None)
        return equal(message, other)

    monkeypatch.setattr("app.gateway.services.apply_checkpoint_to_run_config", started_earlier)
    monkeypatch.setattr("app.gateway.services.build_thread_checkpoint_state_accessor", AsyncMock(side_effect=build))
    monkeypatch.setattr(HumanMessage, "__eq__", counting)
    sent = await kinds.send(*[given(identifier) for identifier in ids[None] + ids["earlier"]])
    assert [kind_of(message) for message in sent] == ["host"] * 60
    assert len(compared) == 0


@pytest.mark.asyncio
async def test_a_host_run_that_sends_a_persons_message_again_is_not_a_persons(kinds):
    async with kinds.gateway.history(stored_message("q", "person")):
        [sent] = await kinds.send(given("q"), request=kinds.internal(run_origin=make_origin("schedule")))
    assert (kind_of(sent), kinds.context) == ("person", "host")


PICTURE = [{"type": "text", "text": "x"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}]


@pytest.mark.asyncio
async def test_a_picture_given_again_unchanged_keeps_who_sent_it(kinds):
    async with kinds.gateway.history(stored_message("q", "host", PICTURE)):
        [sent] = await kinds.send(given("q", PICTURE))
    assert (kind_of(sent), kinds.context) == ("host", "host")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("original", "edited"),
    [
        (stored_message("q", "stranger", PICTURE), PICTURE),
        (stored_message("q", "stranger", "<uploaded_files>a</uploaded_files>\n\nx", original_user_content="x"), "x"),
    ],
    ids=["a-picture", "framed"],
)
async def test_an_unchanged_edit_of_a_picture_or_a_framed_message(kinds, original, edited):
    async with kinds.gateway.history(original, AIMessage(id="answer", content="y")):
        [sent] = await kinds.send({**human(edited), "id": "q2"}, metadata={"regenerate_from_message_id": "answer", "replay_kind": "edit"})
    assert (kind_of(sent), kinds.context) == ("stranger", "stranger")


def states(monkeypatch, **held):
    """What each checkpoint holds, the head's under ``head``; returns the checkpoints read."""
    read = []

    def build(_request, *, thread_id, checkpoint_id=None, **_kwargs):
        async def aget(_config):
            read.append(checkpoint_id or "head")
            return SimpleNamespace(values={"messages": held.get(checkpoint_id or "head", [])}, config={}, parent_config=None)

        return SimpleNamespace(aget=aget), {}

    async def started_earlier(config, **_kwargs):
        config["configurable"]["checkpoint_id"] = "earlier"

    monkeypatch.setattr("app.gateway.services.apply_checkpoint_to_run_config", started_earlier)
    monkeypatch.setattr("app.gateway.services.build_thread_checkpoint_state_accessor", AsyncMock(side_effect=build))
    return read


@pytest.mark.asyncio
@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize(("earlier", "read_there"), [(False, ["head"]), (True, ["head", "earlier"])], ids=["no-checkpoint", "a-checkpoint"])
async def test_what_an_edit_reads(kinds, monkeypatch, scoped, earlier, read_there):
    monkeypatch.setattr("app.gateway.services.admit_message_knowledge_scope", lambda *_args, **_kwargs: None)
    read = states(monkeypatch, head=[stored_message("q", "stranger"), AIMessage(id="answer", content="y")])
    if not earlier:
        monkeypatch.setattr("app.gateway.services.apply_checkpoint_to_run_config", AsyncMock())
    extra = {KNOWLEDGE_SCOPE_KEY: {"version": 1, "mode": "disabled"}} if scoped else {}
    [sent] = await kinds.send({**human("x", **extra), "id": "q2"}, metadata={"regenerate_from_message_id": "answer", "replay_kind": "edit"})
    assert (kind_of(sent), kinds.context, read) == ("stranger", "stranger", read_there)


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["x", "other words"])
async def test_an_edit_cannot_replace_a_message_that_is_only_where_the_run_starts(kinds, monkeypatch, content):
    head = [stored_message("p", "person", "asked"), AIMessage(id="answer", content="y")]
    states(monkeypatch, head=head, earlier=[stored_message("s", "stranger")])
    [sent] = await kinds.send(given("s", content), metadata={"regenerate_from_message_id": "answer", "replay_kind": "edit"})
    assert (kind_of(sent), kinds.context) == ("stranger", "stranger")


@pytest.mark.asyncio
@pytest.mark.parametrize(("origin", "expected"), [("schedule", "host"), ("github", "stranger")])
async def test_a_hidden_note_of_the_host_or_of_github_says_so(kinds, origin, expected):
    async with kinds.gateway.history():
        [note] = await kinds.send(human("a note", hide_from_ui=True), request=kinds.internal(), metadata={DEERFLOW_ORIGIN_KEY: make_origin(origin)})
    assert kind_of(note) == expected


@pytest.mark.asyncio
async def test_a_note_sent_with_a_repeat_is_not_the_persons_own_words(kinds):
    async with kinds.gateway.history(stored_message("q", "person"), AIMessage(id="answer", content="y")):
        note, repeated = await kinds.send(human("a note", hide_from_ui=True), given("q"), metadata={"regenerate_from_message_id": "answer"})
    assert [kind_of(note), kind_of(repeated)] == ["unknown", "person"]


@pytest.mark.asyncio
async def test_a_stored_value_that_is_no_text_is_no_value(kinds):
    source = HumanMessage(id="q", content="x", additional_kwargs={SENDER_KIND_KEY: ["person"]})
    async with kinds.gateway.history(source, AIMessage(id="answer", content="y")):
        [message] = await kinds.send(given("q"), metadata={"regenerate_from_message_id": "answer"})
    assert (kind_of(message), kinds.context) == (None, "unknown")


@pytest.mark.asyncio
async def test_a_conversation_that_cannot_be_read_starts_no_run(kinds, monkeypatch):
    accessor = SimpleNamespace(aget=AsyncMock(side_effect=OSError("no store")))
    monkeypatch.setattr("app.gateway.services.build_thread_checkpoint_state_accessor", AsyncMock(return_value=(accessor, {})))
    with pytest.raises(HTTPException) as refused:
        await kinds.send(given("q"))
    assert (refused.value.status_code, kinds.inputs) == (500, [])


@pytest.mark.asyncio
async def test_a_chat_apps_message_reads_the_conversation_once(kinds):
    origin = {DEERFLOW_ORIGIN_KEY: make_origin("im_channel", provider="telegram")}
    async with kinds.gateway.history(stored_message("q", "person")) as read:
        await kinds.send(given("made-by-the-channel"), request=kinds.internal(owner="bob"), metadata=origin)
    assert (read.await_count, kinds.context) == (1, "person")


@pytest.mark.asyncio
async def test_a_scheduled_prompt_costs_no_read(kinds, monkeypatch):
    handed = {}

    async def start(body, _thread_id, request, **_options):
        handed.update(message=body.input["messages"][0], state=request.state)
        return SimpleNamespace(run_id="r", thread_id="desk")

    monkeypatch.setattr("app.gateway.services.start_run", start)
    await launch_scheduled_thread_run(app=SimpleNamespace(), thread_id="desk", assistant_id="lead_agent", prompt="x", owner_user_id="bob")
    assert handed["state"].host_message_id == handed["message"]["id"]
    monkeypatch.setattr("app.gateway.services.start_run", start_run)
    async with kinds.gateway.history() as read:
        await kinds.send(given(handed["message"]["id"]), request=kinds.internal(run_origin=make_origin("schedule"), host_message_id=handed["message"]["id"]))
    assert (read.await_count, kinds.context) == (0, "host")


# -- an edit ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "context"), [("stranger", "stranger"), ("host", "host"), ("person", "person"), ("unknown", "unknown"), (None, "unknown")])
@pytest.mark.parametrize("scoped", [False, True])
async def test_an_edit_that_changes_no_word_keeps_who_sent_them(kinds, monkeypatch, stored, context, scoped):
    # An edit that brings its own knowledge scope reads nothing else from its source.
    monkeypatch.setattr("app.gateway.services.admit_message_knowledge_scope", lambda *_args, **_kwargs: None)
    extra = {KNOWLEDGE_SCOPE_KEY: {"version": 1, "mode": "disabled"}} if scoped else {}
    async with kinds.gateway.history(stored_message("q", stored), AIMessage(id="answer", content="y")):
        # Space around the words is not a change of them.
        [message] = await kinds.send({**human(" x\n", **extra), "id": "q2"}, metadata={"regenerate_from_message_id": "answer", "replay_kind": "edit"})
    assert (kind_of(message), kinds.context) == (stored, context)
    assert (SENDER_KIND_KEY in message.additional_kwargs) == (stored is not None)


@pytest.mark.asyncio
async def test_an_edit_of_an_answer_that_was_never_stored_is_of_the_last_message(kinds):
    async with kinds.gateway.history(stored_message("q", "stranger")):
        [message] = await kinds.send({**human("x"), "id": "q2"}, metadata={"regenerate_from_message_id": "gone", "replay_kind": "edit"})
    assert kind_of(message) == "stranger" == kinds.context


@pytest.mark.asyncio
async def test_an_edit_with_no_message_to_be_of_is_the_persons(kinds, monkeypatch):
    monkeypatch.setattr("app.gateway.services.admit_message_knowledge_scope", lambda *_args, **_kwargs: None)
    async with kinds.gateway.history():
        [message] = await kinds.send({**human("x", **{KNOWLEDGE_SCOPE_KEY: {}}), "id": "q2"}, metadata={"regenerate_from_message_id": "answer", "replay_kind": "edit"})
    assert kind_of(message) == "person" == kinds.context


@pytest.mark.asyncio
@pytest.mark.parametrize("stamped", [False, True])
async def test_a_retry_matches_the_recorded_message_with_or_without_the_stamp(kinds, stamped):
    first = (await kinds.send(human(), key="k"), kinds.record)[1]
    if not stamped:
        del first.kwargs["input"]["messages"][0]["additional_kwargs"][SENDER_KIND_KEY]
    calls = len(kinds.inputs)
    await kinds.send(human(), key="k")
    assert kinds.record.run_id == first.run_id and len(kinds.inputs) == calls


def test_records_with_and_without_the_stamp_compare_as_the_same_request():
    def recorded(**kwargs):
        return {"messages": [human(**kwargs)]}

    assert without_admission_stamps(recorded(**{SENDER_KIND_KEY: "person"})) == without_admission_stamps(recorded())


# -- queued and steering ------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(("source", "expected"), [("user", "person"), ("extension", "host")])
async def test_a_message_that_steers_a_run_says_who_sent_it(source, expected):
    _store, inputs = await working_run()
    await inputs.submit("s", "Tomorrow too", "steer", source=source)
    [message] = (await RunInputControl(inputs, agent_runs=None, thread_id="desk", checkpointer=None).deliver({"messages": []}))["messages"]
    assert kind_of(message) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(("source", "expected"), [("user", "person"), ("extension", "host")])
async def test_a_queued_message_says_who_queued_it(kinds, monkeypatch, source, expected):
    from app.gateway import run_inputs

    store, inputs = await working_run()
    entry = await inputs.submit("q", "And tomorrow?", "queue", source=source)
    await store.update_status("working", "success")
    state = SimpleNamespace(run_origin=make_origin("extension"))
    request = SimpleNamespace(state=state, headers={}, app=SimpleNamespace(state=SimpleNamespace(run_store=store)))
    started = AsyncMock(return_value=SimpleNamespace(run_id="next", status="pending", assistant_id=None, stop_reason=None))
    monkeypatch.setattr(run_inputs, "_store", lambda _request: store)
    monkeypatch.setattr(run_inputs, "get_current_user", AsyncMock(return_value="bob"))
    monkeypatch.setattr("app.gateway.routers.thread_runs.create_run", started)
    monkeypatch.setattr("app.gateway.services.resolve_thread_assistant_id", AsyncMock(return_value=None))
    await run_inputs.dispatch_one_input("desk", "working", entry["id"], request, host_delivery=True)
    taken = {name: getattr(state, name) for name in ("queued_accepted_at", "run_origin", "admitted_queued_human", "queued_sender") if hasattr(state, name)}
    [message] = await kinds.send(*started.await_args.args[1].input["messages"], request=kinds.gateway.request(**taken))
    assert kind_of(message) == expected == kinds.context


# -- states and copies --------------------------------------------------------


def _state(saver, thread_id):
    return asyncio.run(saver.aget_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})).checkpoint["channel_values"]["messages"]


async def _seed(saver, messages):
    """A checkpoint as a run leaves it: the saver numbers a channel's versions in strings."""
    checkpoint = empty_checkpoint()
    checkpoint["id"] = str(uuid6())
    version = saver.get_next_version(None, None)
    checkpoint["channel_values"], checkpoint["channel_versions"] = {"messages": messages}, {"messages": version}
    await saver.aput({"configurable": {"thread_id": "desk", "checkpoint_ns": ""}}, checkpoint, {"step": 1, "source": "loop", "parents": {}}, {"messages": version})


def test_a_state_write_neither_sets_nor_changes_who_sent_a_message(gateway):  # noqa: F811
    app, _store, saver = _build_thread_app()
    stored = [
        HumanMessage(id="mine", content="mine", additional_kwargs={SENDER_KIND_KEY: "person"}),
        HumanMessage(id="theirs", content="theirs", additional_kwargs={SENDER_KIND_KEY: "stranger"}),
        HumanMessage(id="rewritten", content="mine", additional_kwargs={SENDER_KIND_KEY: "person"}),
        HumanMessage(id="old", content="old"),
        HumanMessage(id="changed", content="old"),
    ]

    with TestClient(app) as client:
        assert client.post("/api/threads", json={"thread_id": "desk"}).status_code == 200
        asyncio.run(_seed(saver, stored))

        def sent(identifier, content, **kwargs):
            return {"id": identifier, "type": "human", "content": content, "additional_kwargs": kwargs}

        written = client.post(
            "/api/threads/desk/state",
            json={
                "values": {
                    "messages": [
                        sent("mine", "mine", **{SENDER_KIND_KEY: "stranger"}),
                        sent("theirs", "other words", **{SENDER_KIND_KEY: "person"}),
                        sent("rewritten", "not mine"),
                        sent("old", "old", **{SENDER_KIND_KEY: "person"}),
                        sent("changed", "new"),
                        sent("added", "added", **{SENDER_KIND_KEY: "person"}),
                        {"id": "said", "type": "ai", "content": "y", "additional_kwargs": {SENDER_KIND_KEY: "person"}},
                    ]
                }
            },
        )
        assert written.status_code == 200, written.text
    kinds_by_id = {message.id: kind_of(message) for message in _state(saver, "desk")}
    assert kinds_by_id == {"mine": "person", "theirs": "stranger", "rewritten": "unknown", "old": None, "changed": "unknown", "added": "unknown", "said": None}


def test_a_branch_keeps_who_sent_each_message(gateway):  # noqa: F811
    app, _store, saver = _build_thread_app()
    app.include_router(thread_runs.router)
    app.state.run_manager.list_by_thread = AsyncMock(return_value=[])
    messages = [
        HumanMessage(id="q", content="Before", additional_kwargs={SENDER_KIND_KEY: "stranger"}),
        AIMessage(id="a", content="Yes"),
    ]
    with TestClient(app) as client:
        assert client.post("/api/threads", json={"thread_id": "desk"}).status_code == 200
        parent = asyncio.run(saver.aget_tuple({"configurable": {"thread_id": "desk", "checkpoint_ns": ""}})).config
        asyncio.run(_write_checkpoint(saver, "desk", str(uuid6()), messages, step=1, parent_config=parent))
        branch = client.post("/api/threads/desk/branches", json={"message_id": "a", "message_ids": ["a"]})
        assert branch.status_code == 200, branch.text
    assert kind_of(_state(saver, branch.json()["thread_id"])[0]) == "stranger"


# -- the embedded client and the model ----------------------------------------


def test_what_the_embedded_client_sends_is_a_persons(tmp_path, monkeypatch):
    from deerflow.client import DeerFlowClient
    from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config

    set_app_config(AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}}))
    seen = {}

    def stream(state, config=None, context=None, **_kwargs):
        seen.update(state=state, context=context)
        return iter(())

    try:
        client = DeerFlowClient()
        monkeypatch.setattr(client, "_ensure_agent", lambda *_args, **_kwargs: (MagicMock(stream=stream), "model"))
        list(client.stream("hello", thread_id="embedded"))
    finally:
        reset_app_config()
    assert kind_of(seen["state"]["messages"][0]) == "person" == seen["context"][SENDER_KIND_KEY]


@pytest.mark.parametrize("payload", PAYLOADS.args[1], ids=PAYLOADS.kwargs["ids"])
def test_the_request_to_a_model_is_the_same_byte_for_byte(payload):
    def asked(**kwargs):
        return [
            SystemMessage(id="s", content="Be brief."),
            HumanMessage(id="a", content="What is on today?", additional_kwargs=kwargs),
            AIMessage(id="b", content="Nothing"),
            HumanMessage(id="c", content=[{"type": "text", "text": "And tomorrow?"}], additional_kwargs=kwargs),
        ]

    def sent(messages):
        return json.dumps(payload(messages), sort_keys=True, default=repr).encode()

    assert sent(asked(**{SENDER_KIND_KEY: "stranger"})) == sent(asked())


# -- against a real checkpoint store ------------------------------------------


@pytest_asyncio.fixture(params=[(store, mode) for store in ("sqlite", "postgres") for mode in ("full", "delta")], ids="-".join)
async def real_state(request, tmp_path, monkeypatch):
    """A conversation in a real checkpoint store, and every read of it the Gateway makes."""
    store, mode = request.param
    if store == "sqlite":
        opened = AsyncSqliteSaver.from_conn_string(str(tmp_path / "checkpoints.db"))
    elif os.getenv("TEST_POSTGRES_URI"):
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        opened = AsyncPostgresSaver.from_conn_string(os.environ["TEST_POSTGRES_URI"])
    else:
        pytest.skip("requires TEST_POSTGRES_URI")
    async with opened as saver:
        await saver.setup()
        thread_id = f"sender-{uuid6()}"
        accessor = CheckpointStateAccessor.bind(build_state_mutation_graph("test", mode), saver, mode=mode)

        async def build(_request, *, thread_id, checkpoint_id=None, **_kwargs):
            return accessor, {"configurable": {"thread_id": thread_id, **({"checkpoint_id": checkpoint_id} if checkpoint_id else {})}}

        monkeypatch.setattr("app.gateway.services.build_thread_checkpoint_state_accessor", build)
        config = {"configurable": {"thread_id": thread_id}}
        await accessor.aupdate({**config, "metadata": {CHECKPOINT_AGENT_NAME_METADATA_KEY: "clerk"}}, {"messages": [stored_message("theirs", "stranger", "theirs"), stored_message("old", None, "old")]}, as_node="test")
        yield SimpleNamespace(saver=saver, accessor=accessor, config=config, thread_id=thread_id, mode=mode)


@pytest.mark.asyncio
async def test_the_stored_sender_is_read_from_a_real_store(kinds, real_state):
    sent = await kinds.send(given("theirs", "theirs"), given("old", "old"), human("and tomorrow?"), thread_id=real_state.thread_id)
    assert [kind_of(message) for message in sent] == ["stranger", None, "person"]
    state = await real_state.accessor.aget(real_state.config)
    merged = add_messages(state.values["messages"], sent)
    assert [kind_of(message) for message in merged] == ["stranger", None, "person"]


@pytest.mark.asyncio
async def test_a_state_write_reads_a_real_store_once(real_state):
    app, _store, _saver = _build_thread_app()
    app.state.checkpointer, app.state.checkpoint_channel_mode = real_state.saver, real_state.mode
    written = [{"id": "theirs", "type": "human", "content": "theirs"}, {"id": "old", "type": "human", "content": "new words"}]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/api/threads", json={"thread_id": real_state.thread_id})).status_code == 200
        answer = await client.post(f"/api/threads/{real_state.thread_id}/state", json={"values": {"messages": written}})
    assert answer.status_code == 200, answer.text
    state = await real_state.accessor.aget(real_state.config)
    assert [kind_of(message) for message in state.values["messages"]] == ["stranger", "unknown"]
    assert state.metadata[CHECKPOINT_AGENT_NAME_METADATA_KEY] == "clerk"


# -- a synth's conversation ---------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("replay", [False, True], ids=["plain", "replay"])
@pytest.mark.parametrize("stored", ["stranger", "host", None])
async def test_a_synths_conversation_keeps_who_sent_a_message_too(case, stored, replay):  # noqa: F811
    chat = await case.conversation(BOB)
    root = await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [], step=1)
    after, messages = await turn(case, chat, BOB, 1, parent=root)
    asked = stored_message("human-1", stored, "question 1", **stamp(BOB))
    await _write_checkpoint(case.app.state.checkpointer, chat, str(uuid6()), [asked, messages[1]], step=4, parent_config=after)
    if replay:
        async with case.client(BOB) as client:
            prepared = (await client.post(f"/api/threads/{chat}/runs/regenerate/prepare", json={"message_id": "answer-1"})).json()
        body = {key: prepared[key] for key in ("input", "checkpoint", "metadata")}
    else:
        body = {"input": {"messages": [{"type": "human", "id": "human-1", "content": "question 1"}, {"type": "human", "content": "and tomorrow?"}]}}
    assert (answer := await send(case, BOB, chat, body)).status_code == 200, answer.text
    [given_input] = case.inputs
    assert [kind_of(message) for message in given_input["messages"]] == [stored] + ([] if replay else ["person"])


# -- a message written back keeps everything that stays with it ---------------

ANSWER = without_thinking(AIMessage(id="a", content="Nothing", additional_kwargs={"reasoning_content": "wombat"}), shown=True)
# As a client reads it, and sends it back.
ANSWER_BACK = {"type": "ai", "id": "a", "content": "Nothing", "additional_kwargs": {"reasoning_content": "wombat"}}


def assert_both_kept(messages):
    asked, answered = messages[:2]
    assert kind_of(asked) == "stranger"
    marks = answered.additional_kwargs
    assert (marks.get(THINKING_GONE_KEY), marks.get(SHOWN_THINKING_KEY), "reasoning_content" in marks) == (True, "wombat", False)


@pytest.mark.asyncio
async def test_a_run_input_that_writes_back_keeps_sender_and_removed_thinking(kinds):
    async with kinds.gateway.history(stored_message("q", "stranger"), ANSWER) as read:
        sent = await kinds.send(given("q"), ANSWER_BACK, human("and tomorrow?"))
    assert_both_kept(sent)
    assert read.await_count == 1


def test_a_state_write_that_writes_back_keeps_sender_and_removed_thinking(gateway, monkeypatch):  # noqa: F811
    app, _store, saver = _build_thread_app()
    reads = []
    read = CheckpointStateAccessor.aget

    async def counted(accessor, config):
        reads.append(None)
        return await read(accessor, config)

    monkeypatch.setattr(CheckpointStateAccessor, "aget", counted)
    with TestClient(app) as client:
        assert client.post("/api/threads", json={"thread_id": "desk"}).status_code == 200
        asyncio.run(_seed(saver, [stored_message("q", "stranger"), ANSWER]))
        written = client.post("/api/threads/desk/state", json={"values": {"messages": [{"type": "human", "id": "q", "content": "x"}, ANSWER_BACK]}})
        assert written.status_code == 200, written.text
    assert_both_kept(_state(saver, "desk"))
    assert len(reads) == 2  # one before the write and one of what it left

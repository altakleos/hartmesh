"""Each message of a run's input is marked as coming from a person, the host or a stranger, and only the host marks it."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import empty_checkpoint, uuid6
from langgraph.types import Command
from starlette.testclient import TestClient
from test_message_times import Gateway, gateway, human, openai_payload, test_no_provider_is_sent_the_time, working_run  # noqa: F401
from test_threads_router import _build_thread_app, _write_checkpoint

from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_INTERNAL, AUTH_SOURCE_PAT, AUTH_SOURCE_SESSION
from app.gateway.internal_auth import INTERNAL_OWNER_USER_ID_HEADER_NAME, INTERNAL_SYSTEM_ROLE
from app.gateway.message_times import without_admission_stamps
from app.gateway.routers import thread_runs
from app.gateway.run_models import RunCreateRequest
from app.gateway.sender_kinds import sender_kind
from app.gateway.services import start_run
from deerflow.runtime.run_origin import DEERFLOW_ORIGIN_KEY, make_origin
from deerflow.runtime.runs.input_control import RunInputControl
from deerflow.utils.messages import SENDER_KIND_KEY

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

        run_input = None if command is not None or not messages else {"messages": list(messages)}
        with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", side_effect=run_agent):
            record = await start_run(RunCreateRequest(input=run_input, command=command, **body), thread_id, request or self.gateway.request(), idempotency_key=key)
            if record.task is not None:
                await record.task
        self.record = record
        graph_input = self.inputs[-1]
        return graph_input["messages"] if isinstance(graph_input, dict) else []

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
@pytest.mark.parametrize(("stored", "expected"), [("person", "person"), ("host", "host"), ("stranger", "stranger"), ("unknown", "unknown"), (None, "unknown"), ("robot", "unknown")])
async def test_another_answer_keeps_who_sent_the_message(kinds, stored, expected):
    source = HumanMessage(id="q", content="What is on today?", additional_kwargs={SENDER_KIND_KEY: stored} if stored else {})
    async with kinds.gateway.history(source, AIMessage(id="answer", content="Nothing")):
        [message] = await kinds.send({**human(), "id": "q"}, metadata={"regenerate_from_message_id": "answer"})
    assert kind_of(message) == expected == kinds.context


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
@pytest.mark.parametrize(("stored", "expected"), [("stranger", "stranger"), ("host", "host"), (None, "unknown")])
async def test_a_message_sent_again_keeps_who_sent_it(kinds, stored, expected):
    kwargs = {SENDER_KIND_KEY: stored} if stored else {}
    source = HumanMessage(id="q", content="x", additional_kwargs=kwargs)
    notice = AIMessage(id="refusal", content="Not answered", additional_kwargs={"error_reason": "rejected_request", "error_type": "model_failure"})
    async with kinds.gateway.history(source, notice):
        [message] = await kinds.send(human("x", resend_of="refusal"))
    assert kind_of(message) == expected == kinds.context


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
                    ]
                }
            },
        )
        assert written.status_code == 200, written.text
    kinds_by_id = {message.id: kind_of(message) for message in _state(saver, "desk")}
    assert kinds_by_id == {"mine": "person", "theirs": "stranger", "rewritten": "unknown", "old": None, "changed": "unknown", "added": "unknown"}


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

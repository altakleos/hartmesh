"""Each human message of a run says when the Gateway accepted it, and only the Gateway can say so."""

import asyncio
import inspect
import json
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.base import uuid6
from starlette.testclient import TestClient
from support.run_config import run_model
from test_threads_router import _build_thread_app, _write_checkpoint

from app.channels.message_bus import InboundMessage, MessageBus
from app.gateway import message_times
from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL, AUTH_SOURCE_PAT, AUTH_SOURCE_SESSION
from app.gateway.internal_auth import ACCEPTED_AT_HEADER_NAME
from app.gateway.routers import thread_runs
from app.gateway.run_models import RunCreateRequest
from app.gateway.services import start_run
from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config
from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore
from deerflow.runtime import RunManager
from deerflow.runtime.events.store.memory import MemoryRunEventStore
from deerflow.runtime.runs.input_control import RunInputControl
from deerflow.runtime.runs.inputs import RunInputs
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.utils.messages import ACCEPTED_AT_KEY

FORGED = "2001-02-03T04:05:06.000007+00:00"
EARLIER = "2026-03-04T05:06:07.000008+00:00"


def human(text="What is on today?", **kwargs):
    return {"type": "human", "content": text, "additional_kwargs": kwargs}


def time_of(message):
    return message.additional_kwargs[ACCEPTED_AT_KEY]


class Gateway:
    """The real admission of a run, with a stand-in for the work itself."""

    def __init__(self):
        from langgraph.checkpoint.memory import InMemorySaver
        from langgraph.store.memory import InMemoryStore

        store = InMemoryStore()
        self.runs, self.saver, self.inputs, self.started = MemoryRunStore(), InMemorySaver(), [], datetime.now(UTC)
        self.manager = RunManager(store=self.runs)
        self.app = SimpleNamespace(
            state=SimpleNamespace(
                stream_bridge=SimpleNamespace(),
                run_manager=self.manager,
                checkpointer=self.saver,
                store=store,
                run_event_store=MemoryRunEventStore(),
                run_events_config=None,
                thread_store=MemoryThreadMetaStore(store),
            )
        )

    def request(self, *, source=AUTH_SOURCE_SESSION, headers=None, **state):
        return SimpleNamespace(headers=dict(headers or {}), state=SimpleNamespace(auth_source=source, **state), app=self.app)

    async def start(self, messages, *, request=None, key=None, **body):
        async def run_agent(*_args, graph_input, **_options):
            self.inputs.append(graph_input)

        with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", side_effect=run_agent):
            record = await start_run(RunCreateRequest(input={"messages": messages}, **body), "desk", request or self.request(), idempotency_key=key)
            if record.task is not None:
                await record.task
        return record

    async def send(self, *messages, **options):
        await self.start(list(messages), **options)
        return self.inputs[-1]["messages"]

    def is_now(self, value):
        return self.started <= datetime.fromisoformat(value) <= datetime.now(UTC)

    @asynccontextmanager
    async def history(self, *messages):
        """What the conversation holds, and that a run reads it once."""
        state = SimpleNamespace(values={"messages": list(messages)}, config={"configurable": {"thread_id": "desk", "checkpoint_id": "head"}}, parent_config=None)
        accessor = SimpleNamespace(aget=AsyncMock(return_value=state))
        build = AsyncMock(return_value=(accessor, {}))
        with patch("app.gateway.services.build_thread_checkpoint_state_accessor", build), patch.object(thread_runs, "build_thread_checkpoint_state_accessor", build):
            yield accessor.aget


@pytest.fixture
def gateway(monkeypatch):
    set_app_config(AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "models": [run_model()]}))
    # The route's own permission check is not the subject here.
    monkeypatch.setattr(thread_runs, "prepare_resend", inspect.unwrap(thread_runs.prepare_resend))
    monkeypatch.setattr(thread_runs, "require_own_turn", AsyncMock())
    yield Gateway()
    reset_app_config()


# -- a new message ------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_message_carries_the_time_of_its_acceptance_in_utc_with_microseconds(gateway):
    record = await gateway.start([human()])
    [message] = gateway.inputs[-1]["messages"]
    value = time_of(message)
    assert gateway.is_now(value)
    assert value == datetime.fromisoformat(value).astimezone(UTC).isoformat(timespec="microseconds")
    # The run's own record says the same.
    [recorded] = record.kwargs["input"]["messages"]
    assert recorded["additional_kwargs"][ACCEPTED_AT_KEY] == value


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [AUTH_SOURCE_SESSION, AUTH_SOURCE_PAT, AUTH_SOURCE_INTERNAL])
@pytest.mark.parametrize("forged", [FORGED, None, 7])
async def test_no_caller_of_any_kind_brings_a_time(gateway, source, forged):
    messages = await gateway.send(
        human(**{ACCEPTED_AT_KEY: forged, "note": "kept"}),
        human("context", **{ACCEPTED_AT_KEY: forged, "hide_from_ui": True}),
        {"type": "ai", "content": "from an uploaded history", "additional_kwargs": {ACCEPTED_AT_KEY: forged}},
        request=gateway.request(source=source),
    )
    shown, hidden, answer = messages
    assert gateway.is_now(time_of(shown)) and shown.additional_kwargs["note"] == "kept"
    assert time_of(hidden) == time_of(shown)
    assert ACCEPTED_AT_KEY not in answer.additional_kwargs


@pytest.mark.parametrize("forged", [FORGED, None])
def test_a_state_update_brings_no_time(gateway, forged):
    app, _store, saver = _build_thread_app()
    with TestClient(app) as client:
        assert client.post("/api/threads", json={"thread_id": "desk"}).status_code == 200
        written = client.post("/api/threads/desk/state", json={"values": {"messages": [human(**{ACCEPTED_AT_KEY: forged, "note": "kept"})]}})
        assert written.status_code == 200, written.text
    stored = asyncio.run(saver.aget_tuple({"configurable": {"thread_id": "desk", "checkpoint_ns": ""}}))
    [message] = stored.checkpoint["channel_values"]["messages"]
    assert message.additional_kwargs["note"] == "kept"
    assert ACCEPTED_AT_KEY not in message.additional_kwargs


def test_a_branch_keeps_the_times_and_a_message_without_one_stays_without(gateway):
    app, _store, saver = _build_thread_app()
    app.include_router(thread_runs.router)
    app.state.run_manager.list_by_thread = AsyncMock(return_value=[])
    messages = [
        HumanMessage(id="old", content="Before"),
        AIMessage(id="a", content="Yes"),
        HumanMessage(id="new", content="After", additional_kwargs={ACCEPTED_AT_KEY: EARLIER}),
        AIMessage(id="b", content="Yes"),
    ]

    async def seed(parent):
        for step, count in enumerate((2, 4), start=1):
            parent = await _write_checkpoint(saver, "desk", str(uuid6()), messages[:count], step=step, parent_config=parent)

    with TestClient(app) as client:
        assert client.post("/api/threads", json={"thread_id": "desk"}).status_code == 200
        asyncio.run(seed(asyncio.run(saver.aget_tuple({"configurable": {"thread_id": "desk", "checkpoint_ns": ""}})).config))
        branch = client.post("/api/threads/desk/branches", json={"message_id": "b", "message_ids": ["b"]})
        assert branch.status_code == 200, branch.text
    copy = asyncio.run(saver.aget_tuple({"configurable": {"thread_id": branch.json()["thread_id"], "checkpoint_ns": ""}}))
    old, _, new, _ = copy.checkpoint["channel_values"]["messages"]
    assert ACCEPTED_AT_KEY not in old.additional_kwargs and time_of(new) == EARLIER


# -- the same message again ---------------------------------------------------

UNKNOWN = [{}, {ACCEPTED_AT_KEY: None}, {ACCEPTED_AT_KEY: "yesterday"}, {ACCEPTED_AT_KEY: "2026-03-04T05:06:07"}, {ACCEPTED_AT_KEY: 7}]


@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "expected"), [({ACCEPTED_AT_KEY: EARLIER}, EARLIER), *((value, None) for value in UNKNOWN)])
# The first message of a conversation is stored under another id once its reminder takes its own.
@pytest.mark.parametrize("stored_id", ["question", "question__user"])
async def test_another_answer_keeps_the_time_of_the_message_from_the_one_read_there_is(gateway, stored, expected, stored_id):
    source = HumanMessage(id=stored_id, content="What is on today?", additional_kwargs=stored)
    async with gateway.history(source, AIMessage(id="answer", content="Nothing"), HumanMessage(id="later", content="x", additional_kwargs={ACCEPTED_AT_KEY: FORGED})) as read:
        [message] = await gateway.send({**human(**{ACCEPTED_AT_KEY: FORGED}), "id": stored_id}, metadata={"regenerate_from_message_id": "answer"})
    assert time_of(message) == expected
    assert read.await_count == 1


@pytest.mark.asyncio
async def test_another_answer_to_a_hidden_message_keeps_the_time_on_all_of_them(gateway):
    async with gateway.history(HumanMessage(id="q", content="x"), AIMessage(id="answer", content="y")):
        messages = await gateway.send(human("context", hide_from_ui=True), human(), metadata={"regenerate_from_message_id": "answer"})
    assert [time_of(message) for message in messages] == [None, None]


@pytest.mark.asyncio
async def test_an_edited_message_is_new(gateway):
    async with gateway.history(HumanMessage(id="q", content="x", additional_kwargs={ACCEPTED_AT_KEY: EARLIER}), AIMessage(id="answer", content="y")) as read:
        [message] = await gateway.send(human("Another day?"), metadata={"regenerate_from_message_id": "answer", "replay_kind": "edit"})
    assert gateway.is_now(time_of(message))
    assert read.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("stored", "expected"), [({ACCEPTED_AT_KEY: EARLIER}, EARLIER), *((value, None) for value in UNKNOWN)])
async def test_a_message_sent_again_keeps_the_time_of_the_first_try_from_the_one_read_there_is(gateway, stored, expected):
    notice = AIMessage(id="notice", content="unavailable", additional_kwargs={"error_type": "model_failure", "deerflow_error_fallback": True})
    async with gateway.history(HumanMessage(id="question__user", content="What is on today?", additional_kwargs=stored), notice) as read:
        [message] = await gateway.send(human(resend_of="notice", knowledge_scope=None, **{ACCEPTED_AT_KEY: FORGED}))
        assert time_of(message) == expected
        assert read.await_count == 1
        # What the page asks for before it sends again does not show the time.
        answer = await thread_runs.prepare_resend("desk", thread_runs.ResendRequest(message_id="notice"), gateway.request())
    assert ACCEPTED_AT_KEY not in answer.model_dump_json()
    assert ACCEPTED_AT_KEY not in json.dumps(thread_runs.ResendInput.model_json_schema())


@pytest.mark.asyncio
async def test_an_answer_to_a_question_is_a_new_message(gateway):
    reply = {"version": 1, "kind": "human_input_response", "source": "ask_clarification", "request_id": "q", "response_kind": "text", "value": "Today"}
    async with gateway.history(HumanMessage(id="q", content="x", additional_kwargs={ACCEPTED_AT_KEY: EARLIER}), AIMessage(id="answer", content="Which day?")):
        [message] = await gateway.send(human("Today", human_input_response=reply))
    assert gateway.is_now(time_of(message))


# -- a retry ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("given", [{}, {"id": "mine"}])
async def test_a_retry_of_a_request_is_the_same_run(gateway, given):
    first = await gateway.start([{**human(), **given}], key="press")
    again = await gateway.start([{**human(), **given}], key="press")
    assert again.run_id == first.run_id and again.idempotency_reused
    assert len(gateway.inputs) == 1
    assert again.kwargs["input"] == first.kwargs["input"]


@pytest.mark.asyncio
@pytest.mark.parametrize("before_times", [False, True])
async def test_a_retry_matches_the_message_that_was_recorded_whatever_its_time(gateway, before_times):
    """A record that holds no digest of the request is compared by its messages."""
    # Admission gave the message its id, so the record equals neither form of the request.
    first = await gateway.start([human()], key="press")
    first.kwargs.pop("knowledge_default_request_hash", None)
    if before_times:
        first.kwargs["input"]["messages"][0]["additional_kwargs"].pop(ACCEPTED_AT_KEY)
    again = await gateway.start([human()], key="press")
    assert again.run_id == first.run_id
    with pytest.raises(HTTPException) as refused:
        await gateway.start([human("Something else")], key="press")
    assert refused.value.status_code == 409


# -- a message that joins a run, or waits for one -----------------------------


async def working_run():
    store = MemoryRunStore()
    await store.put("working", thread_id="desk", user_id="bob", status="running", owner_worker_id="worker")
    inputs = RunInputs(store, "working", "bob", "worker")
    await inputs.reopen()
    return store, inputs


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["user", "extension"])
async def test_a_message_that_joins_a_run_was_accepted_when_it_was_sent(source):
    _store, inputs = await working_run()
    entry = await inputs.submit("s", "Tomorrow too", "steer", source=source)
    await asyncio.sleep(0.002)
    [message] = (await RunInputControl(inputs, agent_runs=None, thread_id="desk", checkpointer=None).deliver({"messages": []}))["messages"]
    assert time_of(message) == entry["created_at"]


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["user", "extension"])
async def test_a_queued_message_was_accepted_when_it_was_queued(gateway, monkeypatch, source):
    from app.gateway import run_inputs

    store, inputs = await working_run()
    entry = await inputs.submit("q", "And tomorrow?", "queue", source=source)
    await store.update_status("working", "success")
    request = SimpleNamespace(state=SimpleNamespace(), headers={}, app=SimpleNamespace(state=SimpleNamespace(run_store=store)))
    started = AsyncMock(return_value=SimpleNamespace(run_id="next", status="pending", assistant_id=None, stop_reason=None))
    monkeypatch.setattr(run_inputs, "_store", lambda _request: store)
    monkeypatch.setattr(run_inputs, "get_current_user", AsyncMock(return_value="bob"))
    monkeypatch.setattr("app.gateway.routers.thread_runs.create_run", started)
    monkeypatch.setattr("app.gateway.services.resolve_thread_assistant_id", AsyncMock(return_value=None))
    await run_inputs.dispatch_one_input("desk", "working", entry["id"], request, host_delivery=True)
    body = started.await_args.args[1]
    [message] = await gateway.send(*body.input["messages"], request=gateway.request(source=AUTH_SOURCE_INTERNAL, queued_accepted_at=request.state.queued_accepted_at))
    assert time_of(message) == entry["created_at"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [None, "", "2026-03-04T05:06:07"])
async def test_a_queued_message_whose_time_is_not_known_says_so(gateway, stored):
    # Not even the time that a chat app names counts for it.
    [message] = await gateway.send(human(), request=gateway.request(source=AUTH_SOURCE_INTERNAL, headers=message_times.accepted_at_headers(1.0), queued_accepted_at=stored))
    assert time_of(message) is None


# -- chat apps ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_chat_apps_message_was_accepted_when_its_connection_took_it_in(gateway):
    taken_in = datetime(2026, 5, 6, 7, 8, 9, 123456, tzinfo=UTC)
    headers = message_times.accepted_at_headers(taken_in.timestamp())
    [message] = await gateway.send(human(), request=gateway.request(source=AUTH_SOURCE_INTERNAL, headers=headers))
    assert time_of(message) == taken_in.isoformat(timespec="microseconds")


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [AUTH_SOURCE_SESSION, AUTH_SOURCE_PAT, None])
async def test_nobody_else_names_a_time_that_way(gateway, source):
    [message] = await gateway.send(human(), request=gateway.request(source=source, headers={ACCEPTED_AT_HEADER_NAME: FORGED}))
    assert gateway.is_now(time_of(message))


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["soon", "2026-03-04T05:06:07", "tomorrow"])
async def test_a_time_that_cannot_be_read_or_is_still_to_come_is_not_used(gateway, value):
    if value == "tomorrow":
        value = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    [message] = await gateway.send(human(), request=gateway.request(source=AUTH_SOURCE_INTERNAL, headers={ACCEPTED_AT_HEADER_NAME: value}))
    assert gateway.is_now(time_of(message))


def inbound(text="hello", **kwargs):
    return InboundMessage(channel_name="github", chat_id="team/project", user_id="ann", text=text, **kwargs)


def named_time(kwargs):
    return datetime.fromisoformat(kwargs["headers"][ACCEPTED_AT_HEADER_NAME]).timestamp()


@pytest.mark.asyncio
async def test_comments_that_waited_for_a_reply_are_as_old_as_the_first_of_them(tmp_path):
    from app.channels.manager import ChannelManager
    from app.channels.store import JsonChannelStore

    manager = ChannelManager(bus=MessageBus(), store=JsonChannelStore(path=tmp_path / "store.json"))
    # The connection can hand them over in another order.
    for number, taken_in in enumerate((2000.5, 1000.25, 3000.0)):
        manager._buffer_followup("desk", inbound(f"comment {number}", created_at=taken_in, metadata={"github": {"delivery_id": str(number)}}))
    client = MagicMock()
    client.runs.create = AsyncMock(return_value={"run_id": "next", "status": "pending"})
    await manager._drain_followups_for_thread(client, "desk", inbound("carrier", created_at=500.0))
    assert named_time(client.runs.create.await_args.kwargs) == 1000.25


@pytest.mark.asyncio
@pytest.mark.parametrize("channel, call", [("feishu", "stream"), ("wechat", "wait")])
async def test_a_chat_apps_message_hands_its_arrival_on_with_the_run(tmp_path, channel, call):
    from test_channels import _make_async_iterator, _make_mock_langgraph_client, _ok_stream_events, _wait_for

    from app.channels.manager import ChannelManager
    from app.channels.store import JsonChannelStore

    bus = MessageBus()
    manager = ChannelManager(bus=bus, store=JsonChannelStore(path=tmp_path / "store.json"))
    manager._client = _make_mock_langgraph_client()
    manager._client.runs.stream = MagicMock(side_effect=lambda *_args, **_kwargs: _make_async_iterator(_ok_stream_events()))
    start = getattr(manager._client.runs, call)
    await manager.start()
    try:
        await bus.publish_inbound(InboundMessage(channel_name=channel, chat_id="chat", user_id="ann", text="hello", created_at=1000.25))
        await _wait_for(lambda: start.called)
    finally:
        await manager.stop()
    assert named_time(start.call_args.kwargs) == 1000.25


@pytest.mark.parametrize("key", [None, "delivery"])
def test_a_run_for_a_chat_apps_message_names_the_time(key):
    from app.channels.manager import _run_request_headers

    headers = _run_request_headers(inbound(created_at=1000.25), key)
    assert named_time({"headers": headers}) == 1000.25


def test_a_message_is_as_old_as_its_place_in_the_queue_when_its_connection_looks_something_up_first():
    async def go():
        bus = MessageBus()
        placeholder = inbound(created_at=time.time() - 60)
        reservation = bus.reserve_inbound(placeholder)
        routed = inbound("hello, found its conversation")
        reservation.commit(routed)
        assert bus.get_inbound_nowait().created_at == placeholder.created_at
        # The place is taken only once a batch is complete, and the batch is older.
        bus.reserve_inbound(inbound("placeholder")).commit(inbound("batch", created_at=5.0))
        assert bus.get_inbound_nowait().created_at == 5.0

    asyncio.run(go())


def test_a_bots_run_names_the_time_beside_its_key_and_never_instead_of_it():
    from app.channels.execution import ChannelExecutionProtocolError
    from app.channels.execution_client import ChannelExecutionFacade
    from app.telegram_bots.gateway_client import _extra_headers

    facade = SimpleNamespace(scope=SimpleNamespace(publication_id="a" * 32))
    both = {"Idempotency-Key": "a" * 32, **message_times.accepted_at_headers(1000.25)}
    assert ChannelExecutionFacade._headers(facade, both, creating=True) == both
    assert _extra_headers(both) == {name.lower(): value for name, value in both.items()}
    for refused in (message_times.accepted_at_headers(1000.25), {**both, "Idempotency-Key": "b" * 32}, {**both, "X-Other": "1"}):
        with pytest.raises(ChannelExecutionProtocolError):
            ChannelExecutionFacade._headers(facade, refused, creating=True)
    # A read starts nothing, so it has no time to name.
    with pytest.raises(ChannelExecutionProtocolError):
        ChannelExecutionFacade._headers(facade, message_times.accepted_at_headers(1000.25), creating=False)
    for value in ("", "x" * 65, "2026-03-04 05:06:07"):
        with pytest.raises(ChannelExecutionProtocolError):
            _extra_headers({ACCEPTED_AT_HEADER_NAME: value})


# -- the model ----------------------------------------------------------------


def openai_payload(name, **options):
    def build(messages):
        import importlib

        module, _, cls = name.rpartition(":")
        return getattr(importlib.import_module(f"deerflow.models.{module}"), cls)(model="m", api_key="k", **options)._get_request_payload(messages)

    return build


def codex_payload(messages):
    from deerflow.models.credential_loader import CodexCliCredential
    from deerflow.models.openai_codex_provider import CodexChatModel

    with patch("deerflow.models.openai_codex_provider.load_codex_cli_credential", return_value=CodexCliCredential(access_token="t", account_id="a")):
        return CodexChatModel(model="m")._prepare_request(messages, None, None)


def gemini_payload(messages):
    from deerflow.models.gemini import FilteredGemini

    return FilteredGemini(model="gemini-2.5-flash", google_api_key="k")._prepare_request(messages)


@pytest.mark.parametrize(
    "payload",
    [
        openai_payload("openai_response:GuardedChatOpenAI"),
        openai_payload("openai_response:GuardedChatOpenAI", use_responses_api=True),
        openai_payload("patched_openai:PatchedChatOpenAI"),
        openai_payload("patched_deepseek:PatchedChatDeepSeek"),
        openai_payload("patched_mimo:PatchedChatMiMo"),
        openai_payload("patched_minimax:PatchedChatMiniMax"),
        openai_payload("patched_stepfun:PatchedChatStepFun"),
        openai_payload("vllm_provider:VllmChatModel"),
        openai_payload("mindie_provider:MindIEChatModel"),
        openai_payload("anthropic:FilteredChatAnthropic"),
        openai_payload("claude_provider:ClaudeChatModel"),
        codex_payload,
        gemini_payload,
    ],
    ids=["openai", "responses", "patched-openai", "deepseek", "mimo", "minimax", "stepfun", "vllm", "mindie", "anthropic", "claude", "codex", "gemini"],
)
def test_no_provider_is_sent_the_time(payload):
    asked = [
        SystemMessage(content="Be brief."),
        HumanMessage(id="question__user", content="What is on today?", additional_kwargs={ACCEPTED_AT_KEY: EARLIER}),
        AIMessage(content="Nothing"),
        HumanMessage(id="b", content=[{"type": "text", "text": "And tomorrow?"}], additional_kwargs={ACCEPTED_AT_KEY: None}),
    ]
    sent = str(payload(asked))
    assert "What is on today?" in sent and "And tomorrow?" in sent
    assert ACCEPTED_AT_KEY not in sent and EARLIER not in sent


def test_a_summary_and_a_memory_update_are_not_told_the_time():
    from deerflow.agents.memory.backends.deermem.deermem.core.prompt import format_conversation_for_update
    from deerflow.agents.middlewares.summarization_middleware import DeerFlowSummarizationMiddleware

    asked = [HumanMessage(content="What is on today?", additional_kwargs={ACCEPTED_AT_KEY: EARLIER}), AIMessage(content="Nothing")]
    summary = DeerFlowSummarizationMiddleware._summary_source_text(SimpleNamespace(_app_config=None), asked)
    for sent in (summary, format_conversation_for_update(asked)):
        assert "What is on today?" in sent
        assert ACCEPTED_AT_KEY not in sent and EARLIER not in sent


def test_a_downloaded_conversation_does_not_show_the_time():
    from app.gateway.transcript import transcript_json, transcript_markdown

    message = HumanMessage(id="q", content="What is on today?", additional_kwargs={ACCEPTED_AT_KEY: EARLIER}).model_dump()
    options = {"title": "Today", "created_at": None, "messages": [message], "exported_at": datetime.now(UTC)}
    for text in (transcript_markdown(**options), transcript_json(thread_id="desk", **options)):
        assert "What is on today?" in text
        assert ACCEPTED_AT_KEY not in text and EARLIER not in text

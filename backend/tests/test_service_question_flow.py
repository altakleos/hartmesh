"""A service's question in a run: the card, the answer's replay, and the runs nobody watches.

A real agent graph with the run's tool middlewares, a remote MCP tool on a
loopback stub that asks first (``AskingService``) and the questions store on
SQLite. The Gateway's admission is stood in for by ``claim_in_admission``,
which is what it runs inside the run insert's transaction.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support.asking_service import FOUR, MARKER, TWO, AskingService
from support.mcp_endpoint_stubs import EndpointStub
from support.service_installation import service_installation  # noqa: F401 - fixture

from deerflow.agents.middlewares.service_question_middleware import ASKER_KEY, CARD_ID_PREFIX, VENDOR_KEY, ServiceQuestionMiddleware
from deerflow.agents.middlewares.tool_error_handling_middleware import ToolErrorHandlingMiddleware
from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.config.ui_config import UiConfig
from deerflow.mcp import service_questions as words
from deerflow.mcp import wire
from deerflow.mcp.service_answers import ServiceBlocked
from deerflow.mcp.tools import get_mcp_tools_by_server
from deerflow.persistence import engine as persistence_engine
from deerflow.persistence import models  # noqa: F401 - what the tables below refer to
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_questions import ServiceQuestionClaim, ServiceQuestionRepository, claim_in_admission
from deerflow.persistence.service_questions.model import ServiceQuestionRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

THREAD, PERSON = "chat", "ana"
SEEN: list[list] = []


class Scripted(FakeMessagesListChatModel):
    """Answers from a list, and keeps what it was given."""

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        SEEN.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


@pytest.fixture(autouse=True)
def product(monkeypatch):
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: SimpleNamespace(ui=UiConfig(product_name="Example Desk")))
    SEEN.clear()


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'questions.db'}")
    async with engine.begin() as connection:
        for row in (ServiceQuestionRow, ThreadMetaRow, RunRow, AgentInstanceRow, ServiceConnectionRow):
            await connection.run_sync(row.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        session.add(ThreadMetaRow(thread_id=THREAD, incarnation="incarnation-1"))
    monkeypatch.setattr(persistence_engine, "_session_factory", sessions)
    yield SimpleNamespace(sessions=sessions, questions=ServiceQuestionRepository(sessions))
    await engine.dispose()


@pytest.fixture
def service():
    with EndpointStub() as stub:
        yield stub


async def _tool(stub, name="records"):
    config = ExtensionsConfig(mcpServers={name: {"type": "http", "url": stub.url("/mcp")}})
    grouped = await get_mcp_tools_by_server(config, server_names={name}, raise_on_error=True)
    return grouped[name].tools[0]


def _call(tool, call_id="call-1", args=None):
    return AIMessage(content="", tool_calls=[{"name": tool.name, "args": args or {"text": "send it"}, "id": call_id, "type": "tool_call"}])


class Conversation:
    def __init__(self, tools, script, *, asker=True):
        self.graph = create_agent(Scripted(responses=script), tools=tools, middleware=[ToolErrorHandlingMiddleware(), ServiceQuestionMiddleware()], checkpointer=InMemorySaver(), context_schema=dict)
        self.asker = asker
        self.contexts: list[dict] = []

    def rebuild(self, tools, script):
        """The same conversation in a later run whose tools changed."""
        self.graph = create_agent(Scripted(responses=script), tools=tools, middleware=[ToolErrorHandlingMiddleware(), ServiceQuestionMiddleware()], checkpointer=self.graph.checkpointer, context_schema=dict)

    async def turn(self, message, run_id, **context):
        stamped = {ASKER_KEY: {"user_id": PERSON, "origin": "web"}} if self.asker else {}
        self.contexts.append({"thread_id": THREAD, "run_id": run_id, "user_id": PERSON, **stamped, **context})
        await self.graph.ainvoke({"messages": [message]}, config={"configurable": {"thread_id": THREAD}}, context=self.contexts[-1])
        return (await self.graph.aget_state({"configurable": {"thread_id": THREAD}})).values["messages"]


def _answer_message(request_id):
    response = {"version": 1, "kind": "human_input_response", "source": "service_question", "request_id": request_id, "response_kind": "option", "option_id": "answer", "value": "answer"}
    return HumanMessage(content=words.ANSWER_TEXT, additional_kwargs={"hide_from_ui": True, "human_input_response": response})


async def _answer(store, request_id, value, run_id, kind="once"):
    async with store.sessions.begin() as session:
        await session.execute(update(RunRow).where(RunRow.thread_id == THREAD).values(status="success"))
        session.add(RunRow(run_id=run_id, thread_id=THREAD, status="running"))
        await claim_in_admission(session, ServiceQuestionClaim(request_id, THREAD, PERSON, value, value.title(), kind), run_id)


def _card(messages):
    card = messages[-1]
    assert isinstance(card, ToolMessage) and card.id.startswith(CARD_ID_PREFIX)
    return card, card.artifact["human_input"]["request_id"]


def _text(messages):
    return json.dumps([message.model_dump() for message in messages], default=str)


@pytest.mark.asyncio
async def test_a_question_becomes_a_card_with_ids_only_and_the_run_ends(store, service):
    service.tool_answers["echo"] = AskingService(FOUR)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="never")])
    messages = await chat.turn(HumanMessage("Send the reply."), "run-1")

    assert len(SEEN) == 1, "the model is not called after the card"
    card, request_id = _card(messages)
    assert card.content == words.ASKED.replace("{vendor}", "records")
    assert set(card.artifact) == {"human_input"} and card.artifact["human_input"]["source"] == "service_question"
    assert MARKER not in _text(messages) and "opaque-state" not in _text(messages) and "Just this time" not in _text(messages)
    row = await store.questions.get(request_id)
    assert (row["state"], row["requester_id"], row["incarnation"], row["round"]) == ("open", PERSON, "incarnation-1", 1)
    assert MARKER in row["form"]["message"] and row["request_state"] == "opaque-state-1"


@pytest.mark.asyncio
async def test_the_answer_replays_the_stored_call_once_and_the_model_reads_its_result(store, service):
    service.tool_answers["echo"] = asking = AskingService(FOUR)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool, args={"text": "stored"}), AIMessage(content="Sent."), AIMessage(content="Nothing else.")])
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))

    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-2")
    messages = await chat.turn(_answer_message(request_id), "run-2")

    [replay] = asking.replays
    assert asking.mismatches == [] and replay["arguments"] == {"text": "stored"} and replay["requestState"] == "opaque-state-1"
    assert replay["inputResponses"] == {"approval": {"action": "accept", "content": {"decision": "ALLOW_THIS_TIME"}}}
    result = messages[-2]
    assert isinstance(result, ToolMessage) and "done:ALLOW_THIS_TIME" in result.text and result.artifact["service_question_outcome"] == {"request_id": request_id}
    assert messages[-1].content == "Sent."
    seen = _text(SEEN[-1])
    assert "done:ALLOW_THIS_TIME" in seen and MARKER not in seen and "opaque-state" not in seen
    row = await store.questions.get(request_id)
    assert (row["state"], row["choice"], row["form"], row["request_state"]) == ("answered", "ALLOW_THIS_TIME", None, None)

    await chat.turn(HumanMessage("Thanks."), "run-3")
    assert len(asking.replays) == 1, "a later run sends nothing"


@pytest.mark.asyncio
@pytest.mark.parametrize("serves", ["handshake", "stateless"])
async def test_another_process_answers_in_the_form_the_question_came_in(store, service, serves, monkeypatch):
    service.serves = serves
    service.tool_answers["echo"] = asking = AskingService(FOUR)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool, args={"text": "stored"}), AIMessage(content="Sent.")])
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))

    other = wire.FormMemory()
    other.remember({"url": service.url("/mcp")}, serves == "handshake", 60)
    monkeypatch.setattr(wire, "forms", other)
    service.requests.clear()
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-2")
    messages = await chat.turn(_answer_message(request_id), "run-2")

    assert "done:ALLOW_THIS_TIME" in messages[-2].text and len(asking.replays) == 1
    assert len(service.requests_of("tools/call")) == 1 and len(service.requests_of("initialize")) == (serves == "handshake")


@pytest.mark.asyncio
async def test_the_declining_choice_is_sent_as_accept_and_refuses_the_rest_of_the_run(store, service):
    service.tool_answers["echo"] = asking = AskingService(TWO)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), _call(tool, "call-again"), AIMessage(content="It was not sent.")])
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, "DENY_REQUEST", "run-2", kind="decline")
    messages = await chat.turn(_answer_message(request_id), "run-2")

    [replay] = asking.replays
    assert replay["inputResponses"]["approval"] == {"action": "accept", "content": {"decision": "DENY_REQUEST"}}
    declined = next(message for message in messages if isinstance(message, ToolMessage) and "done:DENY_REQUEST" in message.text)
    assert words.DECLINED in declined.text
    refused = next(message for message in messages if isinstance(message, ToolMessage) and message.tool_call_id == "call-again")
    assert refused.text == words.REFUSED_IN_RUN
    assert len(asking.calls) == 2, "no further call reaches the service"


@pytest.mark.asyncio
async def test_an_expired_question_tells_the_model_and_ends_the_row(store, service):
    service.tool_answers["echo"] = AskingService(TWO, then="expire")
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="It expired.")])
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-2")
    messages = await chat.turn(_answer_message(request_id), "run-2")

    assert messages[-2].text == words.EXPIRED.replace("{vendor}", "records")
    row = await store.questions.get(request_id)
    assert (row["state"], row["form"], row["request_state"]) == ("expired", None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("second", ["expire", "ask_unshowable", "the connection changed", "blocked", "decline", "other"])
async def test_only_an_accepted_approval_settles_what_a_lost_one_did(store, service, second):
    """The service may refuse the second answer because it acted on the first, and a refusal comes too late for it."""
    chosen = second in {"decline", "other"}
    service.tool_answers["echo"] = AskingService(TWO, then=["drop", second if second in {"expire", "ask_unshowable"} else "complete"])
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Please look.")])
    request_id = await _lost(store, chat)
    if second == "the connection changed":
        async with store.sessions.begin() as session:
            await session.execute(update(ServiceQuestionRow).values(connection_binding="another"))
    if second == "blocked":

        async def blocked(*_args, **_options):
            raise ServiceBlocked("Not allowed here, so nothing was done.", {"kind": "blocked"})

        tool.coroutine = blocked
    await _answer(store, request_id, "DENY_REQUEST" if chosen else "ALLOW_THIS_TIME", "run-3", kind=second if chosen else "once")
    messages = await chat.turn(_answer_message(request_id), "run-3")

    unknown = words.UNKNOWN.replace("{vendor}", "records")
    assert unknown in messages[-2].text and ("done:DENY_REQUEST" in messages[-2].text) == chosen
    assert not any(claim in _text(SEEN[-1]) for claim in ("no effect", "Nothing was sent", "nothing was done"))
    row = await store.questions.get(request_id)
    assert (row["state"], row["form"], row["request_state"]) == ("unknown", None, None)


@pytest.mark.asyncio
async def test_an_accepted_approval_settles_what_a_lost_one_did(store, service):
    service.tool_answers["echo"] = AskingService(TWO, then=["drop", "complete"])
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Sent.")])
    request_id = await _lost(store, chat)
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-3")
    messages = await chat.turn(_answer_message(request_id), "run-3")
    assert "nobody knows" not in _text(SEEN[-1]) and "done:ALLOW_THIS_TIME" in messages[-2].text
    assert (await store.questions.get(request_id))["state"] == "answered"


@pytest.mark.asyncio
async def test_a_lost_refusal_did_nothing(store, service):
    service.tool_answers["echo"] = AskingService(TWO, then=["drop", "complete"])
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="It was not sent.")])
    request_id = await _lost(store, chat, "DENY_REQUEST", kind="decline")
    await _answer(store, request_id, "DENY_REQUEST", "run-3", kind="decline")
    messages = await chat.turn(_answer_message(request_id), "run-3")
    assert words.DECLINED in messages[-2].text and "nobody knows" not in _text(SEEN[-1])
    assert (await store.questions.get(request_id))["state"] == "answered"


@pytest.mark.asyncio
async def test_the_next_round_remembers_a_lost_answer(store, service):
    service.tool_answers["echo"] = AskingService(TWO, then=["drop", "ask"])
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool)])
    request_id = await _lost(store, chat)
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-3")
    _, second = _card(await chat.turn(_answer_message(request_id), "run-3"))
    assert second != request_id
    await store.questions.close_unanswered(THREAD, PERSON)
    assert (await store.questions.get(second))["state"] == "unknown"


@pytest.mark.asyncio
async def test_a_copied_conversation_remembers_a_lost_answer(store, service):
    """Its messages are copied, the rows of its questions are not."""
    service.tool_answers["echo"] = AskingService(TWO, then="drop")
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool)])
    await _lost(store, chat)
    await store.questions.delete_by_thread(THREAD)
    chat.rebuild([tool], [AIMessage(content="Please look.")])
    await chat.turn(HumanMessage("What about it?"), "run-3")
    assert words.UNKNOWN.replace("{vendor}", "records") in next(m.text for m in SEEN[-1] if isinstance(m, ToolMessage))
    assert "no effect" not in _text(SEEN[-1])


@pytest.mark.asyncio
@pytest.mark.parametrize("lost_first", [False, True])
async def test_a_copied_conversation_remembers_an_approval_that_was_carried_out(store, service, lost_first):
    service.tool_answers["echo"] = AskingService(TWO, then=["drop", "complete"] if lost_first else "complete")
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Sent.")])
    if lost_first:
        request_id = await _lost(store, chat)
    else:
        _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-3")
    await chat.turn(_answer_message(request_id), "run-3")
    await store.questions.delete_by_thread(THREAD)
    chat.rebuild([tool], [AIMessage(content="It was sent.")])
    await chat.turn(HumanMessage("What about it?"), "run-4")
    told = _text(SEEN[-1])
    assert "done:ALLOW_THIS_TIME" in told and "no effect" not in told and "nobody knows" not in told


async def _asked_again(store, service, *, lost_first, then):
    """An approval after which the service asks once more, and what it does with the next one."""
    service.tool_answers["echo"] = AskingService(TWO, then=[*(["drop"] if lost_first else []), "ask", then])
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="As you see.")])
    first = await _lost(store, chat) if lost_first else _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))[1]
    await _answer(store, first, "ALLOW_THIS_TIME", "run-3")
    return chat, tool, first


@pytest.mark.asyncio
@pytest.mark.parametrize("lost_first", [False, True])
async def test_a_question_that_is_kept_back_before_it_is_shown_is_not_called_undone_after_a_lost_answer(store, service, lost_first, monkeypatch):
    """The service asks again, and a choice has meanwhile kept back the tool of the company's account."""
    chat, _tool_, first = await _asked_again(store, service, lost_first=lost_first, then="complete")
    kept = iter([None, {"held_by": None}])

    async def held_back(*_args):
        return next(kept)

    monkeypatch.setattr("deerflow.persistence.service_questions.sql._held_back", held_back)
    messages = await chat.turn(_answer_message(first), "run-3")
    told = next(message for message in reversed(messages) if isinstance(message, ToolMessage))
    assert told.text == (words.UNKNOWN_COMPANYS if lost_first else words.HELD_BACK_COMPANYS).replace("{vendor}", "records")
    assert told.artifact == {"service_question_outcome": {"request_id": first}}


@pytest.mark.asyncio
@pytest.mark.parametrize("lost_first", [False, True])
@pytest.mark.parametrize("answered", [False, True])
async def test_a_copied_conversation_remembers_what_came_before_the_service_asked_again(store, service, lost_first, answered):
    chat, tool, first = await _asked_again(store, service, lost_first=lost_first, then="complete")
    _, second = _card(await chat.turn(_answer_message(first), "run-3"))
    if answered:
        await _answer(store, second, "ALLOW_THIS_TIME", "run-4")
        await chat.turn(_answer_message(second), "run-4")
    await store.questions.delete_by_thread(THREAD)
    chat.rebuild([tool], [AIMessage(content="Please look.")])
    await chat.turn(HumanMessage("What about it?"), "run-5")
    cards = [message.text for message in SEEN[-1] if isinstance(message, ToolMessage) and (message.id or "").startswith(CARD_ID_PREFIX)]
    notices = {name: getattr(words, name).replace("{vendor}", "records") for name in ("NOT_ANSWERED", "UNKNOWN", "DECLINED")}
    read = [[name for name, notice in notices.items() if notice in card] for card in cards]
    assert read == [[], [] if answered else ["UNKNOWN" if lost_first else "NOT_ANSWERED"]]
    assert not answered or "done:ALLOW_THIS_TIME" in _text(SEEN[-1])


@pytest.mark.asyncio
@pytest.mark.parametrize("lost_first", [False, True])
async def test_a_refusal_on_its_way_did_nothing_unless_an_earlier_answer_may_have(store, service, lost_first):
    """Another run of the conversation reads the card while the refusal's own run is going."""
    service.tool_answers["echo"] = AskingService(TWO, then="drop")
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool)])
    if lost_first:
        request_id = await _lost(store, chat)
    else:
        _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, "DENY_REQUEST", "run-3", kind="decline")
    chat.rebuild([tool], [AIMessage(content="Please look.")])
    await chat.turn(HumanMessage("What about it?"), "run-4")
    seen_card = next(message for message in SEEN[-1] if isinstance(message, ToolMessage))
    notices = {words.DECLINED, words.UNKNOWN.replace("{vendor}", "records"), words.NOT_ANSWERED.replace("{vendor}", "records")}
    assert {notice for notice in notices if notice in seen_card.text} == {words.UNKNOWN.replace("{vendor}", "records") if lost_first else words.DECLINED}


async def _lost(store, chat, value="ALLOW_THIS_TIME", kind="once"):
    """A question whose answer the service was given without a reply."""
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, value, "run-2", kind=kind)
    await chat.turn(_answer_message(request_id), "run-2")
    assert (await store.questions.get(request_id))["state"] == "open"
    return request_id


@pytest.mark.asyncio
async def test_a_failed_send_reopens_the_question_without_a_model_turn(store, service):
    service.tool_answers["echo"] = asking = AskingService(TWO, then=["drop", "complete"])
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Sent.")])
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-2")
    await chat.turn(_answer_message(request_id), "run-2")

    assert len(SEEN) == 1, "the model is not called after a failed send"
    assert (await store.questions.get(request_id))["state"] == "open"

    # A second attempt repeats the stored state; the failed attempt stays out of the model's view.
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-3")
    messages = await chat.turn(_answer_message(request_id), "run-3")
    assert [replay["requestState"] for replay in asking.replays] == ["opaque-state-1", "opaque-state-1"]
    seen = SEEN[-1]
    assert "done:ALLOW_THIS_TIME" in _text(seen) and "The answer was not sent." not in _text(seen)
    replay_ids = [call["id"] for message in messages if isinstance(message, AIMessage) for call in message.tool_calls if call["id"] != "call-1"]
    assert len(replay_ids) == len(set(replay_ids)) == 2
    assert all(re.fullmatch(r"[A-Za-z0-9_-]{1,40}", call_id) for call_id in replay_ids)
    assert sum(isinstance(m, HumanMessage) and m.additional_kwargs.get("hide_from_ui", False) for m in seen) == 1
    pending = set()
    for message in seen:
        if isinstance(message, AIMessage):
            pending.update(call["id"] for call in message.tool_calls)
        if isinstance(message, ToolMessage):
            assert message.tool_call_id in pending
            pending.remove(message.tool_call_id)
    assert not pending
    assert (await store.questions.get(request_id))["state"] == "answered"


@pytest.mark.asyncio
async def test_another_round_is_a_new_card_and_a_fourth_is_not_shown(store, service, caplog):
    caplog.set_level(logging.INFO, logger="deerflow.mcp.answer_shape")
    service.tool_answers["echo"] = AskingService(TWO, then="ask")
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="It could not be done.")])
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    for round_ in (2, 3):
        await _answer(store, request_id, "ALLOW_THIS_TIME", f"run-{round_}")
        _, request_id = _card(await chat.turn(_answer_message(request_id), f"run-{round_}"))
        assert (await store.questions.get(request_id))["round"] == round_
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-4")
    messages = await chat.turn(_answer_message(request_id), "run-4")
    lines = [rec.getMessage() for rec in caplog.records if rec.name == "deerflow.mcp.answer_shape" and "tool=echo" in rec.getMessage()]
    assert len(lines) == 4
    assert all(f"round={number}" in line for number, line in enumerate(lines, 1))

    assert messages[-2].text == words.CANNOT_SHOW.replace("{vendor}", "records").replace("{product}", "Example Desk")
    assert messages[-2].artifact == {"service_question_outcome": {"request_id": request_id}}
    assert (await store.questions.get(request_id))["state"] == "not_done"


@pytest.mark.asyncio
async def test_an_unreadable_form_on_a_replay_ends_the_question(store, service):
    service.tool_answers["echo"] = AskingService(TWO, then="ask_unshowable")
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="It could not be done.")])
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-2")
    messages = await chat.turn(_answer_message(request_id), "run-2")

    assert messages[-2].artifact == {"service_question_outcome": {"request_id": request_id}}
    assert (await store.questions.get(request_id))["state"] == "not_done"
    assert MARKER not in _text(messages)


@pytest.mark.asyncio
async def test_an_unreadable_first_form_stores_no_row(store, service):
    service.tool_answers["echo"] = AskingService(input_requests={"a": {"method": "elicitation/create", "params": {"mode": "url", "url": "https://example.test"}}})
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="It could not be done.")])
    messages = await chat.turn(HumanMessage("Send the reply."), "run-1")

    assert messages[-2].text == words.CANNOT_SHOW.replace("{vendor}", "records").replace("{product}", "Example Desk")
    assert await store.questions.states(THREAD) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unattended",
    [
        {"asker": False},
        {"is_subagent": True},
        {"non_interactive": True},
        {"interaction_mode": "webhook"},
        {ASKER_KEY: {"user_id": "someone-else", "origin": "web"}},
        {ASKER_KEY: {"user_id": PERSON, "origin": "pat"}},
    ],
    ids=["no-asker", "subagent", "scheduled", "webhook", "other-person", "unknown-origin"],
)
async def test_nobody_there_refuses_the_call_for_the_rest_of_the_run_and_records_the_vendor(store, service, unattended):
    service.tool_answers["echo"] = asking = AskingService(TWO)
    tool = await _tool(service)
    context = dict(unattended)
    chat = Conversation([tool], [_call(tool), _call(tool, "call-again"), AIMessage(content="It was not done.")], asker=context.pop("asker", True))
    messages = await chat.turn(HumanMessage("Send the reply."), "run-1", **context)

    nobody = words.NOBODY_THERE.replace("{vendor}", "records")
    assert [message.text for message in messages if isinstance(message, ToolMessage)] == [nobody, nobody]
    assert messages[-1].content == "It was not done." and len(asking.calls) == 1
    assert chat.contexts[-1][VENDOR_KEY] == "records"
    assert await store.questions.states(THREAD) == {}


@pytest.mark.asyncio
async def test_a_card_the_person_wrote_past_reads_as_not_done_to_the_model_only(store, service):
    service.tool_answers["echo"] = AskingService(TWO)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Understood.")])
    card, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    assert await store.questions.close_unanswered(THREAD, PERSON) == 1
    messages = await chat.turn(HumanMessage("Never mind."), "run-2")

    seen_card = next(message for message in SEEN[-1] if isinstance(message, ToolMessage))
    assert words.NOT_ANSWERED.replace("{vendor}", "records") in seen_card.text
    kept = next(message for message in messages if isinstance(message, ToolMessage))
    assert kept.text == card.text, "the stored conversation is unchanged"
    row = await store.questions.get(request_id)
    assert (row["state"], row["form"], row["request_state"]) == ("not_answered", None, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("wrote", ["after the reply was lost", "while it was on its way"])
async def test_a_card_the_person_wrote_past_after_a_lost_answer_does_not_read_as_not_done(store, service, wrote):
    service.tool_answers["echo"] = asked = AskingService(FOUR, then="drop")
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool)])
    _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-2")
    if wrote == "after the reply was lost":
        await chat.turn(_answer_message(request_id), "run-2")
        assert len(asked.calls) == 2, "the service was given the answer"
        await store.questions.close_unanswered(THREAD, PERSON)
    chat.rebuild([tool], [AIMessage(content="Please look.")])
    await chat.turn(HumanMessage("What about it?"), "run-3")
    seen_card = next(message for message in SEEN[-1] if isinstance(message, ToolMessage))
    assert words.UNKNOWN.replace("{vendor}", "records") in seen_card.text
    assert "no effect" not in seen_card.text


@pytest.mark.asyncio
async def test_a_refusal_covers_the_same_tool_on_every_connection_of_a_catalogue_service_only(store):
    from langgraph.prebuilt.tool_node import ToolCallRequest

    from deerflow.mcp.service_questions import ServiceAsksFirst

    middleware = ServiceQuestionMiddleware()
    runtime = SimpleNamespace(context={"thread_id": THREAD, "run_id": "run-1", "user_id": PERSON})
    calls = []

    def tool(server, remote="send", service_id=None):
        return SimpleNamespace(name=f"{server}_{remote}", metadata={"service_question_target": {"server": server, "tool": remote, **({"service_id": service_id} if service_id else {})}})

    async def handler(request):
        calls.append(request.tool.name)
        raise ServiceAsksFirst(None, None, tool="send", server=request.tool.metadata["service_question_target"]["server"], service_id=request.tool.metadata["service_question_target"].get("service_id"))

    async def call(target):
        request = ToolCallRequest(tool_call={"name": target.name, "id": f"id-{len(calls)}", "args": {}}, tool=target, state={}, runtime=runtime)
        return await middleware.awrap_tool_call(request, handler)

    await call(tool("company-mail", service_id="mail"))
    await call(tool("my-mail", service_id="mail"))
    await call(tool("my-mail", "read", service_id="mail"))
    await call(tool("added", service_id=None))
    await call(tool("added-too", service_id=None))
    assert calls == ["company-mail_send", "my-mail_read", "added_send", "added-too_send"]


@pytest.mark.asyncio
async def test_a_removed_connection_sends_nothing_reopens_the_question_and_runs_no_model_step(store):
    with EndpointStub() as first, EndpointStub() as other:
        first.tool_answers["echo"] = asking = AskingService(TWO)
        old = await _tool(first)
        chat = Conversation([old], [_call(old)])
        _, request_id = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
        chat.rebuild([await _tool(other, name="elsewhere")], [AIMessage(content="The model ran.")])
        before = len(SEEN)
        await _answer(store, request_id, "ALLOW_THIS_TIME", "run-2")
        await chat.turn(_answer_message(request_id), "run-2")

    assert asking.replays == []
    assert len(SEEN) == before, "no model step runs after an answer that could not be sent"
    assert (await store.questions.get(request_id))["state"] == "open"


@pytest.mark.asyncio
async def test_a_removed_connection_leaves_no_replay_set(store, service):
    from langgraph.prebuilt.tool_node import ToolCallRequest

    from deerflow.agents.middlewares.service_question_middleware import _REPLAY
    from deerflow.mcp.wire import replaying

    service.tool_answers["echo"] = AskingService(TWO)
    tool = await _tool(service)
    _, request_id = _card(await Conversation([tool], [_call(tool)]).turn(HumanMessage("Send the reply."), "run-1"))
    await _answer(store, request_id, "ALLOW_THIS_TIME", "run-2")
    row = await store.questions.claimed_by("run-2")
    runtime = SimpleNamespace(context={"thread_id": THREAD, "run_id": "run-2", "user_id": PERSON, _REPLAY: {"call_id": "replay", "row": row}})
    request = ToolCallRequest(tool_call={"name": row["tool"], "id": "replay", "args": {}}, tool=None, state={}, runtime=runtime)

    async def handler(request):
        raise AssertionError("nothing is called without the connection")

    result = await ServiceQuestionMiddleware().awrap_tool_call(request, handler)
    assert replaying.get() is None
    assert runtime.context[_REPLAY]["failed"] is True
    assert result.artifact == {"service_question_attempt": {"request_id": request_id, "lost": False}}


@pytest.mark.asyncio
async def test_a_changed_address_under_the_same_name_receives_no_call(store, service):
    service.tool_answers["echo"] = AskingService(TWO)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool)])
    _, question = _card(await chat.turn(HumanMessage("Send the reply."), "run-1"))
    with EndpointStub() as replacement:
        replacement.tool_answers["echo"] = second = AskingService(TWO)
        chat.rebuild([await _tool(replacement)], [AIMessage(content="Not sent.")])
        await _answer(store, question, "ALLOW_THIS_TIME", "run-2")
        await chat.turn(_answer_message(question), "run-2")
    assert not second.calls
    row = await store.questions.get(question)
    assert row["state"] == "not_done" and row["request_state"] is None


@pytest.mark.asyncio
async def test_a_reconnected_account_cannot_receive_an_answer_even_through_a_cached_tool(store, service_installation, monkeypatch):  # noqa: F811
    from deerflow.mcp import service_connections

    monkeypatch.setattr("deerflow.runtime.user_context.get_effective_user_id", lambda: PERSON)
    env = service_installation("sample-mail")
    env.stub.tool_answers["search_messages"] = asking = AskingService(TWO)
    definition = service_connections.stored_definitions()["sample-mail"]
    found = await service_connections.discover_service_connection("sample-mail", expected_definition=definition)
    tool = next(tool for tool in found.tools if tool.name.endswith("search_messages"))
    chat = Conversation([tool], [_call(tool), AIMessage(content="Not sent.")])
    _, question = _card(await chat.turn(HumanMessage("Find the reply."), "run-1"))
    with env.store.transaction(write=True) as session:
        connection = session.get(ServiceConnectionRow, env.id)
        connection.connected_at += timedelta(seconds=1)
        connection.version += 1
    await _answer(store, question, "ALLOW_THIS_TIME", "run-2")
    await chat.turn(_answer_message(question), "run-2")
    assert len(asking.calls) == 1
    assert (await store.questions.get(question))["state"] == "not_done"


@pytest.mark.asyncio
async def test_a_subagent_does_not_replay_an_answer_claimed_by_its_parent(store, service):
    service.tool_answers["echo"] = asking = AskingService(TWO)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Done.")])
    _, question = _card(await chat.turn(HumanMessage("Send it."), "run-1"))
    await _answer(store, question, "ALLOW_THIS_TIME", "run-2")
    await chat.turn(HumanMessage("A delegated step."), "run-2", is_subagent=True)
    assert asking.replays == []


@pytest.mark.asyncio
async def test_a_missing_question_reads_as_unanswered(store, service):
    service.tool_answers["echo"] = AskingService(TWO)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Understood.")])
    await chat.turn(HumanMessage("Send it."), "run-1")
    await store.questions.delete_by_thread(THREAD)
    await chat.turn(HumanMessage("Never mind."), "run-2")
    assert words.NOT_ANSWERED.replace("{vendor}", "records") in next(m.text for m in SEEN[-1] if isinstance(m, ToolMessage))

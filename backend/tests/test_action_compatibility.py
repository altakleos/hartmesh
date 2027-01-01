"""Legacy service questions and calls remain independent of opt-in action storage."""

from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from _recovery_fields import arguments
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from support.asking_service import TWO, AskingService
from test_action_store import action_engine as action_engine
from test_protected_calls import plan
from test_protected_calls import setup as setup
from test_service_question_flow import THREAD, Conversation, _answer, _answer_message, _call, _card, _tool
from test_service_question_flow import product as product
from test_service_question_flow import service as service
from test_service_question_store import _claim, _open

from deerflow.mcp.action_store import ActionStore
from deerflow.mcp.service_questions import NOBODY_THERE, catalogue_account
from deerflow.persistence import engine as persistence_engine
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_questions import ServiceQuestionRepository
from deerflow.persistence.service_questions.model import ServiceQuestionRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime.runs.manager import ConflictError

_KEY = b"private-test-key" * 2


@pytest_asyncio.fixture
async def legacy(action_engine, monkeypatch):
    url = action_engine.url
    # psycopg works in either mode and keeps this test's private search path.
    engine = create_async_engine(url.set(drivername="sqlite+aiosqlite") if url.get_backend_name() == "sqlite" else url)
    try:
        async with engine.begin() as connection:
            for row in (ServiceQuestionRow, ThreadMetaRow, RunRow):
                await connection.run_sync(row.__table__.create)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as session:
            session.add(ThreadMetaRow(thread_id=THREAD, incarnation="incarnation-1"))
        monkeypatch.setattr(persistence_engine, "_session_factory", sessions)
        questions = ServiceQuestionRepository(sessions)
        questions.sessions = sessions
        yield SimpleNamespace(engine=engine, sessions=sessions, questions=questions)
    finally:
        await engine.dispose()


@pytest.fixture
def signed_in():
    token = catalogue_account.set(("connection", "signed-in"))
    try:
        yield
    finally:
        catalogue_account.reset(token)


def _check_empty(engine):
    with ActionStore(engine, "local", _KEY).write() as rows:
        assert rows == {"serial": 0, "floor": 0, "actions": {}, "attempts": {}}


@pytest.mark.asyncio
async def test_upgrade_and_return_to_legacy_worker(action_engine, legacy, service, product):
    service.tool_answers["echo"] = receiver = AskingService(TWO)
    tool = await _tool(service)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Finished")])
    _, waiting = _card(await chat.turn(HumanMessage("Proceed."), "run-1"))
    questions = legacy.questions
    interrupted = await _open(questions)
    await _claim(questions, interrupted, "stale", status="interrupted")
    before = [await questions.get(item) for item in (waiting, interrupted)]
    assert [row["state"] for row in before] == ["open", "sending"]
    assert "mcp_action_history" not in sa.inspect(action_engine).get_table_names()

    ActionStore.create(action_engine, "local", _KEY)
    await legacy.engine.dispose()
    assert [await questions.get(item) for item in (waiting, interrupted)] == before
    with pytest.raises(ConflictError):
        await _claim(questions, waiting, "outsider", requester="other")
    await _answer(legacy, waiting, "ALLOW_THIS_TIME", "run-2")
    messages = await chat.turn(_answer_message(waiting), "run-2")
    assert len(receiver.calls) == 2 and len(receiver.replays) == 1 and not receiver.mismatches
    assert messages[-1].content == "Finished"
    _check_empty(action_engine)

    # Roll back by stopping private workers. The ordinary implementation still
    # owns interrupted legacy questions and can reopen them after a restart.
    action_engine.dispose()
    await legacy.engine.dispose()
    old = ServiceQuestionRepository(legacy.sessions)
    await old.reopen_if_stale(interrupted)
    resumed = await old.get(interrupted)
    assert resumed["answered_at"] and resumed["request_state"] == before[1]["request_state"]
    assert await old.states(THREAD) == {waiting: "answered", interrupted: "open"}
    assert len(receiver.calls) == 2
    _check_empty(action_engine)


@pytest.mark.asyncio
async def test_ordinary_and_unattended_calls_ignore_private_store(action_engine, legacy, service, product):
    ActionStore.create(action_engine, "local", _KEY)
    tool = await _tool(service)
    user = Conversation([tool], [_call(tool), AIMessage(content="Finished")])
    response = await user.turn(HumanMessage("Echo."), "ordinary", action_review={"decision": "approve", "requestState": "ignored"})
    assert response[-1].content == "Finished" and isinstance(response[-2], ToolMessage) and response[-2].status == "success"
    [ordinary] = service.requests_of("tools/call")
    assert ordinary["params"]["arguments"] == {"text": "send it"}
    assert "ignored" not in str(ordinary)
    service.tool_answers["echo"] = receiver = AskingService(TWO)
    scheduled = Conversation([tool], [_call(tool), _call(tool, "again"), AIMessage(content="Stopped")])
    messages = await scheduled.turn(HumanMessage("Echo."), "scheduled", non_interactive=True)
    assert [message.text for message in messages if isinstance(message, ToolMessage)] == [NOBODY_THERE.replace("{vendor}", "records")] * 2
    assert len(receiver.calls) == 1 and not receiver.replays
    assert await legacy.questions.states(THREAD) == {}
    _check_empty(action_engine)


def test_existing_controlled_attempts_keep_their_own_history(action_engine, setup, signed_in):
    host, calls = setup
    args = arguments()
    key = plan(calls, args, approval=True)
    with pytest.raises(ValueError):
        calls.submit(key, args)
    decision = calls.assess(key, args)
    ActionStore.create(action_engine, "local", _KEY)
    assert calls.submit(key, args, decision=decision) == "lost"
    with pytest.raises(ValueError):
        calls.submit(key, args, decision=decision)
    assert len(host.sent) == 1 and calls.assess(plan(calls, args), args).risk == "possible"
    _check_empty(action_engine)

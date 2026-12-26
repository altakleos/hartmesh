"""Approval through a granted tool in a conversation with two participants."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from support.asking_service import MARKER, AskingService
from test_service_question_admission import _admit, _question, _request
from test_service_question_admission import administrator as administrator
from test_service_question_admission import store as store
from test_service_question_flow import Conversation, _call, _card, _text
from test_synth_personal_connection_runtime import conversation as conversation
from test_synth_personal_connection_runtime import installation as installation

from app.gateway.routers import service_questions
from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentConversations, ConnectionOrigin
from deerflow.mcp import service_questions as words
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_connections.model import ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.service_questions import claim_in_admission
from deerflow.persistence.thread_meta.sql import ThreadMetaRepository
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

pytestmark = pytest.mark.asyncio


async def test_answer_requires_the_sending_person_in_this_conversation(conversation, store, administrator):
    sender = conversation.bound
    question = await _question(store)
    peer = replace(sender, requester=PrincipalRef("human", "ben"))
    for execution, person in (
        (peer, "ben"),
        (peer, "ana"),
        (replace(sender, thread_id="other"), "ana"),
        (replace(sender, connection_origin=ConnectionOrigin("assignment")), "ana"),
    ):
        with pytest.raises(HTTPException) as rejected:
            await _admit(question, instance=execution, request=_request(person))
        assert rejected.value.status_code == 403
    claim, _ = await _admit(question, instance=sender)
    assert claim.requester_id == "ana"


async def test_a_former_participant_cannot_read_the_status(store, monkeypatch):
    question = await _question(store)
    authority = MagicMock(spec=AgentConversations, binding=AsyncMock(return_value=object()), allowed=AsyncMock(return_value=False))
    threads = ThreadMetaRepository(store.sessions, instance_authority=authority)
    monkeypatch.setattr("app.gateway.deps.get_thread_store", lambda request: threads)
    peer = _request("ben")
    peer.app = SimpleNamespace(state=SimpleNamespace())
    peer.state.auth = SimpleNamespace(user=peer.state.user, is_authenticated=True, has_permission=lambda resource, action: (resource, action) == ("threads", "read"))
    with pytest.raises(HTTPException) as denied:
        await service_questions.read_service_question("chat", question, peer)
    assert denied.value.status_code == 404
    authority.allowed.assert_awaited_once_with(actor=PrincipalRef("human", "ben"), thread_id="chat")


async def _issue(c, scope, service):
    if scope == "company":
        [company] = connections.list_connections(c.bound.instance.id, manager=True)
        connections.change_grant(c.bound.instance.id, company["id"], "ana", give=True)
    c.env.stub.tool_answers["search_messages"] = service
    tools, _ = await connection_tools.issue_connection_tools(c.bound)
    prefix = "my_" if scope == "personal" else ""
    return next(tool for tool in tools if tool.name == prefix + "sample-mail_search_messages")


@pytest.mark.parametrize("installation", ["sqlite", "postgres"], indirect=True)
@pytest.mark.parametrize("scope", ["personal", "company"])
@pytest.mark.parametrize("result", ["complete", "withdraw", "leave", "replace", "expire"])
async def test_answer_reuses_the_send_path(conversation, store, administrator, scope, result):
    c = conversation
    asking = AskingService(then=result)
    tool = await _issue(c, scope, asking)
    chat = Conversation([tool], [_call(tool), AIMessage(content="Finished.")])
    messages = await chat.turn(HumanMessage("Find a message."), "run-1")
    _, question = _card(messages)
    assert MARKER not in _text(messages)
    assert [(event["scope"], event["outcome"]) for event in c.events] == [(scope, "sending"), (scope, "asked")]
    async with store.sessions.begin() as session:
        await session.run_sync(lambda sync: UserRow.__table__.create(sync.connection()))
        session.add(UserRow(id="ana", email="ana@example.test", display_name="Ana"))
    read = service_questions.read_service_question.__wrapped__
    mine = await read("chat", question, _request())
    assert MARKER in mine["message"] and mine["choices"] and mine["scope"] == scope
    assert await read("chat", question, _request("ben")) == {"state": "waiting", "vendor": mine["vendor"], "waiting_for": "Ana"}
    peer = replace(c.bound, requester=PrincipalRef("human", "ben"))
    with pytest.raises(HTTPException) as rejected:
        await _admit(question, instance=peer, request=_request("ben"))
    assert rejected.value.status_code == 403

    claim, message = await _admit(question, instance=c.bound)
    async with store.sessions.begin() as session:
        session.add(RunRow(run_id="run-2", thread_id="chat", status="running"))
        await claim_in_admission(session, claim, "run-2")
    if result == "withdraw":
        if scope == "personal":
            with c.env.store.transaction(write=True) as db:
                db.delete(db.get(SynthConnectionGrantRow, (c.bound.instance.id, c.ids["ana"])))
        else:
            [company] = connections.list_connections(c.bound.instance.id, manager=True)
            connections.change_grant(c.bound.instance.id, company["id"], "ana", give=False)
    elif result == "leave":
        c.validate.side_effect = AgentDenied("Left the conversation", reason="not-participant")
    elif result == "replace":
        with c.env.store.transaction(write=True) as db:
            row = db.get(ServiceConnectionRow, c.ids["ana"] if scope == "personal" else c.env.id)
            row.connected_at += timedelta(seconds=1)
            row.version += 1
    await chat.turn(message, "run-2")
    assert c.events[-1]["call_id"] != c.events[0]["call_id"]
    if result in {"withdraw", "leave", "replace"}:
        assert len(asking.calls) == 1
        assert c.events[-1]["outcome"] == "refused"
        assert (await store.get(question))["state"] == ("not_done" if result == "replace" else "open")
        return
    assert await read("chat", question, _request("ben")) == {"state": "ended"}
    assert len(asking.replays) == 1 and not asking.mismatches
    assert asking.replays[0]["inputResponses"]["approval"]["content"] == {"decision": claim.choice}
    final = await read("chat", question, _request())
    if result == "expire":
        assert final["state"] == "expired"
    else:
        assert final["outcome"] == {"kind": "once", "label": claim.choice_label}
        assert [event["outcome"] for event in c.events[2:]] == ["sending", "made"]


async def test_an_assignment_records_the_question_and_cannot_repeat_the_call(conversation, store):
    c = conversation
    c.bound = replace(c.bound, connection_origin=ConnectionOrigin("assignment"), work=object())
    c.context[AGENT_EXECUTION_CONTEXT_KEY] = c.bound
    asking = AskingService()
    tool = await _issue(c, "company", asking)
    chat = Conversation([tool], [_call(tool), _call(tool, "again"), AIMessage(content="Stopped.")], asker=False)
    messages = await chat.turn(HumanMessage("Find a message."), "run-1")
    answers = [message for message in messages if isinstance(message, ToolMessage)]
    assert len(answers) == 2 and all(not message.artifact for message in answers)
    assert answers[0].content == answers[1].content == words.NOBODY_THERE.replace("{vendor}", chat.contexts[0][words.VENDOR_CONTEXT_KEY])
    assert len(asking.calls) == 1 and await store.states("chat") == {}
    assert [event["outcome"] for event in c.events] == ["sending", "asked"]

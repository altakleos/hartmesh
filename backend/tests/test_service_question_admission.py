"""Who may answer a service's question, and what an admitted answer carries into its run."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from langchain_core.messages import HumanMessage
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.gateway.routers import service_questions as admission
from deerflow.mcp import service_questions as words
from deerflow.persistence import engine as persistence_engine
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_questions import ServiceQuestionRepository
from deerflow.persistence.service_questions.model import ServiceQuestionRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow

CHOICES = [
    {"value": "ALLOW_THIS_TIME", "label": "Just this time", "kind": "once"},
    {"value": "ALWAYS_ALLOW_EVERYTHING", "label": "Always for everything", "kind": "always"},
    {"value": "DENY_REQUEST", "label": "Refuse", "kind": "decline"},
]


@pytest_asyncio.fixture
async def store(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'questions.db'}")
    async with engine.begin() as connection:
        for row in (ServiceQuestionRow, ThreadMetaRow, RunRow, AgentInstanceRow, ServiceConnectionRow):
            await connection.run_sync(row.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as session:
        session.add(ThreadMetaRow(thread_id="chat", incarnation="incarnation-1"))
    monkeypatch.setattr(persistence_engine, "_session_factory", sessions)
    repository = ServiceQuestionRepository(sessions)
    repository.sessions = sessions
    yield repository
    await engine.dispose()


@pytest.fixture
def administrator(monkeypatch):
    roles = {"ana": False}

    async def is_admin_user(request):
        return roles.get(request.state.user.id, False)

    monkeypatch.setattr("app.gateway.deps.is_admin_user", is_admin_user)
    return roles


async def _question(store, scope="company", *, service_id="mail"):
    return await store.create(
        thread_id="chat",
        run_id="run-1",
        requester_id="ana",
        origin="web",
        server="mail",
        service_id=service_id,
        connection_binding="binding",
        scope=scope,
        vendor="Sample Mail",
        tool="mail_send",
        remote_tool="send",
        tool_call_id="call-1",
        arguments={"to": "x"},
        request_state="opaque",
        form={"key": "approval", "field": "decision", "title": "t", "message": "m", "choices": CHOICES},
        round=1,
    )


def _request(user="ana", source="session"):
    return SimpleNamespace(state=SimpleNamespace(auth_source=source, user=SimpleNamespace(id=user)))


def _message(request_id, value="ALLOW_THIS_TIME", text="I choose Just this time"):
    response = {"version": 1, "kind": "human_input_response", "source": "service_question", "request_id": request_id, "response_kind": "option", "option_id": value, "value": value, "requestState": "forged", "arguments": {"to": "y"}}
    return HumanMessage(content=text, additional_kwargs={"hide_from_ui": True, "human_input_response": response, "original_user_content": text})


async def _admit(request_id, *, request=None, value="ALLOW_THIS_TIME", metadata=None, instance=None):
    message = _message(request_id, value)
    claim = await admission.admit_answer(request or _request(), "chat", message, metadata=metadata or {}, instance_execution=instance)
    return claim, message


@pytest.mark.asyncio
async def test_the_asker_is_admitted_and_the_answer_message_carries_no_choice(store, administrator):
    question_id = await _question(store)
    claim, message = await _admit(question_id)
    assert (claim.question_id, claim.requester_id, claim.choice, claim.choice_label, claim.choice_kind) == (question_id, "ana", "ALLOW_THIS_TIME", "Just this time", "once")
    assert message.content == words.ANSWER_TEXT and "original_user_content" not in message.additional_kwargs
    assert message.additional_kwargs["human_input_response"] == {"version": 1, "kind": "human_input_response", "source": "service_question", "request_id": question_id, "response_kind": "option", "option_id": "answer", "value": "answer"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"request": _request(user="ben")}, 403),
        ({"request": _request(source="pat")}, 403),
        ({"request": _request(source="internal")}, 403),
        ({"instance": object()}, 403),
        ({"metadata": {"regenerate_from_message_id": "m"}}, 409),
        ({"metadata": {"replay_kind": "edit"}}, 409),
        ({"value": "NOT_OFFERED"}, 422),
        ({"value": "ALWAYS_ALLOW_EVERYTHING"}, 403),
    ],
    ids=["another-person", "token", "internal", "synth", "regenerate", "edit", "not-offered", "always-not-admin"],
)
async def test_answers_that_are_refused(store, administrator, change, status):
    question_id = await _question(store)
    with pytest.raises(HTTPException) as refused:
        await _admit(question_id, **change)
    assert refused.value.status_code == status
    assert (await store.get(question_id))["state"] == "open"


@pytest.mark.asyncio
async def test_a_lasting_pick_for_shared_company_access_is_admin_only_and_free_on_personal_access(store, administrator):
    administrator["ana"] = True
    claim, _ = await _admit(await _question(store), value="ALWAYS_ALLOW_EVERYTHING")
    assert claim.choice_kind == "always"
    administrator["ana"] = False
    claim, _ = await _admit(await _question(store, scope="personal"), value="ALWAYS_ALLOW_EVERYTHING")
    assert claim.choice_kind == "always"


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["address", "personal"], ids=["unknown-credential", "personal-credential"])
async def test_address_choices_follow_the_credential_owner(store, administrator, scope):
    question = await _question(store, scope=scope, service_id=None)
    read = admission.read_service_question.__wrapped__
    view = await read("chat", question, _request())
    if scope == "personal":
        assert view["withheld"] == 0
    else:
        assert view["withheld"] == 1
        with pytest.raises(HTTPException) as refused:
            await _admit(question, value="ALWAYS_ALLOW_EVERYTHING")
        assert refused.value.status_code == 403
        administrator["ana"] = True
    claim, _ = await _admit(question, value="ALWAYS_ALLOW_EVERYTHING")
    assert claim.choice_kind == "always"


@pytest.mark.asyncio
async def test_a_question_of_an_earlier_conversation_with_the_same_id_cannot_be_answered(store, administrator):
    question_id = await _question(store)
    async with store.sessions.begin() as session:
        (await session.get(ThreadMetaRow, "chat")).incarnation = "incarnation-2"
    with pytest.raises(HTTPException) as refused:
        await _admit(question_id)
    assert refused.value.status_code == 409


@pytest.mark.asyncio
async def test_the_route_shows_text_to_the_requester_and_a_name_to_others(store, administrator, monkeypatch):
    question_id = await _question(store)
    async with store.sessions.begin() as session:
        await session.run_sync(lambda sync: UserRow.__table__.create(sync.connection()))
        session.add(UserRow(id="ana", email="ana@example.test", display_name="Ana"))
    read = admission.read_service_question.__wrapped__
    mine = await read("chat", question_id, _request())
    assert [choice["value"] for choice in mine["choices"]] == ["ALLOW_THIS_TIME", "DENY_REQUEST"] and mine["withheld"] == 1 and mine["message"] == "m"
    administrator["ana"] = True
    assert [choice["value"] for choice in (await read("chat", question_id, _request()))["choices"]] == [choice["value"] for choice in CHOICES]
    other = await read("chat", question_id, _request(user="ben"))
    assert other == {"state": "waiting", "vendor": "Sample Mail", "waiting_for": "Ana"}
    # After an answer that got no reply, and only to the person who gave it.
    assert "answer_lost" not in mine
    async with store.sessions.begin() as session:
        (await session.get(ServiceQuestionRow, question_id)).answered_at = datetime.now(UTC)
    assert (await read("chat", question_id, _request()))["answer_lost"] is True
    assert await read("chat", question_id, _request(user="ben")) == other
    await store.close_unanswered("chat", "ana")
    assert await read("chat", question_id, _request(user="ben")) == {"state": "ended"}

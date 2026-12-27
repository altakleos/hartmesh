"""Every frame of a synth's stream is checked again, in one statement.

The stream is driven frame by frame through the real routes and the real
middleware, with the accounts in the database: a fact changes between two
frames, and the second frame is not sent.
"""

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from _storage_spaces_test_support import operation
from sqlalchemy import delete, event, update
from test_agent_conversation_http import app_for
from test_agent_conversations import conversations
from test_agent_instances import create
from test_agent_instances import instances as instances

from app.gateway.auth import mode as auth_mode
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.auth_disabled import AUTH_DISABLED_USER_ID
from app.gateway.routers import runs, thread_runs
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.stream_bridge.memory import MemoryStreamBridge
from deerflow.spaces.contract import PrincipalRef
from deerflow.spaces.principals import HostPrincipalResolver

ISSUER = "https://sign-on.example"


@asynccontextmanager
async def synth_chat(instances, monkeypatch, *, account="local", other_synth=False):
    """A conversation that the reader is in, of a synth that somebody else owns and shares with them."""
    from app.gateway import storage_spaces

    agents, files, sf, _catalog = instances
    _agents, authority, threads, _sf = await conversations(instances)
    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[RoleLimitRow.__table__])
    human = storage_spaces.human_lookup(SQLiteUserRepository(sf))
    monkeypatch.setattr(agents.directory, "human", human)
    files.registry._resolver = HostPrincipalResolver(human=human, nonhuman=agents.directory.lookup, nonhuman_in_session=agents.directory.lookup_in_session)

    owner = PrincipalRef("human", str(uuid.uuid4()))
    reader = PrincipalRef("human", AUTH_DISABLED_USER_ID if account == "auth-disabled" else str(uuid.uuid4()))
    if account == "auth-disabled":
        monkeypatch.setattr(storage_spaces, "is_auth_disabled", lambda: True)
    async with sf() as session, session.begin():
        session.add(UserRow(id=owner.subject_id, email="owner@example.com", system_role="user"))
        if account != "auth-disabled":
            provider = {"oauth_provider": "oidc", "oauth_id": "subject-1", "oauth_issuer": ISSUER} if account == "provider" else {}
            session.add(UserRow(id=reader.subject_id, email="reader@example.com", system_role="user", **provider))
    if other_synth:
        await create(agents, actor=owner, shared_with=reader, name="Other")
    agent = await create(agents, actor=owner, shared_with=reader)
    chat = await authority.create(actor=reader, instance_id=agent.id, creation_id=operation())
    app = app_for(agents, authority, threads, monkeypatch, actor=reader)
    app.state.stream_bridge = MemoryStreamBridge()
    thread_id = chat["thread_id"]
    record = await app.state.run_manager.create(thread_id, user_id=reader.subject_id)

    async def started(*_args, **_options):
        return SimpleNamespace(record=record, created=False, reused=False)

    monkeypatch.setattr(thread_runs, "start_run_reporting_reuse", started)
    monkeypatch.setattr(runs, "start_run_reporting_reuse", started)
    yield SimpleNamespace(app=app, sf=sf, agent=agent, reader=reader, thread_id=thread_id, run_id=record.run_id, bridge=app.state.stream_bridge)


ROUTES = {
    "run-stream": ("POST", "/api/threads/{thread}/runs/stream"),
    "stateless-stream": ("POST", "/api/runs/stream"),
    "join": ("GET", "/api/threads/{thread}/runs/{run}/join"),
    "stream-get": ("GET", "/api/threads/{thread}/runs/{run}/stream"),
    "stream-post": ("POST", "/api/threads/{thread}/runs/{run}/stream"),
}


@asynccontextmanager
async def opened(case, route):
    """The response as it is sent: one queue item for each body chunk, None when it is over."""
    method, path = ROUTES[route]
    path = path.format(thread=case.thread_id, run=case.run_id)
    body = json.dumps({"config": {"configurable": {"thread_id": case.thread_id}}} if route == "stateless-stream" else {}).encode() if method == "POST" else b""
    sent, over = asyncio.Queue(), asyncio.Event()
    requested = False

    async def receive():
        nonlocal requested
        if not requested:
            requested = True
            return {"type": "http.request", "body": body, "more_body": False}
        await over.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            assert message["status"] == 200, message
        elif message.get("body"):
            await sent.put(message["body"].decode())
        if message["type"] == "http.response.body" and not message.get("more_body"):
            await sent.put(None)

    headers = [(b"cookie", b"access_token=fixture"), (b"content-type", b"application/json")]
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"", "headers": headers}
    task = asyncio.create_task(case.app(scope, receive, send))
    try:
        yield sent
        await asyncio.wait_for(task, 5)
    finally:
        over.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def frame(case, sent, text):
    """Publish one frame and return what the reader is sent next."""
    await case.bridge.publish(case.run_id, "custom", {"text": text})
    return await asyncio.wait_for(sent.get(), 5)


@asynccontextmanager
async def statements(case):
    seen = []

    def note(_connection, _cursor, statement, *_rest):
        seen.append(statement)

    engine = case.sf.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", note)


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ROUTES)
async def test_a_frame_is_checked_in_one_statement(instances, monkeypatch, route):
    async with synth_chat(instances, monkeypatch) as case, opened(case, route) as sent:
        assert "first" in await frame(case, sent, "first")
        for text in ("second", "third"):
            async with statements(case) as seen:
                assert text in await frame(case, sent, text)
            assert len(seen) == 1, seen
        await case.bridge.publish_end(case.run_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("account", ["provider", "auth-disabled"])
async def test_a_frame_of_every_kind_of_account_is_checked_in_one_statement(instances, monkeypatch, account):
    async with synth_chat(instances, monkeypatch, account=account) as case, opened(case, "join") as sent:
        assert "first" in await frame(case, sent, "first")
        async with statements(case) as seen:
            assert "second" in await frame(case, sent, "second")
        assert len(seen) == 1, seen
        await case.bridge.publish_end(case.run_id)


async def _change(case, *statements_to_run):
    async with case.sf() as session, session.begin():
        for statement in statements_to_run:
            await session.execute(statement)


async def _add(case, row):
    async with case.sf() as session, session.begin():
        session.add(row)


def _reader(case, **values):
    return update(UserRow).where(UserRow.id == case.reader.subject_id).values(**values)


def _synth(case, **values):
    return update(AgentInstanceRow).where(AgentInstanceRow.id == case.agent.id).values(**values)


def _off(issuer, subject):
    return DisabledIdentityRow(issuer=issuer, subject=subject, disabled_at=datetime.now(UTC))


async def _an_assignment(case, *, open_to_everyone):
    """The conversation is now an assignment's, which the owner gave, and nobody is in it."""
    work_id = "0" * 32
    given = {"creator_id": "owner", "objective": "Review", "success_criteria": "Gaps", "priority": "normal", "assignment_revision": 1, "revision": 1}
    await _add(case, AgentWorkRow(id=work_id, instance_id=case.agent.id, definition_revision=case.agent.definition_revision, status="open", review_required=True, review_state="none", open_to_everyone=open_to_everyone, **given))
    await _change(case, update(AgentConversationRow).values(kind="assignment", work_id=work_id), delete(AgentConversationParticipantRow))


async def _sign_on_only(case, monkeypatch):
    monkeypatch.setattr(auth_mode, "sign_on_only", lambda: True)


# What ends a stream, by the kind of account that reads it.
ENDS = {
    "account-off": ("local", lambda case, _: _add(case, _off(LOCAL_ACCOUNT_ISSUER, case.reader.subject_id))),
    "provider-account-off": ("provider", lambda case, _: _add(case, _off(ISSUER, "subject-1"))),
    "account-released": ("local", lambda case, _: _change(case, _reader(case, released_at=datetime.now(UTC)))),
    "account-gone": ("local", lambda case, _: _change(case, delete(UserRow).where(UserRow.id == case.reader.subject_id))),
    "sign-on-only-now": ("local", _sign_on_only),
    "access-removed": ("local", lambda case, _: _change(case, delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == case.reader.subject_id))),
    "left": ("local", lambda case, _: _change(case, update(AgentConversationParticipantRow).values(left_at=datetime.now(UTC)))),
    "synth-deleted": ("local", lambda case, _: _change(case, _synth(case, status="deleted"))),
    # No step of the product takes a synth back there; the read rule refuses it all the same.
    "synth-provisioning": ("local", lambda case, _: _change(case, _synth(case, status="provisioning"))),
    "synth-record-damaged": ("local", lambda case, _: _change(case, _synth(case, name=""))),
    "thread-deleted": ("local", lambda case, _: _change(case, delete(ThreadMetaRow).where(ThreadMetaRow.thread_id == case.thread_id))),
    "now-an-assignment-closed-to-them": ("local", lambda case, _: _an_assignment(case, open_to_everyone=False)),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("fact", ENDS)
async def test_the_frame_after_the_change_is_not_sent(instances, monkeypatch, fact):
    account, change = ENDS[fact]
    async with synth_chat(instances, monkeypatch, account=account) as case, opened(case, "join") as sent:
        assert "first" in await frame(case, sent, "first")
        await change(case, monkeypatch)
        assert await frame(case, sent, "second") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ROUTES)
async def test_every_streaming_route_ends_when_access_is_removed(instances, monkeypatch, route):
    async with synth_chat(instances, monkeypatch) as case, opened(case, route) as sent:
        assert "first" in await frame(case, sent, "first")
        await ENDS["access-removed"][1](case, monkeypatch)
        assert await frame(case, sent, "second") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("leaver", ["the-reader", "the-other"])
async def test_leaving_ends_the_stream_of_the_person_who_left_only(instances, monkeypatch, leaver):
    async with synth_chat(instances, monkeypatch) as case, opened(case, "join") as sent:
        other = case.agent.owner_id
        await _add(case, AgentConversationParticipantRow(thread_id=case.thread_id, user_id=other))
        assert "first" in await frame(case, sent, "first")
        gone = case.reader.subject_id if leaver == "the-reader" else other
        await _change(case, update(AgentConversationParticipantRow).where(AgentConversationParticipantRow.user_id == gone).values(left_at=datetime.now(UTC)))
        if leaver == "the-reader":
            assert await frame(case, sent, "second") is None
        else:
            assert "second" in await frame(case, sent, "second")
            await case.bridge.publish_end(case.run_id)


@pytest.mark.asyncio
async def test_access_to_another_synth_does_not_keep_the_stream(instances, monkeypatch):
    """The read rule is asked of the conversation's own synth. The other one is older, so a check of any synth would find it first."""
    async with synth_chat(instances, monkeypatch, other_synth=True) as case, opened(case, "join") as sent:
        assert "first" in await frame(case, sent, "first")
        await _change(case, delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.instance_id == case.agent.id))
        assert await frame(case, sent, "second") is None


# What the check of a frame does not decide. The session is read when the stream
# opens; the thread's row and the account's role say nothing about who reads a synth.
GOES_ON = {
    "session-ended": lambda case: _change(case, _reader(case, token_version=7)),
    "thread-row-handed-over": lambda case: _change(case, update(ThreadMetaRow).where(ThreadMetaRow.thread_id == case.thread_id).values(user_id="somebody-else")),
    "role-limited": lambda case: _add(case, RoleLimitRow(issuer=ISSUER, subject="subject-1", role="user", limited_at=datetime.now(UTC))),
    "now-an-assignment-open-to-them": lambda case: _an_assignment(case, open_to_everyone=True),
    "synth-suspended": lambda case: _change(case, _synth(case, status="suspended")),
    "binding-gone": lambda case: _change(
        case,
        delete(AgentConversationParticipantRow),
        delete(AgentConversationRow).where(AgentConversationRow.thread_id == case.thread_id),
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("fact", GOES_ON)
async def test_the_stream_goes_on_where_it_did_before(instances, monkeypatch, fact):
    async with synth_chat(instances, monkeypatch, account="provider") as case, opened(case, "join") as sent:
        assert "first" in await frame(case, sent, "first")
        await GOES_ON[fact](case)
        assert "second" in await frame(case, sent, "second")
        await case.bridge.publish_end(case.run_id)

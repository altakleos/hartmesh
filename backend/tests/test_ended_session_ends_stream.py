"""What an open stream does when the credential it was opened with ends.

Real accounts, real cookies and tokens, the real middleware and routes. A fact
changes between two frames, the Gateway looks once as it does every two
seconds, and the next frame is sent or not.
"""

import asyncio
import json
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, update
from starlette.websockets import WebSocketDisconnect
from test_agent_instances import instances as instances
from test_browser_router import _browser_ws_app
from test_stream_frame_check import ROUTES, frame, opened, statements, synth_chat

from app.gateway import auth_middleware, deps, open_streams, stream_auth
from app.gateway.account_ends import HereEnds
from app.gateway.auth import password_links
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.config import AuthConfig, set_auth_config
from app.gateway.auth.errors import TokenError
from app.gateway.auth.jwt import create_access_token, decode_token
from app.gateway.auth.local_provider import LocalAuthProvider
from app.gateway.auth.password import hash_password
from app.gateway.auth.pat import generate_pat_token, pat_token_digest
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.auth_disabled import AUTH_DISABLED_USER_ID
from app.gateway.internal_auth import INTERNAL_AUTH_HEADER_NAME, INTERNAL_OWNER_USER_ID_HEADER_NAME
from app.gateway.routers import auth
from app.gateway.routers import browser as browser_router
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow
from deerflow.persistence.base import Base
from deerflow.persistence.personal_access_tokens.sql import PersonalAccessTokenRepository
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime import RunStatus

PASSWORD, NEW_PASSWORD = "Str0ng!Pass99", "An0ther!Pass99"
KINDS = ["synth", "ordinary"]
_resolve_session = deps.get_current_user_from_request


def token_of(case, version=0, **lasting):
    return create_access_token(case.reader.subject_id, timedelta(**lasting) if lasting else None, token_version=version)


def cookie(token):
    return (b"cookie", f"access_token={token}".encode())


@asynccontextmanager
async def signed_in(instances, monkeypatch, kind, *, account="local"):
    """A chat of either kind, its reader with an account and a session in this browser."""
    set_auth_config(AuthConfig(jwt_secret="test-secret-key-ended-session-streams-32"))
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
    async with synth_chat(instances, monkeypatch, account=account) as case:
        async with case.sf.kw["bind"].begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        case.users = SQLiteUserRepository(case.sf)
        case.provider = LocalAuthProvider(case.users)
        monkeypatch.setattr(deps, "_cached_repo", case.users)
        monkeypatch.setattr(deps, "_cached_local_provider", case.provider)
        monkeypatch.setattr(deps, "get_current_user_from_request", _resolve_session)
        case.app.state.pat_repo = PersonalAccessTokenRepository(case.sf)
        case.app.include_router(auth.router)
        if account == "local":
            async with case.sf() as session, session.begin():
                await session.execute(update(UserRow).where(UserRow.id == case.reader.subject_id).values(password_hash=hash_password(PASSWORD)))
        if kind == "ordinary":
            case.thread_id = str(uuid.uuid4())
            await case.app.state.thread_store.create(case.thread_id, user_id=case.reader.subject_id)
            case.run_id = (await case.app.state.run_manager.create(case.thread_id, user_id=case.reader.subject_id)).run_id
        case.token = token_of(case)
        nothing = SimpleNamespace(owners=set)
        here = HereEnds(SimpleNamespace(sf=case.sf, sandboxes=None), browsers=lambda: None, tool_sessions=lambda: nothing)
        case.look = lambda: here.look(set())
        yield case


@asynccontextmanager
async def reading(case, route="join", *, signed_in_with=None):
    """The stream, which a test that fails ends, or it would wait for the rest of the answer."""
    async with opened(case, route, signed_in_with=signed_in_with or cookie(case.token)) as sent:
        try:
            yield sent
        except BaseException:
            await case.bridge.publish_end(case.run_id)
            raise


async def ask(case, path, body=None, *, token):
    transport = httpx.ASGITransport(app=case.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test", cookies={"access_token": token}) as client:
        return await client.post(path, json=body or {})


async def change_password(case, *, token):
    return await ask(case, "/api/v1/auth/change-password", {"current_password": PASSWORD, "new_password": NEW_PASSWORD}, token=token)


async def _operator(case):
    assert await case.users.end_sessions(case.reader.subject_id)


async def _new_link(case):
    async with case.sf() as session, session.begin():
        await password_links.make(session, case.reader.subject_id, kind=password_links.NEW, actor=OPERATOR, today=datetime.now(UTC).date())


async def _changed_elsewhere(case):
    assert (await change_password(case, token=token_of(case, hours=5))).status_code == 200


async def _changed_here(case):
    assert (await change_password(case, token=case.token)).status_code == 200


async def _signed_out_here(case):
    assert (await ask(case, "/api/v1/auth/logout", token=case.token)).status_code == 200


async def _signed_out_elsewhere(case):
    assert (await ask(case, "/api/v1/auth/logout", token=token_of(case, hours=5))).status_code == 200


async def _account_off(case):
    await case.users.disable_identity(LOCAL_ACCOUNT_ISSUER, case.reader.subject_id, actor=OPERATOR, allow_no_administrator=True)


async def _access_removed(case):
    """A synth is not shared with them any more; an ordinary chat has another owner."""
    async with case.sf() as session, session.begin():
        await session.execute(delete(AgentInstanceGrantRow).where(AgentInstanceGrantRow.user_id == case.reader.subject_id))
        await session.execute(update(ThreadMetaRow).where(ThreadMetaRow.thread_id == case.thread_id).values(user_id="somebody-else"))


ENDS, GOES_ON = True, False
# What happens, then whether it ends the stream of a synth and of an ordinary chat.
FACTS = {
    "ended-by-the-operator": (_operator, ENDS, ENDS),
    "ended-by-a-new-link": (_new_link, ENDS, ENDS),
    "password-changed-elsewhere": (_changed_elsewhere, ENDS, ENDS),
    "password-changed-in-this-browser": (_changed_here, GOES_ON, GOES_ON),
    # The cookie is taken away and nothing is kept of it, so the session itself has not ended.
    "signed-out-here": (_signed_out_here, GOES_ON, GOES_ON),
    "signed-out-elsewhere": (_signed_out_elsewhere, GOES_ON, GOES_ON),
    "account-off": (_account_off, ENDS, ENDS),
    "access-removed": (_access_removed, ENDS, GOES_ON),
}


async def next_frame(case, sent, text):
    await case.look()
    return await frame(case, sent, text)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("fact", FACTS)
async def test_the_next_frame(instances, monkeypatch, kind, fact):
    change, synth, ordinary = FACTS[fact]
    async with signed_in(instances, monkeypatch, kind) as case, reading(case) as sent:
        assert "first" in await next_frame(case, sent, "first")
        await change(case)
        if synth if kind == "synth" else ordinary:
            assert await next_frame(case, sent, "second") is None
        else:
            assert "second" in await next_frame(case, sent, "second")
            await case.bridge.publish_end(case.run_id)
    assert open_streams.owners() == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ROUTES)
async def test_every_route_of_a_synth_ends_without_a_look(instances, monkeypatch, route):
    async with signed_in(instances, monkeypatch, "synth") as case, reading(case, route) as sent:
        assert "first" in await frame(case, sent, "first")
        await _operator(case)
        assert await frame(case, sent, "second") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_a_company_sign_in_ends_too_and_the_next_one_reads_on(instances, monkeypatch, kind):
    async with signed_in(instances, monkeypatch, kind, account="provider") as case:
        async with reading(case) as sent:
            assert "first" in await next_frame(case, sent, "first")
            await _operator(case)
            assert await next_frame(case, sent, "second") is None
        async with reading(case, signed_in_with=cookie(token_of(case, version=1))) as sent:
            await case.look()
            assert "first" in await asyncio.wait_for(sent.get(), 5)
            assert "second" in await asyncio.wait_for(sent.get(), 5)
            assert "third" in await next_frame(case, sent, "third")
            await case.bridge.publish_end(case.run_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_a_session_that_runs_out_ends_with_the_next_request(instances, monkeypatch, kind):
    async with signed_in(instances, monkeypatch, kind) as case:
        token = token_of(case, seconds=2)
        async with reading(case, signed_in_with=cookie(token)) as sent:
            assert "first" in await next_frame(case, sent, "first")
            async with asyncio.timeout(5):
                while decode_token(token) is not TokenError.EXPIRED:
                    await asyncio.sleep(0.1)
            assert "second" in await next_frame(case, sent, "second")
            await case.bridge.publish_end(case.run_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("fact", ["revoked", "sessions-ended"])
async def test_an_access_token_is_no_session(instances, monkeypatch, fact):
    """Only ordinary chats take one. Its revocation counts from the next request."""
    async with signed_in(instances, monkeypatch, "ordinary") as case:
        token, tokens = generate_pat_token(), case.app.state.pat_repo
        made = await tokens.create(user_id=case.reader.subject_id, name="script", token_digest=pat_token_digest(token), scopes=["runs:read", "threads:read"])
        async with reading(case, signed_in_with=(b"authorization", f"Bearer {token}".encode())) as sent:
            assert "first" in await next_frame(case, sent, "first")
            if fact == "revoked":
                assert await tokens.revoke(made["id"], case.reader.subject_id)
            else:
                await _operator(case)
            assert "second" in await next_frame(case, sent, "second")
            await case.bridge.publish_end(case.run_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_an_internal_call_for_the_person_has_no_session(instances, monkeypatch, kind):
    async with signed_in(instances, monkeypatch, kind) as case:
        monkeypatch.setattr(auth_middleware, "is_valid_internal_auth_token", lambda token: token == "internal")
        owner = {INTERNAL_AUTH_HEADER_NAME: "internal", INTERNAL_OWNER_USER_ID_HEADER_NAME: case.reader.subject_id}
        path = f"/api/threads/{case.thread_id}/runs/{case.run_id}/join"

        async def look_then_go_on():
            async with asyncio.timeout(5):
                while not open_streams.owners():
                    await asyncio.sleep(0.01)
            await _operator(case)
            await case.look()
            await case.bridge.publish(case.run_id, "custom", {"text": "second"})
            await case.bridge.publish_end(case.run_id)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=case.app), base_url="http://test", headers=owner) as client:
            answer, _ = await asyncio.wait_for(asyncio.gather(client.get(path), look_then_go_on()), 10)
        assert "second" in answer.text, answer.text


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_a_password_change_in_this_browser_loses_no_frame(instances, monkeypatch, kind):
    """The new version is stored before the answer with the new cookie is made: a frame and a look fall between."""
    async with signed_in(instances, monkeypatch, kind) as case, reading(case) as sent:
        assert "first" in await next_frame(case, sent, "first")
        replace = case.provider.replace_password

        async def replaced(*args, **options):
            updated = await replace(*args, **options)
            assert "between" in await next_frame(case, sent, "between")
            return updated

        monkeypatch.setattr(case.provider, "replace_password", replaced)
        changed = await change_password(case, token=case.token)
        assert changed.status_code == 200
        assert "second" in await next_frame(case, sent, "second")
        # The stream belongs to the new session now: a change with that one keeps it, and its end ends it.
        monkeypatch.setattr(case.provider, "replace_password", replace)
        again = await ask(case, "/api/v1/auth/change-password", {"current_password": NEW_PASSWORD, "new_password": PASSWORD}, token=changed.cookies["access_token"])
        assert again.status_code == 200, again.text
        assert "third" in await next_frame(case, sent, "third")
        await _operator(case)
        assert await next_frame(case, sent, "fourth") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_a_password_change_that_lost_against_ended_sessions_keeps_nothing(instances, monkeypatch, kind):
    async with signed_in(instances, monkeypatch, kind) as case, reading(case) as sent:
        assert "first" in await next_frame(case, sent, "first")
        replace = case.provider.replace_password

        async def too_late(*args, **options):
            await _operator(case)
            return await replace(*args, **options)

        monkeypatch.setattr(case.provider, "replace_password", too_late)
        assert (await change_password(case, token=case.token)).status_code == 409
        assert await next_frame(case, sent, "second") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "count"), [("synth", 1), ("ordinary", 0)])
async def test_statements_of_a_frame(instances, monkeypatch, kind, count):
    async with signed_in(instances, monkeypatch, kind) as case, reading(case) as sent:
        assert "first" in await frame(case, sent, "first")
        async with statements(case) as seen:
            assert "second" in await frame(case, sent, "second")
        assert len(seen) == count, seen
        await case.bridge.publish_end(case.run_id)


@pytest.mark.asyncio
async def test_a_look_asks_no_more_for_sessions(instances, monkeypatch):
    """The accounts with what is held against them, and what is being stopped."""
    async with signed_in(instances, monkeypatch, "ordinary") as case, reading(case) as sent:
        assert "first" in await frame(case, sent, "first")
        async with statements(case) as seen:
            await case.look()
        assert len(seen) == 2, seen
        await case.bridge.publish_end(case.run_id)


@pytest.mark.parametrize("version", [0, 1], ids=["session-goes-on", "session-ended"])
def test_a_browser_shown_to_the_person_closes_as_signed_out(version):
    store = MagicMock(check_access=AsyncMock(return_value=True), get=AsyncMock(return_value={"thread_id": "thread-1", "user_id": "pat"}))
    page = MagicMock()
    for name in ("current_url", "tabs", "start_screencast", "stop_screencast", "attach", "detach"):
        setattr(page, name, AsyncMock(return_value=None))
    manager = MagicMock()
    manager.acquire_session.return_value.__enter__.return_value = page
    with (
        patch.object(stream_auth, "_authenticate_ws", AsyncMock(return_value=SimpleNamespace(id="pat", token_version=0))),
        patch.object(browser_router, "_browser_tools_enabled", return_value=True),
        patch("deerflow.community.browser_automation.get_browser_session_manager", return_value=manager),
        patch("deerflow.config.get_app_config", return_value=SimpleNamespace(get_tool_config=lambda _name: None)),
        TestClient(_browser_ws_app(store)) as client,
        client.websocket_connect("/api/threads/thread-1/browser/stream") as websocket,
    ):

        async def look():
            async with asyncio.timeout(5):
                while open_streams.owners() != {"pat"}:
                    await asyncio.sleep(0.01)
            return open_streams.end_older_sessions({"pat": version})

        assert client.portal.call(look) == version
        if version:
            with pytest.raises(WebSocketDisconnect) as closed:
                while True:
                    websocket.receive_json()
            assert closed.value.code == 4401


@asynccontextmanager
async def viewing(case, token):
    """The live browser view over its real handshake: what is sent to the page, and a way to press keys in it."""
    sent, pressed, path = asyncio.Queue(), asyncio.Queue(), f"/api/threads/{case.thread_id}/browser/stream"
    await pressed.put({"type": "websocket.connect"})
    scope = {"type": "websocket", "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": "ws", "path": path, "raw_path": path.encode(), "query_string": b"", "headers": [cookie(token)], "subprotocols": []}
    task = asyncio.create_task(case.app(scope, pressed.get, sent.put))

    def send(**event):
        return pressed.put({"type": "websocket.receive", "text": json.dumps(event)})

    try:
        yield SimpleNamespace(sent=sent, send=send, press=lambda key: send(type="key", key=key), unread=pressed.qsize, over=task)
    finally:
        await pressed.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(task, 5)


async def until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


def live_page(monkeypatch):
    """A browser that does what it is told at once, behind the live view."""
    page = MagicMock()
    for name in ("current_url", "tabs", "start_screencast", "stop_screencast", "dispatch_input"):
        setattr(page, name, AsyncMock(return_value=None))
    manager = MagicMock()
    manager.acquire_session.return_value.__enter__.return_value = page
    monkeypatch.setattr(browser_router, "_browser_tools_enabled", lambda: True)
    monkeypatch.setattr("deerflow.community.browser_automation.get_browser_session_manager", lambda: manager)
    monkeypatch.setattr("deerflow.config.get_app_config", lambda: SimpleNamespace(get_tool_config=lambda _name: None))
    monkeypatch.setattr(stream_auth, "resolve_route_permissions", AsyncMock(return_value=["threads:write"]))
    return page


@pytest.mark.asyncio
@pytest.mark.parametrize("waiting", ["for-the-page", "for-the-address-check"])
async def test_input_still_waiting_does_not_run_once_the_live_view_is_closing(instances, monkeypatch, waiting):
    page, busy, free = live_page(monkeypatch), threading.Event(), threading.Event()
    if waiting == "for-the-page":

        async def slow(_event):
            busy.set()
            await asyncio.to_thread(free.wait, 5)

        page.dispatch_input.side_effect = slow
    else:

        def screen(_url):
            busy.set()
            free.wait(5)

        monkeypatch.setattr("deerflow.community.browser_automation.validate_browser_url", screen)
    async with signed_in(instances, monkeypatch, "ordinary") as case:
        case.app.include_router(browser_router.router)
        async with viewing(case, case.token) as view:
            assert (await asyncio.wait_for(view.sent.get(), 5))["type"] == "websocket.accept"
            if waiting == "for-the-page":
                await view.press("a")
            else:
                await view.send(type="navigate", url="https://example.com/")
            await until(busy.is_set)
            await view.press("b")
            await view.press("c")
            await until(lambda: not view.unread())
            await _operator(case)
            await case.look()
            free.set()
            # Long enough for what was queued to run, if it did: this page answers at once.
            await asyncio.sleep(0.2)
        assert page.dispatch_input.await_count == (1 if waiting == "for-the-page" else 0)


def test_a_session_newer_than_what_the_look_read_goes_on():
    """A look can read the account before a change of password whose stream has moved on by then."""
    stream = open_streams.OpenStream("pat", session=("cookie", 1))
    try:
        assert open_streams.end_older_sessions({"pat": 0}) == 0
        assert open_streams.end_older_sessions({"pat": 2}) == 1
    finally:
        stream.over()


@pytest.mark.asyncio
async def test_a_password_change_takes_the_live_view_from_everybody_who_had_it(instances, monkeypatch):
    """Whoever has a copy of the cookie steers the browser without end, so this one is not kept for the browser that changed it."""
    page = live_page(monkeypatch)
    async with signed_in(instances, monkeypatch, "ordinary") as case:
        case.app.include_router(browser_router.router)
        async with viewing(case, case.token) as view:
            assert (await asyncio.wait_for(view.sent.get(), 5))["type"] == "websocket.accept"
            await view.press("a")
            await until(lambda: page.dispatch_input.await_count == 1)
            changed = await change_password(case, token=case.token)
            assert changed.status_code == 200
            await case.look()
            # A page that does not answer the closing can still send.
            await view.press("b")
            await asyncio.wait_for(asyncio.shield(view.over), 5)
            messages = [view.sent.get_nowait() for _ in range(view.sent.qsize())]
            assert [message["code"] for message in messages if message["type"] == "websocket.close"] == [4401]
        assert page.dispatch_input.await_count == 1
        page.stop_screencast.assert_awaited_once()
        async with viewing(case, case.token) as view:
            assert await asyncio.wait_for(view.sent.get(), 5) == {"type": "websocket.close", "code": 4401, "reason": ""}
        # The page of the person connects again by itself, with the new cookie.
        async with viewing(case, changed.cookies["access_token"]) as view:
            assert (await asyncio.wait_for(view.sent.get(), 5))["type"] == "websocket.accept"
            await until(lambda: open_streams.owners() == {case.reader.subject_id})
            await case.look()
            await view.press("c")
            await until(lambda: page.dispatch_input.await_count == 2)


@pytest.mark.asyncio
async def test_where_nobody_signs_in_a_stream_has_no_session(instances, monkeypatch):
    async with synth_chat(instances, monkeypatch, account="auth-disabled") as case, opened(case, "join") as sent:
        assert "first" in await frame(case, sent, "first")
        assert open_streams.end_older_sessions({AUTH_DISABLED_USER_ID: 9}) == 0
        assert "second" in await frame(case, sent, "second")
        await case.bridge.publish_end(case.run_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("change", [_account_off, _operator])
async def test_the_run_is_left_as_for_an_account_turned_off(instances, monkeypatch, kind, change):
    """This reader did not start the run, so the end of their stream asks nothing of it."""
    async with signed_in(instances, monkeypatch, kind) as case:
        async with reading(case) as sent:
            assert "first" in await next_frame(case, sent, "first")
            await change(case)
            assert await next_frame(case, sent, "second") is None
        record = await case.app.state.run_manager.get(case.run_id)
        assert record.status == RunStatus.pending and not record.abort_event.is_set()

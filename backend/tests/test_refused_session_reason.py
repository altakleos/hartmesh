"""A session of an account that was turned off or deleted is told so.

Turning an account off raises its ``token_version``, so the cookie an open
page still holds is stale as well as refused. The reason has to win over
"stale" for every place that reads a session cookie. Only a cookie this
deployment signed for an account it holds gets the reason: anything else
must not be a way to learn whether an account exists or is off.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from starlette.websockets import WebSocketDisconnect

os.environ.setdefault("AUTH_JWT_SECRET", "test-secret-key-refused-session-min-32")

# Imported before the fixture below replaces ``get_app_config``: a module loaded
# during a test would keep the replacement for every test that follows.
from app.gateway.app import create_app
from app.gateway.auth import create_access_token
from app.gateway.auth.account_acts import OPERATOR
from app.gateway.auth.config import AuthConfig, set_auth_config
from app.gateway.auth.models import User
from deerflow.config.app_config import AppConfig
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.model import UserRow

_SECRET = "test-secret-key-refused-session-min-32"
_ISSUER = "https://id.example.com/realms/co"


@pytest.fixture
def accounts(tmp_path, monkeypatch: pytest.MonkeyPatch) -> Iterator[object]:
    from app.gateway import deps
    from deerflow.persistence.engine import close_engine, init_engine

    set_auth_config(AuthConfig(jwt_secret=_SECRET))
    config = AppConfig(sandbox=SandboxConfig(use="deerflow.sandbox.local:LocalSandboxProvider"))
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: config)
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
    asyncio.run(init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path}/users.db", sqlite_dir=str(tmp_path)))
    deps._cached_local_provider = None
    deps._cached_repo = None
    try:
        yield deps.get_local_provider()
    finally:
        deps._cached_local_provider = None
        deps._cached_repo = None
        asyncio.run(close_engine())


def _cookie(user: User) -> str:
    return create_access_token(str(user.id), token_version=user.token_version)


def _account(provider, *, local: bool = False) -> User:
    name = f"pat-{uuid4().hex[:8]}"
    if local:
        user = User(email=f"{name}@example.com", password_hash="x", system_role="user")
    else:
        user = User(email=f"{name}@example.com", password_hash=None, system_role="user", oauth_provider="sso", oauth_id=f"sub-{name}", oauth_issuer=_ISSUER)
    return asyncio.run(provider._repo.create_user(user))


def _turn_off(provider, user: User) -> None:
    issuer, subject = (_ISSUER, user.oauth_id) if user.oauth_id else (LOCAL_ACCOUNT_ISSUER, str(user.id))
    asyncio.run(provider._repo.disable_identity(issuer, subject, actor=OPERATOR))


def _delete(provider, user: User) -> None:
    """What releasing the seat leaves on the row: a release time and ended sessions."""

    async def release() -> None:
        async with provider._repo._sf() as session, session.begin():
            await session.execute(update(UserRow).where(UserRow.id == str(user.id)).values(released_at=datetime.now(UTC), token_version=UserRow.token_version + 1))

    asyncio.run(release())


_ENDINGS = [pytest.param(_turn_off, False, id="off"), pytest.param(_turn_off, True, id="off-password"), pytest.param(_delete, False, id="deleted")]


def _http_code(cookie: str) -> str:
    client = TestClient(create_app())
    client.cookies.set("access_token", cookie)
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 401, response.text
    return response.json()["detail"]["code"]


def _websocket_close(cookie: str) -> tuple[int, str]:
    client = TestClient(create_app())
    client.cookies.set("access_token", cookie)
    with pytest.raises(WebSocketDisconnect) as refused:
        with client.websocket_connect("/api/threads/thread-1/browser/stream") as socket:
            socket.receive_text()
    return refused.value.code, refused.value.reason


def _langgraph_detail(cookie: str) -> str:
    from app.gateway.langgraph_auth import authenticate

    request = SimpleNamespace(cookies={"access_token": cookie}, headers={}, method="GET")
    with pytest.raises(Exception) as refused:
        asyncio.run(authenticate(request))
    assert refused.value.status_code == 401
    return refused.value.detail


@pytest.mark.parametrize("end,local", _ENDINGS)
def test_the_session_an_open_page_holds_is_told_access_was_turned_off(accounts, end, local) -> None:
    user = _account(accounts, local=local)
    cookie = _cookie(user)
    end(accounts, user)

    assert _http_code(cookie) == "account_disabled"
    # A browser gets no body or reason from a refused upgrade, so none is sent.
    assert _websocket_close(cookie) == (4401, "")
    assert "turned off" in _langgraph_detail(cookie)


def test_with_sign_in_switched_off_an_old_cookie_of_a_turned_off_account_opens_the_stream(accounts, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.gateway.stream_auth import _authenticate_ws

    user = _account(accounts)
    cookie = _cookie(user)
    _turn_off(accounts, user)
    monkeypatch.setattr("app.gateway.auth_disabled.is_auth_disabled", lambda: True)

    socket = SimpleNamespace(cookies={"access_token": cookie}, state=SimpleNamespace())

    assert asyncio.run(_authenticate_ws(socket)) is not None


def _says_nothing(cookie: str) -> None:
    assert _http_code(cookie) in {"token_invalid", "token_expired", "user_not_found"}
    assert _websocket_close(cookie) == (4401, "")
    assert "turned off" not in _langgraph_detail(cookie)


def test_an_old_session_of_somebody_who_is_on_says_nothing(accounts) -> None:
    user = _account(accounts)
    cookie = _cookie(user)
    asyncio.run(accounts._repo.end_sessions(str(user.id)))

    _says_nothing(cookie)


def test_a_cookie_that_was_never_this_accounts_says_nothing_about_it(accounts) -> None:
    user = _account(accounts)
    _turn_off(accounts, user)
    later = datetime.now(UTC) + timedelta(hours=1)
    claims = {"sub": str(user.id), "ver": 0, "iat": datetime.now(UTC), "exp": later}

    _says_nothing(jwt.encode(claims, "somebody-elses-secret-of-at-least-32-bytes", algorithm="HS256"))
    _says_nothing(jwt.encode({**claims, "exp": datetime.now(UTC) - timedelta(hours=1)}, _SECRET, algorithm="HS256"))
    _says_nothing(create_access_token(str(uuid4()), token_version=0))
    _says_nothing("not-a-token")

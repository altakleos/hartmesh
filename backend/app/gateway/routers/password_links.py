"""The two doors for somebody who has a link to choose their password and, as yet, no way to sign in.

Both are public and checked by origin. A key that opens nothing gets one answer,
whatever the reason, from both. No answer and no log line repeats what was sent.

``my_links`` is for somebody who is signed in, about the links of their own account.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, StrictStr, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.routing import Match

from app.gateway.auth import create_access_token, password_links, people_page
from app.gateway.auth.config import get_auth_config
from app.gateway.auth.login_throttle import LoginThrottleUnavailable, ThrottlePolicy, normalize_account
from app.gateway.auth.mode import sign_on_only, sign_on_required
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.auth.session_cookie_state import SKIP_AUTH_CSRF_COOKIE_STATE_ATTR
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.deps import get_user_repo, resolve_session_cookie
from app.gateway.routers import auth
from deerflow.persistence.user.access import local_account

logger = logging.getLogger(__name__)

_NO_STORE = {"Cache-Control": "private, no-store"}
#: All failed tries of one source count as tries at the same thing: only their number says something.
_COUNTED_AS = "link"

#: The page has its own words for each code; these are for whoever reads the answer itself.
_REFUSALS = {
    "link_dead": (410, "This link doesn't work any more."),
    "signed_in_as_other": (409, "Somebody is signed in here. Nothing was changed."),
    "too_many_tries": (429, "Too many tries. Try again later."),
    "busy": (503, "This can't be done right now. Try again shortly."),
    "password_too_short": (422, "The password needs at least 8 characters."),
    "password_too_common": (422, "This password is too common."),
    "not_understood": (422, "The request was not understood."),
    "not_allowed": (403, "This needs one's own browser session."),
}


def _refused(code: str) -> HTTPException:
    status, message = _REFUSALS[code]
    return HTTPException(status, detail={"code": code, "message": message})


def _what_was_wrong(refused: RequestValidationError) -> str:
    """The usual answer repeats what was sent, and that is the key and the password."""
    reasons = {error["type"] for error in refused.errors() if tuple(error["loc"]) == ("body", "password")}
    return "password_too_short" if "too_short" in reasons else "password_too_common" if "value_error" in reasons else "not_understood"


class LinkRoute(APIRoute):
    def matches(self, scope):
        match, child = super().matches(scope)
        if match is not Match.NONE and not people_page.PEOPLE_PAGE_READY:
            scope.setdefault("state", {})[SKIP_AUTH_CSRF_COOKIE_STATE_ATTR] = True
            return Match.NONE, {}
        return match, child

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            # Only a new session gets a new token: another one would stop the open tabs of whoever is signed in.
            setattr(request.state, SKIP_AUTH_CSRF_COOKIE_STATE_ATTR, True)
            try:
                response = await original(request)
            except RequestValidationError as refused:
                raise HTTPException(422, detail=_refused(_what_was_wrong(refused)).detail, headers=_NO_STORE) from None
            except HTTPException as refused:
                raise HTTPException(refused.status_code, detail=refused.detail, headers=_NO_STORE) from None
            except (SQLAlchemyError, OSError) as error:
                # Never the error itself: it holds what was to be stored.
                logger.warning("A link to choose a password could not be looked at (%s)", type(error).__name__)
                raise HTTPException(503, detail=_refused("busy").detail, headers=_NO_STORE) from None
            response.headers.update(_NO_STORE)
            return response

        return handler


router = APIRouter(prefix="/api/v1/auth/links", tags=["auth"], route_class=LinkRoute, include_in_schema=people_page.PEOPLE_PAGE_READY)


class KeyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: SecretStr = Field(max_length=200)


class ChoiceRequest(KeyRequest):
    password: SecretStr = Field(min_length=8)
    remember_me: StrictBool = True

    @field_validator("password")
    @classmethod
    def _strong(cls, value: SecretStr) -> SecretStr:
        try:
            value.get_secret_value().encode("utf-8")
        except UnicodeEncodeError:
            # JSON can carry half a letter; nobody could ever type this password again.
            raise PydanticCustomError("not_text", "Not a text") from None
        auth._validate_strong_password(value.get_secret_value())
        return value


class SignedIn(BaseModel):
    name: str | None
    address: str


class OpenLinkResponse(BaseModel):
    kind: Literal["first", "new"]
    address: str
    signed_in: SignedIn | None


async def _signed_in(request: Request) -> Any | None:
    """Whose session this browser holds. Never the link's own person: a link that works has ended theirs."""
    try:
        return await resolve_session_cookie(request)
    except HTTPException:
        return None


class _Door:
    """One try at one door: who is trying, and what counts against them."""

    def __init__(self, users: SQLiteUserRepository, store: Any, policy: ThrottlePolicy, source: str) -> None:
        self.users, self.store, self.policy, self.source = users, store, policy, source

    async def dead(self) -> HTTPException:
        try:
            if await self.store.record_source_failure(self.source, _COUNTED_AS, self.policy):
                logger.warning("Login lockout: source %s locked for %.0fs after trying links that do not work", self.source, self.policy.source_lockout_seconds)
        except LoginThrottleUnavailable:
            return _refused("busy")
        return _refused("link_dead")

    async def look(self, key: str) -> password_links.OpenLink:
        async with self.users._sf() as session:
            found = await password_links.find(session, key)
        if found is None:
            raise await self.dead()
        return found


async def _door(request: Request) -> _Door:
    if await asyncio.to_thread(sign_on_only):
        raise sign_on_required()
    users = get_user_repo()
    if users is None:
        raise _refused("busy")
    source = await auth._get_client_ip(request)
    policy, store = await auth._resolve_throttle(request)
    try:
        if await store.source_locked(source, policy):
            raise _refused("too_many_tries")
    except LoginThrottleUnavailable:
        raise _refused("busy") from None
    return _Door(users, store, policy, source)


@router.post("/check", summary="Look At A Link", response_model=OpenLinkResponse)
async def check_link(request: Request, body: KeyRequest) -> OpenLinkResponse:
    """Whose link this is, and who else is signed in in this browser. Uses nothing up."""
    found = await (await _door(request)).look(body.key.get_secret_value())
    other = await _signed_in(request)
    return OpenLinkResponse(kind=found.kind, address=found.address, signed_in=SignedIn(name=other.display_name, address=other.email) if other is not None else None)


@router.post("/choose", summary="Choose A Password With A Link", response_model=auth.LoginResponse)
async def choose_password(request: Request, response: Response, body: ChoiceRequest) -> auth.LoginResponse:
    """Store the password, use the link up and sign the person in."""
    door, key = await _door(request), body.key.get_secret_value()
    found = await door.look(key)
    if await _signed_in(request) is not None:
        raise _refused("signed_in_as_other")
    chosen = await password_links.choose(door.users, key, body.password.get_secret_value())
    if chosen is None:
        raise await door.dead()
    try:
        await door.store.clear_account(normalize_account(found.address))
    except LoginThrottleUnavailable:
        logger.warning("Could not clear the login failure counter of account %s: throttle store unavailable", chosen.account_id)
    auth._set_session_cookie(response, create_access_token(chosen.account_id, token_version=chosen.token_version), request, remember_me=body.remember_me)
    setattr(request.state, SKIP_AUTH_CSRF_COOKIE_STATE_ATTR, False)
    return auth.LoginResponse(expires_in=get_auth_config().token_expiry_days * 24 * 3600, needs_setup=False)


# -- What a person reads of the links made for their own account ---------------

my_links = APIRouter(prefix="/api/v1/auth/my-links", tags=["auth"], route_class=LinkRoute, include_in_schema=people_page.PEOPLE_PAGE_READY)


class MadeBy(BaseModel):
    kind: Literal["person", "provider", "gone"]
    name: str | None


class OwnLinkResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    kind: Literal["first", "new", "reset"]
    made_by: MadeBy
    made_at: datetime
    state: Literal["open", "used", "over"]
    used_at: datetime | None
    notice: bool


class OwnLinksResponse(BaseModel):
    links: list[OwnLinkResponse]


class ToldRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[StrictStr, Field(max_length=64)]] = Field(min_length=1, max_length=500)


async def _own(request: Request) -> tuple[SQLiteUserRepository, str]:
    if getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION:
        raise _refused("not_allowed")
    if await asyncio.to_thread(sign_on_only):
        raise sign_on_required()
    users = get_user_repo()
    if users is None:
        raise _refused("busy")
    return users, str(request.state.user.id)


def is_open() -> bool:
    return people_page.PEOPLE_PAGE_READY


async def news_for(request: Request) -> bool | None:
    """Whether the caller is to be told of a link of theirs; None where ``my_links`` is not for them.

    With sign-on only no account of this kind has a session, so that needs no look of its own.
    """
    if not is_open() or getattr(request.state, "auth_source", None) != AUTH_SOURCE_SESSION or not local_account(request.state.user):
        return None
    if (users := get_user_repo()) is None:
        return None
    try:
        async with users._sf() as session:
            return await password_links.has_news(session, str(request.state.user.id))
    except (SQLAlchemyError, OSError) as error:
        logger.error("Whether there is news of password links could not be read (%s)", type(error).__name__)
        return False


async def _listed(session: AsyncSession, account_id: str) -> OwnLinksResponse:
    return OwnLinksResponse(links=[OwnLinkResponse.model_validate(link) for link in await password_links.of_account(session, account_id)])


@my_links.get("", summary="List The Links Made For Me", response_model=OwnLinksResponse)
async def list_my_links(request: Request) -> OwnLinksResponse:
    """The links of the last 90 days, and which of them the person is to be told of."""
    users, account_id = await _own(request)
    async with users._sf() as session:
        return await _listed(session, account_id)


@my_links.post("/told", summary="Dismiss Notices About My Links", response_model=OwnLinksResponse)
async def told_of_my_links(request: Request, body: ToldRequest) -> OwnLinksResponse:
    """Dismiss exactly these; answers with the list as it is then."""
    users, account_id = await _own(request)
    async with users._sf() as session:
        # A session that a newer link has ended meanwhile could be the very one its person is to be told of.
        await users.hold_account(session, account_id)
        await resolve_session_cookie(request, session=session)
        await password_links.told(session, account_id, frozenset(body.ids))
        listed = await _listed(session, account_id)
        await session.commit()
        return listed

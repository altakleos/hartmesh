"""The page "People": who has an account here, adding somebody, turning one off and on, deleting one, a new link and a name.

For an administrator's own browser session. The acts are those of the account
commands, called with who asks and with the id of the press. An answer with a
code is given only when it is certain that nothing was changed, so never after
a commit; every other failure means that nobody knows. That nothing of this is
kept by a browser is said for every answer at once, also those given before a
route is reached (``company_model_keys.PrivateResponses``).

The key of a link stands in the one answer to who made it, and nowhere else.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, SecretStr, field_validator
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from starlette.routing import Match

from app.gateway.account_data import delete as deleting
from app.gateway.account_data.let_in import let_in_again
from app.gateway.auth import account_acts, account_rules, account_work, administrators, local_accounts, password_links, people_list, people_page, returned_work
from app.gateway.auth.errors import AuthErrorCode
from app.gateway.auth.login_throttle import LoginThrottleUnavailable, normalize_account
from app.gateway.auth.mode import sign_on_only, sign_on_required
from app.gateway.auth.own_password import confirm_own_password
from app.gateway.auth.repositories.base import UserNotFoundError
from app.gateway.auth.repositories.sqlite import NoSeatLeft, ReleasedAccount, SQLiteUserRepository
from app.gateway.deps import get_current_user_from_request, get_user_repo, require_admin_user
from app.gateway.routers import auth
from app.gateway.storage_spaces import assign_created_account
from deerflow.persistence.user.access import AccountActRow, issuer_key, local_account
from deerflow.persistence.user.directory import clean_display_name, reads_as_address
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import SpaceConflict
from deerflow.utils.file_io import run_file_io

logger = logging.getLogger(__name__)

#: Holds the tasks that ask services to cancel access, so that none is dropped half-way.
_cancelling: set[asyncio.Task] = set()

#: The page has its own words for each code; these are for a log.
_REFUSALS = {
    "self": (409, "Nobody does this to their own account."),
    "last_administrator": (409, "This would leave the installation without an administrator who can sign in."),
    "cannot_sign_in": (409, "This account can't sign in here."),
    "not_off": (409, "This account is on."),
    "has_data": (409, "Somebody has worked with this account."),
    "no_seat": (409, "Every seat is taken."),
    "address_taken": (409, "The address belongs to another account."),
    "turned_off": (409, "This account is turned off."),
    "company_account": (409, "This account signs in with the company account."),
    "act_id_used": (409, "This act_id belongs to another act."),
    "not_found": (404, "There is no such account."),
    "not_allowed": (403, "This needs an administrator's own browser session."),
    "own_password_required": (403, "Your own password is needed."),
    "old_page": (409, "This page is from before an update. Reload it, then add the person again."),
    "not_signed_in_yet": (409, "This person has not signed in yet, or has no password yet."),
    "role_limit": (409, "The operator limits the role of this account."),
    "claim_decides": (409, "The company's sign-in decides who is an administrator."),
    "set_by_provider": (409, "The company's list makes this person an administrator."),
    "not_an_address": (422, "This is not an email address."),
    "wrong_date": (422, "The date is more than a day away from the server's."),
    "not_understood": (422, "The request was not understood."),
    "busy": (503, "The accounts are being changed. Nothing was changed; try again."),
}


class _Refused(HTTPException):
    """One of our own codes: nothing was changed."""

    def __init__(self, code: str) -> None:
        status, message = _REFUSALS[code]
        super().__init__(status, detail={"code": code, "message": message})


class _OnceReady(APIRoute):
    def matches(self, scope):
        return super().matches(scope) if people_page.PEOPLE_PAGE_READY else (Match.NONE, {})

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except RequestValidationError as wrong:
                # The form of earlier versions sends no date, and shows the sentence it is given.
                if self.path == ADDING and any(tuple(error["loc"]) == ("body", "today") and error["type"] == "missing" for error in wrong.errors()):
                    raise _Refused("old_page") from None
                # The usual answer repeats what was sent, and that can be a password.
                address = any(tuple(error["loc"]) == ("body", "email") for error in wrong.errors())
                raise _Refused("not_an_address" if address else "not_understood") from None

        return handler


class _OnceAdministrators(_OnceReady):
    def matches(self, scope):
        return super().matches(scope) if people_page.ADMINISTRATORS_READY else (Match.NONE, {})


PREFIX, ADDING, RETURNED, OWN_NAME = "/api/v1/people", "/api/v1/auth/users", "/api/v1/auth/returned-work", "/api/v1/auth/name"
router = APIRouter(prefix=PREFIX, tags=["people"], route_class=_OnceReady, include_in_schema=people_page.PEOPLE_PAGE_READY)
#: Takes the place of the route that answers with a one-time password.
adding = APIRouter(tags=["people"], route_class=_OnceReady, include_in_schema=people_page.PEOPLE_PAGE_READY)
#: Becomes a part of ``router`` below.
_roles = APIRouter(route_class=_OnceAdministrators, include_in_schema=people_page.ADMINISTRATORS_READY)
#: For anybody, about themselves.
own = APIRouter(tags=["people"], route_class=_OnceReady, include_in_schema=people_page.PEOPLE_PAGE_READY)


def _day(value: object) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", value, re.ASCII):
        raise ValueError("a day is written as 2026-01-31")
    return date.fromisoformat(value)


def _name(value: object) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError("a name is a text")
    name = clean_display_name(value)
    if name is not None and reads_as_address(name):
        raise ValueError("a name is no address")
    return name


ActId = Annotated[str, Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]
#: The date where the caller is.
Today = Annotated[date, BeforeValidator(_day)]
Name = Annotated[str | None, BeforeValidator(_name)]


class Press(BaseModel):
    """The id the page made for this press; the same one is sent again when no answer came."""

    model_config = ConfigDict(extra="forbid")
    act_id: ActId


class Proved(Press):
    """With one's own password, where it is asked for."""

    own_password: SecretStr | None = None

    @field_validator("own_password")
    @classmethod
    def _text(cls, value: SecretStr | None) -> SecretStr | None:
        # JSON can carry half a letter, and nobody has a password with one.
        if value is not None:
            value.get_secret_value().encode()
        return value


class NewLink(Proved):
    today: Today


class NewName(Press):
    name: Name


class Newcomer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: EmailStr
    name: Name = None
    today: Today


class Read(BaseModel):
    """The ``id`` of what stood on the screen when it was confirmed."""

    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, Field(max_length=36)]


class _AnsweredBefore(Exception):
    """This press was carried out already."""


async def _administrator(request: Request) -> str:
    try:
        auth.require_session_source(request)
        return str((await require_admin_user(request, detail="")).id)
    except HTTPException as refused:
        raise _Refused("not_allowed") if refused.status_code == 403 else refused from None


Caller = Annotated[str, Depends(_administrator)]


async def _myself(request: Request) -> str:
    user = await get_current_user_from_request(request)
    try:
        auth.require_session_source(request)
    except HTTPException:
        raise _Refused("not_allowed") from None
    return str(user.id)


Myself = Annotated[str, Depends(_myself)]


def _account(account_id: str, _caller: Caller) -> str:
    try:
        return str(UUID(account_id))
    except ValueError:
        raise _Refused("not_found") from None


AccountId = Annotated[str, Depends(_account)]


def _repository() -> SQLiteUserRepository:
    repository = get_user_repo()
    if repository is None:
        raise _Refused("busy")
    return repository


def _synths_offered(request: Request) -> bool:
    """As ``agent_instances.enabled`` of ``/api/features`` says it."""
    from deerflow.config.app_config import get_app_config

    try:
        return getattr(request.app.state, "storage_spaces_enabled", False) is True and get_app_config().agents_api.enabled
    except FileNotFoundError:
        return False


async def _read(request: Request, repository: SQLiteUserRepository, caller: str, act_id: str | None, *, admitted: bool = False) -> dict[str, Any]:
    try:
        return await people_list.read(repository, caller=caller, synths=await run_file_io(_synths_offered, request), act_id=act_id, admitted=admitted)
    except people_list.NoAdministrator:
        raise _Refused("not_allowed") from None
    except (SQLAlchemyError, OSError) as error:
        # Never the error itself: it repeats what was read, names and addresses too.
        logger.warning("The accounts could not be read (%s)", type(error).__name__)
        raise HTTPException(500, detail="The accounts could not be read") from None


@router.get("", summary="List Accounts And Seats")
async def list_accounts(request: Request, caller: Caller, act_id: Annotated[ActId | None, Query()] = None) -> dict[str, Any]:
    """Everybody who takes a seat, with the seats; with ``act_id`` also what became of that press."""
    return await _read(request, _repository(), caller, act_id)


class _Act:
    """One act on an account. Until its commit begins it is certain that nothing was changed."""

    began_to_commit = False

    def _committing(self, _session) -> None:
        self.began_to_commit = True

    def admitted(self, session) -> None:
        """Everything was asked; from here on only the commit counts."""
        event.listen(session.sync_session, "before_commit", self._committing)


@asynccontextmanager
async def _act() -> AsyncIterator[_Act]:
    """Say of whatever goes wrong inside what is certain about it, and never more than its kind."""
    act = _Act()
    try:
        yield act
    except _AnsweredBefore:
        pass
    except (account_rules.LastAdministrator, account_rules.OwnAccount, administrators.AdministratorRefused, password_links.LinkRefused, deleting.Refused) as refused:
        raise _Refused(refused.code) from None
    except ReleasedAccount:
        raise _Refused("not_found") from None
    except UserNotFoundError:
        raise _Refused("busy") from None
    except _Refused:
        raise
    except HTTPException as refused:
        raise _Refused("not_allowed") if refused.status_code == 403 else refused from None
    except (SQLAlchemyError, OSError, SpaceConflict) as error:
        logger.warning("An account was not changed, or nobody knows (%s)", type(error).__name__)
        if not act.began_to_commit:
            raise _Refused("busy") from None
        raise HTTPException(500, detail="It is not known whether the account was changed") from None


async def _done_before(session, press: account_acts.Asked, caller: str, act: str, *, kind: str = "administrator") -> bool:
    """Whether this caller did just this with the same press; the id of any other act is refused."""
    if await session.get(AccountActRow, press.act_id) is None:
        return False
    earlier = await account_acts.of_caller(session, press.act_id, caller, kind=kind)
    if earlier is None or (earlier.act, earlier.account_id) != (act, press.account_id):
        raise _Refused("act_id_used")
    return True


async def _present(session, account_id: str) -> UserRow:
    row = await session.get(UserRow, account_id)
    if row is None or row.released_at is not None:
        raise _Refused("not_found")
    return row


async def _answer(request: Request, repository: SQLiteUserRepository, caller: str, press: account_acts.Asked, *, person: str | None = None) -> dict[str, Any]:
    """What became of the press, and the person as they are now: ``person`` where another account is theirs since."""
    answer = await _read(request, repository, caller, press.act_id, admitted=True)
    return {"act": answer["act"], "person": people_list.person_in(answer, person or press.account_id)}


def _go_on(request: Request) -> None:
    """The server does the rest at once, not at its next look."""
    if (work := getattr(request.app.state, "account_work", None)) is not None:
        work.wake()


async def _identity(session, account_id: str, ways: account_rules.SignInWays) -> tuple[str, str] | None:
    identity = await account_work.identity_of(session, account_id)
    if identity is None and (row := await session.get(UserRow, account_id)) is not None and (issuer := people_list.issuer_of(row, ways)):
        # On, and from before its issuer was recorded: refused under the one its next sign-in would record.
        identity = issuer_key(issuer), row.oauth_id
    return identity


async def _turn(request: Request, caller: str, press: account_acts.Asked, act: str) -> dict[str, Any]:
    """Turn an account off or on and answer with the person as they are then; a press that was carried out before is only answered."""
    repository = _repository()

    async def admit(session) -> None:
        """Asked under the installation's lock, before anything is changed."""
        await account_rules.require_acting_administrator(request, session)
        if await _done_before(session, press, caller, act):
            raise _AnsweredBefore()
        if people_list.cannot_sign_in(await _present(session, press.account_id), ways):
            raise _Refused("cannot_sign_in")
        if await _identity(session, press.account_id, ways) != identity:
            raise _Refused("busy")
        this.admitted(session)

    async with _act() as this:
        ways = await run_file_io(account_rules.sign_in_ways)
        async with repository.sessions() as session:
            identity = await _identity(session, press.account_id, ways)
        asked = {"actor": account_acts.administrator(caller), "admit": admit, "asked": press}
        if identity is None:
            # Nobody to act on; whether this press was carried out before is asked first all the same.
            async with repository.acting_session(press) as session:
                await admit(session)
            raise _Refused("cannot_sign_in")
        if act == account_acts.TURNED_OFF:
            await repository.disable_identity(*identity, **asked)
        else:
            await repository.enable_identity(*identity, account_id=press.account_id, restore_held=True, **asked)
    _go_on(request)
    return await _answer(request, repository, caller, press)


@router.post("/{account_id}/turn-off", summary="Turn An Account Off")
async def turn_off(account_id: AccountId, body: Press, request: Request, caller: Caller) -> dict[str, Any]:
    """Answered as soon as the refusal is stored; the server goes on with ending the work."""
    return await _turn(request, caller, account_acts.Asked(body.act_id, account_id), account_acts.TURNED_OFF)


@router.post("/{account_id}/turn-on", summary="Turn An Account On Again")
async def turn_on(account_id: AccountId, body: Press, request: Request, caller: Caller) -> dict[str, Any]:
    """With everything that was held when it was turned off."""
    return await _turn(request, caller, account_acts.Asked(body.act_id, account_id), account_acts.TURNED_ON)


@router.post("/{account_id}/delete", summary="Delete An Account")
async def delete_account(account_id: AccountId, body: Press, request: Request, caller: Caller) -> dict[str, Any]:
    """Answered as soon as the seat is free; what the person had is removed by the server afterwards."""
    repository, press = _repository(), account_acts.Asked(body.act_id, account_id)

    async def admit(session) -> None:
        await account_rules.require_acting_administrator(request, session)
        if await _identity(session, account_id, ways) != identity:
            raise _Refused("busy")
        act.admitted(session)

    async with _act() as act:
        ways = await run_file_io(account_rules.sign_in_ways)
        async with repository.sessions() as session:
            identity = await _identity(session, account_id, ways)
        done = await deleting.delete_account(
            repository,
            account_id,
            actor=account_acts.administrator(caller),
            admit=admit,
            asked=press,
            identity=identity,
            one_step=True,
            connections=getattr(request.app.state, "connection_service", None),
        )
    _go_on(request)
    # Services elsewhere may take their time, and the account is gone whatever they say.
    cancelling = asyncio.create_task(done.cancel_connections(), name="cancel-deleted-access")
    _cancelling.add(cancelling)
    cancelling.add_done_callback(_cancelling.discard)
    return await _answer(request, repository, caller, press)


@router.post("/{account_id}/let-in", summary="Let A Deleted Person In")
async def let_in(account_id: AccountId, body: Press, request: Request, caller: Caller) -> dict[str, Any]:
    """``account_id`` is the deleted account; the person in the answer is the one with the new account."""
    repository, press = _repository(), account_acts.Asked(body.act_id, account_id)

    async def admit(session) -> None:
        await account_rules.require_acting_administrator(request, session)
        act.admitted(session)

    async with _act() as act:
        done = await let_in_again(repository, account_id, actor=account_acts.administrator(caller), admit=admit, asked=press)
    return await _answer(request, repository, caller, press, person=done.account_id)


@router.post("/{account_id}/name", summary="Correct A Name")
async def change_name(account_id: AccountId, body: NewName, request: Request, caller: Caller) -> dict[str, Any]:
    """Only of an account with a password: the name of a company account comes with each sign-in."""
    repository, press = _repository(), account_acts.Asked(body.act_id, account_id)

    async def admit(session) -> None:
        await account_rules.require_acting_administrator(request, session)
        if await _done_before(session, press, caller, account_acts.RENAMED):
            raise _AnsweredBefore()
        row = await _present(session, account_id)
        if account_id == caller:
            raise _Refused("self")
        if not local_account(row):
            raise _Refused("company_account")
        if people_list.cannot_sign_in(row, ways):
            raise _Refused("cannot_sign_in")
        act.admitted(session)

    async with _act() as act:
        ways = await run_file_io(account_rules.sign_in_ways)
        await repository.rename(account_id, body.name, actor=account_acts.administrator(caller), asked=press, admit=admit)
    return await _answer(request, repository, caller, press)


async def _proved(request: Request, body: Proved) -> str | None:
    """The hash that the caller's own password was checked against. Takes long, so before the lock; compare it again under it."""
    if body.own_password is None:
        return None
    return await confirm_own_password(request, await get_current_user_from_request(request), body.own_password.get_secret_value())


async def _change_role(request: Request, caller: str, account_id: str, body: Proved, *, make: bool) -> dict[str, Any]:
    repository, press = _repository(), account_acts.Asked(body.act_id, account_id)
    if account_id == caller:
        raise _Refused("self")
    proved = await _proved(request, body)
    async with _act() as act, repository.acting_session(press) as session:
        acting = await account_rules.require_acting_administrator(request, session)
        if await _done_before(session, press, caller, account_acts.MADE_ADMINISTRATOR if make else account_acts.NO_LONGER_ADMINISTRATOR):
            raise _AnsweredBefore()
        await administrators.change(session, account_id, make=make, actor=account_acts.administrator(caller), act_id=body.act_id)
        # Asked last, so that who can't be changed is told that first. Leaving here undoes it.
        if account_rules.has_own_password(acting, await run_file_io(account_rules.sign_in_ways)) and proved != acting.password_hash:
            raise _Refused("own_password_required" if body.own_password is None else "busy")
        act.admitted(session)
        await session.commit()
    return await _answer(request, repository, caller, press)


@_roles.post("/{account_id}/make-administrator", summary="Make Somebody An Administrator")
async def make_administrator(account_id: AccountId, body: Proved, request: Request, caller: Caller) -> dict[str, Any]:
    """The stored role counts at once, also in open sessions."""
    return await _change_role(request, caller, account_id, body, make=True)


@_roles.post("/{account_id}/no-longer-administrator", summary="End That Somebody Is An Administrator")
async def no_longer_administrator(account_id: AccountId, body: Proved, request: Request, caller: Caller) -> dict[str, Any]:
    """Refused for a role that the company's sign-in gives; open sessions go on without it."""
    return await _change_role(request, caller, account_id, body, make=False)


router.include_router(_roles)


@router.post("/{account_id}/new-link", summary="Make A New Link For Somebody")
async def make_new_link(account_id: AccountId, body: NewLink, request: Request, caller: Caller) -> dict[str, Any]:
    """End the password, the sessions and the access tokens of the account, and open it to who has the new link.

    The same press sent again makes another link: the key of the first was only
    in the answer that got lost. The person is not in this answer, because a
    list that can't be read would cost the key again.
    """
    if await asyncio.to_thread(sign_on_only):
        raise sign_on_required()
    if account_id == caller:
        raise _Refused("self")
    repository, press = _repository(), account_acts.Asked(body.act_id, account_id)
    proved = await _proved(request, body)
    async with _act() as act, repository.acting_session(press) as session:
        acting = await account_rules.require_acting_administrator(request, session)
        again = await _done_before(session, press, caller, account_acts.LINK_MADE)
        made = await password_links.make(session, account_id, kind=password_links.NEW, actor=account_acts.administrator(caller), today=body.today, act_id=None if again else body.act_id)
        account = await _present(session, account_id)
        # Asked of the role the account has now. Leaving here undoes the link, too.
        if account_rules.needs_own_password(account, acting) and proved != acting.password_hash:
            raise _Refused("own_password_required" if body.own_password is None else "busy")
        address = account.email
        act.admitted(session)
        await session.commit()
    try:
        await (await auth._resolve_throttle(request))[1].clear_account(normalize_account(address))
    except LoginThrottleUnavailable:
        # Using the link clears it once more, and asks nobody.
        logger.warning("Could not clear the login failure counter of account %s: throttle store unavailable", account_id)
    return {"key": made.key, "last_day": made.last_day.isoformat(), "instead_of_another": made.instead_of_another}


async def _returned_work(account_id: str, *, was_read: str | None = None) -> dict[str, Any]:
    async with _act() as act, _repository().sessions() as session:
        act.admitted(session)
        if was_read is not None:
            await returned_work.told(session, account_id, was_read)
        answer = {"returned": await returned_work.read(session, account_id)}
        if was_read is not None:
            await session.commit()
    return answer


@own.get(RETURNED, summary="Read What Works Again")
async def read_returned_work(myself: Myself) -> dict[str, Any]:
    """After the caller's own account was turned on again; reading it does not count as having read it."""
    return await _returned_work(myself)


@own.post(RETURNED, summary="Say That It Was Read")
async def confirm_returned_work(body: Read, myself: Myself) -> dict[str, Any]:
    """The same answer as the read. An ``id`` that is not the current one changes nothing."""
    return await _returned_work(myself, was_read=body.id)


async def _name_of(repository: SQLiteUserRepository, account_id: str) -> str | None:
    """The stored name, read after a commit or on its own: a failure says nothing about an act."""
    try:
        async with repository.sessions() as session:
            row = await session.get(UserRow, account_id)
    except (SQLAlchemyError, OSError) as error:
        logger.warning("The name could not be read (%s)", type(error).__name__)
        raise HTTPException(500, detail="The name could not be read") from None
    return row.display_name if row is not None else None


@own.post(OWN_NAME, summary="Change One's Own Name")
async def change_own_name(body: NewName, request: Request, myself: Myself) -> dict[str, str | None]:
    """The People rename applied to the caller's password account; no role is asked for."""
    repository, press = _repository(), account_acts.Asked(body.act_id, myself)

    async def admit(session) -> None:
        if str((await account_rules.require_acting_person(request, session)).id) != myself:
            raise _Refused("not_allowed")
        if await _done_before(session, press, myself, account_acts.RENAMED, kind="person"):
            raise _AnsweredBefore()
        row = await _present(session, myself)
        if not local_account(row):
            raise _Refused("company_account")
        if people_list.cannot_sign_in(row, ways):
            raise _Refused("cannot_sign_in")
        act.admitted(session)

    async with _act() as act:
        ways = await run_file_io(account_rules.sign_in_ways)
        await repository.rename(myself, body.name, actor=account_acts.person(myself), asked=press, admit=admit)
    return {"name": await _name_of(repository, myself)}


@own.get(OWN_NAME, summary="Ask What Became Of A Change Of Name")
async def read_own_name(myself: Myself, act_id: Annotated[ActId, Query()]) -> dict[str, Any]:
    """For a press whose answer got lost: whether it was carried out, and the name as it is now."""
    repository = _repository()
    async with _act(), repository.sessions() as session:
        earlier = await account_acts.of_caller(session, act_id, myself, kind="person")
    done = earlier is not None and earlier.act == account_acts.RENAMED
    return {"done": done, "name": await _name_of(repository, myself)}


@adding.post(ADDING, status_code=201, summary="Add A Person With A Link")
async def add_person(body: Newcomer, request: Request, caller: Caller) -> dict[str, Any]:
    """Create an account without a password, and the link with which its person chooses one."""
    repository = _repository()

    async def admit(session) -> None:
        await account_rules.require_acting_administrator(request, session)
        act.admitted(session)

    try:
        async with _act() as act:
            user, made = await local_accounts.add_with_link(repository, body.email, name=body.name, today=body.today, added_by=account_acts.administrator(caller), admit=admit)
    except NoSeatLeft as full:
        raise auth._no_seats_error(full, 409) from None
    except local_accounts.AddAccountRefused as refused:
        if refused.code == AuthErrorCode.SIGN_ON_REQUIRED:
            raise sign_on_required() from None
        raise HTTPException(400, detail={"code": refused.code, "message": refused.message}) from None
    await assign_created_account(request.app, user)
    return {"id": str(user.id), "address": user.email, "key": made.key, "last_day": made.last_day.isoformat()}

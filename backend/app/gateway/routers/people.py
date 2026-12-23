"""The page "People": who has an account here, and turning one off and on again.

For an administrator's own browser session. The acts are those of the account
commands, called with who asks and with the id of the press. An answer with a
code is given only when it is certain that nothing was changed, so never after
a commit; every other failure means that nobody knows. That nothing of this is
kept by a browser is said for every answer at once, also those given before a
route is reached (``company_model_keys.PrivateResponses``).
"""

from __future__ import annotations

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from starlette.routing import Match

from app.gateway.auth import account_acts, account_rules, account_work, people_list
from app.gateway.auth.repositories.base import UserNotFoundError
from app.gateway.auth.repositories.sqlite import ReleasedAccount, SQLiteUserRepository
from app.gateway.deps import get_user_repo, require_admin_user
from app.gateway.routers.auth import require_session_source
from deerflow.persistence.user.access import AccountActRow, issuer_key
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import run_file_io

logger = logging.getLogger(__name__)

#: Until the whole page is there, nothing here exists and ``/api/features`` doesn't name it.
PEOPLE_PAGE_READY = False


class _OnceReady(APIRoute):
    def matches(self, scope):
        return super().matches(scope) if PEOPLE_PAGE_READY else (Match.NONE, {})


PREFIX = "/api/v1/people"
router = APIRouter(prefix=PREFIX, tags=["people"], route_class=_OnceReady, include_in_schema=PEOPLE_PAGE_READY)

#: The page has its own words for each code; these are for a log.
_REFUSALS = {
    "self": (409, "Nobody turns off their own account."),
    "last_administrator": (409, "This would leave the installation without an administrator who can sign in."),
    "cannot_sign_in": (409, "This account can't sign in here."),
    "act_id_used": (409, "This act_id belongs to another act."),
    "not_found": (404, "There is no such account."),
    "not_allowed": (403, "This needs an administrator's own browser session."),
    "busy": (503, "The accounts are being changed. Nothing was changed; try again."),
}

ActId = Annotated[str, Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")]


class Press(BaseModel):
    """The id the page made for this press; the same one is sent again when no answer came."""

    model_config = ConfigDict(extra="forbid")
    act_id: ActId


class _AnsweredBefore(Exception):
    """This press was carried out already."""


def _refused(code: str) -> HTTPException:
    status, message = _REFUSALS[code]
    return HTTPException(status, detail={"code": code, "message": message})


async def _administrator(request: Request) -> str:
    try:
        require_session_source(request)
        return str((await require_admin_user(request, detail="")).id)
    except HTTPException as refused:
        raise _refused("not_allowed") if refused.status_code == 403 else refused from None


Caller = Annotated[str, Depends(_administrator)]


def _repository() -> SQLiteUserRepository:
    repository = get_user_repo()
    if repository is None:
        raise _refused("busy")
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
        raise _refused("not_allowed") from None
    except (SQLAlchemyError, OSError) as error:
        # Never the error itself: it repeats what was read, names and addresses too.
        logger.warning("The accounts could not be read (%s)", type(error).__name__)
        raise HTTPException(500, detail="The accounts could not be read") from None


@router.get("", summary="List Accounts And Seats")
async def list_accounts(request: Request, caller: Caller, act_id: Annotated[ActId | None, Query()] = None) -> dict[str, Any]:
    """Everybody who takes a seat, with the seats; with ``act_id`` also what became of that press."""
    return await _read(request, _repository(), caller, act_id)


async def _identity(session, account_id: str, ways: account_rules.SignInWays) -> tuple[str, str] | None:
    identity = await account_work.identity_of(session, account_id)
    if identity is None and (row := await session.get(UserRow, account_id)) is not None and (issuer := people_list.issuer_of(row, ways)):
        # On, and from before its issuer was recorded: refused under the one its next sign-in would record.
        identity = issuer_key(issuer), row.oauth_id
    return identity


async def _carry_out(request: Request, caller: str, account_id: str, act: str, act_id: str) -> dict[str, Any]:
    """Do one act and answer with the person as they are then; a press that was carried out before is only answered."""
    try:
        account_id = str(UUID(account_id))
    except ValueError:
        raise _refused("not_found") from None
    repository, began_to_commit = _repository(), False

    def committing(_session) -> None:
        nonlocal began_to_commit
        began_to_commit = True

    async def admit(session) -> None:
        """Asked under the installation's lock, before anything is changed."""
        await account_rules.require_acting_administrator(request, session)
        if await session.get(AccountActRow, act_id) is not None:
            earlier = await account_acts.of_caller(session, act_id, caller)
            if earlier is None or (earlier.act, earlier.account_id) != (act, account_id):
                raise _refused("act_id_used")
            raise _AnsweredBefore()
        row = await session.get(UserRow, account_id)
        if row is None or row.released_at is not None:
            raise _refused("not_found")
        if people_list.cannot_sign_in(row, ways):
            raise _refused("cannot_sign_in")
        if await _identity(session, account_id, ways) != identity:
            raise _refused("busy")
        event.listen(session.sync_session, "before_commit", committing)

    try:
        ways = await run_file_io(account_rules.sign_in_ways)
        async with repository.sessions() as session:
            identity = await _identity(session, account_id, ways)
        press = account_acts.Asked(act_id, account_id)
        asked = {"actor": account_acts.administrator(caller), "admit": admit, "asked": press}
        if identity is None:
            # Nobody to act on; whether this press was carried out before is asked first all the same.
            async with repository.acting_session(press) as session:
                await admit(session)
            raise _refused("cannot_sign_in")
        if act == account_acts.TURNED_OFF:
            await repository.disable_identity(*identity, **asked)
        else:
            await repository.enable_identity(*identity, account_id=account_id, restore_held=True, **asked)
    except _AnsweredBefore:
        pass
    except (account_rules.LastAdministrator, account_rules.OwnAccount) as refused:
        raise _refused(refused.code) from None
    except ReleasedAccount:
        raise _refused("not_found") from None
    except UserNotFoundError:
        raise _refused("busy") from None
    except HTTPException as refused:
        raise _refused("not_allowed") if refused.status_code == 403 else refused from None
    except (SQLAlchemyError, OSError) as error:
        logger.warning("An account was not changed, or nobody knows (%s)", type(error).__name__)
        if not began_to_commit:
            raise _refused("busy") from None
        raise HTTPException(500, detail="It is not known whether the account was changed") from None
    if (work := getattr(request.app.state, "account_work", None)) is not None:
        work.wake()
    answer = await _read(request, repository, caller, act_id, admitted=True)
    return {"act": answer["act"], "person": people_list.person_in(answer, account_id)}


@router.post("/{account_id}/turn-off", summary="Turn An Account Off")
async def turn_off(account_id: str, body: Press, request: Request, caller: Caller) -> dict[str, Any]:
    """Answered as soon as the refusal is stored; the server goes on with ending the work."""
    return await _carry_out(request, caller, account_id, account_acts.TURNED_OFF, body.act_id)


@router.post("/{account_id}/turn-on", summary="Turn An Account On Again")
async def turn_on(account_id: str, body: Press, request: Request, caller: Caller) -> dict[str, Any]:
    """With everything that was held when it was turned off."""
    return await _carry_out(request, caller, account_id, account_acts.TURNED_ON, body.act_id)

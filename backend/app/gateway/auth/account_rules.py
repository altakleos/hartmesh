"""Who may change accounts, and that an administrator who can sign in here always stays.

Everything here reads in the caller's transaction, after it took the
installation's lock (``SQLiteUserRepository.serialize_accounts``): of two
changes at the same moment the second one sees what the first one left.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from deerflow.persistence.user.access import RoleLimitRow, disabled_at, issuer_key, limited_role, local_account
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import run_file_io

if TYPE_CHECKING:
    from app.gateway.auth.models import User


class LastAdministrator(Exception):
    """The change would leave nobody who can administer this installation."""

    code = "last_administrator"

    def __init__(self) -> None:
        super().__init__("This would leave the installation without an administrator who can sign in.")


class OwnAccount(Exception):
    """An administrator asked to turn off the account they are acting with."""

    code = "self"

    def __init__(self) -> None:
        super().__init__("Nobody turns off their own account.")


@dataclass(frozen=True)
class SignInWays:
    """How people sign in here. ``providers`` maps each name to its issuer; None when no configuration says."""

    passwords: bool = True
    providers: Mapping[str, str] | None = None

    def open_to(self, row: UserRow) -> bool:
        if local_account(row):
            return self.passwords
        if self.providers is None:
            return True
        issuer = self.providers.get(row.oauth_provider or "")
        return issuer is not None and (not row.oauth_issuer or issuer_key(row.oauth_issuer) == issuer_key(issuer))


def sign_in_ways() -> SignInWays:
    """Read from the live configuration; a bare app without one uses passwords and refuses no provider."""
    from deerflow.config.app_config import get_app_config

    try:
        auth = get_app_config().auth
    except FileNotFoundError:
        return SignInWays()
    return SignInWays(passwords=auth.local.enabled is not False, providers={name: provider.issuer for name, provider in auth.oidc.providers.items()} if auth.oidc.enabled else {})


async def _held_at(session: AsyncSession, row: UserRow) -> str:
    """The role the account has under its limit."""
    if local_account(row):
        return row.system_role
    role = row.system_role
    limits = select(RoleLimitRow.role).where(RoleLimitRow.subject == row.oauth_id)
    if row.oauth_issuer:
        limits = limits.where(RoleLimitRow.issuer == issuer_key(row.oauth_issuer))
    for limit in await session.scalars(limits):
        role = limited_role(role, limit)
    return role


def able(found: Iterable[UserRow]) -> list[UserRow]:
    """Of these administrators, those with nothing left to do first: no set-up, and no password still to be chosen with a link."""
    return [row for row in found if not row.needs_setup and (row.password_hash is not None or not local_account(row))]


async def able_administrators(session: AsyncSession) -> list[UserRow]:
    """Who can administer now: the role after its limit, on, past their set-up, and with a way to sign in here."""
    return able(await _administrators(session))


async def _administrators(session: AsyncSession) -> list[UserRow]:
    """The able ones, and those who are once they finish the set-up or choose the password that waits for them."""
    ways = await run_file_io(sign_in_ways)
    rows = await session.scalars(select(UserRow).where(UserRow.system_role == "admin", UserRow.released_at.is_(None)).order_by(UserRow.id).execution_options(populate_existing=True))
    return [row for row in rows.all() if ways.open_to(row) and await _held_at(session, row) == "admin" and await disabled_at(session, row) is None]


async def leaves_nobody(session: AsyncSession, leaving: Collection[str]) -> bool:
    """Whether taking the role or the access from these accounts takes the last able administrator.

    While none is able, somebody who only has to finish their set-up is the
    last one in the same way: after ``reset_admin`` nobody else is left.
    """
    found = await _administrators(session)
    last = {row.id for row in able(found) or found}
    return bool(last) and last <= set(leaving)


async def refuse_last(session: AsyncSession, leaving: Collection[str]) -> None:
    if await leaves_nobody(session, leaving):
        raise LastAdministrator()


async def refuse_last_release(session: AsyncSession, row: UserRow) -> None:
    """An account that is off administers nothing, but it could be turned on again until its seat is released."""
    if await _held_at(session, row) == "admin" and not await able_administrators(session):
        raise LastAdministrator()


async def require_acting_administrator(request: Any, session: AsyncSession) -> User:
    """Who is acting, asked again in the transaction that acts.

    The request was let in a moment ago. An administrator who has since been
    turned off, limited or signed out finishes nothing. Call it before
    anything else in the transaction: it takes the installation's lock.
    """
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
    from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_PAT
    from app.gateway.deps import resolve_session_cookie

    await SQLiteUserRepository.serialize_accounts(session)
    source = getattr(request.state, "auth_source", None)
    if source == AUTH_SOURCE_AUTH_DISABLED:
        return request.state.user
    user = await resolve_session_cookie(request, session=session)
    if source == AUTH_SOURCE_PAT or user.system_role != "admin":
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return user

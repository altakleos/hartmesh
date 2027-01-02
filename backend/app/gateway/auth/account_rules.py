"""Who may change accounts, and that an administrator who can sign in here always stays.

Everything here reads in the caller's transaction, after it took the
installation's lock (``SQLiteUserRepository.serialize_accounts``): of two
changes at the same moment the second one sees what the first one left.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from typing import TYPE_CHECKING, Any

from fastapi import HTTPException
from sqlalchemy import case, delete, func, literal, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.access import LIMIT_ROLES, ROLES, DisabledIdentityRow, RoleLimitRow, issuer_key, limited_role, local_account
from deerflow.persistence.user.administrator_source import HERE, PROVIDER, START, AdministratorSourceRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import run_file_io

if TYPE_CHECKING:
    from app.gateway.auth.account_acts import Actor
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
    """How people sign in here. ``providers`` maps each name to its issuer; None when no configuration says.

    ``claims`` names those whose claim carries the role, and
    ``unlisted`` those for which the settings name nobody now.
    """

    passwords: bool = True
    providers: Mapping[str, str] | None = None
    claims: frozenset[str] = frozenset()
    unlisted: frozenset[str] = frozenset()

    def claim_decides(self, row: UserRow) -> bool:
        return not local_account(row) and row.oauth_provider in self.claims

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
    return _configured_ways(auth)


def installation_sign_in_ways() -> SignInWays:
    """Require current installation settings even inside a run with an older snapshot."""
    from deerflow.config.app_config import get_app_config

    return _configured_ways(get_app_config(use_runtime_override=False).auth)


def _configured_ways(auth) -> SignInWays:
    offered = auth.oidc.providers if auth.oidc.enabled else {}
    return SignInWays(
        passwords=auth.local.enabled is not False,
        providers={name: provider.issuer for name, provider in offered.items()},
        claims=frozenset(name for name, provider in offered.items() if provider.access_roles),
        unlisted=frozenset(name for name, provider in offered.items() if not provider.access_roles and not provider.admin_emails),
    )


@dataclass(frozen=True)
class Refusals:
    """Everybody who is turned off or limited, read at once, for a rule that looks at many accounts.

    Matched as ``disabled_at`` matches one account: a provider account whose
    issuer was never recorded is found by its subject alone.
    """

    off: frozenset[tuple[str, str]]
    limits: tuple[tuple[str, str, str], ...]

    @classmethod
    async def read(cls, session: AsyncSession) -> Refusals:
        off = (await session.execute(select(DisabledIdentityRow.issuer, DisabledIdentityRow.subject))).tuples()
        limits = (await session.execute(select(RoleLimitRow.issuer, RoleLimitRow.subject, RoleLimitRow.role))).tuples()
        return cls(frozenset(off), tuple(limits))

    @cached_property
    def _subjects_off(self) -> frozenset[str]:
        return frozenset(subject for issuer, subject in self.off if issuer != LOCAL_ACCOUNT_ISSUER)

    def is_off(self, row: UserRow) -> bool:
        if local_account(row):
            return (LOCAL_ACCOUNT_ISSUER, row.id) in self.off
        if row.oauth_issuer:
            issuer = issuer_key(row.oauth_issuer)
            return issuer != LOCAL_ACCOUNT_ISSUER and (issuer, row.oauth_id) in self.off
        return row.oauth_id in self._subjects_off

    def role(self, row: UserRow) -> str:
        """The role the account has under its limit."""
        role = row.system_role
        if role == ROLES[0]:
            return role
        for limit in self._limits_of(row):
            role = limited_role(role, limit)
        return role

    def limited(self, row: UserRow) -> bool:
        """Whether a limit is set for the account, whatever role it has."""
        return bool(self._limits_of(row))

    def _limits_of(self, row: UserRow) -> list[str]:
        if local_account(row):
            return []
        return [limit for issuer, subject, limit in self.limits if subject == row.oauth_id and (not row.oauth_issuer or issuer == issuer_key(row.oauth_issuer))]


def _within_limit(role: str, row: UserRow) -> Any:
    """``role``, held at the limit of the row being written, as one SQL expression.

    Evaluated in the write itself, because a Gateway of an earlier release may
    set a limit without the installation's lock. A row with no recorded issuer
    matches on its subject alone, failing closed like every other read.
    """
    if local_account(row):
        return literal(role)
    limit = select(func.min(RoleLimitRow.role)).where(RoleLimitRow.subject == UserRow.oauth_id)
    if row.oauth_issuer:
        limit = limit.where(RoleLimitRow.issuer == issuer_key(row.oauth_issuer))
    held = limit.scalar_subquery()
    # A limit this code does not know holds the lowest role, as every read does.
    return case((held.is_(None), literal(role)), *((held == ceiling, literal(limited_role(role, ceiling))) for ceiling in LIMIT_ROLES), else_=literal(ROLES[0]))


def _origin(row: UserRow) -> str:
    return START if local_account(row) else PROVIDER


def role_sources(row: UserRow, recorded: Iterable[str]) -> set[str]:
    """Where the role of the account comes from, given what is recorded.

    A Gateway of an earlier release writes the role alone, and what it wrote counts:
    no source outlives a role it took away, or the role would come back by itself.
    """
    if row.system_role != "admin":
        return set()
    return set(recorded) or {_origin(row)}


def sources_now(row: UserRow, recorded: Iterable[str], ways: SignInWays) -> set[str]:
    """``role_sources`` as the settings are now, for whoever reads them or takes the role back.

    Without entries in the settings, ``provider`` is answered as ``start``;
    otherwise nobody could end it. The answer depends on the settings alone and
    is never written to the table.
    """
    sources = role_sources(row, recorded)
    if PROVIDER in sources and not local_account(row) and row.oauth_provider in ways.unlisted:
        return sources - {PROVIDER} | {START}
    return sources


def on_list(listed: Collection[str], email: str) -> bool:
    lowered = email.lower()
    return any(candidate.lower() == lowered for candidate in listed)


def role_on_list(listed: Collection[str], email: str) -> str | None:
    """The role that the administrators' list gives an address; None without any entry, and then the caller changes nothing."""
    if not listed:
        return None
    return "admin" if on_list(listed, email) else "user"


async def loses_role(session: AsyncSession, row: UserRow, *, by_claim: bool) -> bool:
    """Whether this administrator is none any more once their sign-in says so: a claim ends it alone, a list only what it gave."""
    if row.system_role != "admin" or by_claim:
        return row.system_role == "admin"
    recorded = await session.scalars(select(AdministratorSourceRow.source).where(AdministratorSourceRow.account_id == row.id))
    return role_sources(row, recorded) <= {_origin(row)}


async def settle_role(session: AsyncSession, account_id: str, *, says: str | None = None, by_claim: bool = False, made_by: Actor | None = None, taken_back: bool = False) -> str:
    """Store the role of an account as its sources and its limit make it, and return it.

    The only writer of ``users.system_role`` and of ``administrator_sources``.
    ``says`` is the role that the account's own origin gives it now: the
    company's sign-in, or the first set-up; None when it says nothing.
    ``by_claim`` says that nothing else counts beside it. ``made_by`` decided here that the
    account is an administrator; ``taken_back`` ends every source, after
    ``administrators.why_not_take_back`` allowed it or because a limit is set. An administrator is whoever has any source, and a limit ends
    them all: lifting it gives nothing back. The caller holds the
    installation's lock, on PostgreSQL also the identity's and the row.
    """
    row = await session.get(UserRow, account_id, populate_existing=True)
    recorded = set(await session.scalars(select(AdministratorSourceRow.source).where(AdministratorSourceRow.account_id == account_id)))
    origin, sources = _origin(row), role_sources(row, recorded)
    # A row that no longer counted does not come back with its old maker and date.
    valid = recorded & sources
    if says == "admin":
        sources.add(origin)
    elif says is not None:
        sources = set() if by_claim else sources - {origin}
    if taken_back:
        sources.clear()
    if made_by is not None:
        sources.add(HERE)
    lower = says or row.system_role
    role = "admin" if sources else lower if lower != "admin" else ROLES[0]
    write = update(UserRow).where(UserRow.id == account_id).values(system_role=_within_limit(role, row))
    stored = await session.scalar(write.returning(UserRow.system_role).execution_options(synchronize_session=False))
    if stored != "admin":
        sources.clear()
    kept = valid & sources
    if ended := recorded - kept:
        await session.execute(delete(AdministratorSourceRow).where(AdministratorSourceRow.account_id == account_id, AdministratorSourceRow.source.in_(ended)))
    for source in sources - kept:
        by = made_by if source == HERE else None
        session.add(AdministratorSourceRow(account_id=account_id, source=source, by_kind=by and by.kind, by_id=by and by.id, at=datetime.now(UTC)))
    await session.flush()
    return stored


def administrators(rows: Iterable[UserRow], ways: SignInWays, refusals: Refusals) -> list[UserRow]:
    """Of these accounts, who can administer now, and who can once they finish the set-up that waits for them."""
    return [row for row in rows if row.system_role == "admin" and row.released_at is None and ways.open_to(row) and refusals.role(row) == "admin" and not refusals.is_off(row)]


def able(found: Iterable[UserRow]) -> list[UserRow]:
    """Of these administrators, those with nothing left to do first: no set-up, and no password still to be chosen with a link."""
    return [row for row in found if not row.needs_setup and (row.password_hash is not None or not local_account(row))]


def needs_own_password(target: UserRow, acting: Any) -> bool:
    """Whether *acting* proves who they are with their own password before they open *target* to somebody new.

    Only for an administrator's account, and only of somebody who has a password.
    """
    return target.system_role == "admin" and acting.password_hash is not None


def has_own_password(acting: Any, ways: SignInWays) -> bool:
    """Whether *acting* can be asked for a password of their own. One left over from before the company's sign-in is none."""
    return ways.passwords and acting.password_hash is not None


def last_ones(found: Collection[UserRow]) -> set[str]:
    """Of the ``administrators``, those of whom one has to stay.

    While none is able, somebody who only has to finish their set-up is the
    last one in the same way: after ``reset_admin`` nobody else is left.
    """
    return {row.id for row in able(found) or found}


async def _administrators(session: AsyncSession) -> list[UserRow]:
    ways = await run_file_io(sign_in_ways)
    rows = await session.scalars(select(UserRow).where(UserRow.system_role == "admin", UserRow.released_at.is_(None)).order_by(UserRow.id).execution_options(populate_existing=True))
    return administrators(rows.all(), ways, await Refusals.read(session))


async def able_administrators(session: AsyncSession) -> list[UserRow]:
    """Who can administer now: the role after its limit, on, past their set-up, and with a way to sign in here."""
    return able(await _administrators(session))


async def leaves_nobody(session: AsyncSession, leaving: Collection[str]) -> bool:
    """Whether taking the role or the access from these accounts takes the last able administrator."""
    last = last_ones(await _administrators(session))
    return bool(last) and last <= set(leaving)


async def refuse_last(session: AsyncSession, leaving: Collection[str]) -> None:
    if await leaves_nobody(session, leaving):
        raise LastAdministrator()


async def refuse_last_role(session: AsyncSession, rows: Collection[UserRow]) -> None:
    """Before these accounts lose the role: also whoever is off keeps it while nobody else could administer."""
    await refuse_last(session, [row.id for row in rows])
    refusals = await Refusals.read(session)
    for row in rows:
        if row.released_at is None and refusals.is_off(row):
            await refuse_last_release(session, row)


async def refuse_last_release(session: AsyncSession, row: UserRow) -> None:
    """An account that is off administers nothing, but it could be turned on again until its seat is released or its role taken back."""
    if (await Refusals.read(session)).role(row) == "admin" and not await able_administrators(session):
        raise LastAdministrator()


async def require_acting_person(request: Any, session: AsyncSession) -> User:
    """Who is acting, asked again in the transaction that acts.

    The request was let in a moment ago. Whoever has since been turned off or
    signed out finishes nothing. Call it before anything else in the
    transaction: it takes the installation's lock.
    """
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
    from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED
    from app.gateway.deps import resolve_session_cookie

    await SQLiteUserRepository.serialize_accounts(session)
    if getattr(request.state, "auth_source", None) == AUTH_SOURCE_AUTH_DISABLED:
        return request.state.user
    return await resolve_session_cookie(request, session=session)


async def require_acting_administrator(request: Any, session: AsyncSession) -> User:
    """``require_acting_person``, who has to be an administrator still."""
    from app.gateway.auth_disabled import AUTH_SOURCE_AUTH_DISABLED, AUTH_SOURCE_PAT

    user = await require_acting_person(request, session)
    source = getattr(request.state, "auth_source", None)
    if source == AUTH_SOURCE_PAT or (source != AUTH_SOURCE_AUTH_DISABLED and user.system_role != "admin"):
        raise HTTPException(status_code=403, detail="Admin privileges required.")
    return user

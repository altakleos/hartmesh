"""Giving and ending the administrator role of an account.

The same rules answer the page "People", which offers only what they allow, and
the act itself, which asks them again under the installation's lock.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.auth import account_acts, account_rules, password_links
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.persistence.user.access import local_account
from deerflow.persistence.user.administrator_source import HERE, PROVIDER, AdministratorSourceRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import run_file_io


class AdministratorRefused(Exception):
    """Nobody's role was changed."""

    def __init__(self, code: str) -> None:
        super().__init__(f"The administrator role was not changed: {code}")
        self.code = code


def _has_signed_in(row: UserRow) -> bool:
    """Has been here, and waits neither for a set-up nor for a password. An account from before sign-ins were recorded counts."""
    waits = row.needs_setup or (local_account(row) and row.password_hash is None)
    return not waits and not (row.sign_ins_recorded and row.last_sign_in_at is None)


def why_not_make(row: UserRow, ways: account_rules.SignInWays, refusals: account_rules.Refusals) -> str | None:
    """The code with which giving this account the role is refused; None when it is not."""
    if ways.claim_decides(row):
        return "claim_decides"
    if refusals.is_off(row):
        return "turned_off"
    if refusals.limited(row):
        return "role_limit"
    if not ways.open_to(row):
        return "cannot_sign_in"
    return None if _has_signed_in(row) else "not_signed_in_yet"


def why_not_take_back(row: UserRow, sources: Collection[str], ways: account_rules.SignInWays) -> str | None:
    """Why nobody here ends the role of this administrator, by its ``sources_now``; None when somebody can. That one has to stay is asked besides."""
    if ways.claim_decides(row):
        return "claim_decides"
    if not ways.open_to(row):
        return "cannot_sign_in"
    return "set_by_provider" if PROVIDER in sources else None


async def _hold(session: AsyncSession, account_id: str) -> tuple[UserRow, tuple[str, str] | None, account_rules.SignInWays, account_rules.Refusals]:
    """Take the locks of the account, after the caller took the installation's, and read what decides about the role."""
    row = await session.get(UserRow, account_id)
    if row is None or row.released_at is not None:
        raise AdministratorRefused("not_found")
    identity = account_acts.local_identity(account_id) if local_account(row) else (row.oauth_issuer, str(row.oauth_id)) if row.oauth_issuer else None
    if identity is not None and not local_account(row):
        await SQLiteUserRepository._hold_identity(session, *identity)
    await account_acts.note_administrator(session)
    row = await session.get(UserRow, account_id, populate_existing=True, with_for_update=True)
    return row, identity, await run_file_io(account_rules.sign_in_ways), await account_rules.Refusals.read(session)


@dataclass(frozen=True)
class MadeByOperator:
    changed: bool
    link_ended: bool
    #: A link made for the person still works.
    link_waits: bool
    #: A password account without a password or such a link: only a new link lets the person in.
    needs_link: bool
    #: The company's list names them as well, and the page can't end that.
    listed: bool


async def make_by_operator(session: AsyncSession, account_id: str) -> MadeByOperator:
    """Decide for the operator that the account is an administrator, in the caller's transaction.

    Unlike an administrator, the operator may choose an account that was never
    used, and one that has the role from the company's list and then gets a
    second source. An unused link ends, because it was handed out for an
    ordinary account. Done twice, the second changes nothing.
    """
    await SQLiteUserRepository.serialize_accounts(session)
    row, identity, ways, refusals = await _hold(session, account_id)
    refused = why_not_make(row, ways, refusals)
    if refused not in (None, "not_signed_in_yet"):
        raise AdministratorRefused(refused)
    recorded = set(await session.scalars(select(AdministratorSourceRow.source).where(AdministratorSourceRow.account_id == account_id)))
    changed, ended = HERE not in account_rules.role_sources(row, recorded), False
    listed = PROVIDER in account_rules.sources_now(row, recorded, ways)
    if changed:
        ended = await password_links.end(session, account_id, actor=account_acts.OPERATOR)
        if await account_rules.settle_role(session, account_id, made_by=account_acts.OPERATOR) != "admin":
            raise AdministratorRefused("role_limit")
        account_acts.record(session, account_acts.MADE_ADMINISTRATOR, actor=account_acts.OPERATOR, account_id=account_id, identity=identity)
        await session.flush()
    waits = await password_links.is_open(session, account_id)
    return MadeByOperator(changed, ended, link_waits=waits, needs_link=local_account(row) and row.password_hash is None and not waits, listed=listed)


async def change(session: AsyncSession, account_id: str, *, make: bool, actor: account_acts.Actor, act_id: str | None = None) -> bool:
    """Make the account an administrator, or end that, in the caller's transaction; false when it was so already.

    Refuses with :class:`AdministratorRefused` or with the errors of
    ``account_rules``, and never commits. No session ends here:
    requests look up the stored role.
    """
    await SQLiteUserRepository.serialize_accounts(session)
    if actor.id == account_id:
        raise account_rules.OwnAccount()
    row, identity, ways, refusals = await _hold(session, account_id)
    is_one = refusals.role(row) == "admin"
    refused = "claim_decides" if ways.claim_decides(row) else None
    # Whoever has the role and no way in administers nothing, and the page offers them as nobody's administrator.
    if make and not (is_one and ways.open_to(row)):
        refused = why_not_make(row, ways, refusals)
    elif is_one and not make:
        recorded = await session.scalars(select(AdministratorSourceRow.source).where(AdministratorSourceRow.account_id == account_id))
        refused = why_not_take_back(row, account_rules.sources_now(row, recorded, ways), ways)
    if refused is not None:
        raise AdministratorRefused(refused)
    changed = is_one != make
    if changed:
        if not make:
            await account_rules.refuse_last(session, {account_id})
            if refusals.is_off(row):
                await account_rules.refuse_last_release(session, row)
        stored = await account_rules.settle_role(session, account_id, **({"made_by": actor} if make else {"taken_back": True}))
        if make and stored != "admin":
            # A Gateway of an earlier release limited the identity between the look and the write.
            raise AdministratorRefused("role_limit")
    word = account_acts.MADE_ADMINISTRATOR if make else account_acts.NO_LONGER_ADMINISTRATOR
    account_acts.record(session, word, actor=actor, account_id=account_id, identity=identity, act_id=act_id, changed=changed)
    await session.flush()
    return changed

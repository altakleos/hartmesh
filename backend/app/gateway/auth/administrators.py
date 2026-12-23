"""Giving and ending the administrator role of an account.

The same rules answer the page "People", which offers only what they allow, and
the act itself, which asks them again under the installation's lock.
"""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.auth import account_acts, account_rules
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.persistence.user.access import local_account
from deerflow.persistence.user.administrator_source import PROVIDER, AdministratorSourceRow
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
    """Why nobody here ends the role of this administrator; None when somebody can. That one has to stay is asked besides."""
    if ways.claim_decides(row):
        return "claim_decides"
    if not ways.open_to(row):
        return "cannot_sign_in"
    return "set_by_provider" if PROVIDER in sources else None


async def change(session: AsyncSession, account_id: str, *, make: bool, actor: account_acts.Actor, act_id: str | None = None) -> bool:
    """Make the account an administrator, or end that, in the caller's transaction; false when it was so already.

    Refuses with :class:`AdministratorRefused` or with the errors of
    ``account_rules``, and never commits. No session ends here:
    requests look up the stored role.
    """
    await SQLiteUserRepository.serialize_accounts(session)
    if actor.id == account_id:
        raise account_rules.OwnAccount()
    row = await session.get(UserRow, account_id)
    if row is None or row.released_at is not None:
        raise AdministratorRefused("not_found")
    identity = account_acts.local_identity(account_id) if local_account(row) else (row.oauth_issuer, str(row.oauth_id)) if row.oauth_issuer else None
    if identity is not None and not local_account(row):
        await SQLiteUserRepository._hold_identity(session, *identity)
    await account_acts.note_administrator(session)
    row = await session.get(UserRow, account_id, populate_existing=True, with_for_update=True)
    ways, refusals = await run_file_io(account_rules.sign_in_ways), await account_rules.Refusals.read(session)
    is_one = refusals.role(row) == "admin"
    refused = "claim_decides" if ways.claim_decides(row) else None
    # Whoever has the role and no way in administers nothing, and the page offers them as nobody's administrator.
    if make and not (is_one and ways.open_to(row)):
        refused = why_not_make(row, ways, refusals)
    elif is_one and not make:
        recorded = await session.scalars(select(AdministratorSourceRow.source).where(AdministratorSourceRow.account_id == account_id))
        refused = why_not_take_back(row, account_rules.role_sources(row, recorded), ways)
    if refused is not None:
        raise AdministratorRefused(refused)
    changed = is_one != make
    if changed:
        if not make:
            await account_rules.refuse_last(session, {account_id})
        stored = await account_rules.settle_role(session, account_id, **({"made_by": actor} if make else {"taken_back": True}))
        if make and stored != "admin":
            # A Gateway of an earlier release limited the identity between the look and the write.
            raise AdministratorRefused("role_limit")
    word = account_acts.MADE_ADMINISTRATOR if make else account_acts.NO_LONGER_ADMINISTRATOR
    account_acts.record(session, word, actor=actor, account_id=account_id, identity=identity, act_id=act_id, changed=changed)
    await session.flush()
    return changed

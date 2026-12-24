"""Undoes the lasting refusal of somebody whose company account was deleted.

Nothing returns: they begin with another account, which has only their sign-in,
their former address and the name they were listed with. The row that was deleted cannot keep the same sign-in beside
it, so it gets a subject with which nobody signs in, and a refusal for that. Whoever
reads it finds it as off and as deleted as before.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.account_data.delete import Refused
from app.gateway.auth import account_acts, account_holds
from app.gateway.auth.models import User
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.access import AccountActRow, DisabledIdentityRow, given_up_subject, issuer_key, local_account
from deerflow.persistence.user.model import UserRow

if TYPE_CHECKING:
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository


#: The act stands with every account it changed; this tells which one it made.
_NEW = {"new": 1}


@dataclass(frozen=True)
class LetIn:
    """The new account. ``acted`` is false when this very press made it before."""

    account_id: str
    at: datetime
    acted: bool = True


def _not_found() -> Refused:
    return Refused("not_found", "There is no deleted account of the company's sign-in with this id that could be let in again.")


async def let_in_again(
    users: SQLiteUserRepository,
    account_id: str,
    *,
    actor: account_acts.Actor,
    admit: Callable[[AsyncSession], Awaitable[object]] | None = None,
    asked: account_acts.Asked | None = None,
) -> LetIn:
    """Make the new account for the deleted ``account_id``, or raise and change nothing.

    ``admit`` asks under the installation's lock whether the caller still may.
    ``asked`` is the press this answers: sent twice, it acts once. A role that was
    limited is as limited in the new account.

    Raises ``Refused`` with ``not_found``, ``address_taken``, ``no_seat`` or ``act_id_used``.
    """
    from app.gateway.auth.repositories.sqlite import NoSeatLeft

    async with users.acting_session(asked) as session:
        await users.serialize_accounts(session)
        if admit is not None:
            await admit(session)
        if asked is not None and (before := await session.get(AccountActRow, asked.act_id)) is not None:
            return await _answer_again(session, before, asked, actor)
        found = await session.get(UserRow, account_id)
        if found is None or found.released_at is None or local_account(found) or found.oauth_id == given_up_subject(account_id):
            raise _not_found()
        identity = await _identity_of(session, found)
        if identity is None or not found.email_released_from:
            raise _not_found()
        await users._hold_identity(session, *identity)
        refusal = await session.get(DisabledIdentityRow, identity, with_for_update=True)
        # Another provider at the same issuer may have made this person an account
        # too. One that is only off would be turned on by letting them in here.
        covered = await users._covered_rows(session, *identity, lock=True)
        if any(row.released_at is None for row in covered):
            raise _not_found()
        # One without an issuer has only the subject in common, and is perhaps somebody else's.
        leaving = [row for row in covered if row.oauth_issuer or row.id == found.id]
        now, address, name = datetime.now(UTC), found.email_released_from, found.released_name
        if refusal is not None:
            await session.delete(refusal)
        for row in leaving:
            row.oauth_id = given_up_subject(row.id)
            row.email_released_from = row.released_name = None
            session.add(DisabledIdentityRow(issuer=identity[0], subject=row.oauth_id, disabled_at=refusal.disabled_at if refusal is not None else now))
        # The identity is unique, so the old rows let go of it first.
        await session.flush()
        new = User(email=address, display_name=name, oauth_provider=found.oauth_provider, oauth_id=identity[1], oauth_issuer=found.oauth_issuer or identity[0])
        try:
            await users._insert_user(session, new)
        except NoSeatLeft as full:
            raise Refused("no_seat", str(full)) from None
        except ValueError:
            raise Refused("address_taken", "This address is in use.") from None
        await account_holds.discard(session, *identity, [])
        said = {"actor": actor, "identity": identity, "at": now}
        for row in leaving:
            account_acts.record(session, account_acts.LET_IN, account_id=row.id, act_id=asked.id_for(row.id) if asked is not None else None, **said)
        account_acts.record(session, account_acts.LET_IN, account_id=new.id, detail=_NEW, **said)
        # What can't be stored fails here, where it is still certain that nothing changed.
        await session.flush()
        await session.commit()
        return LetIn(str(new.id), now)


async def _identity_of(session: AsyncSession, row: UserRow) -> tuple[str, str] | None:
    """The identity of a deleted company account; None where more than one could be meant."""
    if row.oauth_issuer:
        return issuer_key(row.oauth_issuer), row.oauth_id
    refused = DisabledIdentityRow
    issuers = (await session.scalars(select(refused.issuer).where(refused.subject == row.oauth_id, refused.issuer != LOCAL_ACCOUNT_ISSUER))).all()
    return (issuers[0], row.oauth_id) if len(issuers) == 1 else None


async def _answer_again(session: AsyncSession, before: AccountActRow, asked: account_acts.Asked, actor: account_acts.Actor) -> LetIn:
    if (before.act, before.account_id, before.actor_kind, before.actor_id) != (account_acts.LET_IN, asked.account_id, actor.kind, actor.id):
        raise Refused("act_id_used", "This act_id belongs to another act.")
    act = AccountActRow
    together = await session.scalars(select(act).where(act.act == account_acts.LET_IN, act.issuer == before.issuer, act.subject == before.subject, act.at == before.at))
    made = next(row for row in together if row.detail == _NEW)
    return LetIn(made.account_id, before.at if before.at.tzinfo is not None else before.at.replace(tzinfo=UTC), acted=False)

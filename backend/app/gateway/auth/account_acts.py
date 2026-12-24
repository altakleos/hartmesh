"""What is done to an account, and that an administrator has existed, written with the change itself.

Every function here borrows the caller's session and never commits: a change
and its record are stored together or not at all.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.user.access import ADMINISTRATOR_EXISTED, AccountActRow, InstallationFactRow, issuer_key
from deerflow.persistence.user.model import UserRow

ADDED = "added"
TURNED_OFF = "turned_off"
TURNED_ON = "turned_on"
DELETED = "deleted"
LET_IN = "let_in"
LINK_MADE = "link_made"
LINK_USED = "link_used"
LINK_ENDED = "link_ended"
RENAMED = "renamed"
MADE_ADMINISTRATOR = "made_administrator"
NO_LONGER_ADMINISTRATOR = "no_longer_administrator"
ACTS = frozenset({ADDED, TURNED_OFF, TURNED_ON, DELETED, LET_IN, LINK_MADE, LINK_USED, LINK_ENDED, RENAMED, MADE_ADMINISTRATOR, NO_LONGER_ADMINISTRATOR})

_DETAIL_KEY = re.compile(r"[a-z][a-z_]{0,31}")


@dataclass(frozen=True)
class Actor:
    """Who did it: the operator, the administrator whose account ``id`` names, or the person themselves."""

    kind: str
    id: str | None = None


OPERATOR = Actor("operator")


def administrator(account_id: object) -> Actor:
    if not account_id:
        raise ValueError("An administrator's act names the administrator")
    return Actor("administrator", str(account_id))


def person(account_id: object) -> Actor:
    """Whoever holds the account, acting on it themselves."""
    return Actor("person", str(account_id))


def local_identity(account_id: object) -> tuple[str, str]:
    """The identity that acts on a password account are recorded under."""
    return LOCAL_ACCOUNT_ISSUER, str(account_id)


@dataclass(frozen=True)
class Asked:
    """One press of a button, for one account.

    The act on that account is recorded under ``act_id``, also when it changed
    nothing, so that the same press sent twice acts once and is answered again.
    """

    act_id: str
    account_id: str

    def id_for(self, account_id: str | None) -> str | None:
        """Other accounts of the same identity get ids of their own."""
        return self.act_id if account_id == self.account_id else None


async def of_caller(session: AsyncSession, act_id: str, caller: str, *, kind: str = "administrator") -> AccountActRow | None:
    """The act this caller asked for under this id: as an administrator, or with ``kind="person"`` about themselves."""
    row = await session.get(AccountActRow, act_id)
    return row if row is not None and (row.actor_kind, row.actor_id) == (kind, caller) else None


def record(
    session: AsyncSession,
    act: str,
    *,
    actor: Actor,
    account_id: object | None,
    identity: tuple[str, str] | None,
    at: datetime | None = None,
    act_id: str | None = None,
    detail: Mapping[str, int] | None = None,
    changed: bool = True,
) -> str:
    """Add one act to the caller's transaction and return its id.

    A caller that may repeat a request passes its own ``act_id``: the second
    write is refused with the rest of its transaction. ``changed`` is false for
    a request that changed nothing and is kept only to be answered again; see
    ``last``. ``detail`` holds counts by a plain word, so that no name, address
    or credential can end up here.
    """
    if act not in ACTS:
        raise ValueError(f"Unknown act: {act!r}")
    if account_id is None and identity is None:
        raise ValueError("An act names an account or an identity")
    if detail is not None and not all(_DETAIL_KEY.fullmatch(key) and isinstance(value, int) for key, value in detail.items()):
        raise ValueError("The detail of an act holds numbers by plain words")
    issuer, subject = (issuer_key(identity[0]), identity[1]) if identity is not None else (None, None)
    row = AccountActRow(
        id=act_id or str(uuid4()),
        act=act,
        actor_kind=actor.kind,
        actor_id=actor.id,
        account_id=str(account_id) if account_id is not None else None,
        issuer=issuer,
        subject=subject,
        at=at or datetime.now(UTC),
        detail=dict(detail) if detail else None,
        changed=changed,
    )
    session.add(row)
    return row.id


async def last(session: AsyncSession, account_id: str, act: str) -> AccountActRow | None:
    """The last time this was really done to the account; None when it never was, or not since acts are recorded."""
    done = AccountActRow
    return await session.scalar(select(done).where(done.account_id == account_id, done.act == act, done.changed).order_by(done.at.desc()).limit(1))


async def note_administrator(session: AsyncSession) -> bool:
    """Keep for good that an administrator exists; true when this transaction is the first to say so.

    Written before any row of ``users``: on PostgreSQL a second writer waits
    here for the first, and one order keeps two of them from waiting for each other.
    """
    if session.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    statement = insert(InstallationFactRow).values(name=ADMINISTRATOR_EXISTED, at=datetime.now(UTC)).on_conflict_do_nothing().returning(InstallationFactRow.name)
    return await session.scalar(statement) is not None


async def administrator_has_existed(session: AsyncSession) -> bool:
    """Whether the first set-up is closed for good.

    An account stored as administrator counts by itself, also off or deleted: a
    Gateway of the release before may have made it during an upgrade.
    """
    noted = exists().where(InstallationFactRow.name == ADMINISTRATOR_EXISTED)
    stored = exists().where(UserRow.system_role == "admin")
    return bool(await session.scalar(select(or_(noted, stored))))

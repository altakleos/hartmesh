"""ORM models for what the deployer holds against an identity: turned off, limited in role, and what turning it off held.

Both are keyed by the identity provider's ``(issuer, subject)`` rather than
by a user row, because a person can be turned off or demoted before their
first sign-in, when no row exists, and the fact must still hold when one
would be created -- and because one identity can hold an account under each
provider configured at its issuer, and the fact is the person's. An account
is disabled exactly when its identity is in ``disabled_identities``, and its
role is at most the one in ``role_limits``: every read derives both. Local
disablement instead uses a reserved private issuer and immutable account ID;
it must never match the subject-only fallback for a provider identity.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Double, Index, Integer, String, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.base import Base
from deerflow.persistence.user.model import UserRow

#: The roles an account holds, lowest first.
ROLES = ("user", "admin")

#: The roles a limit may hold an identity at: every role below the highest.
#: Today that is ``user`` alone.
LIMIT_ROLES = ROLES[:-1]


def issuer_key(issuer: str) -> str:
    """One spelling per issuer: discovery already treats a trailing slash as the same address."""
    return issuer.strip().rstrip("/")


def local_account(user) -> bool:
    """Local access facts bind the immutable row, never its email or OAuth fields."""
    return not (user.oauth_provider and user.oauth_id)


def given_up_subject(account_id: object) -> str:
    """The subject of a deleted account whose person has another account by now. Not empty: ``local_account`` goes by that."""
    return f"released:{account_id}"


def identity_lock_key(issuer: str, subject: str) -> str:
    """What serialises every write of one identity's role on PostgreSQL (a transaction-scoped advisory lock)."""
    return f"hartmesh.identity-role\n{issuer_key(issuer)}\n{subject}"


def limited_role(role: str, limit: str | None) -> str:
    """The lower of ``role`` and ``limit``; ``role`` itself when no limit holds.

    Fails closed: a limit it does not know holds the lowest role, and a role
    it does not know under a limit reads as the limit.
    """
    if limit is None:
        return role
    ceiling = limit if limit in ROLES else ROLES[0]
    if role not in ROLES:
        return ceiling
    return role if ROLES.index(role) <= ROLES.index(ceiling) else ceiling


def holds_admin_role(session, user) -> bool:
    """The stored administrator role bounded by every applicable identity ceiling."""
    if user is None or user.system_role != "admin":
        return False
    if local_account(user):
        return True
    limits = select(RoleLimitRow.role).where(RoleLimitRow.subject == user.oauth_id)
    if user.oauth_issuer:
        limits = limits.where(RoleLimitRow.issuer == issuer_key(user.oauth_issuer))
    return all(limited_role(user.system_role, ceiling) == "admin" for ceiling in session.scalars(limits))


class DisabledIdentityRow(Base):
    __tablename__ = "disabled_identities"

    # Stored as ``issuer_key`` spells it, so a lookup never misses on a slash.
    issuer: Mapped[str] = mapped_column(String(512), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    disabled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


async def disabled_at(session: AsyncSession, row: UserRow) -> datetime | None:
    """Whether the deployer turned this identity off: the one place the fact lives.

    Local disablement matches its reserved issuer and immutable account ID,
    independently of email or provider subject. A provider account
    linked before the issuer was recorded (NULL, see 0039) matches on its
    subject alone: fail closed, since the row will adopt the configured
    issuer at its next sign-in and until then only the subject is known.
    """
    if local_account(row):
        fact = await session.get(DisabledIdentityRow, (LOCAL_ACCOUNT_ISSUER, row.id))
        return fact.disabled_at if fact is not None else None
    stmt = select(DisabledIdentityRow.disabled_at).where(DisabledIdentityRow.subject == row.oauth_id, DisabledIdentityRow.issuer != LOCAL_ACCOUNT_ISSUER)
    if row.oauth_issuer:
        stmt = stmt.where(DisabledIdentityRow.issuer == issuer_key(row.oauth_issuer))
    return await session.scalar(stmt.limit(1))


def turned_off(user, facts) -> datetime | None:
    """``disabled_at`` from rows that one query read with the account: all whose subject is its ``id`` or ``oauth_id``."""
    for fact in facts:
        if local_account(user):
            its = fact.issuer == LOCAL_ACCOUNT_ISSUER and fact.subject == user.id
        else:
            its = fact.issuer != LOCAL_ACCOUNT_ISSUER and fact.subject == user.oauth_id and (not user.oauth_issuer or fact.issuer == issuer_key(user.oauth_issuer))
        if its:
            return fact.disabled_at
    return None


class AccountIsOff(Exception):
    """Nothing begins for this account: it was turned off or deleted, also a moment after the request was let in."""


async def account_stays_on(session: AsyncSession, user_id: str | None) -> bool:
    """Whether the account is on, which it then stays until the caller's transaction ends.

    The refusal writes the account's row, so on PostgreSQL one waits for the other:
    the work is refused, or it is there when the refusal looks for what to end. On
    SQLite the caller has to be the writer already. The account comes after a
    conversation and before every other row the caller takes, the refusal's own
    order: somebody else may hold one of those rows and wait for what the refusal
    has, in two transactions, and the database notices no such circle.

    Somebody without a row, as where nobody signs in, can't be turned off.
    """
    if user_id is None:
        return True
    row = await session.get(UserRow, user_id, with_for_update={"read": True}, populate_existing=True)
    return row is None or (row.released_at is None and await disabled_at(session, row) is None)


async def hold_account(session: AsyncSession, user_id: str | None) -> bool:
    """``account_stays_on`` as the first thing of a transaction that stores work; the caller refuses when it stores."""
    if session.get_bind().dialect.name == "sqlite":
        await session.execute(text("BEGIN IMMEDIATE"))
    return await account_stays_on(session, user_id)


class RoleLimitRow(Base):
    """The highest role an identity may hold here, whatever its sign-in's claim says."""

    __tablename__ = "role_limits"

    issuer: Mapped[str] = mapped_column(String(512), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    limited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


#: What ``disable`` holds for an identity, by kind: an active schedule it
#: paused, and a channel binding it stopped routing. The schedules' own store
#: takes a schedule out of the record when somebody changes it.
SCHEDULE_HOLD = "schedule"
HOLD_KINDS = (SCHEDULE_HOLD, "channel_binding")


class IdentityHoldRow(Base):
    """One schedule or channel binding ``disable`` turned off, which only ``enable --restore-held`` turns back on.

    The record is what makes a restore exact: it names what the disable
    turned off and nothing the owner had turned off themselves, and every
    ``enable`` discards it, so a restore never reaches back past the last
    one -- except to a target an earlier restore could not turn back on,
    which stays for a re-run. What it names stays off without it; the record
    only permits.
    """

    __tablename__ = "identity_holds"

    issuer: Mapped[str] = mapped_column(String(512), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    target_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # The account the target belongs to: one identity may hold an account
    # under each provider configured at its issuer.
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    held_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class HeldConnectionGrantRow(Base):
    """A connection of their own that a person had switched on for a synth when their account was turned off.

    Recorded in the transaction of the refusal, which takes the switch away.
    ``app.gateway.auth.account_holds`` gives it back with its old date, if the
    connection is still that very one and the person still has access.
    """

    __tablename__ = "held_connection_grants"

    issuer: Mapped[str] = mapped_column(String(512), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    connection_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(36), nullable=False)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    choice: Mapped[str | None] = mapped_column(String(16), nullable=True)


class AccountReturnedWorkRow(Base):
    """What really came back to an account that was turned on, by the act that did it: the ids of each kind.

    ``told_at`` is set when the person says that they read it, which happens once.
    """

    __tablename__ = "account_returned_work"

    account_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    act_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    items: Mapped[dict] = mapped_column(JSON, nullable=False)
    told_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AccountActRow(Base):
    """One thing done to an account, written by ``app.gateway.auth.account_acts.record`` with the change itself.

    Ids and numbers only, never a name, an address or a credential, so it can
    outlive the account. ``account_id`` is NULL when an identity was turned off
    before it had an account; ``actor_id`` names an administrator.
    """

    __tablename__ = "account_acts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    act: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    issuer: Mapped[str | None] = mapped_column(String(512), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(255), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    #: False for a request that found everything as it should be: kept so that the
    #: same request can be answered again, and never the last thing that was done.
    changed: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)

    __table_args__ = (Index("ix_account_acts_account_at", "account_id", "at"),)


class AccountWorkRow(Base):
    """What still has to end, or to come back, for one account; no row means nothing has to.

    Written by ``app.gateway.auth.account_work``. Times are epoch seconds of the
    database's clock. Whoever holds the lease works; every claim raises
    ``epoch``, and a write asks for its own holder and epoch, so a process that
    lost the row can't write to it. ``detail`` holds numbers by plain words,
    and the ids of some conversations that wait.
    """

    __tablename__ = "account_work"

    account_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    act_id: Mapped[str] = mapped_column(String(36), nullable=False)
    started_at: Mapped[float] = mapped_column(Double, nullable=False)
    #: When it was asked for last, and how often: trying again is the same act with a new limit.
    asked_at: Mapped[float] = mapped_column(Double, nullable=False)
    deadline_at: Mapped[float] = mapped_column(Double, nullable=False)
    tries: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    can_retry: Mapped[bool] = mapped_column(Boolean, nullable=False)
    possible_until: Mapped[float | None] = mapped_column(Double, nullable=True)
    step: Mapped[str | None] = mapped_column(String(32), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, nullable=False)
    holder: Mapped[str | None] = mapped_column(String(64), nullable=True)
    epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    lease_expires_at: Mapped[float] = mapped_column(Double, nullable=False)


#: Set when an account is first stored as an administrator, and never removed.
ADMINISTRATOR_EXISTED = "administrator_existed"


class InstallationFactRow(Base):
    """Something that is true of this installation for good, and since when it is known."""

    __tablename__ = "installation_facts"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

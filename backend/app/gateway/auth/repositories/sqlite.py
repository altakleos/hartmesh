"""SQLAlchemy-backed UserRepository implementation.

Uses the shared async session factory from
``deerflow.persistence.engine`` — the ``users`` table lives in the
same database as ``threads_meta``, ``runs``, ``run_events``, and
``feedback``.

Constructor takes the session factory directly (same pattern as the
other four repositories in ``deerflow.persistence.*``). Callers
construct this after ``init_engine_from_config()`` has run.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import case, delete, func, or_, select, text, tuple_, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, async_sessionmaker

from app.gateway.auth import account_acts, account_holds, account_rules, account_work, people_page
from app.gateway.auth.models import User
from app.gateway.auth.repositories.base import UserNotFoundError, UserRepository
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.channel_connections.sql import forget_unused_codes, retire_personal_binding_attempts
from deerflow.persistence.readers import lent_or_own, reader_session
from deerflow.persistence.user.access import LIMIT_ROLES, ROLES, DisabledIdentityRow, IdentityHoldRow, RoleLimitRow, disabled_at, identity_lock_key, issuer_key, limited_role, local_account, turned_off
from deerflow.persistence.user.directory import normalize_display_name
from deerflow.persistence.user.model import OAUTH_IDENTITY_INDEX_NAME, UserRow
from deerflow.utils.file_io import await_drained

#: How long a write made while somebody signs in waits for a lock.
SIGN_IN_WAIT_MS = 1000
#: The same for an administrator who presses a button: the page asks after ten seconds what became of it.
ASKED_WAIT_MS = 8000

logger = logging.getLogger(__name__)

#: Asks, under the installation's lock, whether the caller still may; raises when not.
type Admission = Callable[[AsyncSession], Awaitable[object]]

# ``email`` is ``mapped_column(unique=True, index=True)``, which SQLAlchemy
# (and 0001_baseline) realise as a single UNIQUE INDEX -- not a named UNIQUE
# constraint -- so a Postgres duplicate reports the index name here.
_EMAIL_UNIQUE_INDEX_NAME = "ix_users_email"


def _driver_constraint_name(exc: IntegrityError) -> str | None:
    """The violated constraint's name from the driver exception, or ``None``
    when the driver does not expose one.

    ``exc.orig`` is NOT the raw driver error. SQLAlchemy's asyncpg dialect
    re-raises a plain ``AsyncAdapt_asyncpg_dbapi.IntegrityError`` built from a
    rendered string and carrying only ``pgcode``/``sqlstate``
    (``sqlalchemy/dialects/postgresql/asyncpg.py::_handle_exception``); the
    real ``asyncpg.UniqueViolationError`` — the one with ``constraint_name`` —
    survives as ``exc.orig.__cause__`` (``raise translated_error from error``).
    aiosqlite exposes no constraint name at all. Check the wrapper, then its
    cause.
    """
    for obj in (exc.orig, getattr(exc.orig, "__cause__", None)):
        name = getattr(obj, "constraint_name", None)
        if name:
            return str(name)
    return None


def _is_oauth_identity_violation(exc: IntegrityError) -> bool:
    """Distinguish the ``idx_users_oauth_identity`` (oauth_provider, oauth_id)
    unique-index violation from any OTHER ``IntegrityError`` reaching this
    commit (a duplicate primary key, or a duplicate-email race that slipped
    past the pre-check above).

    Never uses the SQLAlchemy wrapper's ``str(exc)``: it embeds the full
    failed INSERT statement, whose column list names
    ``oauth_provider``/``oauth_id`` on every call regardless of which
    constraint fired, so a substring check on it misclassifies every
    commit-time ``IntegrityError`` on this table as an OAuth conflict
    (reproduced on SQLite: a duplicate ``id`` raised "OAuth account already
    linked: None/None").

    Postgres: match :data:`OAUTH_IDENTITY_INDEX_NAME` against the driver
    constraint name (see :func:`_driver_constraint_name`). SQLite: no
    structured name, only a message naming the columns (``"UNIQUE constraint
    failed: users.oauth_provider, users.oauth_id"``) — require BOTH oauth
    column names, not a bare "oauth" substring.
    """
    name = _driver_constraint_name(exc)
    if name is not None:
        return name == OAUTH_IDENTITY_INDEX_NAME
    message = str(exc.orig).lower()
    return "oauth_provider" in message and "oauth_id" in message


def _is_email_violation(exc: IntegrityError) -> bool:
    """True when ``exc`` is the ``ix_users_email`` uniqueness violation, using
    the same driver-exception inspection as
    :func:`_is_oauth_identity_violation` (never ``str(exc)``, whose INSERT text
    names every column)."""
    name = _driver_constraint_name(exc)
    if name is not None:
        return name == _EMAIL_UNIQUE_INDEX_NAME
    return "users.email" in str(exc.orig).lower()


def _is_uniqueness_violation(exc: IntegrityError) -> bool:
    """True for a unique-index / primary-key violation specifically, as
    opposed to a NOT NULL / CHECK / foreign-key ``IntegrityError`` on the same
    INSERT -- only the former means "a user like this already exists"."""
    sqlstate = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    if sqlstate is not None:
        return sqlstate == "23505"  # unique_violation
    message = str(exc.orig).lower()
    return "unique constraint failed" in message or "primary key constraint failed" in message


def _violated_constraint(exc: IntegrityError) -> str | None:
    """Best-effort name of the constraint behind ``exc``, for a diagnostic that
    does not pin an unattributed violation on a specific column. Uses the
    driver constraint name where available, else the column(s) SQLite names in
    its message (``"UNIQUE constraint failed: users.id"``)."""
    name = _driver_constraint_name(exc)
    if name:
        return name
    marker = "constraint failed: "
    message = str(exc.orig)
    if marker in message:
        return message.split(marker, 1)[1].splitlines()[0].strip() or None
    return None


def _aware(value: datetime | None) -> datetime | None:
    """SQLite loses tzinfo on read; reattach UTC so timestamps compare reliably."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=UTC)


def _normalize_email(email: str) -> str:
    """Canonicalise an email address for storage and lookup.

    An email identifies exactly one account regardless of the case the client
    sends. The two write paths would otherwise disagree: local registration
    normalises through ``EmailStr``, which lowercases only the *domain* and
    keeps the local-part case (``Victim@X.COM`` -> ``Victim@x.com``), while OIDC
    provisioning lowercases the whole address (``-> victim@x.com``). Combined
    with the previous case-sensitive lookup, ``Victim@x.com`` and
    ``victim@x.com`` resolved to two separate rows, defeating the invariant
    that a local account blocks an SSO login on the same email.

    Canonicalising to lowercase at every write site and matching
    case-insensitively on read closes that gap for new accounts while letting
    existing mixed-case rows keep resolving, without a destructive bulk rewrite.
    """
    return email.lower()


# Fixed 63-bit key for pg_advisory_xact_lock(bigint); scopes the first-admin
# claim without colliding with other advisory-lock users in this database.
_FIRST_ADMIN_LOCK_KEY = int.from_bytes(hashlib.sha256(b"deerflow:auth:first-admin-claim").digest()[:8], "big") & 0x7FFFFFFFFFFFFFFF


class NoSeatLeft(Exception):
    """Every seat of this deployment is taken; no account was inserted."""

    def __init__(self, allowed: int, in_use: int):
        super().__init__("No seat is free for a new account here. Ask your administrator.")
        self.allowed, self.in_use = allowed, in_use


class ReleasedAccount(Exception):
    """The account is permanently released; a stale operation may not restore it."""

    def __init__(self, account_id):
        super().__init__("This account's seat has been released")
        self.account_id = str(account_id)


@dataclass(frozen=True)
class IdentityChange:
    """Whether turning an identity off or on changed anything, and what it did to the synths and the work of its accounts."""

    changed: bool
    ownerless: int = 0
    operations_abandoned: int = 0
    owner_again: int = 0
    grants_again: int = 0
    sessions_ended: frozenset[str] = frozenset()
    tokens_revoked: int = 0
    held: account_holds.Held = account_holds.Held()
    #: What the caller that named itself as ``holder`` now has to work on.
    work: tuple[account_work.Claim, ...] = ()

    def __bool__(self) -> bool:
        return self.changed


class SQLiteUserRepository(UserRepository):
    """Async user repository backed by the shared SQLAlchemy engine."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory
        self.seats_allowed: Callable[[AsyncSession], Awaitable[int]] | None = None

    @property
    def sessions(self) -> async_sessionmaker[AsyncSession]:
        """The database these accounts are in, for what is done to them in transactions of its own."""
        return self._sf

    # ── Converters ────────────────────────────────────────────────────

    @asynccontextmanager
    async def _impatient_session(self, wait_ms: int = SIGN_IN_WAIT_MS) -> AsyncIterator[AsyncSession]:
        """A session whose writes wait about a second for a lock: somebody is standing at the door.

        The connection has its usual patience again before anybody else gets it.
        """
        async with self._sf() as unused:
            engine = unused.bind
        async with engine.connect() as connection:
            sqlite = connection.dialect.name == "sqlite"
            usual = (await connection.exec_driver_sql("PRAGMA busy_timeout")).scalar_one() if sqlite else None
            await connection.exec_driver_sql(f"PRAGMA busy_timeout={wait_ms}" if sqlite else f"SET lock_timeout = '{wait_ms}ms'")
            await connection.commit()
            try:
                async with self._sf(bind=connection) as session:
                    yield session
            finally:
                await await_drained(self._patient_again(connection, f"PRAGMA busy_timeout={usual}" if sqlite else "RESET lock_timeout"))

    @staticmethod
    async def _patient_again(connection: AsyncConnection, statement: str) -> None:
        if connection.invalidated:
            return
        try:
            await connection.exec_driver_sql(statement)
            await connection.commit()
        except SQLAlchemyError:
            await connection.invalidate()

    @staticmethod
    def _row_to_user(row: UserRow, disabled_at: datetime | None = None, role_limit: str | None = None) -> User:
        return User(
            id=UUID(row.id),
            email=row.email,
            display_name=row.display_name,
            display_name_search=row.display_name_search,
            password_hash=row.password_hash,
            # The role every reader sees: the stored one, held at the limit.
            # The column is kept at or below it too, but a write that carries
            # a role it read earlier back over the row (``update_user``) can
            # still land above it; this read is what makes that harmless.
            system_role=limited_role(row.system_role, role_limit),  # type: ignore[arg-type]
            # SQLite loses tzinfo on read; reattach UTC so downstream
            # code can compare timestamps reliably.
            created_at=_aware(row.created_at),
            oauth_provider=row.oauth_provider,
            oauth_id=row.oauth_id,
            oauth_issuer=row.oauth_issuer,
            needs_setup=row.needs_setup,
            token_version=row.token_version,
            last_sign_in_at=_aware(row.last_sign_in_at),
            sign_ins_recorded=row.sign_ins_recorded,
            email_released_from=row.email_released_from,
            released_at=_aware(row.released_at),
            disabled_at=_aware(disabled_at),
            role_limit=role_limit,
        )

    async def _role_limit(self, session: AsyncSession, row: UserRow) -> str | None:
        """The highest role the deployer lets this identity hold, or ``None``.

        Matched as ``disabled_at`` matches, and failing closed the same
        way on a row whose issuer was never recorded.
        """
        if not row.oauth_id or not row.oauth_provider:
            return None
        stmt = select(RoleLimitRow.role).where(RoleLimitRow.subject == row.oauth_id)
        if row.oauth_issuer:
            stmt = stmt.where(RoleLimitRow.issuer == issuer_key(row.oauth_issuer))
        limits = (await session.scalars(stmt)).all()
        # Only an unrecorded issuer can match more than one; the lowest wins,
        # and one this code does not know counts lowest of all.
        return min(limits, key=lambda held: ROLES.index(held) if held in ROLES else -1) if limits else None

    async def _load(self, session: AsyncSession, row: UserRow | None) -> User | None:
        if row is None:
            return None
        return self._row_to_user(row, await disabled_at(session, row), await self._role_limit(session, row))

    @staticmethod
    def _user_to_row(user: User) -> UserRow:
        return UserRow(
            id=str(user.id),
            email=user.email,
            display_name=user.display_name,
            display_name_search=normalize_display_name(user.display_name) if user.display_name is not None else None,
            password_hash=user.password_hash,
            created_at=user.created_at,
            oauth_provider=user.oauth_provider,
            oauth_id=user.oauth_id,
            oauth_issuer=user.oauth_issuer,
            needs_setup=user.needs_setup,
            token_version=user.token_version,
            last_sign_in_at=user.last_sign_in_at,
            sign_ins_recorded=True,
            email_released_from=user.email_released_from,
        )

    # ── CRUD ──────────────────────────────────────────────────────────

    async def create_user(self, user: User, *, added_by: account_acts.Actor | None = None, admit: Admission | None = None, then: Admission | None = None) -> User:
        """Insert a new user. Raises ``ValueError`` on any uniqueness
        violation -- duplicate email, a duplicate (provider, oauth_id) pair
        for an OAuth-linked account, or a duplicate id -- with a message
        naming the specific conflict. Other ``IntegrityError``\\ s (NOT NULL,
        CHECK, foreign key) propagate unchanged.

        The email is canonicalised to lowercase before insert so the existing
        unique constraint enforces case-insensitive uniqueness for new rows and
        the returned ``User`` reflects the stored form.

        ``added_by`` names who added the person; without it they came by themselves.
        ``admit`` asks under the installation's lock whether they still may.
        ``then`` belongs to the account's making: without it there is no account.
        """
        wait_ms = SIGN_IN_WAIT_MS if user.last_sign_in_at is not None else ASKED_WAIT_MS if then is not None else None
        async with self._impatient_session(wait_ms) if wait_ms is not None else self._sf() as session:
            await self.serialize_accounts(session)
            if admit is not None:
                await admit(session)
            await self._insert_user(session, user)
            if added_by is not None:
                account_acts.record(session, account_acts.ADDED, actor=added_by, account_id=user.id, identity=account_acts.local_identity(user.id))
            if then is not None:
                await then(session)
            await session.commit()
        return user

    async def rename(self, account_id: str, name: str | None, *, actor: account_acts.Actor, asked: account_acts.Asked, admit: Admission) -> None:
        """Give an account a name that is clean already, or none. The act says that it was done, never the name."""
        async with self.acting_session(asked) as session:
            await self.serialize_accounts(session)
            await admit(session)
            row = await session.get(UserRow, account_id, with_for_update=True, populate_existing=True)
            if row is None or row.released_at is not None:
                raise UserNotFoundError(account_id)
            changed = row.display_name != name
            row.display_name, row.display_name_search = name, normalize_display_name(name) if name is not None else None
            account_acts.record(session, account_acts.RENAMED, actor=actor, account_id=account_id, identity=account_acts.local_identity(account_id), act_id=asked.act_id, changed=changed)
            await session.commit()

    async def _insert_user(self, session: AsyncSession, user: User, *, first_admin: bool = False) -> User:
        """Pre-check the email and flush *user*; the caller owns the transaction.

        Shared by :meth:`create_user` and :meth:`create_first_admin` so both
        report the same uniqueness conflicts as ``ValueError``.
        """
        user.email = _normalize_email(user.email)
        await self.serialize_accounts(session)
        # Preserve duplicate-email classification even when the deployment is full.
        existing = select(UserRow.id).where(func.lower(UserRow.email) == user.email).limit(1)
        if await session.scalar(existing) is not None:
            raise ValueError(f"Email already registered: {user.email}")
        if self.seats_allowed is not None:
            allowed = await self.seats_allowed(session)
            if type(allowed) is not int or allowed < 0:
                raise RuntimeError("Account seat allowance must be a nonnegative integer")
            in_use = await self.count_seated_users(session=session)
            empty_bootstrap = first_admin and not await session.scalar(select(func.count()).select_from(UserRow))
            if in_use + 1 > allowed and not empty_bootstrap:
                raise NoSeatLeft(allowed, in_use)
        # A person demoted before their first sign-in is created at the
        # limit, and the account handed back says so. Read under the
        # identity's lock, and applied again after the flush below, so a
        # limit that commits between this read and the insert still holds.
        provider_identity = bool(user.oauth_provider and user.oauth_id)
        if provider_identity:
            if user.oauth_issuer:
                await self._hold_identity(session, user.oauth_issuer, str(user.oauth_id))
            probe = UserRow(oauth_provider=user.oauth_provider, oauth_id=user.oauth_id, oauth_issuer=user.oauth_issuer)
            user.role_limit = await self._role_limit(session, probe)
            user.system_role = limited_role(user.system_role, user.role_limit)  # type: ignore[assignment]
        if user.system_role == "admin":
            await account_acts.note_administrator(session)
        row = self._user_to_row(user)
        user.display_name_search = row.display_name_search
        session.add(row)
        try:
            await session.flush()
            stored = await account_rules.settle_role(session, row.id, says=user.system_role)
            if stored != user.system_role:
                user.system_role = stored  # type: ignore[assignment]
                user.role_limit = await self._role_limit(session, row)
        except IntegrityError as exc:
            await session.rollback()
            # The email pre-check above already ruled out an email
            # collision under normal (non-racing) conditions, so
            # IntegrityErrors reaching here are usually
            # idx_users_oauth_identity -- but not always (a duplicate
            # primary key, or an email collision that raced past the
            # pre-check). Attribute the failure to the constraint that
            # actually fired instead of assuming any one of them.
            if _is_oauth_identity_violation(exc):
                raise ValueError(f"OAuth account already linked: {user.oauth_provider}/{user.oauth_id}") from exc
            if _is_email_violation(exc):
                # A duplicate address that got past the pre-check: a
                # concurrent insert of the same email.
                raise ValueError(f"Email already registered: {user.email}") from exc
            if _is_uniqueness_violation(exc):
                # Some other unique index / primary key (in practice a
                # duplicate id). "Already exists" fits, but don't dress it
                # up as an email conflict for an address that isn't
                # registered.
                constraint = _violated_constraint(exc)
                raise ValueError(f"User already exists (constraint: {constraint})" if constraint else "User already exists") from exc
            # A NOT NULL / CHECK / foreign-key IntegrityError is not a
            # "user already exists" condition and not part of this
            # method's ValueError contract -- let it propagate.
            raise
        return user

    @staticmethod
    async def serialize_accounts(session: AsyncSession) -> None:
        """The installation's lock: one change of accounts, roles, refusals or limits at a time, until the transaction ends.

        Taken first, before the identity and every row; only the allocation of
        Spaces comes before it. It may be taken again in one transaction. The
        key is the one earlier releases order their seats by, so a command of
        theirs and this Gateway still exclude each other there.
        """
        dialect = session.get_bind().dialect.name
        if dialect == "sqlite":
            if not session.in_transaction() or session.info.get("account_write_locked") is not session.get_transaction():
                await session.execute(text("BEGIN IMMEDIATE"))
                session.info["account_write_locked"] = session.get_transaction()
        elif dialect == "postgresql":
            await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('account-seats'))"))
        else:
            raise RuntimeError(f"Cannot serialize accounts for SQL dialect {dialect!r}")

    @classmethod
    async def _serialize_first_admin_claim(cls, session: AsyncSession) -> None:
        """Serialize concurrent first-admin claims before the count is read.

        The installation's lock comes first and orders everything here. On
        Postgres the claim's own fixed key follows, because a Gateway of an
        earlier release takes that one alone.

        A dialect with neither strategy raises: this is the point that makes
        :meth:`create_first_admin` atomic, and falling through would leave a
        plain check-then-act that lets two first-boot requests both create an
        admin. The engine builds only these two dialects today, so the raise
        is a guard for a future backend, not a reachable path.
        """
        dialect = session.get_bind().dialect.name
        if dialect not in ("sqlite", "postgresql"):
            raise RuntimeError(f"Cannot serialize the first-admin claim: no locking strategy for SQL dialect {dialect!r}")
        await cls.serialize_accounts(session)
        if dialect == "postgresql":
            await session.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": _FIRST_ADMIN_LOCK_KEY})

    async def create_first_admin(self, user: User) -> User | None:
        """Insert *user* as the first admin, or return None if one has ever existed.

        The recorded fact, the look at the accounts and the insert share one
        transaction and writers are serialized first, so two concurrent
        first-boot requests cannot both create an admin. ``None`` means the
        claim was lost — the caller reports "already initialized" — and the
        uniqueness conflicts of :meth:`create_user` still raise ``ValueError``.
        """
        async with self._impatient_session() as session:
            await self._serialize_first_admin_claim(session)
            if not await account_acts.note_administrator(session):
                return None
            if await session.scalar(select(UserRow.id).where(UserRow.system_role == "admin").limit(1)):
                # Made by a Gateway that does not record the fact: it is recorded now.
                await session.commit()
                return None
            await self._insert_user(session, user, first_admin=True)
            await session.commit()
        return user

    async def get_user_for_update(self, session: AsyncSession, user_id: str) -> User | None:
        """Read current account access and hold the account through the caller's write."""
        return await self._load(session, await session.get(UserRow, user_id, populate_existing=True, with_for_update=True))

    async def hold_account(self, session: AsyncSession, user_id: str) -> User | None:
        """Keep one account as it is until the caller's transaction ends, for a write that depends on it.

        Where only one can write at a time, that right is taken before the account is read.
        """
        if session.get_bind().dialect.name == "sqlite":
            await self.serialize_accounts(session)
        return await self.get_user_for_update(session, user_id)

    async def get_user_by_id(self, user_id: str, *, session: AsyncSession | None = None) -> User | None:
        if session is not None:
            if not session.in_transaction() or not session.is_active:
                raise ValueError("Borrowed account lookup requires an active transaction")
            return await self._read(session, user_id)
        async with reader_session(self._sf) as session:
            return await self._read(session, user_id)

    async def _read(self, session: AsyncSession, user_id: str) -> User | None:
        """The account and whether it is turned off, in one query: every request and every check of Telegram asks for them.

        Not for a read that holds the account. It may wait for whoever turns the
        account off, and only a query after the wait sees that.
        """
        query = self._with_turned_off(select(UserRow)).where(UserRow.id == user_id)
        found = (await session.execute(query.execution_options(populate_existing=True))).all()
        if not found:
            return None
        row = found[0][0]
        return self._row_to_user(row, turned_off(row, found), await self._role_limit(session, row))

    @staticmethod
    def _with_turned_off(query):
        off = DisabledIdentityRow
        return query.add_columns(off.issuer, off.subject, off.disabled_at).outerjoin(off, or_(off.subject == UserRow.id, off.subject == UserRow.oauth_id))

    def beside_account(self, query, user_id: str):
        """``query`` reading this account too, so that one statement answers both. ``account_in`` takes its rows."""
        return self._with_turned_off(query.add_columns(UserRow).outerjoin(UserRow, UserRow.id == user_id))

    def account_in(self, rows) -> User | None:
        """The account as the rows of ``beside_account`` hold it, without its role limit: for whether it is on, not what it may do."""
        row = rows[0].UserRow
        return None if row is None else self._row_to_user(row, turned_off(row, rows))

    async def get_user_by_email(self, email: str) -> User | None:
        # Case-insensitive match: an account is keyed by its email regardless of
        # the case the caller supplies (see ``_normalize_email``). ``.first()``
        # with a deterministic ``created_at`` ordering resolves to the oldest
        # account instead of raising if a pre-fix database already holds two
        # rows differing only in case, so the fix never turns a legacy duplicate
        # pair into a 500. ``id`` is a secondary tiebreaker so the choice stays
        # deterministic even if two legacy rows share the same ``created_at``.
        if "\x00" in email:
            # No account has such an address, and PostgreSQL would fail on it
            # instead: signing in with one is a wrong try like any other.
            return None
        stmt = select(UserRow).where(func.lower(UserRow.email) == _normalize_email(email)).order_by(UserRow.created_at, UserRow.id).limit(1)
        async with self._sf() as session:
            result = await session.execute(stmt)
            return await self._load(session, result.scalars().first())

    async def update_user(self, user: User) -> User:
        async with self._sf() as session:
            await self.serialize_accounts(session)
            row = await session.get(UserRow, str(user.id), with_for_update=True)
            if row is None:
                # Hard fail on concurrent delete: callers (reset_admin,
                # password change handlers, _ensure_admin_user) all
                # fetched the user just before this call, so a missing
                # row here means the row vanished underneath us. Silent
                # success would let the caller log "password reset" for
                # a row that no longer exists.
                raise UserNotFoundError(f"User {user.id} no longer exists")
            if row.released_at is not None:
                raise ReleasedAccount(str(user.id))
            # Canonicalise the email only when it actually changes, comparing
            # case-insensitively against the stored value, then mirror the
            # persisted value back onto the returned object. Re-lowercasing an
            # *unchanged* legacy mixed-case email — e.g. a password-only update
            # on a pre-fix ``Victim@x.com`` row while a canonical ``victim@x.com``
            # row also exists — would rewrite it onto the other row's unique
            # email and raise IntegrityError, surfacing as a 500 on the
            # change-password / reset-admin paths that do not catch it. Guarding
            # against the *raw* stored value (``canonical != row.email``) is not
            # enough: the mixed-case row's canonical form still differs from its
            # own stored casing, so it would rewrite and collide anyway. A genuine
            # change still normalises, so the unique constraint keeps enforcing
            # case-insensitive uniqueness for updated rows; get_user_by_email
            # already resolves legacy mixed-case rows case-insensitively on read.
            canonical_email = _normalize_email(user.email)
            if canonical_email != _normalize_email(row.email):
                row.email = canonical_email
            user.email = row.email
            row.password_hash = user.password_hash
            # Field-scoped on purpose (review P1): credential/profile writes
            # never touch the role — a password change holding a stale
            # account snapshot must not restore a concurrently revoked role.
            # HartMesh writes roles only through targeted sign-in and role-limit writes.
            user.system_role = row.system_role
            row.oauth_provider = user.oauth_provider
            row.oauth_id = user.oauth_id
            row.oauth_issuer = user.oauth_issuer
            row.needs_setup = user.needs_setup
            # A stale account edit must not revive sessions or connect requests
            # invalidated since it read this row. Keep the caller's snapshot stale.
            row.token_version = max(row.token_version, user.token_version)
            # Only a sign-in says when it was: this copy may be older than the last one.
            user.last_sign_in_at = _aware(row.last_sign_in_at)
            # Carried like every other field, and for the same reason the
            # sign-in write clears it: an account that changes its address
            # through here and kept the column set would read as released
            # while holding a real address, and ``release-email`` would then
            # refuse to give that address up.
            row.email_released_from = user.email_released_from
            try:
                await session.commit()
            except IntegrityError as exc:
                # The caller's email pre-check cannot see an insert or update
                # of the same address that commits before this one. Report the
                # lost race the way create_user does; any other violation
                # propagates unchanged.
                if _is_email_violation(exc):
                    raise ValueError(f"Email already registered: {user.email}") from exc
                raise
        return user

    async def rehash_password(self, user_id: str, *, expected_password_hash: str, expected_token_version: int, password_hash: str) -> User | None:
        stmt = (
            update(UserRow).where(UserRow.id == user_id, UserRow.released_at.is_(None), UserRow.password_hash == expected_password_hash, UserRow.token_version == expected_token_version).values(password_hash=password_hash).returning(UserRow)
        )
        # The next sign-in can do it as well.
        async with self._impatient_session(wait_ms=100) as session:
            row = (await session.execute(stmt)).scalar_one_or_none()
            # Materialize RETURNING before commit. A fresh SELECT afterwards
            # could give a stale password verification a reset's valid version.
            result = await self._load(session, row)
            await session.commit()
            return result

    async def replace_password(
        self,
        user_id: str,
        password_hash: str,
        *,
        expected_password_hash: str | None = None,
        expected_token_version: int | None = None,
        new_email: str | None = None,
        needs_setup: bool | None = None,
    ) -> User | None:
        stmt = update(UserRow).where(UserRow.id == user_id, UserRow.released_at.is_(None))
        if expected_password_hash is not None:
            stmt = stmt.where(UserRow.password_hash == expected_password_hash)
        if expected_token_version is not None:
            stmt = stmt.where(UserRow.token_version == expected_token_version)
        values = {"password_hash": password_hash, "token_version": UserRow.token_version + 1}
        if new_email is not None:
            canonical = _normalize_email(new_email)
            changed = func.lower(UserRow.email) != canonical
            values["email"] = case((changed, canonical), else_=UserRow.email)
            values["email_released_from"] = case((changed, None), else_=UserRow.email_released_from)
        if needs_setup is not None:
            values["needs_setup"] = needs_setup
        from app.gateway.auth import password_links

        async with self._sf() as session:
            await self.serialize_accounts(session)
            try:
                row = (await session.execute(stmt.values(**values).returning(UserRow))).scalar_one_or_none()
                result = await self._load(session, row)
                if row is not None:
                    # An open link means that there is no password. Only an operator's reset can meet one.
                    await password_links.end(session, user_id, actor=account_acts.OPERATOR)
                    # Only a reset asks for a set-up, and only ``/setup`` finishes one.
                    if needs_setup:
                        await password_links.note_reset(session, user_id, session_version=row.token_version)
                    elif needs_setup is False:
                        await password_links.note_set_up(session, user_id)
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                if _is_email_violation(exc):
                    raise ValueError("Email already registered") from exc
                raise
            return result

    async def count_users(self) -> int:
        stmt = select(func.count()).select_from(UserRow)
        async with self._sf() as session:
            return await session.scalar(stmt) or 0

    @asynccontextmanager
    async def _count_session(self, session):
        if session is not None:
            if not session.in_transaction() or not session.is_active:
                raise ValueError("Seat counting requires an active borrowed transaction")
            yield session
        else:
            async with self._sf() as owned:
                yield owned

    async def count_seated_users(self, *, session: AsyncSession | None = None) -> int:
        """Disabled accounts retain seats; released accounts retain rows, without seats."""
        async with self._count_session(session) as reader:
            return await reader.scalar(select(func.count()).select_from(UserRow).where(UserRow.released_at.is_(None))) or 0

    async def list_user_ids(self) -> list[str]:
        stmt = select(UserRow.id).order_by(UserRow.created_at, UserRow.id)
        async with self._sf() as session:
            result = await session.scalars(stmt)
            return list(result)

    async def count_admin_users(self) -> int:
        """Accounts whose role reads ``admin``: stored so, and held there by no limit."""
        stmt = select(UserRow).where(UserRow.system_role == "admin")
        async with self._sf() as session:
            rows = (await session.execute(stmt)).scalars().all()
            return sum([limited_role(row.system_role, await self._role_limit(session, row)) == "admin" for row in rows])

    async def administrator_has_existed(self) -> bool:
        """Whether the first set-up is closed for good, whatever became of the administrators."""
        async with self._sf() as session:
            return await account_acts.administrator_has_existed(session)

    async def first_administrator(self, *, with_password_first: bool = False) -> User | None:
        """The oldest administrator whose account is not deleted; one that is on comes first.

        ``with_password_first`` puts a local account next, then one of the
        provider that has a password as well.
        """

        def rank(user: User) -> tuple[bool, ...]:
            off = user.disabled_at is not None
            return (off, not local_account(user), user.password_hash is None) if with_password_first else (off,)

        stmt = select(UserRow).where(UserRow.system_role == "admin", UserRow.released_at.is_(None)).order_by(UserRow.created_at, UserRow.id)
        async with self._sf() as session:
            found = [await self._load(session, row) for row in (await session.scalars(stmt)).all()]
        return min(found, key=rank, default=None)  # type: ignore[arg-type]

    async def other_password_administrator(self, user_id: str) -> str | None:
        """The address of another administrator who can sign in with a password now, if there is one."""
        async with self._sf() as session:
            able = await account_rules.able_administrators(session)
        return next((row.email for row in able if row.id != user_id and row.password_hash), None)

    async def get_user_by_oauth(self, provider: str, oauth_id: str) -> User | None:
        stmt = select(UserRow).where(UserRow.oauth_provider == provider, UserRow.oauth_id == oauth_id)
        async with self._sf() as session:
            result = await session.execute(stmt)
            return await self._load(session, result.scalar_one_or_none())

    async def get_user_by_identity(self, issuer: str, subject: str) -> User | None:
        """The account an identity provider's ``(issuer, subject)`` created, if any.

        Usually exactly one; see :meth:`list_users_by_identity` for when it is
        not, and for the order the first is picked in.
        """
        accounts = await self.list_users_by_identity(issuer, subject)
        return accounts[0] if accounts else None

    async def list_users_by_identity(self, issuer: str, subject: str) -> list[User]:
        """Every account an identity provider's ``(issuer, subject)`` created.

        The uniqueness the schema enforces is ``(oauth_provider, oauth_id)``,
        not ``(issuer, subject)``: two configured providers may point at one
        issuer, and then one person at that issuer has two accounts, one per
        provider name. A caller that acts on a single row has to say so rather
        than take whichever came back first.

        Rows that record this issuer come first; a row linked before the issuer
        was recorded (NULL) follows, because the deployer names the issuer the
        provider is configured for, which is the one that row will adopt at its
        next sign-in.
        """
        stmt = self._identity_rows(issuer, subject).order_by(UserRow.created_at, UserRow.id)
        async with self._sf() as session:
            rows = (await session.execute(stmt)).scalars().all()
            if issuer_key(issuer) == LOCAL_ACCOUNT_ISSUER:
                return [await self._load(session, row) for row in rows]
            recorded = [row for row in rows if row.oauth_issuer and issuer_key(row.oauth_issuer) == issuer_key(issuer)]
            adopting = [row for row in rows if not row.oauth_issuer]
            return [await self._load(session, row) for row in (*recorded, *adopting)]  # type: ignore[misc]

    @staticmethod
    def _identity_rows(issuer, subject):
        if issuer_key(issuer) == LOCAL_ACCOUNT_ISSUER:
            return select(UserRow).where(UserRow.id == subject, or_(UserRow.oauth_provider.is_(None), UserRow.oauth_id.is_(None), UserRow.oauth_provider == "", UserRow.oauth_id == ""))
        # Issuer matching uses issuer_key in _covered_rows: SQL trim differs
        # from Python strip for tabs, newlines and Unicode whitespace.
        return select(UserRow).where(UserRow.oauth_id == subject, UserRow.oauth_provider.is_not(None))

    async def end_sessions(self, user_id: str) -> bool:
        """Invalidate every session of the account: one atomic increment of ``token_version``.

        Atomic so a sign-in writing the row at the same moment cannot carry
        a stale version back over the bump.
        """
        async with self._sf() as session:
            result = await session.execute(update(UserRow).where(UserRow.id == user_id).values(token_version=UserRow.token_version + 1))
            await session.commit()
            return bool(result.rowcount)

    async def record_sign_in(
        self,
        user_id: str,
        *,
        system_role: str | None,
        oauth_issuer: str | None,
        last_sign_in_at: datetime,
        email: str | None = None,
        display_name: str | None = None,
        role_of_email: bool = False,
        listed: Collection[str] | None = None,
        only_with_email: bool = False,
    ) -> bool:
        """What a provider sign-in writes to an existing account, and nothing else.

        Returns whether the address followed: ``False`` when none was offered,
        and when one was but another account holds it by the time of the write.
        ``only_with_email`` then writes nothing at all.

        A targeted update rather than ``update_user``: the sign-in must not
        carry a ``token_version`` it read a moment ago back over an
        ``end_sessions`` that landed in between.

        ``email`` is written only when the caller decided the address follows
        this sign-in; omitted, the stored one is untouched. It is canonicalised
        here like every other write, so the unique index keeps enforcing
        case-insensitive uniqueness.

        Writing an address also clears ``email_released_from``, because that
        column *is* what "released" means: an account that holds a real
        address again is not one whose address is going spare, and it must be
        releasable again if the deployer later turns it off. Leaving the
        column set would make a release a once-per-account act and re-open the
        lock-out this exists to end.

        The role stored is the lower of ``system_role`` and the identity's
        role limit, read inside the write (``settle_role``) rather than before it: a
        sign-in that read the claim before the deployer's limit committed
        stores the limit if the limit is there when the write runs.

        ``role_of_email`` says that ``system_role`` belongs to ``email``: it is
        stored together with that address or not at all, and the account keeps
        the role it has. ``listed`` is the administrators' list where every
        sign-in reads it: then the address the account holds in the end is
        looked up in it here, and ``system_role`` counts for nothing.

        A sign-in that says less never takes the last administrator's role:
        they keep it until a sign-in after somebody else has it too.
        """
        stamp: dict[str, object] = {
            "oauth_issuer": oauth_issuer,
            "last_sign_in_at": last_sign_in_at,
            "display_name": display_name,
            "display_name_search": normalize_display_name(display_name) if display_name is not None else None,
        }

        by_claim = listed is None and not role_of_email

        async def hold(session: AsyncSession, *, follows: bool) -> str | None:
            """Take every lock, and answer with the role this sign-in gives; None when it says nothing of it."""
            await self.serialize_accounts(session)
            subject, stored_role, held = (await session.execute(select(UserRow.oauth_id, UserRow.system_role, UserRow.email).where(UserRow.id == user_id))).one_or_none() or (None, None, "")
            if listed is not None:
                role = account_rules.role_on_list(listed, email if follows and email is not None else held)
            else:
                role = system_role if follows or not role_of_email else None
            if oauth_issuer and subject:
                await self._hold_identity(session, oauth_issuer, subject)
            # Also when this sign-in takes the role away: they were one until now.
            if "admin" in (role, stored_role):
                await account_acts.note_administrator(session)
            current = await session.get(UserRow, user_id, populate_existing=True, with_for_update=True)
            if current is not None and current.released_at is not None:
                raise ReleasedAccount(user_id)
            says_less = current is not None and role not in ("admin", None)
            stays = says_less and await account_rules.loses_role(session, current, by_claim=by_claim) and await account_rules.leaves_nobody(session, {user_id})
            if stays:
                logger.warning("The sign-in of account %s says %s; it keeps the administrator role, because it is the last administrator here", user_id, role)
            return None if stays else role

        async def store(session: AsyncSession, says: str | None, **address: object) -> None:
            written = (await session.execute(update(UserRow).where(UserRow.id == user_id).values(**stamp, **address).returning(UserRow.system_role, UserRow.oauth_id))).one_or_none()
            if written is not None:
                before, subject = written
                now = await account_rules.settle_role(session, user_id, says=says, by_claim=by_claim)
                if people_page.ADMINISTRATORS_READY:
                    self._note_role_change(session, user_id, (oauth_issuer, subject) if oauth_issuer else None, before, now)
            await session.commit()

        async with self._impatient_session() as session:
            says = await hold(session, follows=email is not None)
            if email is not None:
                try:
                    await store(session, says, email=_normalize_email(email), email_released_from=None)
                    return True
                except IntegrityError as exc:
                    if not _is_email_violation(exc):
                        raise
                    # Another account took the address between the caller's
                    # holder check and this write. Stamping the sign-in is not
                    # optional, and the address not following is the same
                    # outcome the caller already has a path for.
                    await session.rollback()
                    if only_with_email:
                        return False
                    says = await hold(session, follows=False)
            await store(session, says)
            return False

    @staticmethod
    def _note_role_change(session: AsyncSession, account_id: str, identity: tuple[str, str] | None, before: str, now: str) -> None:
        """Record that the claim, the operator's list or a limit made somebody an administrator, or ended that."""
        if (before == "admin") != (now == "admin"):
            act = account_acts.MADE_ADMINISTRATOR if now == "admin" else account_acts.NO_LONGER_ADMINISTRATOR
            account_acts.record(session, act, actor=account_acts.OPERATOR, account_id=account_id, identity=identity)

    async def list_ends_role(self, user_id: str, *, listed: Collection[str], email: str) -> bool:
        """Whether a sign-in with this address would end the administrator role. Only read: it takes no lock."""
        if account_rules.role_on_list(listed, email) in ("admin", None):
            return False
        async with self._sf() as session:
            row = await session.get(UserRow, user_id)
            return row is not None and await account_rules.loses_role(session, row, by_claim=False)

    @staticmethod
    async def stamp_sign_in(session: AsyncSession, user_id: str, *, token_version: int) -> bool:
        """Record a sign-in to a local account in the caller's transaction; false when no session may be given.

        ``token_version`` is the one the session will carry. Turning the
        account off or changing its password in the meantime has moved it on,
        and on PostgreSQL this waits for such a change to finish.
        """
        stmt = update(UserRow).where(UserRow.id == user_id, UserRow.released_at.is_(None), UserRow.token_version == token_version)
        return bool((await session.execute(stmt.values(last_sign_in_at=datetime.now(UTC)))).rowcount)

    async def is_last_administrator(self, user_id: str) -> bool:
        """Whether nobody else could administer without this account. Only read: it takes no lock."""
        async with self._sf() as session:
            return await account_rules.leaves_nobody(session, {user_id})

    async def record_local_sign_in(self, user_id: str, *, token_version: int) -> bool:
        """:meth:`stamp_sign_in` in a transaction of its own, with what the person is to be told of now."""
        from app.gateway.auth import password_links

        async with self._impatient_session() as session:
            recorded = await self.stamp_sign_in(session, user_id, token_version=token_version)
            if recorded:
                await password_links.notice_at_sign_in(session, user_id)
            await session.commit()
            return recorded

    @staticmethod
    async def _hold_identity(session: AsyncSession, issuer: str, subject: str) -> None:
        """Serialise this transaction with every other write of the identity's role, until it ends.

        On PostgreSQL a statement reads other tables as of its own start, so a
        sign-in whose write began before a limit committed would store the
        claim's role after it; a transaction-scoped advisory lock taken by the
        limit, the lift, a sign-in and a first sign-in's insert orders them
        instead. SQLite has one writer at a time and needs nothing.
        """
        connection = await session.connection()
        if connection.dialect.name != "postgresql":
            return
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": identity_lock_key(issuer, subject)})

    async def release_email(self, user_id: str, *, replacement: str) -> str | None:
        """Give up the account's address, recording what it held. Returns that address.

        ``None`` when the account is gone or is already holding a released
        address, so the caller can say which of the two happened without a
        second read.

        The write is a compare-and-swap on the address it read: two runs at
        once release once, and a sign-in that changed the address in between
        cannot have the older one recorded as what was given up. An account
        that took a real address again at a later sign-in has the column
        cleared (:meth:`record_sign_in`), so it can be released again --
        a release is not a once-per-account act, or the lock-out this exists
        to end would simply come back.
        """
        async with self._sf() as session:
            await self.serialize_accounts(session)
            row = await session.get(UserRow, user_id)
            if row is None or row.released_at is not None or row.email_released_from is not None:
                return None
            held = row.email
            result = await session.execute(
                update(UserRow).where(UserRow.id == user_id, UserRow.email == held, UserRow.email_released_from.is_(None)).values(email=_normalize_email(replacement), email_released_from=held),
            )
            await session.commit()
            return held if result.rowcount else None

    async def list_users(self) -> list[User]:
        """Every account, oldest first, each with its derived disabled state."""
        async with self._sf() as session:
            rows = (await session.execute(select(UserRow).order_by(UserRow.created_at, UserRow.id))).scalars().all()
            return [await self._load(session, row) for row in rows]  # type: ignore[misc]

    @staticmethod
    def _directory_query(query, ids, exact):
        statement = select(UserRow).order_by(func.lower(UserRow.email), UserRow.id)
        if ids is not None:
            statement = statement.where(UserRow.id.in_(ids))
        elif query is not None:
            address = func.lower(UserRow.email)
            if exact:
                statement = statement.where(address == query.lower())
            else:
                match = address.startswith(query.lower(), autoescape=True, escape="\\")
                key = normalize_display_name(query)
                if len(key) >= 2:
                    name = UserRow.display_name_search
                    match = or_(match, name.startswith(key, autoescape=True, escape="\\"), name.contains(" " + key, autoescape=True, escape="\\"))
                statement = statement.where(match)
        else:
            raise ValueError("Account lookup requires a query or IDs")
        return statement

    async def directory_candidates(self, query: str, *, batch: int, session: AsyncSession | None = None) -> AsyncIterator[list[User]]:
        """Stream one lookup in email order. Only eligibility is needed, never the role.

        Several disabled identities can have one subject. Keep one matching
        refusal while streaming adjacent rows of the same account.
        """
        statement = self._with_turned_off(self._directory_query(query, None, False))
        async with lent_or_own(session, self._sf) as session:
            rows = await session.stream(statement.execution_options(yield_per=batch, populate_existing=True))
            try:
                previous = refusal = None
                page = []
                async for fact in rows:
                    row = fact.UserRow
                    if previous is not None and previous.id != row.id:
                        page.append(self._row_to_user(previous, refusal))
                        if len(page) == batch:
                            yield page
                            page = []
                        refusal = None
                    previous = row
                    refusal = refusal or turned_off(row, (fact,))
                if previous is not None:
                    page.append(self._row_to_user(previous, refusal))
                if page:
                    yield page
            finally:
                await rows.close()

    async def lookup_users(self, *, query: str | None = None, ids: list[str] | None = None, exact: bool = False, offset: int = 0, session: AsyncSession | None = None) -> list[User]:
        """A bounded candidate page; the directory filters live accounts before its limit."""
        statement = self._directory_query(query, ids, exact).limit(50).offset(offset)
        async with lent_or_own(session, self._sf) as session:
            rows = (await session.scalars(statement.execution_options(populate_existing=True))).all()
            return [await self._load(session, row) for row in rows]  # type: ignore[misc]

    # ── Identities the deployer turned off ────────────────────────────

    async def is_identity_disabled(self, issuer: str, subject: str) -> bool:
        """Read before an account is created or returned at sign-in."""
        stmt = select(DisabledIdentityRow.disabled_at).where(DisabledIdentityRow.issuer == issuer_key(issuer), DisabledIdentityRow.subject == subject)
        async with self._sf() as session:
            return await session.scalar(stmt) is not None

    def acting_session(self, asked: account_acts.Asked | None):
        """For an act; with less patience for a lock when somebody waits at a page."""
        return self._impatient_session(ASKED_WAIT_MS) if asked is not None else self._sf()

    async def disable_identity(
        self, issuer: str, subject: str, *, actor: account_acts.Actor, admit: Admission | None = None, allow_no_administrator: bool = False, holder: str | None = None, asked: account_acts.Asked | None = None
    ) -> IdentityChange:
        """Refuse the identity, end its sessions and tokens, hold what runs for it and remove its shared synth ownership atomically.

        What has to come back is recorded here, so that nothing is lost however
        the caller ends. A repeated refusal still ends every covered account's
        sessions, holds what it finds, and is no further act. What is running
        is ended by the server after this (``account_work``), with a new limit
        when the refusal is repeated; a caller that gives ``holder`` does it itself.
        ``admit`` asks under the installation's lock whether the actor still
        may. The last administrator is refused unless ``allow_no_administrator``,
        and nobody turns off the account they act with. Somebody who ``asked``
        on a page waits less for a lock, is remembered also when nothing
        changed, and repeats a refusal only where that can help.
        """
        # Read here only: the offline account commands import this module and need no synth until now.
        from app.gateway.auth import password_links
        from deerflow.agent_instances import ownership
        from deerflow.persistence.personal_access_tokens.sql import revoke_all

        key = issuer_key(issuer)
        async with self.acting_session(asked) as session:
            await self.serialize_accounts(session)
            if admit is not None:
                await admit(session)
            await self._hold_identity(session, key, subject)
            people = [row.id for row in await self._covered_rows(session, key, subject)]
            # The codes come before the accounts, as a confirmation takes them. The
            # new session version refuses one that is being issued at this moment.
            codes = await forget_unused_codes(session, people, of_bots=False)
            await ownership.hold_people(session, people)
            # A deleted account has nothing left to turn off, and its removal must go on.
            covered = [row for row in await self._covered_rows(session, key, subject, lock=True) if row.released_at is None]
            ids = [row.id for row in covered]
            if actor.id in ids:
                raise account_rules.OwnAccount()
            if not allow_no_administrator:
                await account_rules.refuse_last(session, ids)
            now = datetime.now(UTC)
            recorded = await session.get(DisabledIdentityRow, (key, subject)) is None
            if asked is not None and not recorded:
                account_acts.record(session, account_acts.TURNED_OFF, actor=actor, account_id=asked.account_id, identity=(key, subject), at=now, act_id=asked.act_id, changed=False)
                work = (await account_work.standing(session, [asked.account_id])).get(asked.account_id)
                if work is None or not work["can_retry"]:
                    await session.commit()
                    return IdentityChange(False)
            for row in covered:
                row.token_version += 1
            if recorded:
                session.add(DisabledIdentityRow(issuer=key, subject=subject, disabled_at=now))
                for account_id in ids or [None]:
                    account_acts.record(session, account_acts.TURNED_OFF, actor=actor, account_id=account_id, identity=(key, subject), at=now, act_id=asked.id_for(account_id) if asked is not None else None)
                await session.flush()
            # A first sign-in that would add an account takes the identity's lock too.
            lost = await ownership.accounts_turned_off(session, ids, now=now, identity=(key, subject))
            held = await account_holds.hold(session, key, subject, ids, now=now, connect_codes=codes)
            await account_holds.nothing_came_back(session, ids)
            tokens_revoked = 0
            for account_id in ids:
                tokens_revoked += await revoke_all(session, account_id, now=now)
                # For good: somebody who is on again gets a new one.
                await password_links.end(session, account_id, actor=actor, now=now)
            work = await account_work.begin(session, ids, account_work.STOPPING, holder=holder)
            await session.commit()
            return IdentityChange(recorded, ownerless=lost.ownerless, operations_abandoned=lost.operations_abandoned, sessions_ended=frozenset(ids), tokens_revoked=tokens_revoked, held=held, work=work)

    async def hold_again(self, issuer: str, subject: str) -> account_holds.Held | None:
        """Hold what a request let in before the refusal still made; None, and nothing held, once the identity is on again."""
        key = issuer_key(issuer)
        async with self._sf() as session:
            await self.serialize_accounts(session)
            await self._hold_identity(session, key, subject)
            if await session.get(DisabledIdentityRow, (key, subject)) is None:
                return None
            codes = await forget_unused_codes(session, [row.id for row in await self._covered_rows(session, key, subject)], of_bots=False)
            ids = [row.id for row in await self._covered_rows(session, key, subject, lock=True)]
            held = await account_holds.hold(session, key, subject, ids, now=datetime.now(UTC), connect_codes=codes)
            await session.commit()
            return held

    @asynccontextmanager
    async def while_on(self, issuer: str, subject: str, user_id: str) -> AsyncIterator[AsyncSession | None]:
        """A transaction in which this account can't be turned off, to turn on again what was held; None when it is off. A deleted one is neither: the caller looks."""
        async with self._sf() as session:
            await self.serialize_accounts(session)
            await self._hold_identity(session, issuer_key(issuer), subject)
            account = await session.get(UserRow, user_id, with_for_update={"read": True})
            if account is not None and account.released_at is None and await disabled_at(session, account) is not None:
                yield None
                return
            yield session
            await session.commit()

    async def enable_identity(
        self, issuer: str, subject: str, *, actor: account_acts.Actor, account_id=None, discard_holds=False, restore_held=False, admit: Admission | None = None, holder: str | None = None, asked: account_acts.Asked | None = None
    ) -> IdentityChange:
        """Withdraw the refusal, and in the same transaction give the accounts that are on again the synths still waiting for them.

        With ``restore_held`` the connections they had switched on for synths
        return here too, as far as they still may; the server turns the rest of
        the record on afterwards (``account_work``), or the caller that gives
        ``holder``. ``discard_holds`` forgets all of it. Nothing of theirs is
        ended any more. False when there was no refusal. ``asked`` as in
        ``disable_identity``.
        """
        from deerflow.agent_instances import ownership, timed_tasks

        async with self.acting_session(asked) as session:
            key = issuer_key(issuer)
            await self.serialize_accounts(session)
            if admit is not None:
                await admit(session)
            await self._hold_identity(session, key, subject)
            existing = await session.get(DisabledIdentityRow, (key, subject), with_for_update=True)
            owners = [row.id for row in await self._covered_rows(session, key, subject)]
            if existing is not None:
                # Legacy codes and replay receipts carry no session version. Take
                # their locks before the user rows, in the same order as confirmation.
                await retire_personal_binding_attempts(session, owners)
            await ownership.hold_people(session, owners)
            covered = await self._covered_rows(session, key, subject, lock=True)
            if owners != [row.id for row in covered]:
                raise UserNotFoundError("The accounts covered by this identity changed during enable")
            targets = [row for row in covered if account_id is None or row.id == account_id]
            if account_id is not None and not targets:
                raise UserNotFoundError("The selected account no longer belongs to this identity")
            if targets and all(row.released_at is not None for row in targets):
                raise ReleasedAccount(targets[0].id)
            # Disablement and holds cover the whole identity, including its accounts
            # under other configured providers. A deleted one stays shut without the
            # refusal, so it keeps nobody else out and takes no part in this.
            covered = [row for row in covered if row.released_at is None]
            if existing is not None:
                await session.delete(existing)
                for covered_id in [row.id for row in covered] or [None]:
                    account_acts.record(session, account_acts.TURNED_ON, actor=actor, account_id=covered_id, identity=(key, subject), act_id=asked.id_for(covered_id) if asked is not None else None)
                await session.flush()
            elif asked is not None:
                account_acts.record(session, account_acts.TURNED_ON, actor=actor, account_id=asked.account_id, identity=(key, subject), act_id=asked.act_id, changed=False)
            # Read under the keys: an account linked before its issuer was recorded
            # may still be off through another identity.
            on = [row.id for row in covered if await disabled_at(session, row) is None]
            if discard_holds:
                await account_holds.discard(session, key, subject, on)
            waited_for = await account_holds.synths_waited_for(session, on) if restore_held else []
            synths = await ownership.accounts_turned_on(session, on, now=datetime.now(UTC), also=waited_for)
            grants = await account_holds.return_grants(session, on) if waited_for else {}
            await timed_tasks.owner_back(session, on)
            for account in on:
                await account_holds.came_back(session, account, account_holds.CONNECTIONS, grants.get(account, []))
            waiting = set(await session.scalars(select(IdentityHoldRow.user_id).where(IdentityHoldRow.issuer == key, IdentityHoldRow.subject == subject, IdentityHoldRow.user_id.in_(on)))) if restore_held else set()
            await account_work.nothing_left(session, [account for account in on if account not in waiting])
            work = await account_work.begin(session, sorted(waiting), account_work.RESTORING, holder=holder)
            await session.commit()
            return IdentityChange(existing is not None, owner_again=sum(synths.values()), grants_again=sum(map(len, grants.values())), work=work)

    async def list_refused_user_ids(self) -> set[str]:
        """Every account a recorded refusal covers, in one read.

        The match ``disabled_at`` makes for one account, made for all:
        subject, plus the issuer when one is recorded (a row whose issuer was
        never recorded matches on its subject alone, failing closed).
        """
        async with self._sf() as session:
            refused = {(row.issuer, row.subject) for row in (await session.execute(select(DisabledIdentityRow.issuer, DisabledIdentityRow.subject))).all()}
            provider_subjects = {subject for issuer, subject in refused if issuer != LOCAL_ACCOUNT_ISSUER}
            rows = (await session.execute(select(UserRow))).scalars().all()
            result = set()
            for row in rows:
                if row.released_at is not None:
                    result.add(row.id)
                elif local_account(row):
                    if (LOCAL_ACCOUNT_ISSUER, row.id) in refused:
                        result.add(row.id)
                elif row.oauth_issuer:
                    if issuer_key(row.oauth_issuer) != LOCAL_ACCOUNT_ISSUER and (issuer_key(row.oauth_issuer), row.oauth_id) in refused:
                        result.add(row.id)
                elif row.oauth_id in provider_subjects:
                    result.add(row.id)
            return result

    async def list_disabled_identities(self) -> list[tuple[str, str, datetime]]:
        """Every identity turned off, whether or not an account exists for it."""
        stmt = select(DisabledIdentityRow).order_by(DisabledIdentityRow.disabled_at, DisabledIdentityRow.issuer, DisabledIdentityRow.subject)
        async with self._sf() as session:
            rows = (await session.execute(stmt)).scalars().all()
            return [(row.issuer, row.subject, _aware(row.disabled_at)) for row in rows]  # type: ignore[misc]

    # ── What turning an identity off held ─────────────────────────────

    async def record_holds(self, issuer: str, subject: str, targets: list[tuple[str, str, str]]) -> None:
        """Record ``(kind, target_id, user_id)`` as held for this identity; a target already recorded stays as it was."""
        if not targets:
            return
        key = issuer_key(issuer)
        async with self._sf() as session:
            await self.serialize_accounts(session)
            await self._hold_identity(session, key, subject)
            await account_holds.record(session, key, subject, targets, at=datetime.now(UTC))
            await session.commit()

    async def list_holds(self, issuer: str, subject: str) -> list[tuple[str, str, str]]:
        """``(kind, target_id, user_id)`` for everything held for this identity, oldest first."""
        stmt = (
            select(IdentityHoldRow.kind, IdentityHoldRow.target_id, IdentityHoldRow.user_id)
            .where(IdentityHoldRow.issuer == issuer_key(issuer), IdentityHoldRow.subject == subject)
            .order_by(IdentityHoldRow.held_at, IdentityHoldRow.kind, IdentityHoldRow.target_id)
        )
        async with self._sf() as session:
            return [(str(kind), str(target_id), str(user_id)) for kind, target_id, user_id in (await session.execute(stmt)).all()]

    async def list_all_holds(self) -> list[tuple[str, str, str, str, str]]:
        """``(issuer, subject, kind, target_id, user_id)`` for every hold recorded, by identity."""
        stmt = select(IdentityHoldRow.issuer, IdentityHoldRow.subject, IdentityHoldRow.kind, IdentityHoldRow.target_id, IdentityHoldRow.user_id).order_by(
            IdentityHoldRow.issuer, IdentityHoldRow.subject, IdentityHoldRow.kind, IdentityHoldRow.target_id
        )
        async with self._sf() as session:
            return [tuple(str(value) for value in row) for row in (await session.execute(stmt)).all()]  # type: ignore[misc]

    async def discard_holds(self, issuer: str, subject: str, targets: list[tuple[str, str]] | None = None) -> int:
        """Forget ``(kind, target_id)`` from this identity's record, or the whole record; returns how many were forgotten."""
        stmt = delete(IdentityHoldRow).where(IdentityHoldRow.issuer == issuer_key(issuer), IdentityHoldRow.subject == subject)
        if targets is not None:
            if not targets:
                return 0
            stmt = stmt.where(tuple_(IdentityHoldRow.kind, IdentityHoldRow.target_id).in_(targets))
        async with self._sf() as session:
            result = await session.execute(stmt)
            await session.commit()
            return int(result.rowcount or 0)

    # ── Role limits the deployer holds ────────────────────────────────

    async def _covered_rows(self, session: AsyncSession, issuer: str, subject: str, *, lock=False) -> list[UserRow]:
        """The rows :meth:`list_users_by_identity` returns, inside the caller's transaction."""
        stmt = self._identity_rows(issuer, subject).order_by(UserRow.id)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        rows = (await session.execute(stmt)).scalars().all()
        if issuer_key(issuer) == LOCAL_ACCOUNT_ISSUER:
            return rows
        return [row for row in rows if not row.oauth_issuer or issuer_key(row.oauth_issuer) == issuer_key(issuer)]

    async def _lower_to(self, session: AsyncSession, issuer: str, subject: str, role: str) -> int:
        """Bring every covered row's stored role down to ``role``, the limit that is recorded; returns how many were above it."""
        if any(row.system_role == "admin" for row in await self._covered_rows(session, issuer, subject)):
            await account_acts.note_administrator(session)
        before = {row.id: row.system_role for row in await self._covered_rows(session, issuer, subject, lock=True)}
        for account_id, stored in before.items():
            # A password account's role is not read under the limit, so every source has to go here.
            now = await account_rules.settle_role(session, account_id, taken_back=True)
            if people_page.ADMINISTRATORS_READY:
                self._note_role_change(session, account_id, (issuer, subject), stored, now)
        return sum(limited_role(stored, role) != stored for stored in before.values())

    async def role_limit_for(self, issuer: str, subject: str) -> tuple[str, datetime] | None:
        """The limit held for this identity and when it was set, or ``None``."""
        async with self._sf() as session:
            row = await session.get(RoleLimitRow, (issuer_key(issuer), subject))
            return None if row is None else (row.role, _aware(row.limited_at))  # type: ignore[return-value]

    async def limit_role(self, issuer: str, subject: str, role: str, *, allow_no_administrator: bool = False) -> tuple[bool, int, int]:
        """Hold the identity at ``role``, and lower every covered account's stored role in the same transaction.

        Returns whether the limit is new (or changed), how many stored roles
        were above it, and how many accounts' sessions it ended. Re-running it
        re-lowers: a role written past the limit is brought down again and
        counted. When either changed anything, every covered account's
        sessions end in that same transaction, so a command that dies after
        the commit cannot leave them open while every later pass reads no
        change. The last administrator is refused unless ``allow_no_administrator``.
        """
        if role not in LIMIT_ROLES:
            raise ValueError(f"a role limit holds an identity below its highest role; one of {', '.join(LIMIT_ROLES)}")
        key = issuer_key(issuer)
        async with self._sf() as session:
            await self.serialize_accounts(session)
            await self._hold_identity(session, key, subject)
            if not allow_no_administrator:
                await account_rules.refuse_last_role(session, await self._covered_rows(session, key, subject))
            existing = await session.get(RoleLimitRow, (key, subject))
            recorded = existing is None or existing.role != role
            if existing is None:
                session.add(RoleLimitRow(issuer=key, subject=subject, role=role, limited_at=datetime.now(UTC)))
            elif existing.role != role:
                existing.role = role
                existing.limited_at = datetime.now(UTC)
            try:
                await session.flush()
            except IntegrityError:
                # Lost a race with another limit of the same identity, set by
                # an earlier release: it is recorded either way; lower under it.
                await session.rollback()
                recorded = False
                await self.serialize_accounts(session)
                await self._hold_identity(session, key, subject)
            lowered = await self._lower_to(session, key, subject, role)
            ended = 0
            if recorded or lowered:
                ids = [row.id for row in await self._covered_rows(session, key, subject)]
                if ids:
                    result = await session.execute(update(UserRow).where(UserRow.id.in_(ids)).values(token_version=UserRow.token_version + 1))
                    ended = int(result.rowcount or 0)
            await session.commit()
            return recorded, lowered, ended

    async def lift_role_limit(self, issuer: str, subject: str) -> bool:
        """Withdraw the limit; returns False when there was none (idempotent).

        The stored role stays where the limit held it -- in the same
        transaction, so a role a racing sign-in wrote past the limit is not
        handed back by the lift. Only the next sign-in reads the claim again.
        """
        key = issuer_key(issuer)
        async with self._sf() as session:
            await self.serialize_accounts(session)
            await self._hold_identity(session, key, subject)
            existing = await session.get(RoleLimitRow, (key, subject))
            if existing is None:
                return False
            await self._lower_to(session, key, subject, existing.role)
            await session.execute(delete(RoleLimitRow).where(RoleLimitRow.issuer == key, RoleLimitRow.subject == subject))
            await session.commit()
            return True

    async def list_role_limits(self) -> list[tuple[str, str, str, datetime]]:
        """Every limit held, whether or not an account exists for its identity."""
        stmt = select(RoleLimitRow).order_by(RoleLimitRow.limited_at, RoleLimitRow.issuer, RoleLimitRow.subject)
        async with self._sf() as session:
            rows = (await session.execute(stmt)).scalars().all()
            return [(row.issuer, row.subject, row.role, _aware(row.limited_at)) for row in rows]  # type: ignore[misc]

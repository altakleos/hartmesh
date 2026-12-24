"""Links with which a person chooses the password of their own account.

Whoever makes one is shown the key once; the database keeps its hash until the
link is used or ended. While a link is open its account has no password, so
nobody is signed in to it. ``make``, ``find`` and ``end`` borrow the caller's
session and never commit; ``choose`` is the door itself and has its own
transactions, so that no password is hashed while the installation's lock is held.

A key that opens nothing takes one lookup and is None, whatever the reason.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4

from sqlalchemy import ColumnElement, and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.gateway.auth import account_acts
from app.gateway.auth.password import hash_password_async
from app.gateway.auth.pat import _base62
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.personal_access_tokens.sql import revoke_all
from deerflow.persistence.user.access import DisabledIdentityRow, disabled_at, local_account
from deerflow.persistence.user.directory import shown_name
from deerflow.persistence.user.model import UserRow
from deerflow.persistence.user.password_link import PasswordLinkRow

#: The first link of an account, one made later, and an operator's reset, which has no key.
FIRST, NEW, RESET = "first", "new", "reset"

GOOD_FOR = timedelta(days=7)
#: How long a used link is worth telling the person about.
RECENT = timedelta(days=90)
_KEY_BYTES = 16

_REFUSALS = {
    "not_found": "There is no such account.",
    "turned_off": "This account is turned off.",
    "company_account": "This account signs in with the company account and has no password here.",
    "wrong_date": "The date is more than a day away from the server's.",
}


class LinkRefused(Exception):
    """No link was made and nothing was changed."""

    def __init__(self, code: str) -> None:
        super().__init__(_REFUSALS[code])
        self.code = code


@dataclass(frozen=True)
class MadeLink:
    id: str
    last_day: date
    #: Whether an open link stopped working because of this one.
    instead_of_another: bool
    #: Not part of ``repr``, which may end up in a log.
    key: str = field(repr=False)


@dataclass(frozen=True)
class OpenLink:
    account_id: str
    kind: str
    address: str


@dataclass(frozen=True)
class Chosen:
    """Whom to sign in, and the version their session has to carry."""

    account_id: str
    token_version: int


def new_key() -> str:
    """128 random bits in 22 letters and digits, which every program leaves alone at the end of an address."""
    return _base62(secrets.token_bytes(_KEY_BYTES))


def _digest(key: str) -> str:
    # Half a letter, which can't be encoded, is somebody's guess like any other.
    return hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()


def last_day_and_end(today: date) -> tuple[date, datetime]:
    """The last day a link made ``today`` works, and the moment that day is over in the last place on earth."""
    last_day = today + GOOD_FOR
    return last_day, datetime.combine(last_day + timedelta(days=1), time(12), tzinfo=UTC)


def _aware(value: datetime) -> datetime:
    """SQLite gives times back without their zone."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _opens(digest: str, now: datetime) -> ColumnElement[bool]:
    """That this hash opens the ``users`` row it is asked about: one condition for looking and for choosing."""
    return _can_be_used(now, PasswordLinkRow.key_hash == digest)


def _can_be_used(now: datetime, *link: ColumnElement[bool]) -> ColumnElement[bool]:
    """That the ``users`` row it is asked about has such a link, and that it still works."""
    return and_(
        exists().where(PasswordLinkRow.account_id == UserRow.id, PasswordLinkRow.ends_at > now, *link),
        UserRow.password_hash.is_(None),
        UserRow.released_at.is_(None),
        # ``local_account``, asked in SQL.
        or_(UserRow.oauth_provider.is_(None), UserRow.oauth_id.is_(None), UserRow.oauth_provider == "", UserRow.oauth_id == ""),
        ~exists().where(DisabledIdentityRow.issuer == LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow.subject == UserRow.id),
    )


async def _close(session: AsyncSession, account_id: str, now: datetime) -> bool:
    """End the account's open link; false when there was none, or it had run out by itself."""
    open_link = select(PasswordLinkRow).where(PasswordLinkRow.account_id == account_id, PasswordLinkRow.key_hash.is_not(None))
    row = await session.scalar(open_link.with_for_update().execution_options(populate_existing=True))
    if row is None:
        return False
    ran_out = _aware(row.ends_at)
    row.key_hash, row.ended_at = None, min(now, ran_out)
    # Now, because the database refuses a second open link before the first one is closed.
    await session.flush()
    return now < ran_out


async def make(session: AsyncSession, account_id: str, *, kind: str, actor: account_acts.Actor, today: date, now: datetime | None = None, act_id: str | None = None) -> MadeLink:
    """Take the account's password, sessions and access tokens, and open it to whoever has the new key.

    ``today`` is the date where the caller is: the last day is counted from it.
    Raises :class:`LinkRefused` before it changes anything.
    """
    await SQLiteUserRepository.serialize_accounts(session)
    now = now or datetime.now(UTC)
    if abs(today - now.date()) > timedelta(days=1):
        raise LinkRefused("wrong_date")
    account = await session.get(UserRow, account_id, populate_existing=True, with_for_update=True)
    if account is None or account.released_at is not None:
        raise LinkRefused("not_found")
    if not local_account(account):
        raise LinkRefused("company_account")
    if await disabled_at(session, account) is not None:
        raise LinkRefused("turned_off")
    account.password_hash = None
    account.needs_setup = False
    account.token_version += 1
    await session.flush()
    await revoke_all(session, account_id, now=now)
    instead_of_another = await _close(session, account_id, now)
    await _end_waiting_reset(session, account_id, now)
    key = new_key()
    last_day, ends_at = last_day_and_end(today)
    link = PasswordLinkRow(
        id=str(uuid4()),
        account_id=account_id,
        key_hash=_digest(key),
        kind=kind,
        made_by_kind=actor.kind,
        made_by_id=actor.id,
        made_at=now,
        last_day=last_day,
        ends_at=ends_at,
        session_version=account.token_version,
    )
    session.add(link)
    account_acts.record(session, account_acts.LINK_MADE, actor=actor, account_id=account_id, identity=account_acts.local_identity(account_id), at=now, act_id=act_id)
    await session.flush()
    return MadeLink(id=link.id, last_day=last_day, instead_of_another=instead_of_another, key=key)


async def find(session: AsyncSession, key: str, *, now: datetime | None = None) -> OpenLink | None:
    """What the key opens. Changes nothing."""
    digest = _digest(key)
    row = (await session.execute(select(UserRow.id, UserRow.email).where(_opens(digest, now or datetime.now(UTC))))).one_or_none()
    if row is None:
        return None
    kind = await session.scalar(select(PasswordLinkRow.kind).where(PasswordLinkRow.key_hash == digest))
    # Between the two reads somebody else may have used it.
    return OpenLink(account_id=row.id, kind=kind, address=row.email) if kind is not None else None


@dataclass(frozen=True)
class Standing:
    """The last link of an account that has no password yet."""

    row: PasswordLinkRow
    open: bool

    @property
    def last_day(self) -> date | None:
        """Until when it works or worked; None when it was ended before."""
        ended = self.row.ended_at
        return None if ended is not None and _aware(ended) < _aware(self.row.ends_at) else self.row.last_day


async def standing(session: AsyncSession, *, now: datetime | None = None) -> dict[str, Standing]:
    """What became of the last link of everybody who still has no password, by account. Two queries, however many there are."""
    link, now = PasswordLinkRow, now or datetime.now(UTC)
    waiting = select(UserRow.id).where(UserRow.password_hash.is_(None), UserRow.released_at.is_(None))
    order = func.row_number().over(partition_by=link.account_id, order_by=(link.key_hash.is_(None), link.made_at.desc(), link.id)).label("place")
    ranked = select(link.id, order).where(link.account_id.in_(waiting), link.kind != RESET).subquery()
    rows = (await session.scalars(select(link).join(ranked, ranked.c.id == link.id).where(ranked.c.place == 1))).all()
    working = set(await session.scalars(select(UserRow.id).where(_can_be_used(now, link.key_hash.is_not(None)))))
    return {row.account_id: Standing(row, row.account_id in working) for row in rows}


async def is_open(session: AsyncSession, account_id: str) -> bool:
    """Whether a link that still works waits for this person."""
    waiting = _can_be_used(datetime.now(UTC), PasswordLinkRow.key_hash.is_not(None))
    return await session.scalar(select(UserRow.id).where(UserRow.id == account_id, waiting)) is not None


async def choose(users: SQLiteUserRepository, key: str, password: str, *, now: datetime | None = None) -> Chosen | None:
    """Store the password of the key's account and use the link up; None when the key opens nothing (any more).

    ``password`` has passed the rules for passwords. The session is the
    caller's to give, with the version returned here.
    """
    async with users._sf() as session:
        if await find(session, key, now=now) is None:
            return None
    password_hash = await hash_password_async(password)
    async with users._impatient_session() as session:
        chosen = await _use(session, _digest(key), password_hash, now)
        if chosen is not None:
            await session.commit()
        return chosen


async def _use(session: AsyncSession, digest: str, password_hash: str, now: datetime | None) -> Chosen | None:
    await SQLiteUserRepository.serialize_accounts(session)
    # Only now: the link may have run out while others had their turn.
    now = now or datetime.now(UTC)
    # This write decides. Everything that could have ended the link meanwhile is in its condition.
    stored = update(UserRow).where(_opens(digest, now)).values(password_hash=password_hash, last_sign_in_at=now)
    account = (await session.execute(stored.returning(UserRow.id, UserRow.token_version).execution_options(synchronize_session=False))).one_or_none()
    if account is None:
        return None
    used = update(PasswordLinkRow).where(PasswordLinkRow.key_hash == digest).values(key_hash=None, used_at=now)
    link_id = await session.scalar(used.returning(PasswordLinkRow.id).execution_options(synchronize_session=False))
    await _others_are_news_again(session, account.id, link_id, now)
    account_acts.record(session, account_acts.LINK_USED, actor=account_acts.person(account.id), account_id=account.id, identity=account_acts.local_identity(account.id), at=now)
    await session.flush()
    return Chosen(account_id=account.id, token_version=account.token_version)


async def _others_are_news_again(session: AsyncSession, account_id: str, link_id: str, now: datetime) -> None:
    """If the one who has just chosen is not the person, the person learns of it at their next look, also of what they were told before."""
    recent = update(PasswordLinkRow).where(PasswordLinkRow.account_id == account_id, PasswordLinkRow.id != link_id, PasswordLinkRow.used_at >= now - RECENT)
    await session.execute(recent.values(notice_due=True).execution_options(synchronize_session=False))


def _waiting_reset(account_id: str) -> ColumnElement[bool]:
    return and_(PasswordLinkRow.account_id == account_id, PasswordLinkRow.kind == RESET, PasswordLinkRow.used_at.is_(None), PasswordLinkRow.ended_at.is_(None))


async def _end_waiting_reset(session: AsyncSession, account_id: str, now: datetime) -> None:
    await session.execute(update(PasswordLinkRow).where(_waiting_reset(account_id)).values(ended_at=now).execution_options(synchronize_session=False))


async def note_reset(session: AsyncSession, account_id: str, *, session_version: int) -> None:
    """The operator gave the account a one-time password: keep that among its links, for the person to read.

    It has no key and no last day; its two dates only fill their columns.
    Unlike a link it outlives turning the account off, as its password does.
    """
    now = datetime.now(UTC)
    await _end_waiting_reset(session, account_id, now)
    maker = account_acts.OPERATOR
    session.add(PasswordLinkRow(id=str(uuid4()), account_id=account_id, kind=RESET, made_by_kind=maker.kind, made_by_id=maker.id, made_at=now, last_day=now.date(), ends_at=now, session_version=session_version))
    await session.flush()


async def note_set_up(session: AsyncSession, account_id: str) -> None:
    """The set-up of the account is done: with it, the reset it was waiting for, if there was one."""
    now = datetime.now(UTC)
    used = update(PasswordLinkRow).where(_waiting_reset(account_id)).values(used_at=now)
    link_id = await session.scalar(used.returning(PasswordLinkRow.id).execution_options(synchronize_session=False))
    if link_id is not None:
        await _others_are_news_again(session, account_id, link_id, now)


async def ended_session(session: AsyncSession, account_id: str, version: int, *, now: datetime | None = None) -> bool:
    """Whether a link that still works was made after sessions of ``version`` began, and so ended them."""
    waiting = _can_be_used(now or datetime.now(UTC), PasswordLinkRow.key_hash.is_not(None), PasswordLinkRow.session_version > version)
    return await session.scalar(select(UserRow.id).where(UserRow.id == account_id, waiting)) is not None


@dataclass(frozen=True)
class OwnLink:
    """One link as the person it was made for reads of it."""

    id: str
    kind: str
    #: ``person`` with a name, ``gone`` for an administrator who was deleted, or ``provider`` for the operator.
    made_by: dict[str, str | None]
    made_at: datetime
    #: ``open``, ``used``, or ``over`` without having been used.
    state: str
    used_at: datetime | None
    notice: bool


def _recent(account_id: str, now: datetime) -> ColumnElement[bool]:
    return and_(PasswordLinkRow.account_id == account_id, func.coalesce(PasswordLinkRow.used_at, PasswordLinkRow.made_at) >= now - RECENT)


async def has_news(session: AsyncSession, account_id: str) -> bool:
    """Whether :func:`of_account` has a link with a notice, in one query."""
    return bool(await session.scalar(select(exists().where(_recent(account_id, datetime.now(UTC)), PasswordLinkRow.notice_due))))


async def of_account(session: AsyncSession, account_id: str, *, now: datetime | None = None) -> list[OwnLink]:
    """The account's links that were used, or else made, lately; the newest first."""
    now = now or datetime.now(UTC)
    rows = (await session.scalars(select(PasswordLinkRow).where(_recent(account_id, now)).order_by(PasswordLinkRow.made_at.desc(), PasswordLinkRow.id))).all()
    makers = select(UserRow.id, UserRow.display_name, UserRow.email).where(UserRow.id.in_({row.made_by_id for row in rows if row.made_by_id}), UserRow.released_at.is_(None))
    names = {maker.id: shown_name(maker.display_name, maker.email) or maker.email for maker in await session.execute(makers)}

    def works(row: PasswordLinkRow) -> bool:
        return row.ended_at is None if row.kind == RESET else row.key_hash is not None and _aware(row.ends_at) > now

    def made_by(row: PasswordLinkRow) -> dict[str, str | None]:
        if row.made_by_kind == account_acts.OPERATOR.kind:
            return {"kind": "provider", "name": None}
        name = names.get(row.made_by_id or "")
        return {"kind": "person" if name else "gone", "name": name}

    return [
        OwnLink(
            id=row.id,
            kind=row.kind,
            made_by=made_by(row),
            made_at=_aware(row.made_at),
            state="used" if row.used_at else "open" if works(row) else "over",
            used_at=_aware(row.used_at) if row.used_at else None,
            notice=row.notice_due,
        )
        for row in rows
    ]


async def notice_at_sign_in(session: AsyncSession, account_id: str) -> None:
    """Somebody signs in with the password: tell them of used links that nobody was told of.

    Not of the one that set the account up: that is how they chose this password.
    It is the first one, or the one made instead of a first one nobody used.
    An old one stays unseen, because :func:`of_account` leaves it out.
    """
    first, before = aliased(PasswordLinkRow), aliased(PasswordLinkRow)
    set_up = and_(
        exists().where(first.account_id == account_id, first.kind == FIRST, first.used_at.is_(None)),
        ~exists().where(before.account_id == account_id, before.used_at < PasswordLinkRow.used_at),
    )
    news = update(PasswordLinkRow).where(PasswordLinkRow.account_id == account_id, PasswordLinkRow.kind != FIRST, PasswordLinkRow.used_at.is_not(None), PasswordLinkRow.told_at.is_(None), ~set_up)
    await session.execute(news.values(notice_due=True).execution_options(synchronize_session=False))


async def told(session: AsyncSession, account_id: str, ids: Collection[str]) -> None:
    """The person has read of these. The rest stays news, and so does what another use made news again."""
    now = datetime.now(UTC)
    for row in await session.scalars(select(PasswordLinkRow).where(PasswordLinkRow.account_id == account_id, PasswordLinkRow.notice_due)):
        if row.id in ids:
            row.told_at, row.notice_due = now, False
    await session.flush()


async def end(session: AsyncSession, account_id: str, *, actor: account_acts.Actor, now: datetime | None = None, act_id: str | None = None) -> bool:
    """End the account's open link; false when none was open, and that is no act.

    The account keeps having no password: only a new link lets the person in.
    """
    await SQLiteUserRepository.serialize_accounts(session)
    now = now or datetime.now(UTC)
    if not await _close(session, account_id, now):
        return False
    account_acts.record(session, account_acts.LINK_ENDED, actor=actor, account_id=account_id, identity=account_acts.local_identity(account_id), at=now, act_id=act_id)
    return True

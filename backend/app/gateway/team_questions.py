"""Internal operations for a trusted host with an authenticated human and a deliberate send gesture."""

import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, select

from app.gateway.auth import account_rules
from app.gateway.auth.models import User
from app.gateway.auth.people_list import cannot_sign_in
from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.teams import able_to_act
from deerflow.access.teams import Denied, require
from deerflow.config.review_wait import installation_wait, validate_wait
from deerflow.persistence.clock import db_now, in_utc
from deerflow.persistence.team_questions import TeamQuestionClaimRow, TeamQuestionPeriodRow, TeamQuestionRow
from deerflow.persistence.team_responses import TeamResponseRow
from deerflow.persistence.teams import TeamRow, TeamStayRow
from deerflow.persistence.user.access import DisabledIdentityRow, disabled_at, local_account, turned_off
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import run_file_io

_READERS = 256
_REVIEW_LIFE = timedelta(minutes=15)
_BATCH = 64


class Unavailable(Exception):
    """No reliable answer. The caller can check status separately."""


class _AudienceTooLarge(Unavailable):
    """A pending review cannot cover a roster that exceeds the read bound."""


@dataclass(frozen=True, repr=False)
class Review:
    id: str
    team: str
    name: str
    words: str
    readers: int
    audience: str = "You and eligible team members can read this, including people who join later or regain access."


@dataclass(frozen=True, repr=False)
class Question:
    id: str
    team: str
    words: str
    sent_at: datetime
    deadline: datetime
    state: str = "open"
    ended_at: datetime | None = None


@dataclass(frozen=True, repr=False)
class Settled(Question):
    """Visible to both sides. Task identity and terms stay out of the exchange."""

    responder: str = ""
    reply: str | None = None


def _text(value, limit):
    require(type(value) is str and 0 < len(value) <= limit and value.strip() and "\0" not in value)
    try:
        require(len(value.encode()) <= limit)
    except UnicodeError:
        raise Denied("Invalid text") from None
    return value


def _binding(review, *evidence):
    data = json.dumps([vars(review), *evidence], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def _available(condition):
    if not condition:
        raise Unavailable


def _eligible(row, ways, off):
    return row.released_at is None and off is None and not cannot_sign_in(row, ways) and able_to_act(row, ways)


async def _current_account(session, actor):
    require(type(actor) is User and actor.disabled_at is None and actor.released_at is None)
    # Session revocation updates the user directly, independently of the account lock.
    row = await session.get(UserRow, str(actor.id), with_for_update={"read": True}, populate_existing=True)
    require(row is not None and actor.token_version == row.token_version and actor.created_at == in_utc(row.created_at))
    return row


async def _question_actor(session, actor):
    row = await _current_account(session, actor)
    ways, _ = await _require_eligible(session, row)
    return ways


def _installation_settings():
    """A reload must not combine admission from one configuration with a different deadline."""
    from deerflow.config.app_config import get_app_config

    config = get_app_config(use_runtime_override=False)
    return account_rules.configured_ways(config.auth), config


async def _require_eligible(session, row):
    ways, snapshot = await run_file_io(_installation_settings)
    require(_eligible(row, ways, await disabled_at(session, row)))
    return ways, snapshot


async def _period(session, team, now):
    current = (await session.scalars(select(TeamQuestionPeriodRow).where(TeamQuestionPeriodRow.team_id == team, TeamQuestionPeriodRow.is_current).limit(2))).one_or_none()
    _available(current is not None and current.started_at <= now)
    _available(current.ended_at is None or current.started_at <= current.ended_at <= now)
    return current


async def _members(session, ways, team):
    """Bound the private roster, including temporarily inactive members."""
    query = select(TeamStayRow, UserRow).outerjoin(UserRow, TeamStayRow.user_id == UserRow.id).where(TeamStayRow.team_id == team, TeamStayRow.left_at.is_(None)).order_by(TeamStayRow.user_id).limit(_READERS + 1)
    rows = (await session.execute(query)).all()
    if len(rows) > _READERS:
        raise _AudienceTooLarge
    _available(all(row is not None for _, row in rows))
    subjects = {row.id if local_account(row) else row.oauth_id for _, row in rows}
    refusals = (await session.scalars(select(DisabledIdentityRow).where(DisabledIdentityRow.subject.in_(subjects)).limit(_READERS + 1))).all()
    if len(refusals) > _READERS:
        raise _AudienceTooLarge
    members = {}
    for stay, row in rows:
        if row.released_at is not None:
            continue
        _available(row.id not in members and stay.role in ("manager", "member"))
        eligible = _eligible(row, ways, turned_off(row, refusals))
        members[row.id] = (stay, in_utc(row.created_at), eligible)
    return members


async def _audience(session, actor, ways, team, words, review_id, now):
    """Keep the roster private. Compare stays and account incarnations, including inactive members."""
    target = await session.get(TeamRow, _text(team, 36))
    require(target is not None)
    name = _text(target.name, 1024)
    current = await _period(session, team, now)
    require(current.ended_at is None)
    roster = await _members(session, ways, team)
    require(str(actor.id) not in roster)
    members = {person: [stay.n, created.isoformat(), eligible] for person, (stay, created, eligible) in roster.items()}
    count = sum(eligible for _, _, eligible in roster.values())
    require(count > 0)
    review = Review(review_id, team, name, _text(words, 16384), count)
    return review, current.id, _binding(review, actor.token_version, current.id, members)


def _owned(actor, claim):
    return claim is not None and claim.user_id == str(actor.id) and claim.account_created == actor.created_at


async def _receipt(session, actor, key):
    return await session.scalar(select(TeamQuestionClaimRow).where(TeamQuestionClaimRow.user_id == str(actor.id), TeamQuestionClaimRow.retry_key == _text(key, 128)))


async def _question_message(session, actor, attempt, *, owner_only, close, now):
    row = await session.get(TeamQuestionRow, _text(attempt, 36))
    require(row is not None)
    origin = await session.get(TeamQuestionPeriodRow, row.period_id)
    _available(origin is not None)
    claim = await session.scalar(select(TeamQuestionClaimRow).where(TeamQuestionClaimRow.question_id == row.id))
    if not _owned(actor, claim):
        require(not owner_only and not close)
        member = select(TeamStayRow.role).where(TeamStayRow.team_id == origin.team_id, TeamStayRow.left_at.is_(None), TeamStayRow.user_id == str(actor.id))
        require((await session.scalars(member.limit(2))).one_or_none() in ("member", "manager"))
    _available(await session.get(TeamRow, origin.team_id) is not None)
    current = await _period(session, origin.team_id, now)
    _available(origin.started_at <= row.sent_at <= now and row.sent_at < row.deadline)
    if current.id != origin.id:
        _available(origin.ended_at is not None and origin.ended_at <= current.started_at)
    if origin.ended_at is not None:
        _available(row.sent_at <= origin.ended_at <= now)
    # A manual close must precede the deadline. Equality records witnessed expiry,
    # which survives a clock correction and cannot be replaced by a later command.
    if row.closed_at == row.deadline:
        return Question(row.id, origin.team_id, row.words, row.sent_at, row.deadline, "expired", row.deadline)
    # A committed close won its transaction, even when a later finish has the same timestamp.
    if row.closed_at is not None:
        _available(row.sent_at <= row.closed_at < row.deadline and (origin.ended_at is None or row.closed_at <= origin.ended_at))
        response = await session.get(TeamResponseRow, row.id)
        if response is not None:
            state = "answered" if response.reply is not None else "accepted"
            return Settled(row.id, origin.team_id, row.words, row.sent_at, row.deadline, state, row.closed_at, response.responder, response.reply)
    elif origin.ended_at is not None and origin.ended_at < row.deadline:
        return Question(row.id, origin.team_id, row.words, row.sent_at, row.deadline, "finished", origin.ended_at)
    elif now >= row.deadline:
        row.closed_at = row.deadline
        return Question(row.id, origin.team_id, row.words, row.sent_at, row.deadline, "expired", row.deadline)
    elif close:
        row.closed_at = now
    return Question(row.id, origin.team_id, row.words, row.sent_at, row.deadline, "closed" if row.closed_at else "open", row.closed_at)


class TeamQuestions:
    def __init__(self, sessions, *, clock=None):
        self.sessions, self.clock = sessions, clock

    async def _now(self, session):
        if self.clock is not None:
            return self.clock().astimezone(UTC)
        return datetime.fromtimestamp(await session.scalar(select(db_now(session.get_bind().dialect.name))), UTC)

    @asynccontextmanager
    async def _transaction(self):
        try:
            async with self.sessions.begin() as session:
                await SQLiteUserRepository.serialize_accounts(session)
                yield session
        except Denied:
            raise
        except Exception:
            # Driver exceptions can contain the message or account details.
            raise Unavailable("Question status unavailable") from None

    async def review(self, actor: User, team: str, words: str) -> Review:
        async with self._transaction() as session:
            ways = await _question_actor(session, actor)
            now = await self._now(session)
            review, _, binding = await _audience(session, actor, ways, team, words, uuid4().hex, now)
            pending = select(TeamQuestionClaimRow.id).where(TeamQuestionClaimRow.user_id == str(actor.id), TeamQuestionClaimRow.question_id.is_(None), TeamQuestionClaimRow.expires_at > now).limit(_BATCH)
            _available(len((await session.scalars(pending)).all()) < _BATCH)
            session.add(TeamQuestionClaimRow(id=review.id, user_id=str(actor.id), account_created=actor.created_at, expires_at=now + _REVIEW_LIFE, binding=binding))
            return review

    async def submit(self, actor: User, review: Review, key: str) -> Question:
        """Only called for an explicit human submission of this exact review."""
        async with self._transaction() as session:
            account = await _current_account(session, actor)
            require(type(review) is Review)
            claim = await session.get(TeamQuestionClaimRow, _text(review.id, 36))
            require(_owned(actor, claim))
            receipt = await _receipt(session, actor, key)
            if receipt is not None:
                await _require_eligible(session, account)
                require(receipt.id == claim.id and receipt.binding == _binding(review))
                return await _question_message(session, actor, receipt.question_id, owner_only=True, close=False, now=await self._now(session))
            require(claim.question_id is None)
            try:
                ways, snapshot = await _require_eligible(session, account)
                started = await self._now(session)
                require(claim.expires_at - _REVIEW_LIFE <= started < claim.expires_at)
                expected, period, binding = await _audience(session, actor, ways, review.team, review.words, review.id, started)
                require(expected == review and binding == claim.binding)
                wait = installation_wait(snapshot=snapshot)
                now = await self._now(session)
                require(started <= now < claim.expires_at)
            except (Denied, _AudienceTooLarge) as error:
                # Commit invalidation before refusing. The roster may later look the same again.
                await session.delete(claim)
                refusal = Unavailable("Audience unavailable") if isinstance(error, _AudienceTooLarge) else Denied("Review required")
            else:
                deadline = now + timedelta(seconds=validate_wait(wait, now=now.timestamp()))
                row = TeamQuestionRow(id=uuid4().hex, period_id=period, words=review.words, sent_at=now, deadline=deadline)
                session.add(row)
                await session.flush()
                claim.question_id, claim.retry_key, claim.binding = row.id, key, _binding(review)
                return Question(row.id, review.team, row.words, now, deadline)
        raise refusal

    async def read(self, actor: User, attempt: str) -> Question:
        async with self._transaction() as session:
            await _question_actor(session, actor)
            return await _question_message(session, actor, attempt, owner_only=False, close=False, now=await self._now(session))

    async def close(self, actor: User, attempt: str) -> Question:
        async with self._transaction() as session:
            await _question_actor(session, actor)
            return await _question_message(session, actor, attempt, owner_only=True, close=True, now=await self._now(session))

    async def recover(self, actor: User, key: str) -> Question | None:
        """None confirms no submission under this account and key at this instant."""
        async with self._transaction() as session:
            await _question_actor(session, actor)
            receipt = await _receipt(session, actor, key)
            if receipt is None:
                return None
            require(_owned(actor, receipt))
            return await _question_message(session, actor, receipt.question_id, owner_only=True, close=False, now=await self._now(session))

    async def cleanup(self) -> int:
        """Host maintenance only. Never remove creation receipts or messages."""
        async with self._transaction() as session:
            expired = select(TeamQuestionClaimRow.id).where(TeamQuestionClaimRow.question_id.is_(None), TeamQuestionClaimRow.expires_at <= await self._now(session)).order_by(TeamQuestionClaimRow.expires_at).limit(_BATCH)
            ids = (await session.scalars(expired)).all()
            if ids:
                await session.execute(delete(TeamQuestionClaimRow).where(TeamQuestionClaimRow.id.in_(ids)))
            return len(ids)

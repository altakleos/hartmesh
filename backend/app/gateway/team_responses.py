"""Internal, deliberate decisions by a member. No delivery or execution."""

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from uuid import uuid4

from sqlalchemy import delete, select

from app.gateway.team_questions import (
    _BATCH,
    _READERS,
    _REVIEW_LIFE,
    Question,
    Settled,
    TeamQuestions,
    Unavailable,
    _AudienceTooLarge,
    _available,
    _current_account,
    _eligible,
    _members,
    _owned,
    _period,
    _question_actor,
    _question_message,
    _require_eligible,
    _text,
)
from app.gateway.teams import _active
from deerflow.access.team_work import readable_tasks, require_responder, work_audience
from deerflow.access.teams import Denied, require
from deerflow.persistence.clock import in_utc
from deerflow.persistence.team_questions import TeamQuestionClaimRow, TeamQuestionRow
from deerflow.persistence.team_responses import TeamResponseClaimRow, TeamResponseRow, TeamTaskRow
from deerflow.persistence.teams import TeamRow
from deerflow.persistence.user.access import disabled_at
from deerflow.persistence.user.model import UserRow
from deerflow.scheduler.schedules import next_run_at
from deerflow.utils.file_io import run_file_io


@dataclass(frozen=True, repr=False)
class ResponseReview:
    id: str
    question: Question
    team_name: str
    action: str
    words: str
    run_at: str | None
    zone: str | None
    readers: int
    task_readers: int
    task_audience: str | None
    effect: str
    audience: str = "The asker and eligible team members can read the response, including people who join later or regain access."


@dataclass(frozen=True, repr=False)
class Task:
    id: str
    team: str
    setter: str
    stay: int
    created_at: datetime
    instructions: str
    run_at: datetime
    zone: str
    revision: int
    question_id: str


@dataclass(frozen=True, repr=False)
class Result:
    question: Question
    task: Task | None


def _task(row):
    return Task(row.id, row.team_id, row.setter, row.stay, row.created_at, row.instructions, row.run_at, row.zone, row.revision, row.question_id)


def _digest(*values):
    data = json.dumps(values, default=datetime.isoformat, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def _payload(review):
    require(type(review) is ResponseReview and type(review.question) in (Question, Settled))
    q = review.question
    _text(review.id, 36)
    _text(q.id, 36)
    _text(q.team, 36)
    _text(q.words, 16384)
    require(type(q.sent_at) is datetime and type(q.deadline) is datetime)
    require(type(q.state) is str and type(review.action) is str)
    if type(q) is Settled:
        require(q.state == "accepted" and q.reply is None and type(q.ended_at) is datetime and review.action == "another")
        _text(q.responder, 36)
    else:
        require(q.state == "open" and q.ended_at is None and review.action != "another")
    _text(review.team_name, 1024)
    _text(review.audience, 1024)
    _text(review.effect, 1024)
    require(type(review.readers) is int and 0 < review.readers <= _READERS + 1)
    require(type(review.task_readers) is int and 0 <= review.task_readers <= _READERS)
    _text(review.words, 16384)
    require(review.action in ("answer", "accept_work", "another"))
    if review.action == "answer":
        require(review.run_at is None and review.zone is None and review.task_audience is None)
    else:
        _text(review.task_audience, 1024)
        _text(review.zone, 128)
        _text(review.run_at, 64)
    return _digest(asdict(review))


def _instant(value, zone, now):
    try:
        require(datetime.fromisoformat(value).tzinfo is not None)
        when = next_run_at("once", {"run_at": value}, zone, now=now)
        require(when is not None)
        return when
    except (ValueError, OverflowError):
        raise Denied("Choose a future time and zone") from None


async def _requester(session, question, ways):
    claim = await session.scalar(select(TeamQuestionClaimRow).where(TeamQuestionClaimRow.question_id == question.id))
    if claim is None:
        return None
    user = await session.get(UserRow, claim.user_id)
    _available(user is not None and in_utc(user.created_at) == claim.account_created)
    return (user.id, claim.account_created, _eligible(user, ways, await disabled_at(session, user)))


async def _proposal(session, actor, ways, question, now, review_id, action, words, run_at, zone):
    person = str(actor.id)
    require(type(action) is str and question.state == ("accepted" if action == "another" else "open"))
    current = await _period(session, question.team, now)
    require(current.ended_at is None)
    name = _text((await session.get(TeamRow, question.team)).name, 1024)
    row, policy = await _active(session)
    roster = await _members(session, ways, question.team)
    require_responder(roster, person, policy, action)
    members = {key: (stay.n, created, active) for key, (stay, created, active) in roster.items()}
    readers = {key for key, (_, _, active) in members.items() if active}
    requester = await _requester(session, question, ways)
    if requester and requester[2]:
        readers.add(requester[0])
    work = {}
    notice = None
    if action == "answer":
        effect = "Your exact reply, your identity and the time will be visible."
    else:
        work = await work_audience(session, question.team, roster, person)
        notice = "Only authorized team members can read the work, including those who join later or regain access. Asking grants no task access."
        effect = "Create separate work without sending another response." if action == "another" else "The team accepts. The response shows who accepted and when. Task instructions and timing stay with the team."
    review = ResponseReview(review_id, question, name, action, words, run_at, zone, len(readers), len(work), notice, effect)
    stay = roster[person][0]
    authority = _digest(person, actor.token_version, stay.role, row.revision, policy.digest, current.id, members, requester, work)
    return review, authority, stay.n


async def _by_key(session, actor, key):
    return await session.scalar(select(TeamResponseClaimRow).where(TeamResponseClaimRow.user_id == str(actor.id), TeamResponseClaimRow.retry_key == _text(key, 128)))


async def _message(session, actor, attempt, now):
    return await _question_message(session, actor, attempt, owner_only=False, close=False, now=now)


async def _result(session, actor, question, task_id):
    require(question.state != "open")
    row = None
    if task_id:
        scoped = readable_tasks(str(actor.id), actor.created_at)
        row = await session.scalar(scoped.where(TeamTaskRow.team_id == question.team, TeamTaskRow.question_id == question.id, TeamTaskRow.id == task_id))
    return Result(question, _task(row) if row else None)


async def _create_work(session, actor, review, stay, when, now):
    """Only within a reviewed acceptance or a separately reviewed addition."""
    task_id = uuid4().hex
    session.add(TeamTaskRow(id=task_id, team_id=review.question.team, question_id=review.question.id, setter=str(actor.id), stay=stay, created_at=now, instructions=review.words, run_at=when, zone=review.zone, revision=1))
    await session.flush()
    return task_id


class TeamResponses(TeamQuestions):
    async def preview(self, actor, attempt, action, words, *, run_at=None, zone=None):
        async with self._transaction() as session:
            ways = await _question_actor(session, actor)
            now = await self._now(session)
            question = await _message(session, actor, attempt, now)
            if question.state != "expired":
                draft, authority, _ = await _proposal(session, actor, ways, question, now, uuid4().hex, action, words, run_at, zone)
                payload = _payload(draft)
                if run_at is not None:
                    await run_file_io(_instant, run_at, zone, now)
                pending = select(TeamResponseClaimRow.id).where(TeamResponseClaimRow.user_id == str(actor.id), TeamResponseClaimRow.retry_key.is_(None), TeamResponseClaimRow.expires_at > now).limit(_BATCH)
                _available(len((await session.scalars(pending)).all()) < _BATCH)
                session.add(TeamResponseClaimRow(id=draft.id, user_id=str(actor.id), account_created=actor.created_at, question_id=attempt, expires_at=now + _REVIEW_LIFE, payload=payload, authority=authority))
                return draft
        # Commit witnessed expiry before refusing.
        raise Denied("Question expired")

    async def respond(self, actor, review, key):
        """The host must supply the exact review confirmed by this person."""
        async with self._transaction() as session:
            account = await _current_account(session, actor)
            payload = _payload(review)
            claim = await session.get(TeamResponseClaimRow, review.id)
            require(_owned(actor, claim) and claim.payload == payload)
            receipt = await _by_key(session, actor, key)
            if receipt is not None:
                require(receipt.id == claim.id)
                await _require_eligible(session, account)
                question = await _message(session, actor, claim.question_id, await self._now(session))
                return await _result(session, actor, question, claim.task_id)
            require(claim.retry_key is None)
            try:
                ways, _ = await _require_eligible(session, account)
                now = await self._now(session)
                question = await _message(session, actor, claim.question_id, now)
                require(claim.expires_at - _REVIEW_LIFE <= now < claim.expires_at)
                if review.action != "another" and question.state != "open":
                    # A different response, closure or expiry has already won.
                    winner = await session.get(TeamResponseRow, question.id)
                    claim.retry_key, claim.task_id = key, winner.first_task if winner else None
                    return await _result(session, actor, question, claim.task_id)
                expected, current, stay = await _proposal(session, actor, ways, question, now, claim.id, review.action, review.words, review.run_at, review.zone)
                require(expected == review and current == claim.authority)
                when = await run_file_io(_instant, review.run_at, review.zone, now) if review.run_at else None
                row = await session.get(TeamQuestionRow, question.id)
                at = await self._now(session)
                if review.action != "another" and at >= question.deadline:
                    row.closed_at = question.deadline
                    claim.retry_key = key
                    return Result(await _message(session, actor, question.id, at), None)
                require(now <= at < claim.expires_at and (when is None or at < when))
            except (Denied, _AudienceTooLarge) as error:
                await session.delete(claim)
                refusal = Unavailable("Audience unavailable") if isinstance(error, _AudienceTooLarge) else Denied("Review required")
            else:
                if when is not None:
                    claim.task_id = await _create_work(session, actor, review, stay, when, at)
                if review.action != "another":
                    row.closed_at = at
                    session.add(TeamResponseRow(question_id=question.id, responder=str(actor.id), reply=review.words if when is None else None, first_task=claim.task_id))
                claim.retry_key = key
                await session.flush()
                return await _result(session, actor, await _message(session, actor, question.id, at), claim.task_id)
        raise refusal

    async def outcome(self, actor, key):
        async with self._transaction() as session:
            await _question_actor(session, actor)
            receipt = await _by_key(session, actor, key)
            if receipt is None:
                return None
            require(_owned(actor, receipt))
            question = await _message(session, actor, receipt.question_id, await self._now(session))
            return await _result(session, actor, question, receipt.task_id)

    async def task(self, actor, task_id):
        async with self._transaction() as session:
            await _question_actor(session, actor)
            query = readable_tasks(str(actor.id), actor.created_at).where(TeamTaskRow.id == _text(task_id, 36))
            row = await session.scalar(query)
            require(row is not None)
            await _period(session, row.team_id, await self._now(session))
            return _task(row)

    async def linked(self, actor, attempt, *, limit=32, after=""):
        async with self._transaction() as session:
            await _question_actor(session, actor)
            require(type(limit) is int and 0 < limit <= _BATCH)
            question = await _message(session, actor, attempt, await self._now(session))
            if question.state != "accepted":
                return ()
            query = readable_tasks(str(actor.id), actor.created_at).where(TeamTaskRow.team_id == question.team, TeamTaskRow.question_id == question.id)
            if after != "":
                previous = await session.scalar(query.where(TeamTaskRow.id == _text(after, 36)))
                require(previous is not None)
                query = query.where((TeamTaskRow.created_at > previous.created_at) | ((TeamTaskRow.created_at == previous.created_at) & (TeamTaskRow.id > previous.id)))
            return tuple(_task(row) for row in await session.scalars(query.order_by(TeamTaskRow.created_at, TeamTaskRow.id).limit(limit)))

    async def cancel_response(self, actor, review_id):
        async with self._transaction() as session:
            await _question_actor(session, actor)
            claim = await session.get(TeamResponseClaimRow, _text(review_id, 36))
            require(_owned(actor, claim) and claim.retry_key is None)
            await session.delete(claim)

    async def cleanup_responses(self):
        async with self._transaction() as session:
            expired = select(TeamResponseClaimRow.id).where(TeamResponseClaimRow.retry_key.is_(None), TeamResponseClaimRow.expires_at <= await self._now(session)).order_by(TeamResponseClaimRow.expires_at).limit(_BATCH)
            ids = (await session.scalars(expired)).all()
            if ids:
                await session.execute(delete(TeamResponseClaimRow).where(TeamResponseClaimRow.id.in_(ids)))
            return len(ids)

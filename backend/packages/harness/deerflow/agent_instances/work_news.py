"""What an assignment without a set time came to, as news for whoever has it in hand.

A result nobody has to look at, work that did not finish, and a stop somebody
else pressed wait until whoever has it in hand opened the assignment. What was
opened is settled, whoever comes to have it in hand after that; what nobody
opened goes along with it. Each end has a key of its own, so that opening one
never takes a later one for seen. What the last end was is read from the
assignment as it stands now.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import aliased

from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances.timed_task_views import _Piece, _utc, _what_decides
from deerflow.agent_instances.work import UNRESOLVED, AgentWork
from deerflow.agent_instances.work_execution import TIME_LIMIT
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow

_UNFINISHED = frozenset({"error", "time_limit", "no_report", "paused"})
_BATCH = 500


@dataclass(frozen=True)
class News:
    work: AgentWorkRow
    synth: AgentInstanceRow
    kind: str
    key: str
    state: str
    at: datetime
    # Who stopped it, if that is known.
    by: str | None = None


def _ended(user_id: str):
    """The assignments this person has in hand whose last work is over, each with that work.

    Not what ended, or began, before ``news_from``: see ``pass_on``.
    """
    work, synth, attempt, by = AgentWorkRow, AgentInstanceRow, AgentWorkAttemptRow, _ended_by()
    query = AgentWork._with_attempt(select(work, synth).join(synth, synth.id == work.instance_id)).add_columns(by)
    # What is accepted, and what somebody stopped themselves, is never opened. Read here it would be read again each time, for ever.
    accepted = and_(work.status == "completed", work.review_required)
    stopped = and_(work.status != "completed", attempt.status == "cancelled", attempt.contained_reason.is_distinct_from("lifecycle"))
    themselves = func.coalesce(by, "").in_((user_id, task_access._given_by))
    return query.where(
        ~accepted,
        ~and_(stopped, themselves),
        agent_access.has_access(user_id),
        task_access._in_hand(user_id),
        synth.status.not_in(("provisioning", "deleted")),
        # None made at a set time has this. It comes first in an index, so that those are not even read.
        work.news_from.is_not(None),
        work.status.in_(("open", "blocked", "completed")),
        attempt.status.not_in(UNRESOLVED),
        attempt.settled_at.is_not(None),
        attempt.created_at >= work.news_from,
    )


def _ended_by():
    """Who ended the attempt first, if a person did: a change or a withdrawal ends the work, too."""
    event, start, attempt = aliased(AgentWorkEventRow), aliased(AgentWorkEventRow), AgentWorkAttemptRow
    began = select(func.max(start.revision)).where(start.work_id == attempt.work_id, start.operation_id == attempt.activation_id).correlate(attempt).scalar_subquery()
    ends = select(event.actor_id).where(event.work_id == attempt.work_id, event.action.in_(("stop", "edit", "cancel")), event.revision > func.coalesce(began, 0))
    return ends.order_by(event.revision).limit(1).correlate(attempt).scalar_subquery()


async def _read(session, user_id: str, query) -> list[tuple[tuple[datetime, str], News | None]]:
    """The place and the news of each row of ``_ended``, or None where it is none. Up to ``_BATCH`` take no more queries than one."""
    # The values the query chose by: the session may hold the same work from before it ended.
    rows, pieces = (await session.execute(query.execution_options(populate_existing=True))).tuples().all(), {}
    for first in range(0, len(rows), _BATCH):
        # A database takes only so many ids at once.
        pieces |= await _what_decides(session, {work.id: _Piece(work, attempt) for work, _synth, attempt, _by in rows[first : first + _BATCH]})
    found = []
    for work, synth, attempt, by in rows:
        state, kind = pieces[work.id].state(None), None
        if state == "stopped":
            if by is None and (synth.generation, synth.definition_revision) != (attempt.instance_generation, attempt.definition_revision):
                state = "paused"
            elif by not in {user_id, work.giver_id or work.creator_id}:
                kind = "stopped"
        elif state == "error" and attempt.contained_reason == TIME_LIMIT:
            state = "time_limit"
        elif state == "result" and not work.review_required:
            kind = "result"
        if state in _UNFINISHED:
            kind = "unfinished"
        news = News(work, synth, kind, work.outcome_id or attempt.id, state, _utc(attempt.settled_at), by if kind == "stopped" else None) if kind is not None else None
        found.append(((_utc(attempt.settled_at), work.id), news))
    return found


async def pass_on(session, instance_id: str, *, now) -> None:
    """The synth gets another owner: what the owner before had in hand counts as new only from here on, as with ``timed_tasks.pass_on``."""
    work = AgentWorkRow
    await session.execute(update(work).where(work.instance_id == instance_id, work.news_from.is_not(None), task_access.has_left(task_access._given_by)).values(news_from=now).execution_options(synchronize_session=False))


async def waiting(session, user_id: str, *where) -> list[News]:
    """What waits for this person."""
    work, attempt = AgentWorkRow, AgentWorkAttemptRow

    def unopened(key):
        return or_(work.opened_key.is_(None), work.opened_key != key)

    # The results are told apart first, by the assignment alone: they are most of what was opened.
    query = _ended(user_id).where(or_(work.outcome_id.is_(None), unopened(work.outcome_id)), unopened(func.coalesce(work.outcome_id, attempt.id)))
    return [news for _place, news in await _read(session, user_id, query.where(*where)) if news is not None]


async def all_of(session, user_id: str, limit: int, behind) -> list[News]:
    """The newest of them, opened or not. ``behind`` says which rows come after a place in that order."""
    attempt, work = AgentWorkAttemptRow, AgentWorkRow
    found, last = [], None
    batch = max(limit, 100)
    while len(found) < limit:
        query = _ended(user_id).where(behind(last, attempt.settled_at, work.id)).order_by(attempt.settled_at.desc(), work.id.desc())
        rows = await _read(session, user_id, query.limit(batch))
        found += [news for _place, news in rows if news is not None]
        if len(rows) < batch:
            break
        last = rows[-1][0]
    return found[:limit]

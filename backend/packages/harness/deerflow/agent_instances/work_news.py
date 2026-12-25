"""What an assignment without a set time came to, as news for whoever has it in hand.

A result nobody has to look at, work that did not finish, and a stop somebody
else pressed wait for that person until they opened the assignment. Each end
has a key of its own, so that opening one never takes a later one for seen.
What the last end was is read from the assignment as it stands now.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import aliased

from deerflow.agent_instances import agent_access, task_access
from deerflow.agent_instances.timed_task_views import _pieces, _utc
from deerflow.agent_instances.work import UNRESOLVED, AgentWork
from deerflow.agent_instances.work_execution import TIME_LIMIT
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow

_UNFINISHED = frozenset({"error", "time_limit", "no_report", "paused"})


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

    Not what ended, or began, before such news were kept, and for somebody
    who did not give it also not what began before the synth was theirs.
    """
    work, synth, attempt = AgentWorkRow, AgentInstanceRow, AgentWorkAttemptRow
    query = AgentWork._with_attempt(select(work, synth).join(synth, synth.id == work.instance_id))
    return query.where(
        agent_access.has_access(user_id),
        task_access._in_hand(user_id),
        synth.status.not_in(("provisioning", "deleted")),
        # None made at a set time has this. It comes first in an index, so that those are not even read.
        work.news_from.is_not(None),
        work.status.in_(("open", "blocked", "completed")),
        attempt.status.not_in(UNRESOLVED),
        attempt.settled_at.is_not(None),
        attempt.created_at >= work.news_from,
        or_(task_access._given_by == user_id, synth.owner_set_how == "returned", attempt.created_at >= synth.owner_since),
    )


async def _stopped_by(session, attempts) -> dict[str, str]:
    """Who ended each of these first, of those a person ended: a change or a withdrawal ends the work, too."""
    if not attempts:
        return {}
    event, start, attempt = AgentWorkEventRow, aliased(AgentWorkEventRow), AgentWorkAttemptRow
    began = select(func.max(start.revision)).where(start.work_id == attempt.work_id, start.operation_id == attempt.activation_id).correlate(attempt).scalar_subquery()
    query = select(attempt.id, event.actor_id).join(event, event.work_id == attempt.work_id)
    query = query.where(attempt.id.in_(attempts), event.action.in_(("stop", "edit", "cancel")), event.revision > func.coalesce(began, 0)).order_by(event.revision.desc())
    return dict((await session.execute(query)).tuples().all())


async def _read(session, user_id: str, query) -> list[tuple[tuple[datetime, str], News | None]]:
    """The place and the news of each row of ``_ended``, or None where it is none. Many take no more queries than one."""
    rows = (await session.execute(query)).tuples().all()
    pieces = await _pieces(session, [work.id for work, _synth, _attempt in rows])
    states = {work.id: pieces[work.id].state(None) for work, _synth, _attempt in rows}
    people = await _stopped_by(session, [attempt.id for work, _synth, attempt in rows if states[work.id] == "stopped"])
    found = []
    for work, synth, attempt in rows:
        state, by, kind = states[work.id], people.get(attempt.id), None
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


async def waiting(session, user_id: str, *where) -> list[News]:
    """What waits for this person."""
    unopened = or_(AgentWorkRow.opened_key.is_(None), AgentWorkRow.opened_by.is_(None), AgentWorkRow.opened_by != user_id, AgentWorkRow.opened_key != func.coalesce(AgentWorkRow.outcome_id, AgentWorkAttemptRow.id))
    return [news for _place, news in await _read(session, user_id, _ended(user_id).where(unopened, *where)) if news is not None]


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

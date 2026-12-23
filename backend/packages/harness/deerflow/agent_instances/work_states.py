"""Newest-first Work pages. Positions authorize no reads and expire on restart."""

import hashlib
import hmac
import json
import secrets
from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import aliased

from deerflow.agent_instances import agent_access, timed_tasks
from deerflow.agent_instances.work import UNRESOLVED, _date
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow

_KEY = secrets.token_bytes(32)


class InvalidPosition(ValueError):
    pass


def _sign(scope, position):
    data = json.dumps([*scope, position]).encode()
    return hmac.new(_KEY, data, hashlib.sha256).hexdigest()


def _before(scope, cursor, column):
    position, _, signature = cursor.rpartition(".")
    if not hmac.compare_digest(signature.encode(), _sign(scope, position).encode()):
        raise InvalidPosition
    timestamp, key = position.split("/")
    when = datetime.fromisoformat(timestamp)
    return or_(column < when, and_(column == when, AgentWorkRow.id < key))


async def read_state(service, session, actor, instance_id, state, limit, cursor):
    if state not in ("finished", "unfinished"):
        raise ValueError("Unknown Work state")
    scope = (actor.subject_id, instance_id, state)
    attempt = aliased(AgentWorkAttemptRow)
    closing = select(attempt.id).where(attempt.work_id == AgentWorkRow.id, attempt.status.in_(UNRESOLVED)).exists()
    finished = or_(AgentWorkRow.status == "completed", and_(AgentWorkRow.status == "cancelled", ~closing))
    # Terminal records stop changing at acceptance, completion or withdrawal
    # (after settlement if still closing). Reopening removes them from this order.
    history = state == "finished"
    column = AgentWorkRow.updated_at if history else AgentWorkRow.created_at
    base = (
        select(AgentWorkRow, AgentInstanceRow)
        .join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
        .where(AgentWorkRow.instance_id == instance_id, agent_access.has_access(actor.subject_id), AgentInstanceRow.status != "deleted", finished if history else ~finished, timed_tasks.listed())
    )
    result = {"next_cursor": None}
    if history:
        result["total"] = await session.scalar(base.with_only_columns(func.count(AgentWorkRow.id)))
    if cursor is not None:
        base = base.where(_before(scope, cursor, column))
    # Limit before attaching the latest attempt. Otherwise the planner can
    # look up an attempt for every finished assignment before sorting.
    order = (column.desc(), AgentWorkRow.id.desc())
    page = base.with_only_columns(AgentWorkRow.id).order_by(*order).limit(limit + 1).subquery()
    query = service._with_attempt(select(AgentWorkRow, AgentInstanceRow).join(page, page.c.id == AgentWorkRow.id).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id).order_by(*order))
    rows = (await session.execute(query)).all()
    if len(rows) > limit:
        last = rows[limit - 1][0]
        position = f"{_date(getattr(last, column.key))}/{last.id}"
        result["next_cursor"] = position + "." + _sign(scope, position)
    records = [await service._project(session, actor, parent, service._snapshot(row), attempt=latest) for row, parent, latest in rows[:limit]]
    if records:
        await _add_facts(session, records, rows)
    result["work"] = records
    return result


async def _add_facts(session, records, rows):
    from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow as Question
    from deerflow.persistence.agent_instances.human_input import HumanInputResponseRow as Response
    from deerflow.persistence.agent_instances.work import AgentWorkEventRow as Event
    from deerflow.persistence.run.model import RunRow

    by_id = {r["id"]: r for r in records}
    questions = {r["human_input_request_id"]: r for r in records if r["human_input_request_id"]}
    if questions:
        supplied = select(func.max(Response.created_at)).where(Response.request_id == Question.id, Response.request_revision == Question.request_revision, Response.disposition == "supplied").scalar_subquery()
        for key, purpose, state, asked, answered in await session.execute(select(Question.id, Question.purpose, Question.state, Question.created_at, supplied).where(Question.id.in_(questions))):
            questions[key]["question"] = {"purpose": purpose, "asked_at": _date(asked), "answered_at": _date(answered) if state == "answered" and answered else None}

    # A subsequent activation supersedes an earlier human action. Partition
    # before joining so a long history does not grow the page in memory.
    actions = ("decide", "edit", "cancel", "reopen", "changes_requested", "activate")
    latest = select(Event.work_id, func.max(Event.revision).label("revision")).where(Event.work_id.in_(by_id), Event.action.in_(actions)).group_by(Event.work_id).subquery()
    previous = aliased(Event)
    events = (
        select(Event.work_id, Event.action, Event.created_at, previous.result["status"].as_string())
        .join(latest, and_(latest.c.work_id == Event.work_id, latest.c.revision == Event.revision))
        .outerjoin(previous, and_(previous.work_id == Event.work_id, previous.revision == Event.revision - 1))
    )
    for key, action, when, prior in await session.execute(events):
        if action == "cancel":
            by_id[key]["withdrawn_at"] = _date(when)
        elif action != "activate" and (action != "edit" or prior == "blocked"):
            by_id[key]["last_action"] = action

    failed = {a.run_id for _, _, a in rows if a and a.run_id and a.status == "failed"}
    refused = set()
    if failed:
        reasons = ("busy", "run-limit", "restarting", "starting-elsewhere", "start-failed", "files-full", "storage-busy")
        refused = set(await session.execute(select(RunRow.run_id, RunRow.thread_id).where(RunRow.run_id.in_(failed), RunRow.stop_reason.in_(reasons))))
    for row, _, attempt in rows:
        if attempt:
            by_id[row.id]["attempt"].update(started_at=_date(attempt.created_at), did_not_start=(attempt.run_id, attempt.thread_id) in refused)

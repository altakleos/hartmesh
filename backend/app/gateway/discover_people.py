"""One directory disclosure followed by synths from ordinary discovery.

The outer search cursor authenticates and conceals the initial cohort. No
address or name from that directory is kept. Re-run the ordinary lookup on
each page, then intersect with this cohort before disclosing anything.
"""

import re
from bisect import insort

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.gateway.auth import people
from app.gateway.auth.mode import require_live_account
from app.gateway.auth_disabled import AUTH_SOURCE_SESSION
from app.gateway.authz import resolve_route_permissions_for_request
from app.gateway.conversation_pages import limits
from app.gateway.routers import agent_instances, auth
from deerflow.agent_instances.contract import AgentDenied
from deerflow.persistence.readers import one_moment
from deerflow.utils.file_io import run_file_io


async def _directory(query, *, session=None):
    if not 2 <= len(query) <= 320:
        return [], False
    if people.get_user_repo() is None:
        return [], False
    try:
        rows = await people.lookup_people(query=query, ids=None, limit=people.DIRECTORY_LIMIT, session=session)
    except HTTPException as error:
        if error.status_code != 400:
            raise
        return [], False
    # Exactly the same public answer at the cap, with or without overflow.
    return rows, len(rows) < people.DIRECTORY_LIMIT


def _words(query):
    return [term for term in re.split(r"[\s._-]+", query.casefold()) if term]


async def _synths(request, query, after, limit, *, session=None):
    if not request.state.auth.has_permission("agents", "read"):
        return [], 0
    try:
        service = await agent_instances._service(request)
        actor = await agent_instances._actor(request)
    except HTTPException as error:
        if error.status_code in (403, 501):
            return [], 0 if error.status_code == 403 else None
        raise
    words = _words(query)
    batch = min(500, (await limits()).batch)
    ranked = []
    count = offset = 0
    while True:
        rows = await service.list(actor=actor, limit=batch, offset=offset, include_provisioning=False, session=session)
        for instance in rows:
            name = instance.name.casefold()
            if not all(term in name for term in words):
                continue
            count += 1
            key = [name, instance.id]
            if after and key <= after:
                continue
            insort(ranked, (key, instance.name))
            if len(ranked) > limit + 1:
                ranked.pop()
        if len(rows) < batch:
            break
        offset += len(rows)
    return ranked, count


async def _read(request, query, after, limit, *, session=None, synths=True):
    auth.require_session_source(request)
    await auth.get_current_user_from_request(request)
    try:
        ranked, count = await _synths(request, query, after, limit, session=session) if synths else ([], 0)
    except (SQLAlchemyError, AgentDenied):
        ranked, count = [], None
    try:
        directory, complete = await _directory(query, session=session)
    except (SQLAlchemyError, ValidationError):
        directory, complete = [], False
    if directory and await people.exact_only() and any(row["email"].lower() != query.lower() for row in directory):
        directory, complete = [], False
    return directory, complete, ranked, count


async def matches(request, query: str, *, after, limit: int, defer=False):
    if request.state.auth_source != AUTH_SOURCE_SESSION:
        return dict(items=[], more=False, after=None, total=0, coverage="complete")
    cursor = after or {}
    if not _words(query):
        return dict(items=[], more=False, after=None, total=0, coverage="complete")
    # A grant or account can change while reading another batch or source.
    # Confirm the full bounded answer, including totals and the next match.
    # Allow one change, then require a fresh start if it still won't settle.
    previous = await _read(request, query, cursor.get("synth"), limit)
    for _ in range(2):
        current = await _read(request, query, cursor.get("synth"), limit)
        if current == previous:
            break
        previous = current
    else:
        raise HTTPException(409, "Search results changed. Start the search again.")
    # Agreement between scans detects churn, but does not authorize disclosure.
    # Resolve the live account, ordinary directory and grants at one instant.
    repo = people.get_user_repo()
    if repo is None:
        raise HTTPException(503, "Account checks are unavailable.")
    if defer:
        return None
    async with one_moment(repo.sessions) as session:
        return await confirm(request, query, cursor, limit, session)


async def confirm(request, query, cursor, limit, session):
    repo = people.get_user_repo()
    if repo is None:
        raise HTTPException(503, "Account checks are unavailable.")
    signed_in = request.state.auth.require_user()
    user = await repo.get_user_by_id(str(signed_in.id), session=session)
    if user is None or user.token_version != signed_in.token_version or user.system_role != signed_in.system_role:
        raise HTTPException(401, "Please sign in again")
    await run_file_io(require_live_account, user)
    permissions = await resolve_route_permissions_for_request(request, user)
    directory, complete, ranked, count = await _read(request, query, cursor.get("synth"), limit, session=session, synths="agents:read" in permissions)
    cohort = cursor.get("people", [row["id"] for row in directory])
    directory = [row for row in directory if row["id"] in cohort]
    done = cursor.get("done", 0)
    available = [row for row in directory if not done & (1 << cohort.index(row["id"]))] if not cursor.get("synth") else []
    items = [dict(kind="person", **row) for row in available[:limit]]
    for row in items:
        done |= 1 << cohort.index(row["id"])
    synth = cursor.get("synth")
    more = len(available) > limit
    for key, name in ranked:
        if len(items) == limit:
            more = True
            break
        items.append(dict(kind="synth", id=key[1], name=name))
        synth = key
    next_position = dict(people=cohort, done=done, synth=synth) if more else None
    full = complete and count is not None
    return dict(items=items, more=more, after=next_position, total=len(directory) + count if full else None, coverage="complete" if full else "partial")

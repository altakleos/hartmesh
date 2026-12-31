"""One person's connection switches for one synth, under the same access locks as sharing."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from app.connections.service import _iso
from app.connections.store import ConnectionRefusal
from app.gateway.authz import Permissions, resolve_route_permissions
from deerflow.access import synths as agent_access
from deerflow.agent_instances.contract import AgentConflict, AgentDenied
from deerflow.agent_instances.ownership import hold_people
from deerflow.config import app_config, synth_start
from deerflow.config.agents_api_config import get_agents_api_config
from deerflow.mcp.service_connections import choice_problem, choice_shown, first_choice
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.readers import reader_session
from deerflow.persistence.service_connections.model import WITH, WITHOUT, ConnectionServiceRow, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.persistence.service_questions.sql import end_held_back
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import await_drained, run_file_io


async def may_switch(permissions):
    """Whether somebody holding these may switch an account on for a synth: what the switch's route asks by its own checks, for a sign-in's return."""
    needed = {Permissions.AGENTS_READ, Permissions.AGENTS_WRITE}
    return (await run_file_io(get_agents_api_config)).enabled and needed <= set(permissions)


def by_current_role(user_id):
    """``may_switch`` for somebody who is not asking through that route, by the role they hold at the moment of asking."""

    async def allowed(session):
        user = await session.get(UserRow, user_id, populate_existing=True)
        return user is not None and await may_switch(await resolve_route_permissions(user, is_internal=False))

    return allowed


async def _require(allowed, session):
    if allowed is not None and not await allowed(session):
        raise ConnectionRefusal("not-allowed", "You may not switch this on for a synth.", status=403)


@asynccontextmanager
async def _reader(agents):
    async with reader_session(agents._sf) as session:
        # The account lookup, synth access and connection rows share one snapshot.
        sql = "BEGIN" if session.get_bind().dialect.name == "sqlite" else "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        await session.execute(text(sql))
        yield session


async def _accessible(agents, session, actor, instance_id, *, locked=False):
    await agents._human(actor, session=session)
    if not await agents.directory.account_on(actor.subject_id, session):
        raise AgentDenied()
    # PostgreSQL takes no NUL in a value, and no synth has one in its id.
    if "\x00" in instance_id or not await agent_access.access(session, instance_id, actor.subject_id, lock=locked):
        raise AgentDenied()
    return await session.get(AgentInstanceRow, instance_id)


def _list(db, service, actor_id, synth):
    if service is None:
        return []
    snapshot = service._snapshot(actor_id, company=False, session=db)
    grants = {
        grant.connection_id: grant
        for grant in db.scalars(
            select(SynthConnectionGrantRow).where(
                SynthConnectionGrantRow.agent_instance_id == synth.id,
                SynthConnectionGrantRow.user_id == actor_id,
            )
        )
    }
    result = []
    for service_id, rows in snapshot.by_service.items():
        entry = service.catalog.entry(service_id)
        for row in rows:
            state, _ = service._state(row, snapshot)
            if entry and service.reason == "no-secret":
                state = "switched-off"
            grant = grants.get(row.id)
            if entry and grant and state != "switched-off" and choice_problem(grant.choice, entry):
                state = "no-longer-offered"
            kind = "shared_synth" if entry and synth.sharing == "shared" and entry.tools.shared_synth is not None else "personal"
            limited = entry is not None and getattr(entry.tools, kind) is not None
            note = entry.display.limit_notes.get(kind) if limited else None
            chosen = {}
            # A switch for what is not offered any more can still be taken back; the page tells it by its choice.
            stuck = grant is not None and state == "no-longer-offered"
            if synth_start.SYNTH_START_READY and (stuck or choice_shown(entry, *([grant.choice] if grant else []))):
                words = entry.display.choices if entry and entry.actions else None
                chosen = {"choice": grant.choice if grant and grant.choice in (WITH, WITHOUT) else None, "choices": words.model_dump(by_alias=True) if words else None}
            result.append(
                {
                    "service_id": service_id,
                    "name": entry.name if entry else service_id,
                    "account_label": row.account_label,
                    "state": state,
                    "granted": grant is not None,
                    "granted_at": _iso(grant.granted_at if grant else None),
                    **chosen,
                    "limited": limited,
                    "limit_note": note.model_dump() if note else None,
                    "picture": service.catalog.picture_url(service_id),
                    "glyph": entry.display.glyph if entry else None,
                }
            )
    return sorted(result, key=lambda item: (item["name"], item["service_id"]))


async def list_personal_grants(agents, service, actor, instance_id):
    async with _reader(agents) as session:
        synth = await _accessible(agents, session, actor, instance_id)
        return await session.run_sync(_list, service, actor.subject_id, synth)


def _not_connected():
    return ConnectionRefusal("not-connected", "There is no such connection.", status=404)


def _owned(actor, service_id):
    return select(ServiceConnectionRow.id).where(
        ServiceConnectionRow.service_id == service_id,
        ServiceConnectionRow.scope == "personal",
        ServiceConnectionRow.owner_user_id == actor.subject_id,
    )


async def _change(agents, service, actor, instance_id, service_id, give, choice, allowed):
    owned = _owned(actor, service_id)
    # If the original account was disconnected while this request was waiting,
    # it cannot confer access to a new connection with the same service name.
    async with _reader(agents) as reader:
        await _accessible(agents, reader, actor, instance_id)
        original = await reader.scalar(owned) if give else None
        if give and original is None:
            raise _not_connected()
        # The rule is for switching on. Ending one's own access is always possible.
        if give:
            await _require(allowed, reader)
    async with agents._sf() as session, session.begin():
        await agents._reserve_writer(session)
        await hold_people(session, [actor.subject_id])
        synth = await _accessible(agents, session, actor, instance_id, locked=True)
        if not give:
            await session.execute(
                delete(SynthConnectionGrantRow).where(
                    SynthConnectionGrantRow.agent_instance_id == instance_id,
                    SynthConnectionGrantRow.user_id == actor.subject_id,
                    SynthConnectionGrantRow.connection_id.in_(owned),
                )
            )
            return
        row_id = await session.scalar(owned.with_for_update())
        if row_id is None or row_id != original:
            raise _not_connected()
        await _require(allowed, session)
        entry = service.catalog.entry(service_id) if service else None
        if entry is None:
            raise ConnectionRefusal("no-longer-offered", "This service is not available right now.")
        switch = await session.get(ConnectionServiceRow, service_id)
        if service.reason == "no-secret" or not switch or not switch.enabled:
            raise ConnectionRefusal("service-off", f"{entry.name} is switched off for this company. Ask an administrator to switch it on.")
        if not await run_file_io(app_config.agent_connections_enabled):
            raise AgentConflict("Connections for synths are switched off for this installation.", reason="not-available")
        # Somebody asked for less than everything: without the lists there is no less, so nothing is given.
        if choice == WITHOUT and not entry.actions:
            raise ConnectionRefusal("no-choice", f"There is nothing to choose for {entry.name} right now.")
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
        first = choice or first_choice(entry)
        statement = insert(SynthConnectionGrantRow).values(agent_instance_id=instance_id, connection_id=row_id, user_id=actor.subject_id, granted_at=datetime.now(UTC), choice=first)
        key = ["agent_instance_id", "connection_id"]
        statement = statement.on_conflict_do_update(index_elements=key, set_={"choice": choice}) if choice else statement.on_conflict_do_nothing(index_elements=key)
        try:
            await session.execute(statement)
        except IntegrityError as exc:
            cause = exc.orig
            if getattr(cause, "sqlstate", None) == "23503" or getattr(cause, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_FOREIGNKEY":
                raise _not_connected() from None
            raise
        if entry.actions:
            saved = await session.scalar(select(SynthConnectionGrantRow.choice).where(SynthConnectionGrantRow.agent_instance_id == instance_id, SynthConnectionGrantRow.connection_id == row_id))
            await end_held_back(session, synth, actor.subject_id, entry, saved)


async def change_personal_grant(agents, service, actor, instance_id, service_id, *, give, choice=None, allowed=None):
    """Switch it on or off. A ``choice`` that is named replaces the saved one; without one, a switch that is on stays as it is."""
    await await_drained(_change(agents, service, actor, instance_id, service_id, give, choice, allowed))


async def _choose(agents, service, actor, instance_id, service_id, choice):
    async with agents._sf() as session, session.begin():
        await agents._reserve_writer(session)
        await hold_people(session, [actor.subject_id])
        synth = await _accessible(agents, session, actor, instance_id, locked=True)
        row_id = await session.scalar(_owned(actor, service_id).with_for_update())
        if row_id is None:
            raise _not_connected()
        entry = service.catalog.entry(service_id) if service else None
        if entry is None or not entry.actions:
            raise ConnectionRefusal("no-choice", f"There is nothing to choose for {entry.name if entry else service_id} right now.")
        grant = SynthConnectionGrantRow
        changed = await session.execute(update(grant).where(grant.agent_instance_id == instance_id, grant.connection_id == row_id, grant.user_id == actor.subject_id).values(choice=choice))
        if not changed.rowcount:
            raise ConnectionRefusal("not-switched-on", f"{entry.name} is switched off for {synth.name}. Switch it on first.")
        await end_held_back(session, synth, actor.subject_id, entry, choice)


async def choose_for_personal_grant(agents, service, actor, instance_id, service_id, *, choice):
    """Change what the synth may do with an account that is switched on; it never switches one on."""
    await await_drained(_choose(agents, service, actor, instance_id, service_id, choice))

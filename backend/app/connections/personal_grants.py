"""One person's connection switches for one synth, under the same access locks as sharing."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from app.connections.service import _iso
from app.connections.store import ConnectionRefusal
from deerflow.agent_instances import agent_access
from deerflow.agent_instances.contract import AgentConflict, AgentDenied
from deerflow.agent_instances.ownership import hold_people
from deerflow.config import app_config
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.readers import reader_session
from deerflow.persistence.service_connections.model import ConnectionServiceRow, ServiceConnectionRow, SynthConnectionGrantRow
from deerflow.utils.file_io import await_drained, run_file_io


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
    if not await agent_access.access(session, instance_id, actor.subject_id, lock=locked):
        raise AgentDenied()
    return await session.get(AgentInstanceRow, instance_id)


def _list(db, service, actor_id, synth):
    if service is None:
        return []
    snapshot = service._snapshot(actor_id, company=False, session=db)
    grants = dict(
        db.execute(
            select(SynthConnectionGrantRow.connection_id, SynthConnectionGrantRow.granted_at).where(
                SynthConnectionGrantRow.agent_instance_id == synth.id,
                SynthConnectionGrantRow.user_id == actor_id,
            )
        ).all()
    )
    result = []
    for service_id, rows in snapshot.by_service.items():
        entry = service.catalog.entry(service_id)
        for row in rows:
            state, _ = service._state(row, snapshot)
            if entry and service.reason == "no-secret":
                state = "switched-off"
            kind = "shared_synth" if entry and synth.sharing == "shared" and entry.tools.shared_synth is not None else "personal"
            limited = entry is not None and getattr(entry.tools, kind) is not None
            note = entry.display.limit_notes.get(kind) if limited else None
            result.append(
                {
                    "service_id": service_id,
                    "name": entry.name if entry else service_id,
                    "account_label": row.account_label,
                    "state": state,
                    "granted": row.id in grants,
                    "granted_at": _iso(grants.get(row.id)),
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


async def _change(agents, service, actor, instance_id, service_id, give):
    owned = select(ServiceConnectionRow.id).where(
        ServiceConnectionRow.service_id == service_id,
        ServiceConnectionRow.scope == "personal",
        ServiceConnectionRow.owner_user_id == actor.subject_id,
    )
    # If the original account was disconnected while this request was waiting,
    # it cannot confer access to a new connection with the same service name.
    async with _reader(agents) as reader:
        await _accessible(agents, reader, actor, instance_id)
        original = await reader.scalar(owned) if give else None
        if give and original is None:
            raise _not_connected()
    async with agents._sf() as session, session.begin():
        await agents._reserve_writer(session)
        await hold_people(session, [actor.subject_id])
        await _accessible(agents, session, actor, instance_id, locked=True)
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
        entry = service.catalog.entry(service_id) if service else None
        if entry is None:
            raise ConnectionRefusal("no-longer-offered", f"{service_id} is no longer offered. You can only disconnect it.")
        switch = await session.get(ConnectionServiceRow, service_id)
        if service.reason == "no-secret" or not switch or not switch.enabled:
            raise ConnectionRefusal("service-off", f"{entry.name} is switched off for this company. Ask an administrator to switch it on.")
        if not await run_file_io(app_config.agent_connections_enabled):
            raise AgentConflict("Connections for synths are switched off for this installation.", reason="not-available")
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
        statement = insert(SynthConnectionGrantRow).values(agent_instance_id=instance_id, connection_id=row_id, user_id=actor.subject_id, granted_at=datetime.now(UTC))
        try:
            await session.execute(statement.on_conflict_do_nothing(index_elements=["agent_instance_id", "connection_id"]))
        except IntegrityError as exc:
            cause = exc.orig
            if getattr(cause, "sqlstate", None) == "23503" or getattr(cause, "sqlite_errorname", None) == "SQLITE_CONSTRAINT_FOREIGNKEY":
                raise _not_connected() from None
            raise


async def change_personal_grant(agents, service, actor, instance_id, service_id, *, give):
    await await_drained(_change(agents, service, actor, instance_id, service_id, give))

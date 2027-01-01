"""Private, read-only preview for an authenticated company connection administrator."""

from sqlalchemy import and_, or_, select

from app.connections.authority import current_administrator
from deerflow.access import synths as agent_access
from deerflow.access import tasks as task_access
from deerflow.agent_instances import connections, timed_tasks
from deerflow.agent_instances.contract import SHARED
from deerflow.config import app_config, synth_start
from deerflow.mcp.action_store import ActionStore
from deerflow.mcp.recorded_use import recorded
from deerflow.mcp.service_connections import _build, choice_problem, choice_shown, get_connection_store, strictest
from deerflow.persistence.agent_instances.model import AgentConversationRow as Conversation
from deerflow.persistence.agent_instances.model import AgentInstanceRow as Synth
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow as Attempt
from deerflow.persistence.agent_instances.work import AgentWorkRow as Work
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow as Details
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow as Piece
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow as Occurrence
from deerflow.persistence.scheduled_tasks.model import SYNTH_CONTEXT_MODE
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow as Task
from deerflow.persistence.service_connections.model import WITH, ServiceConnectionRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.model import UserRow
from deerflow.utils.file_io import run_file_io

MAX_ATTEMPTS = 100


class _HistoryGap(Exception):
    pass


def _switches(raw, row, entry, enabled):
    binding = connections.catalogue_binding(row.id)
    agents = raw.get("agentConnections", {}).get("agents", {})
    if not binding or not isinstance(agents, dict):
        raise ValueError
    # A colliding address definition can obscure the catalogue entry.
    for name, definition in raw.get("mcpServers", {}).items():
        if name == entry.id or connections.binding_id(definition) == binding or (definition.get("capability") or {}).get("id") == f"service-connection:{row.id}":
            raise ValueError
    return agents, binding, enabled


def _grants(db, actor, row, entry, switches, limit, after):
    agents, binding, enabled = switches
    person = agent_access.people()
    query = select(Synth.id, Synth.name, person.c.access).join(person, person.c.instance_id == Synth.id).where(agent_access.granted_to(person.c, actor), Synth.sharing == SHARED, Synth.status.in_(("active", "suspended"))).order_by(Synth.id)
    grants, accessible = [], []
    # Only the viewer's shared synths. No private grant keys go into SQL.
    # The installation limit is 100. Stream older, larger directories.
    with db.execute(query.execution_options(yield_per=100)) as visible:
        for synth in visible:
            manager = agent_access.manages(synth.access)
            records = agents.get(synth.id, {})
            if not isinstance(records, dict) or (binding in records and not connections._known_grant(records[binding], chosen=True)):
                if manager:
                    return None, None, []
                continue
            given = binding in records
            choice = records[binding].get("choice", WITH) if given else None
            # list_connections lets the owner inspect even an off switch.
            if not manager and (not given or not enabled or choice_problem(strictest(row.choice, choice), entry)):
                continue
            if len(accessible) < 100:
                accessible.append(synth.id)
            if not given or (after and synth.id <= after):
                continue
            shown = synth_start.SYNTH_START_READY and choice_shown(entry, row.choice, choice)
            grants.append(dict(synth_id=synth.id, name=synth.name, choice=connections._readable(choice) if shown else None))
            if len(grants) > limit and len(accessible) == 100:
                break
    return grants[:limit], grants[limit - 1]["synth_id"] if len(grants) > limit else None, accessible


def _candidates(db, actor, accessible):
    # Limit after both access policies, including the containing schedule.
    scheduled = and_(
        timed_tasks.SYNTH_TASKS_READY,
        Task.context_mode == SYNTH_CONTEXT_MODE,
        Task.status != "cancelled",
        task_access.reads_task(actor),
        Details.instance_id == Synth.id,
        Task.user_id == Attempt.requester_id,
        Occurrence.task_id == Task.id,
        Occurrence.launch_accounted.is_(True),
        Occurrence.run_id == Attempt.run_id,
        Occurrence.thread_id == Attempt.thread_id,
        Piece.activation_id == Attempt.activation_id,
    )
    query = (
        select(
            Synth.id.label("synth_id"),
            Work.id.label("work_id"),
            Attempt.id.label("attempt_id"),
            Attempt.requester_id,
            Attempt.thread_id,
            Attempt.incarnation,
            Attempt.run_id,
            Attempt.activation_id,
            Piece.task_id,
            Piece.occurrence_id,
            Piece.starts,
        )
        .select_from(Synth)
        .join(Work, Work.instance_id == Synth.id)
        .join(Attempt, Attempt.work_id == Work.id)
        .join(Conversation, Conversation.work_id == Work.id)
        .join(ThreadMetaRow, ThreadMetaRow.thread_id == Attempt.thread_id)
        .outerjoin(Piece, Piece.work_id == Work.id)
        .outerjoin(Occurrence, Occurrence.id == Piece.occurrence_id)
        .outerjoin(Task, Task.id == Piece.task_id)
        .outerjoin(Details, Details.task_id == Task.id)
        .where(
            Synth.sharing == SHARED,
            Synth.status != "provisioning",
            task_access.reads(actor),
            Synth.id.in_(accessible),
            Conversation.kind == "assignment",
            Conversation.instance_id == Synth.id,
            Conversation.thread_id == Attempt.thread_id,
            Attempt.incarnation == ThreadMetaRow.incarnation,
            Attempt.incarnation != "",
            Attempt.run_id != "",
            or_(Piece.occurrence_id.is_(None), scheduled),
        )
        .order_by(Attempt.id)
        .limit(MAX_ATTEMPTS)
    )
    return db.execute(query).all()


def _read(service, actor, version, service_id, history, installation, limit, after):
    def current(db, initial, include_history):
        user = db.get(UserRow, actor)
        if not current_administrator(db, actor, user) or user.token_version != version or service.store is not get_connection_store():
            raise ValueError
        row = db.scalar(select(ServiceConnectionRow).where(ServiceConnectionRow.service_id == service_id, ServiceConnectionRow.scope == "company"))
        entry = service._entry_of(row) if row and row.id else None
        if not entry or not entry.kinds.company:
            raise ValueError
        connection = (row.id, entry)
        if not app_config.agent_connections_enabled():
            return connection, None, None, []
        try:
            enabled = _build(service.store, db, row).enabled
            switches = _switches(initial, row, entry, enabled)
        except Exception:
            return connection, None, None, []
        grants, following, accessible = _grants(db, actor, row, entry, switches, limit, after)
        candidates = []
        if include_history and accessible and type(history) is ActionStore and history.installation == installation:
            try:
                candidates = _candidates(db, actor, accessible)
            except Exception:
                raise _HistoryGap from None
        # The grant file has its own lifetime. Compare only what the same
        # SQL snapshot may reveal, ignoring changes to unrelated switches.
        try:
            latest = _switches(service.read_extensions(), row, entry, enabled)
        except Exception:
            return connection, None, None, []
        if _grants(db, actor, row, entry, latest, limit, after) != (grants, following, accessible):
            return connection, None, None, []
        return connection, grants, following, candidates

    def snapshot(include_history):
        try:
            initial = service.read_extensions()
        except Exception:
            initial = None
        with service.store.transaction() as db:
            return current(db, initial, include_history)

    try:
        connection, _, _, candidates = snapshot(True)
    except _HistoryGap:
        # A failed SELECT can leave the transaction unusable. Repeat all
        # grant and authority checks without depending on task tables.
        connection, _, _, candidates = snapshot(False)
    matched = set()
    if candidates:
        # Keep optional history on a separate transaction. A missing table
        # aborts a PostgreSQL transaction and must not hide the switches.
        try:
            with service.store.sessions() as db:
                connection_id, entry = connection
                matched = recorded(db.connection(), history, candidates, connection_id, entry, service.catalog.descriptions.get(service_id))
        except Exception:
            matched = set()
    try:
        latest, grants, following, candidates = snapshot(bool(matched))
    except _HistoryGap:
        latest, grants, following, candidates = snapshot(False)
    if latest != connection:
        return None
    tasks = {("schedule" if item.occurrence_id else "assignment", item.synth_id, item.task_id or item.work_id) for item in candidates if item in matched}
    return dict(grants=grants, next_grant=following, recorded_tasks=[dict(kind=kind, synth_id=synth, task_id=task) for kind, synth, task in sorted(tasks)], coverage="examples", private_work_excluded=True)


async def company_usage(request, service_id, *, installation, history=None, limit=50, after=None):
    """Read one page of visible switches and a bounded sample of recorded calls."""
    from app.gateway.authz import resolve_route_permissions_for_request
    from app.gateway.routers import agent_instances
    from app.gateway.routers.connections import _administrator

    async def viewer():
        service, actor = await _administrator(request)
        auth = request.state.auth
        user = auth.require_user()
        if not auth.has_permission("agents", "read") or actor != str(user.id) or type(user.token_version) is not int:
            raise ValueError
        agents = await agent_instances._service(request)
        person = await agent_instances._actor(request)
        if person.subject_id != actor:
            raise ValueError
        await agents._human(person)
        if "agents:read" not in await resolve_route_permissions_for_request(request, user):
            raise ValueError
        return service, actor, user.token_version

    if type(limit) is not int or not 1 <= limit <= 100 or (after is not None and (type(after) is not str or len(after) > 32)):
        return None
    try:
        authority = await viewer()
        result = await run_file_io(_read, *authority, service_id, history, installation, limit, after)
        if await viewer() == authority:
            return result
    except Exception:
        # Never pass through a database, history or configuration diagnostic.
        return None

"""The services a synth's job needs, as they stand for one person on this synth: codes, and what a row shows beside them."""

from sqlalchemy import select

from app.connections.personal_grants import _accessible, _reader
from app.connections.service import _BLOCKED_SETUP
from deerflow.config import app_config
from deerflow.mcp.service_connections import choice_problem
from deerflow.persistence.service_connections.model import WITH, WITHOUT, SynthConnectionGrantRow
from deerflow.utils.file_io import run_file_io


def _state(service, snap, entry, row, grant, administrator, connections_on):
    """The code, and why: always for ``unavailable``, and where an account is there that needs signing in again. The first that fits counts."""

    def signing_in(state, reason=None):
        """``state``, where a sign-in begun now can come about."""
        if service.reason:
            return "unavailable", "not-available"
        if service._setup_state(entry, snap) in _BLOCKED_SETUP:
            if administrator:
                return "set-up", "setup-needed" if row else None
            return ("unavailable", "setup-needed") if row else ("ask-administrator", None)
        if service._sign_in_state(entry, snap) not in (None, "open"):
            return "unavailable", "sign-in-stopped"
        return state, reason

    if not connections_on:
        return "unavailable", "connections-off"
    if service.reason in {"no-secret", "no-database"}:
        return "unavailable", "not-available"
    switch = snap.switches.get(entry.id)
    if not switch or not switch.enabled:
        return signing_in("switched-off") if administrator else ("ask-administrator", None)
    if row is None:
        return signing_in("not-connected")
    if grant and choice_problem(grant.choice, entry):
        return "unavailable", "no-longer-offered"
    state, reason = service._state(row, snap)
    if state == "connected":
        return "in-use" if grant else "not-in-use", None
    if state != "needs-reconnect":
        return "unavailable", state
    if reason == "secret-unreadable" and not administrator:
        return "unavailable", reason
    return signing_in("needs-reconnect", reason)


def _rows(db, service, actor_id, synth, service_ids, administrator, connections_on):
    if service is None:
        return []
    snap = service._snapshot(actor_id, company=False, session=db)
    grants = SynthConnectionGrantRow
    given = {grant.connection_id: grant for grant in db.scalars(select(grants).where(grants.agent_instance_id == synth.id, grants.user_id == actor_id))}
    result = []
    for service_id in dict.fromkeys(service_ids):
        entry = service.catalog.entry(service_id)
        if entry is None or entry.kinds.personal != "sign-in":
            continue
        row = next(iter(snap.by_service.get(service_id, ())), None)
        grant = given.get(row.id) if row else None
        state, reason = _state(service, snap, entry, row, grant, administrator, connections_on)
        kind = "shared_synth" if synth.sharing == "shared" and entry.tools.shared_synth is not None else "personal"
        limited = getattr(entry.tools, kind) is not None
        note = entry.display.limit_notes.get(kind) if limited else None
        client = service.catalog.client_display(entry.client_key)
        words = entry.display.choices if entry.actions else None
        result.append(
            {
                "service_id": service_id,
                "name": entry.name,
                "vendor": client.vendor or entry.name,
                "picture": service.catalog.picture_url(service_id),
                "glyph": entry.display.glyph,
                "state": state,
                "reason": reason,
                "account_label": row.account_label if row else None,
                "choice": grant.choice if grant and grant.choice in (WITH, WITHOUT) else None,
                "choices": words.model_dump(by_alias=True) if words else None,
                "limited": limited,
                "limit_note": note.model_dump() if note else None,
                "provider_app": service._sign_in_state(entry, snap) is not None,
            }
        )
    return result


async def needed_services(agents, service, actor, instance_id, service_ids, *, administrator):
    """In the order asked. What people cannot sign in to for themselves here is left out."""
    connections_on = await run_file_io(app_config.agent_connections_enabled)
    async with _reader(agents) as session:
        synth = await _accessible(agents, session, actor, instance_id)
        return await session.run_sync(_rows, service, actor.subject_id, synth, service_ids, administrator, connections_on)

"""What everybody may do with the company's connection to a service, chosen by an administrator."""

from sqlalchemy import select

from app.connections.authority import lock_company_administrator
from app.connections.store import ConnectionRefusal, unavailable
from deerflow.config import synth_start
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_questions.sql import ending_for_company


def end_waiting(db, entry):
    """End the waiting questions that the company's saved choice keeps back, also one that a new connection began with."""
    if not synth_start.SYNTH_START_READY:
        return
    db.flush()
    saved = db.execute(select(ServiceConnectionRow.choice).where(ServiceConnectionRow.service_id == entry.id, ServiceConnectionRow.scope == "company")).one_or_none()
    if saved is not None and (ending := ending_for_company(entry, saved.choice)) is not None:
        db.execute(ending)


def set_company_choice(service, service_id, choice, actor):
    """It counts for every call whose last check comes later. It never makes a connection, nor touches what owners chose."""
    if service.reason in {"no-secret", "no-database"}:
        raise unavailable(service.reason)
    with service.store.transaction(write=True) as db:
        if not lock_company_administrator(db, actor):
            raise ConnectionRefusal("not-administrator", "Only an administrator can do this.", status=403)
        row = db.scalar(select(ServiceConnectionRow).where(ServiceConnectionRow.service_id == service_id, ServiceConnectionRow.scope == "company").with_for_update())
        if row is None:
            raise ConnectionRefusal("not-connected", "There is no such connection.", status=404)
        entry = service.catalog.entry(service_id)
        if entry is None or not entry.actions:
            raise ConnectionRefusal("no-choice", f"There is nothing to choose for {entry.name if entry else service_id} right now.")
        row.choice = choice
        end_waiting(db, entry)
    return service.service_view(service_id, actor, True)["company"]

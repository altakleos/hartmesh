"""An administrator's choice between the provider's app and the company's own.

A switch touches no connection and deletes no app: each connection goes on with
the app it was made with, and the other one can be used again.
"""

from datetime import UTC, datetime

from app.connections import service_status
from app.connections.authority import lock_company_administrator
from app.connections.sign_in import NeedWord, _setup_needed, _write, not_answering
from app.connections.store import ConnectionRefusal, unavailable
from deerflow.mcp.service_connections import whom_to_ask
from deerflow.persistence.service_connections.model import ConnectionClientRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository


def _choose(service, client_key, use, actor, asked=False):
    if service.reason is not None:
        raise unavailable(service.reason)
    entry = service._client_services(client_key, False)[0]
    vendor = service.catalog.client_display(client_key).vendor or entry.name
    with service.store.transaction(write=True) as session:
        if not lock_company_administrator(session, actor):
            raise ConnectionRefusal("not-administrator", "Only an administrator can do this.", status=403)
        repo = ServiceConnectionRepository(session)
        repo.hold_client(client_key)
        own = session.get(ConnectionClientRow, client_key)
        if use == "own":
            if own is None or own.source != "provided":
                raise _setup_needed(entry)
            repo.choose_app(client_key, use, actor, datetime.now(UTC))
        else:
            state = service.store.provider_app_state(session, entry)
            if state is None:
                raise ConnectionRefusal("app-not-offered", f"Your provider's {vendor} app is not offered on this installation, so nothing was changed.")
            # Pressed again after a lost answer, it is done already, whatever the service says now.
            if service.store.app_for_sign_in(session, entry, own) != use:
                if not asked:
                    return NeedWord(vendor)
                if state != "open":
                    raise ConnectionRefusal("sign-in-stopped", f"Signing in to {vendor} isn't available right now, so nothing was changed. Ask {whom_to_ask(service.store, True)}.")
                repo.choose_app(client_key, use, actor, datetime.now(UTC))
        return {"client_key": client_key, "app": service._app_setup(entry, service._snapshot(actor, service_id=entry.id, administrator=True, session=session))}


async def use_app(service, client_key, use, actor):
    """Let new sign-ins use the ``provider``'s app or the company's ``own``.

    Nobody is moved to an app with which nobody could sign in, so the provider's
    service is asked first, and nothing in the database is held meanwhile.
    """
    result = await _write(_choose, service, client_key, use, actor)
    if isinstance(result, NeedWord):
        if not await service_status.ask(service):
            raise not_answering(service, result.name, True)
        result = await _write(_choose, service, client_key, use, actor, True)
    return result

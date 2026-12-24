"""Keep the installation's connection service available until runtime shutdown."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from app.connections import service_status
from app.connections.service import build_service
from deerflow.mcp.service_catalog import set_current_service_catalog
from deerflow.mcp.service_connections import set_connection_store
from deerflow.mcp.service_credentials import tell_operator
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.tools.builtins.suggest_connection_tool import suggestion_source
from deerflow.utils.file_io import await_drained
from deerflow.utils.task_end import end_tasks

logger = logging.getLogger("app.connections")
FORGET_SECONDS = 60


def _forget(store):
    with store.transaction(write=True) as session:
        ServiceConnectionRepository(session).forget_accounts(datetime.now(UTC))


async def _forget_accounts(service):
    """An account's name waits ten minutes for its person. Unread, it goes without anybody coming back."""
    while True:
        await asyncio.sleep(FORGET_SECONDS)
        if not service.started:
            continue  # The tables may still be on their way.
        failed = False
        try:
            await await_drained(asyncio.to_thread(_forget, service.store))
        except Exception:
            failed = True
        tell_operator(
            "names not cleared",
            failed,
            "connections: the names of refused accounts could not be cleared; trying again every minute",
            "connections: the names of refused accounts are cleared again",
            level=logging.WARNING,
        )


def watch_sign_in_service(service):
    """Begin to ask the sign-in service, once the tables are there. Nobody waits for it, and the lifetime ends it."""
    if service.store.sessions is not None and service.provider_apps():
        service.tasks.append(asyncio.create_task(service_status.poll(service), name="sign-in-service-status"))


@asynccontextmanager
async def connection_service_lifetime(app, config):
    service = await asyncio.to_thread(build_service, config)
    previous = set_connection_store(service.store if service.store.sessions is not None else None)
    previous_catalogue = set_current_service_catalog(service.catalog)
    app.state.connection_service = service
    if service.store.sessions is not None:
        service.tasks.append(asyncio.create_task(_forget_accounts(service), name="refused-account-names"))
    try:
        with suggestion_source(service.suggestible_entries):
            yield service
    finally:
        await end_tasks(service.tasks)
        service.tasks.clear()
        app.state.connection_service = None
        set_connection_store(previous)
        set_current_service_catalog(previous_catalogue)

"""Keep the installation's connection service available until runtime shutdown."""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from app.connections.service import build_service
from deerflow.mcp import service_catalog
from deerflow.mcp.service_catalog import set_current_service_catalog
from deerflow.mcp.service_connections import set_connection_store
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.tools.builtins.suggest_connection_tool import suggestion_source
from deerflow.utils.file_io import await_drained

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
        try:
            await await_drained(asyncio.to_thread(_forget, service.store))
        except Exception:
            logger.warning("connections: the names of refused accounts could not be cleared; trying again in a minute")


@asynccontextmanager
async def connection_service_lifetime(app, config):
    service = await asyncio.to_thread(build_service, config)
    previous = set_connection_store(service.store if service.store.sessions is not None else None)
    previous_catalogue = set_current_service_catalog(service.catalog)
    app.state.connection_service = service
    # Only a sign-in with the provider's app leaves such a name.
    forgetting = asyncio.create_task(_forget_accounts(service)) if service_catalog.PROVIDER_APPS_READY and service.store.sessions is not None else None
    try:
        with suggestion_source(service.suggestible_entries):
            yield service
    finally:
        if forgetting is not None:
            forgetting.cancel()
            await asyncio.gather(forgetting, return_exceptions=True)
        app.state.connection_service = None
        set_connection_store(previous)
        set_current_service_catalog(previous_catalogue)

"""Keep the installation's connection service available until runtime shutdown."""

import asyncio
from contextlib import asynccontextmanager

from app.connections.service import build_service
from deerflow.mcp.service_catalog import set_current_service_catalog
from deerflow.mcp.service_connections import set_connection_store
from deerflow.tools.builtins.suggest_connection_tool import suggestion_source


@asynccontextmanager
async def connection_service_lifetime(app, config):
    service = await asyncio.to_thread(build_service, config)
    previous = set_connection_store(service.store if service.store.sessions is not None else None)
    previous_catalogue = set_current_service_catalog(service.catalog)
    app.state.connection_service = service
    try:
        with suggestion_source(service.suggestible_entries):
            yield service
    finally:
        app.state.connection_service = None
        set_connection_store(previous)
        set_current_service_catalog(previous_catalogue)

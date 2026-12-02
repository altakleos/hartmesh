"""Assemble catalogue-backed tools for this run, outside the company file cache."""

import asyncio
import logging

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.service_connections import get_connection_store
from deerflow.tools.sync import make_sync_tool_wrapper

logger = logging.getLogger(__name__)


async def _discover(name, *, expected_definition):
    from deerflow.mcp.service_connections import discover_service_connection

    return await discover_service_connection(name, expected_definition=expected_definition)


async def discover_available(definitions, excluded_names):
    available = {}
    for name, definition in definitions.items():
        if name in excluded_names:
            logger.warning("Skipping catalogue connection with an existing runtime name: %s", name)
        elif definition.enabled:
            available[name] = definition
    results = await asyncio.gather(*(_discover(name, expected_definition=definition) for name, definition in available.items()))
    tools = [tool for (name, definition), result in zip(available.items(), results, strict=True) if not result.reason and result.definition == definition for tool in result.tools]
    return tools, ExtensionsConfig(mcpServers=available)


def get_service_connection_tools(user_id, excluded_names):
    if get_connection_store() is None:
        return [], ExtensionsConfig()
    from deerflow.mcp.service_connections import stored_definitions

    definitions = stored_definitions(owner_user_id=user_id)
    if not definitions:
        return [], ExtensionsConfig()
    return make_sync_tool_wrapper(discover_available, "service connection discovery")(definitions, excluded_names)

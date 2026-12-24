"""Assemble catalogue-backed tools for this run, outside the company file cache."""

import asyncio
import logging
from contextvars import ContextVar

from deerflow.config.extensions_config import ExtensionsConfig
from deerflow.mcp.service_connections import PASSING_REASONS, discover_service_connection, held_back, stored_definitions
from deerflow.tools.sync import make_sync_tool_wrapper

logger = logging.getLogger(__name__)

# From the reading of the tools to the words of the same run, which are written right after it. A list, as the
# reading may happen in a copy of this context.
_unreached: ContextVar[list | None] = ContextVar("unreached_service_connections", default=None)
_limited: ContextVar[list | None] = ContextVar("limited_service_connections", default=None)


async def discover_available(definitions, excluded_names):
    available = {}
    for name, definition in definitions.items():
        if name in excluded_names:
            logger.warning("Skipping catalogue connection with an existing runtime name: %s", name)
        elif definition.enabled:
            available[name] = definition
    results = await asyncio.gather(*(discover_service_connection(name, expected_definition=definition) for name, definition in available.items()))
    unreached, limited = _unreached.get(), _limited.get()
    if unreached is not None:
        for (name, definition), result in zip(available.items(), results, strict=True):
            data = definition.service_connection
            service = data["label"].rsplit(" (", 1)[0]
            if result.reason in PASSING_REASONS:
                unreached.append((name, service, data["scope"]))
            elif limited is not None and not result.reason and result.definition == definition and (held := held_back(definition, result.names)):
                limited.append((name, service, held))
    tools = [tool for definition, result in zip(available.values(), results, strict=True) if not result.reason and result.definition == definition for tool in result.tools]
    return tools, ExtensionsConfig(mcpServers=available)


def keep_unreached(names):
    """An agent that is given only some connections is told of no other."""
    for told in (_unreached, _limited):
        told.set([item for item in told.get() or () if item[0] in names])


def take_limited():
    """The name of each company connection with a limiting choice, and what that keeps back. Told once, like the next one."""
    found = _limited.get()
    _limited.set(None)
    return sorted(((service, held) for _, service, held in found or ()), key=lambda item: item[0])


def take_unreached():
    """The name and scope of each connection that the tools just read could not reach. Told once, to the run being built."""
    found = _unreached.get()
    _unreached.set(None)
    return sorted((service, scope) for _, service, scope in found or ())


def get_service_connection_tools(user_id, excluded_names):
    _unreached.set([])
    _limited.set([])
    definitions = stored_definitions(owner_user_id=user_id)
    if not definitions:
        return [], ExtensionsConfig()
    return make_sync_tool_wrapper(discover_available, "service connection discovery")(definitions, excluded_names)

"""Offer a personal connection from the authenticated caller's current catalogue."""

import asyncio
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Annotated

from langchain_core.tools import tool
from pydantic import Field

from deerflow.agent_instances.contract import Refusal
from deerflow.mcp.service_catalog import ServiceEntry
from deerflow.runtime.user_context import get_authenticated_user_id

_source: Callable[[str], Sequence[ServiceEntry]] | None = None


@contextmanager
def suggestion_source(reader: Callable[[str], Sequence[ServiceEntry]]) -> Iterator[None]:
    global _source
    previous, _source = _source, reader
    try:
        yield
    finally:
        _source = previous


def _available(owner: str):
    if _source is None or not owner or get_authenticated_user_id() not in (None, owner):
        return {}
    try:
        return {entry.id: entry for entry in _source(owner)}
    except Refusal:
        return {}


def connection_suggestion(owner: str, *, product: str, channel: str | None):
    available = _available(owner)
    if not available:
        return None, ""

    offered_ids = frozenset(available)

    @tool("suggest_connection", response_format="content_and_artifact")
    async def suggest_connection(service_id: Annotated[str, Field(description="An id from the connections_available list.")]):
        """Offer the person a way to connect one of the services listed in the instructions under "connections_available". Use it once, when the person asks for something that service would give. Its only effect is that offer."""
        entry = (await asyncio.to_thread(_available, owner)).get(service_id) if service_id in offered_ids else None
        if entry is None:
            return f"{service_id} cannot be offered. Do not suggest it again in this run.", None
        if channel:
            return (
                f"No button can be shown in this chat. Tell the person in one sentence that connecting {entry.name} lets you do this, "
                f"that they can connect it in {product} on the web under Settings > Connections, and to ask again after connecting.",
                None,
            )
        return (
            f"A button to connect {entry.name} is shown to the person. Tell them in one sentence that connecting {entry.name} lets you do this, and to ask again after connecting.",
            {"connection_card": {"kind": "connect", "service_id": entry.id, "service_name": entry.name}},
        )

    lines = ["<connections_available>", "The person has not connected these services, so you have no tools for them:"]
    lines.extend(f"- {entry.id}: {entry.description.en}" for entry in available.values())
    lines.extend(("When the person asks for something one of these services would give, call suggest_connection once with its id. Never suggest a service that is not in this list.", "</connections_available>"))
    return suggest_connection, "\n\n" + "\n".join(lines)

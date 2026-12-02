"""Access to the connection store installed by the Gateway for a runtime lifetime."""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Protocol

from sqlalchemy.orm import Session

from deerflow.mcp.service_catalog import ServiceCatalog


class ConnectionStore(Protocol):
    catalog: ServiceCatalog

    def transaction(self, *, write: bool = False) -> AbstractContextManager[Session]: ...


_store: ConnectionStore | None = None


def get_connection_store() -> ConnectionStore | None:
    return _store


def set_connection_store(store: ConnectionStore | None) -> ConnectionStore | None:
    global _store
    previous, _store = _store, store
    return previous

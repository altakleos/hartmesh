"""Bind stored connection credentials to the destinations authorized at issuance."""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from deerflow.mcp.service_catalog import ServiceEntry


def _host(url: str | None) -> str | None:
    if not url:
        return None
    try:
        address = urlsplit(url)
        hostname, port = address.hostname, address.port
    except ValueError:
        return None
    if not hostname:
        return None
    if ":" in hostname:
        hostname = f"[{hostname}]"
    return hostname if port is None else f"{hostname}:{port}"


def _hosts(*urls: str | None) -> list[str]:
    return sorted({host for url in urls if (host := _host(url)) is not None})


def address_hosts(address: str | None) -> list[str]:
    return _hosts(address)


def connection_hosts(entry: ServiceEntry) -> list[str]:
    return _hosts(entry.mcp_url, entry.token_endpoint, entry.revocation_endpoint)


def client_hosts(entry: ServiceEntry) -> list[str]:
    return _hosts(entry.token_endpoint, entry.revocation_endpoint)


def destination_allowed(issued_hosts: Collection[str] | None, url: str | None) -> bool:
    host = _host(url)
    return host is not None and issued_hosts is not None and host in issued_hosts


def hosts_changed(issued_hosts: Collection[str] | None, current_hosts: Collection[str]) -> bool:
    return issued_hosts is None or not set(current_hosts).issubset(issued_hosts)

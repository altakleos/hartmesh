"""Credential destination checks use a synthetic catalogue and no network."""

from types import SimpleNamespace

import pytest

from deerflow.mcp.service_host_binding import client_hosts, connection_hosts, destination_allowed, hosts_changed


@pytest.fixture
def entry():
    return SimpleNamespace(
        mcp_url="https://Tools.example.com/mcp",
        token_endpoint="https://Keys.example.com:8443/token",
        revocation_endpoint="https://Keys.example.com:8443/revoke",
    )


def test_sorted_unique_hosts_are_bound_separately_for_each_credential(entry):
    assert connection_hosts(entry) == ["keys.example.com:8443", "tools.example.com"]
    assert client_hosts(entry) == ["keys.example.com:8443"]


def test_a_missing_binding_never_authorizes_a_destination(entry):
    assert not destination_allowed(None, entry.token_endpoint)
    assert not destination_allowed(None, None)
    assert not destination_allowed([], entry.token_endpoint)


def test_path_changes_and_retired_destinations_do_not_require_a_reconnect(entry):
    issued = connection_hosts(entry)
    entry.mcp_url = "https://tools.example.com/v2/mcp"
    entry.revocation_endpoint = None
    assert not hosts_changed(issued, connection_hosts(entry))
    assert destination_allowed(issued, entry.mcp_url)


def test_an_added_destination_requires_a_reconnect(entry):
    issued = connection_hosts(entry)
    entry.token_endpoint = "https://keys.example.com:9443/token"
    assert hosts_changed(issued, connection_hosts(entry))
    assert not destination_allowed(issued, entry.token_endpoint)

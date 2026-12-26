"""Stored service tools join the caller's inventory without entering the file registry."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deerflow.agent_instances import connections
from deerflow.agent_instances.contract import AgentConflict
from deerflow.config import synth_start
from deerflow.mcp.service_connections import StoredConnectionDefinition


def definition(row_id="c" * 32, *, service="sample-mail", state=None, scope="company"):
    name = "Sample Mail" if service == "sample-mail" else service
    return StoredConnectionDefinition(
        type="http",
        url="https://example.test/mcp" if state != "no-longer-offered" else None,
        enabled=state is None,
        description=name,
        capability={"id": f"service-connection:{row_id}", "instance_binding_secret": connections.catalogue_binding_secret(row_id)},
        service_connection={"service_id": service, "scope": scope, "owner_user_id": "alice" if scope == "personal" else None, "connection_id": row_id, "unusable": state, "label": name + (" (company)" if scope == "company" else " (yours)")},
    )


def test_company_switch_follows_only_the_current_database_row(tmp_path, monkeypatch):
    file = tmp_path / "extensions.json"
    file.write_text('{"mcpServers":{}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    current = definition()
    monkeypatch.setattr(connections, "_stored_company_definitions", lambda *_: {"sample-mail": current})
    [item] = connections.list_connections("synth", manager=True)
    assert item["service_name"] == "Sample Mail" and item["service_id"] == "sample-mail" and item["account_label"] is None
    connections.change_grant("synth", item["id"], "owner", give=True)
    assert list(json.loads(file.read_text())["mcpServers"]) == []
    assert connections.list_connections("synth", manager=False) == [{"name": "sample-mail", "service_name": "Sample Mail", "picture": None, "glyph": None}]
    for state, grantable in [("needs-reconnect", True), ("switched-off", True), ("no-longer-offered", False)]:
        current = definition(state=state)
        [item] = connections.list_connections("synth", manager=True)
        assert item["given"] and item["can_give"] is grantable and item["reason"] == state
        assert connections.granted_connections("synth") == []
    current = definition("d" * 32)
    [replacement] = connections.list_connections("synth", manager=True)
    assert not replacement["given"] and connections.list_connections("synth", manager=False) == []


def test_by_address_names_take_precedence_and_stored_personal_rows_never_enter_company_grants(monkeypatch):
    monkeypatch.setattr(connections, "_stored_company_definitions", lambda *_: {"sample-mail": definition()})
    rows = list(connections._connections({"mcpServers": {"sample-mail": {"type": "http", "url": "https://legacy.example"}}}))
    assert len(rows) == 1 and rows[0].server.url == "https://legacy.example"


def test_a_connection_by_address_is_switched_on_without_a_choice_and_takes_none(tmp_path, monkeypatch):
    monkeypatch.setattr(synth_start, "SYNTH_START_READY", True)
    monkeypatch.setattr(connections, "_stored_company_definitions", lambda *_: {})
    file = tmp_path / "extensions.json"
    file.write_text('{"mcpServers":{"old":{"type":"http","url":"https://old.example"}}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(file))
    [item] = connections.list_connections("synth", manager=True)
    for refused in (lambda: connections.change_grant("synth", item["id"], "owner", give=True, choice="with"), lambda: connections.choose_for_grant("synth", item["id"], "with", synth_name="Pear counter")):
        with pytest.raises(AgentConflict) as conflict:
            refused()
        assert conflict.value.reason == "no-choice"
    connections.change_grant("synth", item["id"], "owner", give=True)
    [(_, record)] = json.loads(file.read_text())["agentConnections"]["agents"]["synth"].items()
    assert set(record) == {"given_by", "given_at"}
    assert not {"choice", "company_choice", "choices"} & connections.list_connections("synth", manager=True)[0].keys()


@pytest.mark.asyncio
async def test_run_discovery_loads_both_scopes_without_crossing_a_file_name(monkeypatch):
    from deerflow.mcp import service_tools
    from deerflow.mcp.cache import CompanyServerTools

    company = definition()
    personal = definition("b" * 32, scope="personal")
    tool = SimpleNamespace(name="my_sample-mail_read")
    discover = AsyncMock(return_value=CompanyServerTools(tools=(tool,), definition=personal))
    monkeypatch.setattr(service_tools, "discover_service_connection", discover)
    tools, config = await service_tools.discover_available({"sample-mail": company, "my_sample-mail": personal}, {"sample-mail"})
    assert tools == [tool] and list(config.mcp_servers) == ["my_sample-mail"]
    discover.assert_awaited_once_with("my_sample-mail", expected_definition=personal)


def test_forged_file_metadata_does_not_issue_a_stored_connection(monkeypatch):
    monkeypatch.setattr(connections, "_stored_company_definitions", lambda *_: {})
    (item,) = connections._connections({"mcpServers": {"fake": {"type": "http", "url": "https://legacy.test", "service_connection": {"scope": "company", "unusable": "switched-off"}}}})
    assert item.catalogue is None and item.reason is None


def test_unavailable_service_database_keeps_by_address_company_grants(monkeypatch):
    from deerflow.agent_instances.contract import Refusal
    from deerflow.mcp import service_connections

    def unavailable(**_):
        raise Refusal("Connections database is unavailable.", reason="sign-in-unavailable", status=503)

    monkeypatch.setattr(service_connections, "get_connection_store", lambda: object())
    monkeypatch.setattr(service_connections, "stored_definitions", unavailable)
    (found,) = connections._connections({"mcpServers": {"old": {"type": "http", "url": "https://old.example"}}})
    assert found.name == "old" and found.catalogue is None

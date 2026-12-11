"""Browser administration of installation service switches and client credentials."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.gateway.refusals import refusal_handler
from app.gateway.routers import connections
from deerflow.agent_instances.contract import Refusal


@pytest.fixture
def installation(monkeypatch):
    app = FastAPI()
    app.include_router(connections.router)
    app.add_exception_handler(Refusal, refusal_handler)
    service = Mock(reason=None)
    service.set_enabled.return_value = {"id": "sample-notes", "enabled": True}
    service.set_client.return_value = {"client_key": "sample-suite", "client_id": "app"}
    app.state.connection_service = service
    monkeypatch.setattr(connections, "get_current_user_from_request", AsyncMock(return_value=SimpleNamespace(id="admin")))
    role = AsyncMock(return_value=True)
    monkeypatch.setattr(connections, "is_admin_user", role)
    return TestClient(app), service, role


def test_only_the_current_administrator_changes_a_switch(installation):
    """Both the role and acting account are taken from the caller of this request."""
    client, service, role = installation
    url = "/api/connections/services/sample-notes"
    assert client.put(url, json={"enabled": True}).json() == {"id": "sample-notes", "enabled": True}
    service.set_enabled.assert_called_once_with("sample-notes", True, actor="admin")
    role.return_value = False
    refused = client.put(url, json={"enabled": False})
    assert refused.status_code == 403 and refused.json()["reason"] == "not-administrator"
    assert service.set_enabled.call_count == 1


def test_setting_and_clearing_a_client_never_echoes_the_secret(installation):
    """Validation and successful responses exclude submitted credentials."""
    client, service, _ = installation
    url = "/api/connections/clients/sample-suite"
    saved = client.put(url, json={"client_id": "app", "client_secret": "opaque-secret"})
    assert saved.status_code == 200 and "opaque-secret" not in saved.text
    service.set_client.assert_called_once_with("sample-suite", "app", "opaque-secret", actor="admin")
    bad = client.put(url, json={"client_secret": "opaque-secret"})
    assert bad.status_code == 422 and "opaque-secret" not in bad.text
    assert client.put(url, json={"client_id": "app"}).status_code == 200
    assert client.delete(url).status_code == 204
    service.clear_client.assert_called_once_with("sample-suite")


def test_unavailable_installation_refuses_browser_writes(installation):
    """Unavailable installation responses carry the reason displayed on the page."""
    client, service, _ = installation
    service.reason = "no-secret"
    refused = client.put("/api/connections/services/sample-notes", json={"enabled": True})
    assert refused.status_code == 409 and refused.json()["cause"] == "no-secret"
    service.set_enabled.assert_not_called()


@pytest.mark.parametrize("name", ["sample-mail", "my_custom"])
def test_all_company_writes_reserve_new_catalogue_names_but_preserve_old_ones(tmp_path, name, monkeypatch):
    """A colliding file name is blocked at the common write boundary."""
    from fastapi import HTTPException
    from support.service_examples import example_catalogue

    from app.gateway.routers.mcp import _commit_mcp_config_write
    from deerflow.mcp import service_catalog

    monkeypatch.setattr(service_catalog, "_current", example_catalogue())

    definition = {"type": "http", "url": "https://old.example/mcp"}
    with pytest.raises(HTTPException) as caught:
        _commit_mcp_config_write(tmp_path / "extensions.json", {"mcpServers": {name: definition}}, previous_raw={})
    assert caught.value.status_code == 409
    assert not (tmp_path / "extensions.json").exists()
    from app.gateway.routers import mcp

    monkeypatch.setattr(mcp, "reload_extensions_config", lambda: None)
    monkeypatch.setattr(mcp, "prepare_mcp_reconciliation", lambda *args, **kwargs: None)
    old = {"mcpServers": {name: definition.copy()}}
    _commit_mcp_config_write(tmp_path / "extensions.json", {"mcpServers": {name: definition}}, previous_raw=old)
    assert (tmp_path / "extensions.json").is_file()

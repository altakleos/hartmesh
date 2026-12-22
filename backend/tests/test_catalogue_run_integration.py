"""Run assembly, selected synth grants and secret-free call receipts using a local service."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from support.service_examples import example_catalogue
from test_agent_execution_runtime import execution
from test_service_connection_runtime import installation as installation

from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.mcp import service_catalog
from deerflow.mcp.service_host_binding import connection_hosts
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
from deerflow.persistence.user.model import UserRow
from deerflow.runtime.journal import RunJournal
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.tools.tools import get_available_tools


def _file(tmp_path, monkeypatch):
    path = tmp_path / "extensions.json"
    path.write_text('{"mcpServers":{}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(path))
    return path


def test_ordinary_and_custom_chat_tools_use_stable_ids_and_only_their_owners_credentials(installation, tmp_path, monkeypatch):
    env = installation("sample-mail")
    file = _file(tmp_path, monkeypatch)
    with env.store.transaction(write=True) as db:
        db.add(UserRow(id="ana", email="ana@example.test"))
        row_id, _ = ServiceConnectionRepository(db).save_connection(
            service_id="sample-mail",
            issued_hosts=connection_hosts(env.entry),
            scope="personal",
            owner_user_id="ana",
            method="sign-in",
            client_id=env.stub.client_id,
            connected_by="ana",
            connected_at=datetime.now(UTC),
            account_label=None,
            scopes_granted=[],
            access_expires_at=None,
            wrap_for_id=lambda id: (env.store.cipher.wrap(f"service-connection:{id}:access", "access-seed"), None),
        )
    config = SimpleNamespace(tools=[], models=[], get_model_config=lambda _: None)

    def get(user, selected=None):
        identity = set_current_user(SimpleNamespace(id=user))
        try:
            return {tool.name: tool for tool in get_available_tools(app_config=config, mcp_plugins=selected) if tool.name.startswith(("sample-mail_", "my_sample-mail_"))}
        finally:
            reset_current_user(identity)

    all_tools = get("ana")
    assert {"sample-mail_write_draft", "my_sample-mail_write_draft", "my_sample-mail_send_message", "my_sample-mail_reply", "my_sample-mail_forward"} <= all_tools.keys()
    assert not {"sample-mail_send_message", "sample-mail_reply", "sample-mail_forward"} & all_tools.keys()
    assert all_tools["sample-mail_write_draft"].description.startswith("Company Sample Mail: ")
    assert all_tools["my_sample-mail_write_draft"].description.startswith("Your Sample Mail: ")
    assert set(get("ana", [f"service-connection:{row_id}"])) == {name for name in all_tools if name.startswith("my_")}
    assert not get("ben", [f"service-connection:{row_id}"])
    assert set(get("ben")) == {name for name in all_tools if name.startswith("sample-mail_")}
    file.write_text("invalid file", encoding="utf-8")
    assert get("ana", [f"service-connection:{env.id}"]).keys() == {name for name in all_tools if name.startswith("sample-mail_")}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["message", "assignment"])
async def test_only_a_current_synth_grant_may_send_and_produce_a_catalogue_receipt(installation, tmp_path, monkeypatch, kind):
    env = installation("sample-mail")
    file = _file(tmp_path, monkeypatch)
    bound = replace(execution(), connection_origin=ConnectionOrigin(kind))
    monkeypatch.setattr(type(bound), "validate", AsyncMock())
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    with env.store.transaction(write=True) as db:
        db.get(ServiceConnectionRow, env.id).account_label = "company-account"
    [row] = connections.list_connections(bound.instance.id, manager=True)
    assert row["account_label"] is None
    # What a reader is shown of a listed service, apart from the model's text.
    catalogue = example_catalogue()
    monkeypatch.setattr(service_catalog, "_current", catalogue)
    [row] = connections.list_connections(bound.instance.id, manager=True)
    words = catalogue.entry("sample-mail").description.model_dump()
    assert words["en"] and words["zh"] and row["service_description"] == words != row["description"]
    assert connections.list_connections(bound.instance.id, manager=True, administrator=True)[0]["account_label"] == "company-account"
    assert (await connection_tools.issue_connection_tools(bound))[0] == []
    connections.change_grant(bound.instance.id, row["id"], "owner", give=True)
    tools, names = await connection_tools.issue_connection_tools(bound)
    assert names == [("sample-mail", True)]
    action = next(tool for tool in tools if tool.name == "sample-mail_write_draft")
    events = []

    class Journal(RunJournal):
        async def record_connection_call(self, changes):
            events.append(changes)

    monkeypatch.setattr(connection_tools, "get_runtime", lambda: SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: bound, "__run_journal": object.__new__(Journal)}))
    req = {"type": "tool_call", "id": "call-one", "name": action.name, "args": {}}
    await action.ainvoke(req, {})
    assert [event["outcome"] for event in events] == ["sending", "made"]
    assert all((e["origin"], e["service_id"], e["service_name"], e["scope"]) == (kind, "sample-mail", "Sample Mail", "company") and "owner_user_id" not in e for e in events)
    assert not any(s in (str(events) + file.read_text()) for s in ["company-account", "access-seed", "refresh-seed"])
    with env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, env.id)
        row.state = "needs-reconnect"
        row.state_reason = "token-refused"
    with pytest.raises(connection_tools.ConnectionRefused) as unavailable:
        await action.ainvoke(req, {})
    assert unavailable.value.reason == "needs-reconnect"
    assert unavailable.value.tool_artifact == {"connection_card": {"kind": "reconnect", "service_id": "sample-mail", "service_name": "Sample Mail", "scope": "company", "owner_user_id": None}}
    assert events[-1]["reason"] == "needs-reconnect"
    connections.change_grant(bound.instance.id, connections.list_connections(bound.instance.id, manager=True)[0]["id"], "owner", give=False)
    with pytest.raises(connection_tools.ConnectionRefused) as withdrawn:
        await action.ainvoke(req, {})
    assert withdrawn.value.reason == "not-given"


@pytest.mark.asyncio
async def test_checked_key_gateway_routes_fence_admin_owner_fields_and_connection_state(installation, monkeypatch):
    import httpx
    from fastapi import FastAPI, Request

    from app.connections.service import ConnectionService
    from app.gateway.refusals import refusal_handler
    from app.gateway.routers import connections as routes
    from deerflow.agent_instances.contract import Refusal

    env = installation("sample-reach")
    with env.store.transaction(write=True) as db:
        db.add(UserRow(id="reader", email="reader@example.test", system_role="admin"))
    service = ConnectionService(env.store, verification=True, return_address=None, secret="set", read_extensions=lambda: {})
    app = FastAPI()
    app.state.connection_service = service
    app.add_exception_handler(Refusal, refusal_handler)

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.user = SimpleNamespace(id="reader", system_role=request.headers.get("x-test-role", "user"))
        request.state.auth_source = request.headers.get("x-test-auth", "session")
        return await call_next(request)

    async def caller(request):
        return request.state.user

    monkeypatch.setattr(routes, "get_current_user_from_request", caller)
    app.include_router(routes.router)
    fields = {f.name: (env.stub.key if f.secret else env.stub.location) for f in env.entry.key_fields}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://product.test") as client:
        base = "/api/connections/sample-reach"
        admin = {"x-test-role": "admin"}
        assert (await client.put(base + "/key", json=fields)).status_code == 403
        assert (await client.put(base + "/key", json=fields, headers={**admin, "x-test-auth": "pat"})).status_code == 401
        assert (await client.post(base + "/check?scope=company")).status_code == 403
        assert (await client.post(base + "/check?scope=personal")).json()["reason"] == "not-connected"
        for invalid in [{}, dict(fields, unknown="undisclosed"), dict(fields, token=["undisclosed"]), dict(fields, token="undisclosed\r\ninvalid")]:
            response = await client.put(base + "/key", json=invalid, headers=admin)
            assert response.status_code == 422 and "undisclosed" not in response.text
        refused = await client.put(base + "/key", json=dict(fields, token="invalid"), headers=admin)
        assert refused.status_code == 502 and refused.json()["reason"] == "service-refused"
        with env.store.transaction() as db:
            assert db.get(ServiceConnectionRow, env.id).version == 1
        saved = await client.put(base + "/key", json=fields, headers=admin)
        assert saved.status_code == 200 and saved.json()["method"] == "key" and "tool_names" not in saved.json() and env.stub.key not in saved.text
        result = await client.post(base + "/check?scope=company", headers=admin)
        assert result.status_code == 200 and result.json()["tool_names"] == list(env.stub.tools)
        service.verification = False
        result = await client.post(base + "/check?scope=company", headers=admin)
        assert result.json()["tool_count"] == len(env.stub.tools) and "tool_names" not in result.json()
        service.reason = "no-secret"
        assert (await client.put(base + "/key", json=fields, headers=admin)).json()["cause"] == "no-secret"
        assert (await client.post(base + "/check?scope=company", headers=admin)).json()["cause"] == "no-secret"


@pytest.mark.asyncio
async def test_synth_reports_the_classified_failure_from_discovery_or_dispatch(installation, tmp_path, monkeypatch):
    from deerflow.mcp import cache
    from deerflow.mcp.service_connections import ServiceConnectionUnavailable

    installation("sample-mail")
    _file(tmp_path, monkeypatch)
    bound = replace(execution(), connection_origin=ConnectionOrigin("message"))
    monkeypatch.setattr(type(bound), "validate", AsyncMock())
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    [row] = connections.list_connections(bound.instance.id, manager=True)
    connections.change_grant(bound.instance.id, row["id"], "owner", give=True)
    tools, _ = await connection_tools.issue_connection_tools(bound)
    action = next(t for t in tools if t.name == "sample-mail_write_draft")
    events = []

    class Journal(RunJournal):
        async def record_connection_call(self, changes):
            events.append(changes)

    monkeypatch.setattr(connection_tools, "get_runtime", lambda: SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: bound, "__run_journal": object.__new__(Journal)}))
    request = {"type": "tool_call", "id": "refused-call", "name": action.name, "args": {}}
    for reason in ("busy", "switched-off", "no-longer-offered", "removed", "tool-not-offered", "unreachable", "client-replaced", "needs-reconnect"):
        with monkeypatch.context() as failed:
            failed.setattr(connection_tools, "_dispatch", AsyncMock(side_effect=ServiceConnectionUnavailable(reason, service="Sample Mail")))
            with pytest.raises(connection_tools.ConnectionRefused) as refusal:
                await action.ainvoke(request, {})
            expected = "needs-reconnect" if reason == "client-replaced" else reason
            assert events[-1]["reason"] == refusal.value.reason == expected
            if expected == "needs-reconnect":
                assert refusal.value.tool_artifact["connection_card"]["service_name"] == "Sample Mail"
            else:
                assert refusal.value.tool_artifact is None
    busy = ServiceConnectionUnavailable("busy", service="Sample Mail")
    monkeypatch.setattr(cache, "get_company_server_tools", AsyncMock(return_value=cache.CompanyServerTools(reason=busy.reason, unavailable=busy)))
    assert (await connection_tools.issue_connection_tools(bound)) == ([], [("sample-mail", False)])
    with pytest.raises(connection_tools.ConnectionRefused) as refused:
        await action.ainvoke(request, {})
    assert refused.value.reason == "busy" and "Sample Mail" in refused.value.guidance and events[-1]["outcome"] == "refused"

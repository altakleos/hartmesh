"""The installed catalogue is shared by the routes and inspected by the operator."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from test_service_pack import pack as pack

from app.connections import cli, sign_in_routes
from app.connections.lifetime import connection_service_lifetime
from app.connections.service import build_service
from app.gateway.routers import connections, mcp
from deerflow.mcp.service_catalog import reset_configured_service_catalog
from deerflow.mcp.service_host_binding import connection_hosts
from deerflow.mcp.service_pack import pack_summary
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow
from deerflow.persistence.service_connections.sql import ServiceConnectionRepository


@pytest.fixture
def sessions(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'accounts.db'}")
    for model in (ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow):
        model.__table__.create(engine)
    try:
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def fresh_snapshot():
    reset_configured_service_catalog()
    yield
    reset_configured_service_catalog()


def config(path, verification=True):
    return SimpleNamespace(
        product_pack=SimpleNamespace(path=path),
        connection_sign_in=SimpleNamespace(verification=verification, public_base_url="https://app.example.com"),
    )


def build(sessions, path, *, verification=True, extensions=None):
    return build_service(
        config(path, verification),
        sessions=sessions,
        environ={"HARTMESH_PROVIDER_KEYS_SECRET": "a" * 32},
        read_extensions=lambda: {"mcpServers": extensions or {}},
    )


@pytest.fixture
def browser(monkeypatch):
    app = FastAPI()
    app.include_router(sign_in_routes.router, prefix="/api/connections")
    app.include_router(mcp.router)

    async def caller(request):
        actor = request.headers.get("x-fixture-user")
        if not actor:
            raise HTTPException(401)
        return SimpleNamespace(id=actor)

    async def administrator(request):
        return request.headers.get("x-fixture-user") == "admin"

    monkeypatch.setattr(connections, "get_current_user_from_request", caller)
    monkeypatch.setattr(sign_in_routes, "is_admin_user", administrator)
    with TestClient(app) as client:
        yield client


def test_startup_list_and_operator_share_one_pack(pack, sessions, browser, capsys, caplog, monkeypatch):
    service = build(sessions, pack)
    browser.app.state.connection_service = service
    with caplog.at_level(logging.INFO):
        service.startup()
    assert f"connections: {pack_summary(service.catalog)}" in caplog.messages
    assert [line.removeprefix("connections: ") for line in caplog.messages if line.startswith("connections: product pack:")] == list(service.catalog.report.problems)
    headers = {"X-Fixture-User": "admin"}
    response = browser.get("/api/connections", headers=headers)
    assert response.headers["cache-control"] == "private, no-store"
    answer = response.json()
    assert answer["catalogue"] == "ready"
    assert answer["categories"] == [row.model_dump() for row in service.catalog.categories]
    assert len(answer["services"]) == 9
    services = {row["service_id"]: row for row in answer["services"]}
    mail = services["sample-mail"]
    assert set(mail) == {
        "service_id",
        "picture",
        "glyph",
        "note",
        "shared",
        "approvals_address",
        "limit_notes",
        "disconnect_note",
        "name",
        "description",
        "category",
        "offered",
        "limited",
        "status",
        "personal",
        "company",
        "connection_count",
        "enabled_by",
        "enabled_at",
        "unverified",
        "setup",
        "key_fields",
        "choices",
    }
    assert mail["choices"] is None
    assert mail["picture"] == service.catalog.picture_url("sample-mail")
    assert mail["glyph"] == "mail"
    assert mail["shared"] == {"vendor": "Sample Suite", "services": ["Sample Calendar", "Sample Mail"]}
    assert mail["setup"]["vendor"] == mail["shared"]["vendor"]
    assert mail["setup"]["guide"]["steps"][1]["return_address"] is True
    assert "**" in mail["setup"]["guide"]["steps"][0]["text"]["en"]
    assert mail["setup"]["guide"]["steps"][0]["link"].startswith("https://")
    assert set(mail["limit_notes"]["company"]) == {"en", "zh"}
    assert set(services["sample-pay"]["key_fields"][0]["help"]) == {"en", "zh"}
    assert services["sample-pay"]["picture"] is None
    service.set_client("sample-suite", "client", "secret", "admin")
    service.set_enabled("sample-mail", True, "admin")
    member = browser.get("/api/connections", headers={"X-Fixture-User": "member"}).json()
    assert "catalogue" not in member
    [mail] = member["services"]
    assert "setup" not in mail
    assert mail["disconnect_note"]["company"] is None
    assert set(mail["disconnect_note"]["personal"]) == {"en", "zh"}

    monkeypatch.setattr(cli, "_load_service", lambda: service)
    assert cli.main(["pack"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["note"] == pack_summary(service.catalog)
    assert report["pack"]["problems"] == list(service.catalog.report.problems)
    for verb in ("status", "services"):
        assert cli.main([verb]) == 0
        assert json.loads(capsys.readouterr().out)["pack"] == {key: report["pack"][key] for key in ("state", "source", "revision", "digest")}


@pytest.mark.parametrize("malformed", [False, True])
def test_missing_or_unreadable_pack_offers_no_services(pack, malformed, sessions, browser, caplog):
    path = pack if malformed else pack / "absent"
    if malformed:
        (path / "connections/connections.json").write_text('{"format":2}', encoding="utf-8")
    service = build(sessions, path)
    browser.app.state.connection_service = service
    with caplog.at_level(logging.INFO):
        service.startup()
    response = browser.get("/api/connections", headers={"X-Fixture-User": "admin"}).json()
    assert response["catalogue"] == ("unreadable" if malformed else "none")
    assert response["services"] == []
    assert response["categories"] == []
    assert f"connections: {pack_summary(service.catalog)}" in caplog.messages
    assert "catalogue" not in browser.get("/api/connections", headers={"X-Fixture-User": "member"}).json()


def test_add_by_address_saves_through_the_admin_route_without_a_pack(tmp_path, sessions, browser, monkeypatch):
    path = tmp_path / "extensions.json"
    path.write_text('{"mcpServers": {}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(path))
    monkeypatch.setattr(mcp, "request_customer_administration_policy", lambda request: None)
    monkeypatch.setattr(mcp, "reload_extensions_config", lambda: None)

    async def require_admin(request, **kwargs):
        if request.headers.get("X-Fixture-User") != "admin":
            raise HTTPException(403)

    monkeypatch.setattr(mcp, "require_admin_user", require_admin)
    browser.app.state.connection_service = build(sessions, None, verification=False)
    headers = {"X-Fixture-User": "admin"}
    listing = browser.get("/api/connections", headers=headers).json()
    assert listing["catalogue"] == "none" and listing["services"] == []
    server = {"type": "http", "url": "https://archive.example.com/mcp", "enabled": False}
    body = {"mcp_servers": {"sample-archive": server}}
    assert browser.post("/api/mcp/config/servers", json=body, headers={"X-Fixture-User": "member"}).status_code == 403
    response = browser.post("/api/mcp/config/servers", json=body, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["mcp_servers"]["sample-archive"]["url"] == server["url"]
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["sample-archive"]["enabled"] is False
    assert browser.get("/api/connections", headers=headers).json() == listing


def test_picture_uses_the_startup_table_and_requires_a_session(pack, sessions, browser):
    service = build(sessions, pack, verification=False)
    browser.app.state.connection_service = service
    headers = {"X-Fixture-User": "member"}
    url = service.catalog.picture_url("sample-mail")
    response = browser.get(url, headers=headers)
    assert response.content == (pack / "connections" / "pictures" / "sample-mail.png").read_bytes()
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "private, max-age=300"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert browser.get(url).status_code == 401

    def refused(address):
        response = browser.get(address, headers=headers)
        assert (response.status_code, response.json()) == (404, {"detail": "Picture not found"})

    for identifier in ("unknown", "SAMPLE-MAIL", "sample-calendar", "sample-desk", "..%2F", "a" * 41):
        refused(f"/api/connections/{identifier}/picture")
    (pack / "connections" / "pictures" / "sample-mail.png").write_bytes(response.content + b"x")
    refused(url)


def save_connection(sessions, service, service_id):
    now = datetime.now(UTC)
    entry = service.catalog.entry(service_id)
    with sessions.begin() as session:
        connection_id, _ = ServiceConnectionRepository(session).save_connection(
            issued_hosts=connection_hosts(entry) if entry else None,
            service_id=service_id,
            scope="company",
            owner_user_id=None,
            method="sign-in",
            client_id="client",
            connected_by="admin",
            connected_at=now,
            account_label="Example account",
            scopes_granted=[],
            access_expires_at=None,
            first_choice="with",
            wrap_for_id=lambda ident: (service.store.cipher.wrap(f"service-connection:{ident}:access", "sample-token"), None),
        )
        return connection_id


def test_candidate_and_restart_keep_saved_rows(pack, sessions, tmp_path, capsys, caplog, monkeypatch):
    service = build(sessions, pack)
    identifier = "sample-crm"
    service.set_enabled(identifier, True, "admin")
    service.set_client(identifier, "client", "secret", "admin")
    row_id = save_connection(sessions, service, identifier)
    candidate = tmp_path / "next"
    candidate.mkdir()
    index = candidate / "pack.json"
    index.write_text('{"format":2,"revision":"candidate"}', encoding="utf-8")
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", tmp_path)
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    assert cli.main(["pack", "--candidate", str(candidate)]) == 0
    report = json.loads(capsys.readouterr().out)["pack"]
    assert report["verdict"] == "attention"
    assert report["orphans"] == [{"service_id": identifier, "connections": {"company": 1, "personal": 0}, "enabled": True, "client": True}]
    assert service.status()["by_state"]["connected"] == 1
    assert cli.main(["pack", "--candidate", str(tmp_path.parent)]) == 1
    assert "inside the operator directory" in json.loads(capsys.readouterr().out)["error"]

    (pack / f"connections/services/{identifier}.json").rename(tmp_path / f"{identifier}.json")
    assert build(sessions, pack).catalog is service.catalog
    assert service.status()["by_state"]["connected"] == 1
    reset_configured_service_catalog()
    restarted = build(sessions, pack)
    with caplog.at_level(logging.INFO):
        restarted.startup()
    assert f"connections: {pack_summary(restarted.catalog)}" in caplog.messages
    assert f"connections: 1 connection, 1 switch and 1 client are kept for services the pack does not hold ({identifier}); nothing uses them until it does" in caplog.messages
    assert restarted.status()["by_state"]["no_longer_offered"] == 1
    with sessions() as session:
        assert session.get(ServiceConnectionRow, row_id)
        assert session.get(ConnectionServiceRow, identifier).enabled
        assert session.get(ConnectionClientRow, identifier).client_id == "client"

    (tmp_path / f"{identifier}.json").rename(pack / f"connections/services/{identifier}.json")
    index = pack / "pack.json"
    index.write_text(index.read_text(encoding="utf-8").replace("fixture-1", "fixture-2"), encoding="utf-8")
    assert restarted.status()["by_state"]["no_longer_offered"] == 1
    reset_configured_service_catalog()
    restored = build(sessions, pack)
    with caplog.at_level(logging.INFO):
        restored.startup()
    assert restored.catalog.report.revision == "fixture-2"
    assert restored.catalog.report.digest == service.catalog.report.digest
    assert f"connections: {pack_summary(restored.catalog)}" in caplog.messages
    assert restored.status()["by_state"]["connected"] == 1


@pytest.mark.asyncio
async def test_without_a_pack_reserve_names_from_saved_rows(tmp_path, monkeypatch, sessions, caplog):
    service = build(sessions, None)
    another_id = "former-mail"
    save_connection(sessions, service, another_id)
    with sessions.begin() as session:
        session.add(ConnectionServiceRow(service_id="former-notes", enabled=False, enabled_by="admin", enabled_at=datetime.now(UTC)))
        session.add(ConnectionServiceRow(service_id=another_id, enabled=True, enabled_by="admin", enabled_at=datetime.now(UTC)))
    monkeypatch.setattr("app.connections.lifetime.build_service", lambda _cfg: service)
    monkeypatch.setattr(mcp, "reload_extensions_config", lambda: None)
    monkeypatch.setattr(mcp, "prepare_mcp_reconciliation", lambda *args, **kwargs: None)
    file = tmp_path / "extensions.json"
    definition = {"type": "http", "url": "https://archive.example.com/api"}
    async with connection_service_lifetime(FastAPI(), config(None)):
        await asyncio.to_thread(service.startup)
        assert any("1 connection, 2 switches and 0 clients are kept" in line for line in caplog.messages)
        for name in [another_id, "former-notes"]:
            with pytest.raises(HTTPException) as caught:
                mcp._commit_mcp_config_write(file, {"mcpServers": {name: definition}}, previous_raw={})
            assert caught.value.status_code == 409
            assert not file.exists()
        mcp._commit_mcp_config_write(file, {"mcpServers": {"sample-archive": definition}}, previous_raw={})
        assert json.loads(file.read_text(encoding="utf-8"))["mcpServers"]["sample-archive"]["url"] == definition["url"]


def test_model_verification_banner(pack, sessions, caplog):
    settings = config(pack, verification=False)
    config_pack = settings.product_pack
    config_pack.model_verification = True
    service = build_service(settings, sessions=sessions, environ={"HARTMESH_PROVIDER_KEYS_SECRET": "a" * 32}, read_extensions=lambda: {"mcpServers": {}})
    with caplog.at_level("INFO"):
        service.startup()
    (line,) = [line for line in service.pack()["model_providers"] if "HARTMESH_MODEL_VERIFY" in line]
    assert "Orchard" in line and "Harbor" not in line and line in caplog.text
    (search_line,) = [line for line in service.pack()["searches"] if "HARTMESH_MODEL_VERIFY" in line]
    assert search_line in caplog.text
    assert all(search.name in search_line for search in service.searches.searches.values())


@pytest.mark.parametrize("failure", ["disabled", "level"])
def test_invalid_model_at_start_and_during_inspection(pack, sessions, capsys, caplog, monkeypatch, failure):
    from app.connections import pack_report

    file = pack / "models/providers/harbor.json"
    values = json.loads(file.read_text())
    if failure == "level":
        values["use"] = "langchain_google_genai:ChatGoogleGenerativeAI"
        values["address_field"] = None
        field = "thinking_level"
        options = {"reasoning": {"thinking": "optional", "effort": {"path": field, "values": ["high", "unknownlevel"]}}}
    else:
        field = "reasoning"
        options = {"reasoning": {"thinking": "optional", "effort": {"path": "extra_body.reasoning.effort", "values": ["high"]}}, "when_thinking_disabled": {"extra_body": {"reasoning": {"effort": "unknownlevel"}}}}
    values["models"].append({"id": "cloudy", "name": "Cloudy", "entry": options})
    file.write_text(json.dumps(values))
    service = build(sessions, pack)
    service.startup()
    line = next(line for line in caplog.messages if "harbor.json" in line and "cloudy" in line).removeprefix("connections: ")
    assert field in line and "unknownlevel" not in line
    assert "harbor" not in service.model_providers.providers
    assert "orchard" in service.model_providers.providers
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", pack.parent)
    for args in (["pack"], ["pack", "--candidate", str(pack)]):
        assert cli.main(args) == 0
        assert line in json.loads(capsys.readouterr().out)["pack"]["model_providers"]
    pack_report.main([str(pack)])
    assert line in capsys.readouterr().out.splitlines()


def test_model_provider_candidate_and_restart(pack, sessions, capsys, monkeypatch):
    from pathlib import Path
    from shutil import copytree, rmtree

    example = Path(__file__).resolve().parents[2] / "deploy/compose/examples/product"
    rmtree(pack / "models")
    service = build(sessions, pack)
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", pack.parent)
    copytree(example / "models", pack / "models", dirs_exist_ok=True)
    (pack / "models/models.yaml").touch()
    (pack / "models/search").mkdir()
    assert cli.main(["pack"]) == 0
    before = json.loads(capsys.readouterr().out)["pack"]["model_providers"]
    assert len(before) == 17 and all("not tested" in line for line in before)
    assert cli.main(["pack", "--candidate", str(pack)]) == 0
    after = json.loads(capsys.readouterr().out)["pack"]["model_providers"]
    assert "Harbor: tested 2025-05-10, limit recognised, picture" in after
    assert "Orchard: not tested, limit not recognised, picture" in after
    assert sum(line.startswith("Maker ") for line in after) == 1
    assert "models/models.yaml: shared list present" in after
    assert not any("read by a later release" in line for line in after)
    assert "harbor" not in service.model_providers.providers
    reset_configured_service_catalog()
    restarted = build(sessions, pack)
    assert restarted.pack()["model_providers"] == after
    monkeypatch.setattr(cli, "_load_service", lambda: restarted)
    assert cli.main(["pack"]) == 0
    assert json.loads(capsys.readouterr().out)["pack"]["model_providers"] == after
    assert next(p for p in restarted.model_providers.public() if p["id"] == "harbor")["picture"]


def test_unreadable_check_without_connections(pack, sessions, capsys, monkeypatch):
    (pack / "connections/connections.json").unlink()
    service = build(sessions, pack)
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", pack.parent)
    for args in (["pack"], ["pack", "--candidate", str(pack)]):
        assert cli.main(args) == 0
        report = json.loads(capsys.readouterr().out)["pack"]
        assert report["state"] == "unreadable"
        assert report["verdict"] == "attention"
        assert report["orphans"] == []


def test_search_catalogue_in_current_and_candidate_pack(pack, sessions, capsys, caplog, monkeypatch):
    from test_search_catalog import write

    service = build(sessions, pack)
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", pack.parent)
    path = write(pack, picture="coast.png")
    path.with_suffix(".png").write_bytes((pack / "models/providers/harbor.png").read_bytes())
    write(pack, "bad", id="bad", check={"address": "sensitive-input", "key_in": "bearer"})
    assert cli.main(["pack"]) == 0
    active = json.loads(capsys.readouterr().out)["pack"]["searches"]
    assert len(active) == 9
    assert all("not tested, limit not recognised, no picture" in line for line in active)
    assert cli.main(["pack", "--candidate", str(pack)]) == 0
    candidate = json.loads(capsys.readouterr().out)["pack"]
    assert candidate["verdict"] == "attention"
    lines = candidate["searches"]
    assert lines == [*active, "Coast: tested 2025-08-09, limit recognised, picture", "models/search/bad.json: check: invalid search field"]
    assert service.pack()["searches"] == active
    reset_configured_service_catalog()
    restarted = build(sessions, pack)
    with caplog.at_level(logging.WARNING):
        restarted.startup()
    assert restarted.pack()["searches"] == lines
    assert lines[-1] in caplog.text
    assert "sensitive-input" not in caplog.text + str(candidate)

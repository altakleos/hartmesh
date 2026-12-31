"""A company in full use, and everything the product tells people about its services.

The pack is written here and not taken from the example pack, so that a change
of the example does not change the recorded answers. ``shared`` and ``address``
add what a provider supplies for signing in with an app of its own; without
them the pack is one that an earlier release reads.
"""

import json
import logging
from contextlib import contextmanager
from datetime import UTC, datetime
from io import StringIO
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.connections import cli, pack_report, sign_in_routes
from app.connections.cipher import connections_cipher
from app.connections.service import build_service
from app.gateway.routers import connections
from app.gateway.routers.features import ConnectionSignInFeature
from deerflow.config import synth_start
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow

ADDRESS = "https://sign-in.example.test"
SERVICE_ID, SERVICE_SECRET = "fictional-installation", "fictional-sign-in-service-secret"
SETTINGS = {"HARTMESH_SIGN_IN_SERVICE_ID": SERVICE_ID, "HARTMESH_SIGN_IN_SERVICE_SECRET": SERVICE_SECRET}
WRAPPING = {"HARTMESH_PROVIDER_KEYS_SECRET": "x" * 40}
SHARED = {
    "verified": "2026-12-01",
    "trouble": {"en": "An administrator can allow {product} in the {vendor} console. Set it to **Trusted**.", "zh": "管理员可在 {vendor} 控制台允许 {product}，并设为 **Trusted**。"},
    "work_account_claim": "org",
}
ADMINISTRATOR, MEMBER, COLLEAGUE = "dora", "ana", "ben"
NOW = datetime(2026, 12, 3, 9, 30, tzinfo=UTC)


def _words(en, zh):
    return {"en": en, "zh": zh}


def _service(identifier, name, client_key, *, verified="2026-11-20", company="sign-in", personal="sign-in", client="provided", **changes):
    host = f"https://{client_key}.example.test"
    document = {
        "id": identifier,
        "name": name,
        "description": _words(f"Work with {name}.", f"使用 {name}。"),
        "display": {"category": "work", "glyph": "document"},
        "mcp_url": f"https://{identifier}.example.test/mcp",
        "client_key": client_key,
        "kinds": {"personal": personal, "company": company},
        "tools": {"personal": None, "company": None, "shared_synth": None},
        "verified": verified,
    }
    if client:
        document |= {
            "client": client,
            "authorization_endpoint": f"{host}/authorize",
            "token_endpoint": f"{host}/token",
            "registration_endpoint": f"{host}/register" if client == "registered" else None,
            "token_endpoint_auth_method": "none" if client == "registered" else "client_secret_post",
            "scopes": ["openid", f"{identifier}.use"],
        }
    return document | changes


def _services():
    yield _service(
        "fern-mail",
        "Fern Mail",
        "fennel",
        tools={"personal": None, "company": ["read_mail"], "shared_synth": None},
        display={"category": "work", "glyph": "mail", "note": _words("{product} reads mail.", "{product} 读取邮件。"), "limit_notes": {"company": _words("Reading only.", "仅读取。")}},
        authorize_params={"access_type": "offline"},
        account_label={"from": "id-token", "claim": "email"},
        issuer="https://fennel.example.test",
    )
    yield _service("fern-calendar", "Fern Calendar", "fennel")
    yield _service("moss-crm", "Moss CRM", "moss", revocation_endpoint="https://moss.example.test/revoke", resource="https://moss-crm.example.test/mcp")
    yield _service("reed-docs", "Reed Docs", "reed")
    yield _service("brook-wiki", "Brook Wiki", "brook")
    yield _service("alder-forms", "Alder Forms", "alder", verified=None)
    yield _service("larch-notes", "Larch Notes", "larch", client="registered")
    key = {"name": "token", "label": _words("Token", "令牌"), "header": "Authorization", "prefix": "Bearer ", "secret": True}
    yield _service("hazel-pay", "Hazel Pay", "hazel", company="key", personal=None, client=None, key_fields=[key])


def write_pack(root, *, shared=None, address=None, cancels=False):
    """Write the pack; ``shared`` goes to every client that is set up by hand. ``cancels``: Fennel takes access back."""

    def write(name, document):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

    write("pack.json", {"format": 2, "revision": "as-before", **({"sign_in_service": {"address": address}} if address is not None else {})})
    write("connections/connections.json", {"format": 1, "categories": [{"id": "work", "name": _words("Work", "工作")}]})
    for service in _services():
        if cancels and service["client_key"] == "fennel":
            service["revocation_endpoint"] = "https://fennel.example.test/revoke"
        write(f"connections/services/{service['id']}.json", service)
    for key, vendor in (("fennel", "Fennel"), ("moss", "Moss"), ("reed", "Reed"), ("brook", "Brook"), ("alder", "Alder")):
        guide = {"steps": [{"text": _words("Open **Apps** at {vendor} and add {scopes}.", "在 {vendor} 打开 **Apps**，添加 {scopes}。"), "return_address": True}]}
        document = {"client_key": key, "vendor": vendor, "guide": guide, "disconnect_note": {"personal": _words("Remove {product} at {vendor} too.", "请同时在 {vendor} 移除 {product}。")}}
        write(f"connections/clients/{key}.json", document | ({"shared": shared} if shared is not None else {}))
    return root


def build(pack, sessions, *, settings=None, verification=False, backend="sqlite", public=True):
    config = SimpleNamespace(database=SimpleNamespace(backend=backend), connection_sign_in=SimpleNamespace(public_base_url="https://app.example.test" if public else None, verification=verification))
    return build_service(config, environ={**WRAPPING, **(settings or {})}, sessions=sessions, read_extensions=lambda: {"mcpServers": {}}, catalog=load_service_pack(pack, verification=verification))


def seed(sessions, catalogue):
    """Rows of every kind, as the release before this work left them."""
    entries = {entry.id: entry for entry in catalogue.valid_entries()}
    cipher = connections_cipher(WRAPPING)

    def client(key, service_id, *, source="provided", refused=False):
        return ConnectionClientRow(
            client_key=key,
            client_id=f"{key}-app",
            client_secret_enc=cipher.wrap(f"connection-client:{key}:secret", f"{key}-app-secret") if source == "provided" else None,
            source=source,
            redirect_uri="https://app.example.test/api/connections/callback",
            set_by=ADMINISTRATOR,
            set_at=NOW,
            refused_at=NOW if refused else None,
            issued_hosts=client_hosts(entries[service_id]) if source == "provided" else None,
        )

    def connection(service_id, owner, *, method="sign-in", reason=None):
        identifier = f"{service_id}-{owner or 'company'}"
        entry = entries.get(service_id)
        return ServiceConnectionRow(
            id=identifier,
            service_id=service_id,
            scope="personal" if owner else "company",
            owner_user_id=owner,
            method=method,
            client_id=f"{entry.client_key if entry else 'withdrawn'}-app" if method == "sign-in" else None,
            connected_by=owner or ADMINISTRATOR,
            connected_at=NOW,
            account_label=f"{owner or 'office'}@fennel.example.test" if service_id == "fern-mail" else None,
            scopes_granted=["openid"],
            choice=None if owner else "with",
            state="needs-reconnect" if reason else "connected",
            state_reason=reason,
            state_since=NOW,
            last_ok_at=NOW,
            issued_hosts=connection_hosts(entry) if entry else ["withdrawn.example.test:443"],
            access_token_enc=cipher.wrap(f"service-connection:{identifier}:{'access' if method == 'sign-in' else 'key'}", "fictional-access"),
            refresh_token_enc=cipher.wrap(f"service-connection:{identifier}:refresh", "fictional-renewal") if method == "sign-in" else None,
        )

    with sessions.begin() as session:
        for service_id, enabled in (("fern-mail", True), ("fern-calendar", False), ("moss-crm", True), ("reed-docs", True), ("larch-notes", True), ("hazel-pay", True), ("birch-board", True)):
            session.add(ConnectionServiceRow(service_id=service_id, enabled=enabled, enabled_by=ADMINISTRATOR, enabled_at=NOW))
        session.add_all([client("fennel", "fern-mail"), client("moss", "moss-crm", refused=True), client("larch", "larch-notes", source="registered")])
        session.add_all(
            [
                connection("fern-mail", None),
                connection("fern-mail", ADMINISTRATOR),
                connection("fern-mail", MEMBER),
                connection("fern-mail", COLLEAGUE, reason="token-refused"),
                connection("fern-calendar", MEMBER),
                connection("moss-crm", None, reason="client-replaced"),
                connection("moss-crm", MEMBER, reason="renewal-refused"),
                connection("larch-notes", MEMBER),
                connection("hazel-pay", None, method="key"),
                connection("birch-board", MEMBER),
            ]
        )


@contextmanager
def _log_lines():
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(f"{record.levelname}: {record.getMessage()}")
    logger = logging.getLogger("app.connections")
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield lines
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)


def _people(service, monkeypatch):
    app = FastAPI()
    app.state.connection_service = service
    app.include_router(sign_in_routes.router, prefix="/api/connections")
    caller = {}

    async def current(_request):
        return SimpleNamespace(id=caller["id"])

    async def administrator(_request):
        return caller["administrator"]

    monkeypatch.setattr(connections, "get_current_user_from_request", current)
    monkeypatch.setattr(sign_in_routes, "is_admin_user", administrator)
    client = TestClient(app)
    for person, role in ((ADMINISTRATOR, True), (MEMBER, False)):
        caller.update(id=person, administrator=role)
        response = client.get("/api/connections")
        assert response.status_code == 200, response.text
        yield "administrator" if role else "member", {"list": response.json(), "features": ConnectionSignInFeature.model_validate(service.feature(person, role)).model_dump(mode="json")}


def _operator(service, pack, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    capsys.readouterr()
    # The last ones change something, so what they answer is read after everything else.
    commands = ("status", "services", "pack", "disable fern-mail", "enable fern-calendar", "enable alder-forms", "set-client fennel --client-id second-app", "clear-client fennel", "clear-client reed")
    for command in commands:
        monkeypatch.setattr("sys.stdin", StringIO("second-app-secret\n"))
        cli.main(command.split())
        yield f"cn {command}", json.loads(capsys.readouterr().out)
    pack_report.main([str(pack)])
    yield "pack report", capsys.readouterr().out.splitlines()


def read_answers(service, pack, monkeypatch, capsys):
    """What an administrator, a member and the operator are told, in that order.

    The folder and the digest of the pack are replaced: they name the files and
    say nothing about the answer. The models, searches and prompts a release knows are
    left out, so that a new one does not ask for a new recording.
    """
    with _log_lines() as lines:
        service.startup()
    answers = {"start lines": lines, **dict(_people(service, monkeypatch)), "operator": dict(_operator(service, pack, monkeypatch, capsys))}
    if synth_start.SYNTH_START_READY:
        # The one word that the recording does not have: this pack sorts no tools, so there is nothing to choose.
        for person in ("administrator", "member"):
            assert {row.pop("choices") for row in answers[person]["list"]["services"]} == {None}
    known = {line for name in ("model_providers", "searches", "prompts") for line in answers["operator"]["cn pack"]["pack"].pop(name)}
    answers["operator"]["pack report"] = [line for line in answers["operator"]["pack report"] if line not in known]
    text = json.dumps(answers).replace(str(pack), "<pack>").replace(service.catalog.report.digest, "<digest>")
    return json.loads(text)

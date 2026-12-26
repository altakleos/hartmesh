"""Setup, installation diagnostics and caller-specific connection state."""

import json
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from support.service_examples import example_catalogue
from test_company_choice_saved import sort_tools

from app.connections.accounts import read_connections
from app.connections.cipher import connections_cipher
from app.connections.probes import _check_target
from app.connections.service import ConnectionRefusal, build_service
from app.connections.sign_in import _entry
from deerflow.agent_instances.connection_tools import ConnectionRefused
from deerflow.agent_instances.connections import catalogue_binding
from deerflow.mcp.service_connections import ServiceConnectionUnavailable
from deerflow.mcp.service_host_binding import connection_hosts
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow

NOW = datetime.now(UTC)
SECRET = "x" * 40
PREVIOUS = "y" * 40


@pytest.fixture(params=["sqlite", "postgres"])
def installation(request, tmp_path):
    schema = None
    if request.param == "sqlite":
        engine = sa.create_engine(f"sqlite:///{tmp_path / 'connections.db'}")
    else:
        uri = os.getenv("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = "connection_setup_" + uuid4().hex
        admin = sa.create_engine(make_url(uri).set(drivername="postgresql+psycopg"))
        try:
            with admin.begin() as connection:
                connection.execute(sa.schema.CreateSchema(schema))
        finally:
            admin.dispose()
        engine = sa.create_engine(make_url(dsn_with_search_path(uri, schema)).set(drivername="postgresql+psycopg"))
    for model in (ConnectionClientRow, ConnectionServiceRow, ProviderAppRow, ServiceConnectionRow, ServiceSignInRow):
        model.__table__.create(engine)
    sessions = sessionmaker(engine, expire_on_commit=False)
    raw = {"mcpServers": {}}

    def build(host="https://app.example.org", secret=SECRET, previous=None, verification=True, backend=request.param, catalog=None):
        env = {"HARTMESH_PROVIDER_KEYS_SECRET": secret or "", "HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS": previous or ""}
        cfg = SimpleNamespace(database=SimpleNamespace(backend=backend), connection_sign_in=SimpleNamespace(public_base_url=host, verification=verification))
        return build_service(cfg, environ=env, sessions=sessions if backend in {"sqlite", "postgres"} else None, read_extensions=lambda: raw, catalog=catalog or example_catalogue(verification=verification))

    try:
        yield build, sessions, raw
    finally:
        if schema is not None:
            with engine.begin() as connection:
                connection.execute(sa.schema.DropSchema(schema, cascade=True))
        engine.dispose()


def _rows(service):
    return {row["service_id"]: row for row in service.services()["services"]}


def _attention(service, user, administrator):
    """The services that need this person; the count and the names always agree."""
    feature = service.feature(user, administrator)
    assert feature["attention"] == len(feature["attention_services"])
    return feature["attention_services"]


def _seed(session, identifier, *, service="sample-mail", owner=None, secret=SECRET, reason=None, client_id="sample-suite-app"):
    cipher = connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": secret})
    entry = example_catalogue().entry(service)
    row = ServiceConnectionRow(
        id=identifier,
        issued_hosts=connection_hosts(entry) if entry else None,
        service_id=service,
        scope="company" if owner is None else "personal",
        owner_user_id=owner,
        method="sign-in",
        client_id=client_id,
        connected_by=owner or "creator",
        connected_at=NOW,
        account_label="Private display name",
        scopes_granted=["read"],
        choice="with" if owner is None else None,
        state="needs-reconnect" if reason else "connected",
        state_reason=reason,
        state_since=NOW,
        access_token_enc=cipher.wrap(f"service-connection:{identifier}:access", "secret-access"),
        refresh_token_enc=cipher.wrap(f"service-connection:{identifier}:refresh", "secret-renewal"),
    )
    session.add(row)


def test_availability_precedence_and_operator_preparation_without_a_secret(installation):
    """A switch can be prepared by the operator without the secret, and each unavailable cause is reported."""
    build, sessions, _ = installation
    for secret, label in ((None, "absent"), ("short", "invalid")):
        service = build(host=None, secret=secret, backend="memory")
        assert service.reason == "no-secret"
        assert service.status()["secret"] == label
        assert service.status()["values"] == dict(current=None, previous=None, unreadable=None)
    assert build(host=None, backend="memory").reason == "no-database"
    assert build(host=None).reason == "no-public-host"
    assert build().reason is None
    service = build(secret=None)
    assert service.feature("ana", False) == dict(enabled=False, reason="no-secret", verification=True, attention=0, attention_services=[])
    assert service.set_enabled("sample-mail", True, "host:operator", operator=True)["verdict"] == "enabled"
    with pytest.raises(ConnectionRefusal, match="Connections cannot be made") as denied:
        service.set_enabled("sample-mail", False, "ana")
    assert denied.value.extra == {"cause": "no-secret"}
    assert service.set_enabled("sample-mail", True, "another", operator=True)["verdict"] == "already_enabled"
    with sessions() as session:
        assert session.get(ConnectionServiceRow, "sample-mail").enabled_by == "host:operator"
    with pytest.raises(ConnectionRefusal, match="Connections cannot be made"):
        build(host=None).set_client("sample-suite", "id", "secret", "ana")


def test_the_connections_of_each_service_are_counted_together(installation):
    """The company's connection and each person's make one number, on either database."""
    build, sessions, _ = installation
    service = build()
    with sessions.begin() as session:
        for owner in (None, "ana", "ben"):
            _seed(session, f"mail-{owner}", owner=owner)
        _seed(session, "calendar-ana", service="sample-calendar", owner="ana")
    counts = {row["service_id"]: row["connection_count"] for row in read_connections(service, "admin", True)["services"]}
    assert (counts["sample-mail"], counts["sample-calendar"], counts["sample-crm"]) == (3, 1, 0)


def test_a_company_connection_counts_only_shared_synths(installation):
    """The number would otherwise tell that somebody has a private synth with this connection."""
    build, sessions, raw = installation
    service = build()
    with sessions.begin() as session:
        _seed(session, "company")
        session.execute(sa.text("CREATE TABLE agent_instances (id TEXT PRIMARY KEY, status TEXT NOT NULL, sharing TEXT NOT NULL)"))
        session.execute(sa.text("INSERT INTO agent_instances VALUES ('hers','active','private'),('ours','active','shared'),('sales','active','shared'),('gone','deleted','shared')"))
    grant = {"given_by": "admin", "given_at": "2026-01-01T00:00:00Z"}
    raw["agentConnections"] = {"agents": {synth: {catalogue_binding("company"): grant} for synth in ("hers", "ours", "sales", "gone")}}
    rows = {row["service_id"]: row for row in read_connections(service, "admin", True)["services"]}
    assert rows["sample-mail"]["company"]["agent_count"] == 2
    # Nothing to choose at a service whose tools are not sorted, so nobody can lose anything.
    assert not {"choice", "losing"} & rows["sample-mail"]["company"].keys()


def test_an_administrator_reads_how_many_shared_synths_can_do_everything_with_the_companys_account(installation, monkeypatch):
    """These would lose something. A private one changes nothing in the answer, whatever its owner chose."""
    monkeypatch.setattr("deerflow.config.synth_start.SYNTH_START_READY", True)
    build, sessions, raw = installation
    service = build()
    sort_tools(SimpleNamespace(service=service, slug="sample-mail"))
    service.set_enabled("sample-mail", True, "host:operator", operator=True)
    with sessions.begin() as session:
        _seed(session, "company")
        session.execute(sa.text("CREATE TABLE agent_instances (id TEXT PRIMARY KEY, status TEXT NOT NULL, sharing TEXT NOT NULL)"))
        session.execute(sa.text("INSERT INTO agent_instances VALUES ('hers','active','private'),('ours','active','shared'),('sales','active','shared'),('desk','active','shared'),('gone','deleted','shared')"))

    def company(user="admin", administrator=True, **choices):
        grant = {"given_by": "admin", "given_at": "2026-01-01T00:00:00Z"}
        raw["agentConnections"] = {"agents": {synth: {catalogue_binding("company"): {**grant, **({"choice": choice} if choice != "from before" else {})}} for synth, choice in choices.items()}}
        rows = {row["service_id"]: row for row in read_connections(service, user, administrator)["services"]}
        return rows["sample-mail"]["company"]

    assert company()["losing"] == 0 and company(ours="without", sales="unreadable")["losing"] == 0
    assert company(ours="with", sales="without")["losing"] == 1
    several = company(ours="with", sales="from before", desk="without", gone="with")
    assert (several["losing"], several["agent_count"]) == (2, 3)
    assert company(ours="with", sales="from before", desk="without", gone="with", hers="with") == several
    assert company("ana", False, ours="with").keys() == {"state", "choice"}


def test_unverified_removed_and_colliding_services_have_distinct_operator_outcomes(installation):
    """Unverified entries stay hidden to customers and a name from either reserved spelling blocks enabling."""
    build, sessions, raw = installation
    normal = build(verification=False)
    assert {item["status"] for item in normal.services()["services"]} == {"unverified", "off"}
    assert len(_rows(normal)) == len(example_catalogue(verification=False).valid_entries())
    with pytest.raises(ConnectionRefusal) as problem:
        normal.set_enabled("sample-notes", True, "ana")
    assert problem.value.reason == "service-unknown"
    with pytest.raises(ConnectionRefusal) as problem:
        normal.set_enabled("sample-notes", True, "host:operator", operator=True)
    assert "unverified" in problem.value.operator_message
    with sessions.begin() as session:
        _seed(session, "old", service="former")
    assert _rows(normal)["former"]["status"] == "no-longer-offered"
    with pytest.raises(ConnectionRefusal) as problem:
        normal.set_enabled("former", True, "host:operator", operator=True)
    assert problem.value.reason == "no-longer-offered"
    for name in ("sample-mail", "my_sample-mail"):
        raw["mcpServers"] = {name: {}}
        with pytest.raises(ConnectionRefusal) as problem:
            build().set_enabled("sample-mail", True, "ana")
        assert problem.value.reason == "name-taken" and problem.value.extra["name"] == name


def test_shared_setup_scope_union_rotation_refusal_and_address_confirmation(installation):
    """Both Sample Suite services share one encrypted client and keeping the secret requires the same client id."""
    build, sessions, _ = installation
    service = build()
    service.set_enabled("sample-calendar", True, "admin")
    result = service.set_enabled("sample-mail", True, "admin")
    assert result["status"] == "being-set-up" and result["setup"]["state"] == "needed"
    expected_scopes = list(dict.fromkeys(scope for entry in service.catalog.valid_entries() if entry.client_key == "sample-suite" for scope in entry.scopes))
    assert result["setup"]["scopes"] == expected_scopes
    saved = service.set_client("sample-suite", "first", "saved-secret", "admin")
    assert saved["client_id"] == "first" and "saved-secret" not in str(saved)
    with sessions.begin() as session:
        row = session.get(ConnectionClientRow, "sample-suite")
        assert "saved-secret" not in row.client_secret_enc
        row.refused_at = NOW
    assert _rows(service)["sample-mail"]["setup"] == "refused"
    for current, state in ((service, "refused"), (build(secret=PREVIOUS), "unreadable")):
        admin_view = current.service_view("sample-mail", "admin", True)
        assert admin_view["setup"]["state"] == state
        assert admin_view["setup"]["client_id"] == "first"
        assert "setup" not in current.service_view("sample-mail", "ana", False)
    # One refused registration stops both services, and each of them is named.
    assert _attention(service, "admin", True) == ["Sample Calendar", "Sample Mail"]
    assert _attention(service, "ana", False) == []
    assert service.set_client("sample-suite", "first", None, "admin", operator=True)["verdict"] == "replaced"
    renamed = build(host="https://renamed.example")
    assert _rows(renamed)["sample-calendar"]["setup"] == "address-changed"
    assert renamed.service_view("sample-calendar", "admin", True)["setup"]["client_id"] == "first"
    updated = build(host="https://renamed.example").set_client("sample-suite", "first", None, "admin")
    assert updated["redirect_uri"] == "https://renamed.example/api/connections/callback"
    with pytest.raises(ConnectionRefusal) as problem:
        service.set_client("sample-suite", "changed", None, "admin")
    assert problem.value.reason == "setup-needed"
    assert _rows(build(secret=PREVIOUS))["sample-mail"]["setup"] == "unreadable"
    with pytest.raises(ConnectionRefusal):
        build(secret=PREVIOUS).set_client("sample-suite", "first", None, "admin")
    with sessions.begin() as session:
        _seed(session, "a", owner="ana", client_id="first")
        _seed(session, "b", owner="ben", service="former", client_id="first")
    assert service.set_client("sample-suite", "next", "new-secret", "admin", operator=True)["connections"] == 1
    assert service.clear_client("sample-suite", operator=True)["verdict"] == "cleared"
    assert service.clear_client("sample-suite", operator=True)["verdict"] == "already_clear"


def test_status_is_read_only_and_startup_rewraps_values_and_removes_expired_returns(installation, caplog):
    """Only startup rewrites previous ciphertext and clears old state across users, even with another unreadable row."""
    build, sessions, _ = installation
    old = build(secret=PREVIOUS)
    old.set_client("sample-suite", "sample-suite-app", "saved-secret", "ana")
    old.set_enabled("sample-mail", True, "ana")
    with sessions.begin() as session:
        _seed(session, "usable", secret=PREVIOUS, owner="ana")
        _seed(session, "broken", secret="z" * 40, owner="ben")
        for key, offset in (("expired", -2), ("younger", 1)):
            session.add(ServiceSignInRow(state_hash=key, user_id=key, service_id="sample-mail", scope="personal", client_id="id", code_verifier_enc="opaque", return_to="/workspace", created_at=NOW, expires_at=NOW + timedelta(days=offset)))
    service = build(previous=PREVIOUS)
    status = service.status()
    assert status["values"] == {"current": 0, "previous": 3, "unreadable": 2}
    assert status["attention"][0]["state_reason"] == "secret-unreadable"
    assert status["by_state"]["needs_reconnect"] == 1
    assert "Private display name" not in json.dumps(status) and "saved-secret" not in json.dumps(status)
    assert service.status()["values"] == status["values"]
    with caplog.at_level("INFO", logger="app.connections"):
        service.startup()
    assert "connections: rewrapped 3 value(s)" in caplog.text
    assert "VERIFICATION MODE" in caplog.text
    assert service.status()["values"] == {"current": 3, "previous": 0, "unreadable": 2}
    with sessions() as session:
        assert session.get(ServiceConnectionRow, "usable").version == 2
        assert session.get(ServiceSignInRow, "expired") is None
        assert session.get(ServiceSignInRow, "younger") is not None


def test_feature_attention_and_service_view_only_show_the_callers_data(installation):
    """Changing role changes actionable counts and hides the account behind the company connection."""
    build, sessions, _ = installation
    service = build()
    service.set_enabled("sample-mail", True, "admin")
    with sessions.begin() as session:
        _seed(session, "ana", owner="ana", reason="token-refused")
        _seed(session, "ben", owner="ben", reason="token-refused")
        _seed(session, "company", reason="token-refused")
    assert _attention(service, "ana", False) == []
    assert _attention(service, "ana", True) == ["Sample Mail"], "a service with two broken connections counts once"
    service.set_client("sample-suite", "sample-suite-app", "saved-secret", "admin")
    assert _attention(service, "ana", False) == ["Sample Mail"]
    assert _attention(service, "nobody", True) == ["Sample Mail"]
    assert _attention(service, "nobody", False) == [], "the company's broken connection is not this person's to repair"
    row = service.service_view("sample-mail", "nobody", False)
    assert row["company"] == {"state": "needs-reconnect"}
    assert row["personal"] is None and "setup" not in row
    assert service.service_view("sample-mail", "ana", True)["personal"]["state_reason"] == "token-refused"


def test_feature_attention_names_each_faulty_service_once_and_none_that_is_off(installation):
    """A broken connection and a refused registration of one service are one name; switching the service off removes it."""
    build, sessions, _ = installation
    service = build()
    service.set_enabled("sample-mail", True, "admin")
    service.set_client("sample-suite", "sample-suite-app", "saved-secret", "admin")
    assert _attention(service, "ana", True) == []
    with sessions.begin() as session:
        _seed(session, "ana", owner="ana", reason="token-refused")
        session.get(ConnectionClientRow, "sample-suite").refused_at = NOW
    # Its sibling shares the registration, but nobody switched that one on.
    assert _attention(service, "ana", True) == ["Sample Mail"]
    # A person cannot repair the registration that their connection needs.
    assert _attention(service, "ana", False) == []
    service.set_enabled("sample-mail", False, "admin")
    assert _attention(service, "ana", True) == []


@pytest.mark.parametrize("host", ["https://127.0.0.1", "https://localhost", "https://[broken", "https://app.example:443", "http://app.example", "https://a..example"])
def test_an_unusable_public_address_leaves_the_installation_available_for_existing_connections(host):
    """A bad return address has the narrower no-public-host cause and never becomes a callback."""
    config = SimpleNamespace(database=SimpleNamespace(backend="sqlite"), connection_sign_in=SimpleNamespace(public_base_url=host, verification=False))
    service = build_service(config, environ={"HARTMESH_PROVIDER_KEYS_SECRET": SECRET}, sessions=object())
    assert service.reason == "no-public-host"
    assert service.return_address is None


def test_opening_credentials_rewraps_previous_values_without_changing_the_account(installation):
    """Reads at use rotate only matching ciphertext; a stale read cannot overwrite a newer client or account."""
    build, sessions, _ = installation
    old = build(secret=PREVIOUS)
    old.set_client("sample-suite", "app", "first", "admin")
    with sessions.begin() as session:
        _seed(session, "a", owner="ana", secret=PREVIOUS)
    service = build(previous=PREVIOUS)
    with sessions() as session:
        client = session.get(ConnectionClientRow, "sample-suite")
        row = session.get(ServiceConnectionRow, "a")
        session.expunge_all()
    assert service.store.open_client_secret(client) == "first"
    assert service.store.open_connection_secrets(row) == ("secret-access", "secret-renewal")
    assert service.status()["values"] == {"current": 3, "previous": 0, "unreadable": 0}
    service.set_client("sample-suite", "new", "second", "admin")
    assert service.store.open_client_secret(client) is None
    assert service.store.open_connection_secrets(row) is None
    with sessions() as session:
        assert service.store.inspect_client(session.get(ConnectionClientRow, "sample-suite")).key == "second"
        assert session.get(ServiceConnectionRow, "a").version == 2


def test_operator_status_preserves_an_existing_sqlite_file_and_never_creates_a_missing_one(tmp_path):
    """A setup diagnosis cannot change SQLite's journal mode or create a deployment database."""
    import sqlite3

    from deerflow.config.database_config import DatabaseConfig

    config = SimpleNamespace(database=DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    db_path = tmp_path / "deerflow.db"
    with pytest.raises(ConnectionRefusal):
        build_service(config, existing_only=True)
    assert not db_path.exists()
    with sqlite3.connect(db_path) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)

    service = build_service(config, existing_only=True)
    try:
        with pytest.raises(ConnectionRefusal) as missing:
            service.status()
        assert "has no connection tables" in missing.value.operator_message
    finally:
        service.close()
    with sqlite3.connect(db_path) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)


@pytest.mark.asyncio
async def test_offer_rechecks_current_person_setup_and_switches_at_each_call(installation):
    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.persistence.user.access import DisabledIdentityRow
    from deerflow.persistence.user.model import UserRow
    from deerflow.runtime.user_context import bind_authenticated_user
    from deerflow.tools.builtins.suggest_connection_tool import connection_suggestion, suggestion_source

    build, sessions, _ = installation
    service = build()
    with sessions.begin() as db:
        for model in (UserRow, DisabledIdentityRow):
            model.__table__.create(db.connection())
        db.add_all([UserRow(id=owner, email=f"{owner}@example.test") for owner in ("ana", "ben")])
    assert service.names_switched_on() == ()
    for slug in ("sample-mail", "sample-notes", "sample-pay"):
        service.set_enabled(slug, True, "admin")
    # Mail still waits for its app: nobody can connect it, so it gets nothing.
    assert service.names_switched_on() == ("Sample Notes", "Sample Pay")
    with suggestion_source(service.suggestible_entries):
        tool, prompt = connection_suggestion("ana", product="Workspace", channel=None)
        assert "- sample-notes:" in prompt and "- sample-mail:" not in prompt and "- sample-pay:" not in prompt
        service.set_client("sample-suite", "id", "secret", "admin")
        assert "Sample Mail" in service.names_switched_on()
        with sessions.begin() as db:
            _seed(db, "bens-row", owner="ben")
        tool, prompt = connection_suggestion("ana", product="Workspace", channel=None)
        assert "- sample-mail:" in prompt
        assert "- sample-mail:" not in connection_suggestion("ben", product="Workspace", channel=None)[1]
        call = {"type": "tool_call", "name": "suggest_connection", "args": {"service_id": "sample-mail"}, "id": "call"}
        result = await tool.ainvoke(call)
        assert result.artifact == {"connection_card": {"kind": "connect", "service_id": "sample-mail", "service_name": "Sample Mail"}}
        with bind_authenticated_user("ben"):
            assert (await tool.ainvoke(call)).artifact is None
        channel, _ = connection_suggestion("ana", product="Workspace", channel="telegram")
        result = await channel.ainvoke(call)
        assert result.artifact is None and "in Workspace on the web" in result.content
        service.set_enabled("sample-mail", False, "admin")
        result = await tool.ainvoke(call)
        assert result.artifact is None and result.content == "sample-mail cannot be offered. Do not suggest it again in this run."
        service.set_enabled("sample-mail", True, "admin")
        with sessions.begin() as db:
            db.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="ana", disabled_at=NOW))
        assert (await tool.ainvoke(call)).artifact is None
        assert connection_suggestion("absent", product="Workspace", channel=None) == (None, "")


def test_missing_service_sends_neutral_web_and_model_refusals(installation):
    build, sessions, _ = installation
    service = build()
    unavailable = "This service is not available right now."
    with sessions.begin() as session:
        _seed(session, "retained-connection", service="retired", owner="ana")
    with pytest.raises(ConnectionRefusal) as refused:
        service.set_enabled("retired", True, "host:operator", operator=True)
    assert refused.value.reason == "no-longer-offered"
    assert str(refused.value) == unavailable
    with pytest.raises(ConnectionRefusal) as refused:
        _check_target(service, "retired", "personal", "ana")
    assert refused.value.reason == "no-longer-offered"
    assert str(refused.value) == unavailable
    with sessions() as session, pytest.raises(ConnectionRefusal) as refused:
        _entry(session, service, "retired", "personal", "ana", False)
    assert refused.value.reason == "no-longer-offered"
    assert str(refused.value) == unavailable
    assert str(ConnectionRefused("no-longer-offered")) == unavailable
    assert str(ServiceConnectionUnavailable("no-longer-offered")) == unavailable

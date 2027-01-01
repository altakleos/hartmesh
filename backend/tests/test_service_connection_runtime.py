"""Discovery and calls use current, scoped credentials against the real MCP transport."""

import asyncio
import json
import os
import time
from datetime import UTC, datetime
from multiprocessing import get_context
from types import SimpleNamespace
from urllib.parse import parse_qs
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema
from support.service_endpoint_stub import Grant, Reply, ServiceEndpointStub, route_service_stubs
from support.service_examples import example_catalogue

from app.connections.cipher import connections_cipher
from app.connections.store import ConnectionStore
from deerflow.config.extensions_config import McpServerConfig
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.service_catalog import ServiceCatalog, ServiceEntry
from deerflow.mcp.service_host_binding import client_hosts, connection_hosts
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.service_connections.model import ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow
from deerflow.persistence.user.access import DisabledIdentityRow, RoleLimitRow
from deerflow.persistence.user.model import UserRow


@pytest.fixture
def installation(tmp_path, monkeypatch, request):
    def build(profile):
        stub = ServiceEndpointStub(profile, extra_tools=("send_message", "reply", "forward"))
        stub.__enter__()
        stubs.append(stub)
        route_service_stubs(monkeypatch, stub)
        entry = example_catalogue().entry(profile)
        changes = {"mcp_url": stub.endpoint("mcp")}
        if entry.token_endpoint:
            changes["token_endpoint"] = stub.endpoint("token")
        entry = entry.model_copy(update=changes)
        store = ConnectionStore(sessions, cipher, ServiceCatalog([entry], (), verification=True))
        runtime.set_connection_store(store)
        now = datetime.now(UTC)
        row_id = uuid4().hex
        credentials = {f.name: (stub.key if f.secret else stub.location) for f in entry.key_fields} if entry.key_fields else None
        method = entry.kinds.company
        if method == "sign-in":
            stub.authority.refresh["refresh-seed"] = Grant(stub.client_id, entry.resource)
            stub.authority.access["access-seed"] = Grant(stub.client_id, entry.resource)
        with sessions.begin() as db:
            db.add(ConnectionServiceRow(service_id=profile, enabled=True, enabled_by="admin", enabled_at=now))
            if entry.client == "provided":
                db.add(
                    ConnectionClientRow(
                        client_key=entry.client_key,
                        client_id=stub.client_id,
                        client_secret_enc=cipher.wrap(f"connection-client:{entry.client_key}:secret", stub.client_secret),
                        source="provided",
                        issued_hosts=client_hosts(entry),
                        redirect_uri="https://product.test/api/connections/callback",
                        set_by="admin",
                        set_at=now,
                    )
                )
            db.add(
                ServiceConnectionRow(
                    id=row_id,
                    service_id=profile,
                    issued_hosts=connection_hosts(entry),
                    scope="company",
                    method=method,
                    client_id=stub.client_id if method == "sign-in" else None,
                    connected_by="admin",
                    connected_at=now,
                    scopes_granted=[],
                    choice="with",
                    state="connected",
                    state_since=now,
                    access_token_enc=cipher.wrap(f"service-connection:{row_id}:" + ("access" if method == "sign-in" else "key"), "access-seed" if method == "sign-in" else json.dumps(credentials)),
                    refresh_token_enc=cipher.wrap(f"service-connection:{row_id}:refresh", "refresh-seed") if method == "sign-in" else None,
                )
            )
        return SimpleNamespace(stub=stub, entry=entry, store=store, id=row_id, db_url=engine.url.render_as_string(hide_password=False))

    stubs = []
    schema = None
    if getattr(request, "param", "sqlite") == "postgres":
        uri = os.getenv("TEST_POSTGRES_URI")
        if not uri:
            pytest.skip("requires TEST_POSTGRES_URI")
        schema = "service_runtime_" + uuid4().hex
        admin = create_engine(make_url(uri).set(drivername="postgresql+psycopg"))
        try:
            with admin.begin() as db:
                db.execute(CreateSchema(schema))
        finally:
            admin.dispose()
        engine = create_engine(make_url(dsn_with_search_path(uri, schema)).set(drivername="postgresql+psycopg"))
    else:
        engine = create_engine(f"sqlite:///{tmp_path / 'runtime.db'}")
    for row in (ConnectionClientRow, ConnectionServiceRow, ServiceConnectionRow, UserRow, DisabledIdentityRow, RoleLimitRow):
        row.__table__.create(engine)
    sessions = sessionmaker(engine)
    cipher = connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "A" * 40})
    previous = runtime.get_connection_store()
    yield build
    runtime.set_connection_store(previous)
    for stub in stubs:
        stub.__exit__(None, None, None)
    if schema:
        with engine.begin() as db:
            db.execute(DropSchema(schema, cascade=True))
    engine.dispose()


@pytest.mark.asyncio
async def test_typed_headers_reach_discovery_and_calls_but_never_the_definition(installation):
    env = installation("sample-reach")
    definition = runtime.stored_definitions()["sample-reach"]
    assert definition.model_copy(deep=True) == definition
    assert definition.enabled and definition.headers == {}
    assert definition.service_connection["allowed_tools"] is None
    assert env.stub.key not in definition.model_dump_json()
    result = await runtime.discover_service_connection("sample-reach", expected_definition=definition)
    assert result.reason is None and result.tools
    assert all(t.description.startswith("Company Sample Reach: ") for t in result.tools)
    count = len(env.stub.bodies("/mcp"))
    cached = await runtime.discover_service_connection("sample-reach", expected_definition=definition)
    assert cached.tools == result.tools
    assert len(env.stub.bodies("/mcp")) == count
    assert (await result.tools[0].ainvoke({})) is not None
    assert len(env.stub.bodies("/mcp")) > count
    with env.store.transaction(write=True) as db:
        db.get(ConnectionServiceRow, "sample-reach").enabled = False
    with pytest.raises(runtime.ServiceConnectionUnavailable) as denied:
        await result.tools[0].ainvoke({})
    assert denied.value.reason == "switched-off"


@pytest.mark.asyncio
async def test_serialized_definition_cannot_access_storage_or_change_endpoint(installation):
    env = installation("sample-reach")
    built = runtime.stored_definitions()["sample-reach"]
    forged = McpServerConfig.model_validate(dict(built.model_dump(), url="https://other.example/mcp"))
    assert (await runtime.discover_service_connection("sample-reach", expected_definition=forged)).reason == "changed"
    assert not env.stub.bodies("/mcp")


@pytest.mark.asyncio
async def test_parallel_401s_use_one_rotating_refresh_and_apply_catalogue_limit(installation):
    env = installation("sample-mail")
    definition = runtime.stored_definitions()["sample-mail"]
    env.stub.expire_access("access-seed")
    env.stub.renewal_delay = 0.15
    results = await asyncio.gather(*(runtime.discover_service_connection("sample-mail", expected_definition=definition, fresh=True) for _ in range(2)))
    assert all(result.tools for result in results)
    assert "sample-mail_send_message" not in {tool.name for tool in results[0].tools}
    assert len(env.stub.bodies("/token")) == 1
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        assert row.version == 2 and row.refresh_lease_owner is None
        assert env.store.open(f"service-connection:{env.id}:refresh", row.refresh_token_enc).key != "refresh-seed"


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "state", "reason"), [(400, "needs-reconnect", "renewal-refused"), (403, "connected", None), (503, "connected", None)])
async def test_renewal_classifies_provider_status(installation, answer, state, reason):
    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        db.get(ServiceConnectionRow, env.id).access_expires_at = time.time() + 1
    env.stub.renewal_reply = Reply(answer, {"error": "invalid_grant" if answer == 400 else "failed"})
    result = await runtime.discover_service_connection("sample-mail", expected_definition=runtime.stored_definitions()["sample-mail"], fresh=True)
    assert result.reason and not result.tools
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        assert (row.state, row.state_reason, row.refresh_lease_owner) == (state, reason, None)


@pytest.mark.asyncio
async def test_only_verification_compares_tool_descriptions(installation, caplog, monkeypatch):
    from deerflow.mcp.tool_descriptions import parse_descriptions

    env = installation("sample-mail")
    env.store.catalog.descriptions["sample-mail"] = parse_descriptions({"version": 1, "service_id": "sample-mail", "tools": {"withdraw": {"effect": "change", "fields": {}}}}, "sample-mail")
    responses = iter([["reply"], ["reply"], [], None])
    calls = []

    async def listing(definition, headers):
        calls.append(1)
        names = next(responses)
        if names is None:
            raise TimeoutError
        return [], names, {"reply": {"readOnlyHint"}}

    monkeypatch.setattr(runtime, "_list_tools", listing)
    await runtime.probe_connection(env.id)
    assert "tool descriptions" not in caplog.text
    result = await runtime.probe_connection(env.id, verification=True)
    assert result == {"state": "connected", "tool_count": 1, "problem": None, "tool_names": ["reply"]}
    assert "tool descriptions missing for: reply" in caplog.text and "described tools absent: withdraw" in caplog.text
    caplog.clear()
    await runtime.probe_connection(env.id, verification=True)
    assert "described tools absent: withdraw" in caplog.text and "listing unavailable" not in caplog.text
    caplog.clear()
    await runtime.probe_connection(env.id, verification=True)
    assert "listing unavailable" in caplog.text and "withdraw" not in caplog.text
    assert len(calls) == 4


@pytest.mark.asyncio
async def test_check_lists_unfiltered_names_and_repairs_only_after_success(installation):
    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, env.id)
        row.state, row.state_reason = "needs-reconnect", "token-refused"
    env.stub.renewal_reply = Reply(400, {"error": "invalid_grant"})
    rejected = await runtime.probe_connection(env.id, verification=True)
    assert rejected == {"state": "needs-reconnect", "tool_count": None, "problem": None, "tool_names": None}
    assert not env.stub.bodies("/mcp")
    env.stub.renewal_reply = None
    ok = await runtime.probe_connection(env.id, verification=True)
    assert ok == {"state": "connected", "tool_count": len(env.stub.tools), "problem": None, "tool_names": list(env.stub.tools)}
    assert "tool_names" not in await runtime.probe_connection(env.id)


@pytest.mark.asyncio
async def test_key_probe_never_changes_the_current_credentials(installation):
    env = installation("sample-reach")
    fields = {f.name: (env.stub.key if f.secret else env.stub.location) for f in env.entry.key_fields}
    assert await runtime.probe_service_key("sample-reach", fields) == list(env.stub.tools)
    with pytest.raises(runtime.ServiceConnectionUnavailable) as e:
        await runtime.probe_service_key("sample-reach", dict.fromkeys(fields, "incorrect"))
    assert e.value.reason == "refused"
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        assert row.version == 1 and row.state == "connected"


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["reconnect", "delete"])
async def test_inflight_refresh_yields_to_reconnect_or_delete(installation, mutation):
    env = installation("sample-mail")
    definition = runtime.stored_definitions()["sample-mail"]
    env.stub.renewal_delay = 0.5
    env.stub.expire_access("access-seed")
    task = asyncio.create_task(runtime.discover_service_connection("sample-mail", expected_definition=definition))
    async with asyncio.timeout(5):
        while not env.stub.bodies("/token"):
            await asyncio.sleep(0.01)
    with env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, env.id)
        if mutation == "delete":
            db.delete(row)
        else:
            row.refresh_lease_owner = row.refresh_lease_until = None
            row.version += 1
            row.access_token_enc = env.store.cipher.wrap(f"service-connection:{env.id}:access", "reconnected")
            row.refresh_token_enc = env.store.cipher.wrap(f"service-connection:{env.id}:refresh", "reconnected-refresh")
            env.stub.authority.access["reconnected"] = Grant(env.stub.client_id, env.entry.resource)
    result = await task
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        if mutation == "delete":
            assert result.reason == "removed" and row is None
        else:
            assert result.tools and row.version == 2
            assert env.store.open(f"service-connection:{env.id}:refresh", row.refresh_token_enc).key == "reconnected-refresh"


@pytest.mark.asyncio
async def test_double_401_marks_token_refused_and_does_not_expose_credentials(installation, caplog):
    env = installation("sample-mail")
    definition = runtime.stored_definitions()["sample-mail"]
    env.stub.expire_access("access-seed")
    env.stub.renewal_reply = Reply(200, {"access_token": "token-that-is-not-valid", "token_type": "Bearer", "refresh_token": "other-secret"})
    result = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    assert result.reason == "needs-reconnect"
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        assert row.state_reason == "token-refused" and row.last_error_at
    assert len(env.stub.bodies("/token")) == 1
    assert "token-that-is-not-valid" not in caplog.text and "other-secret" not in caplog.text


@pytest.mark.asyncio
async def test_forbidden_action_preserves_connection_and_allowlist_is_enforced_before_contact(installation):
    from types import SimpleNamespace

    env = installation("sample-mail")
    definition = runtime.stored_definitions()["sample-mail"]
    discovery = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    tool = next(t for t in discovery.tools if t.name == "sample-mail_read_message")
    env.stub.forbidden_tool = "read_message"
    with pytest.raises(Exception) as refused:
        await tool.ainvoke({})
    assert runtime.http_status_of(refused.value) == 403
    count = len(env.stub.bodies("/mcp"))

    async def rejected(_request):
        pytest.fail("An action outside the list reached the transport")

    with pytest.raises(runtime.ServiceConnectionUnavailable) as denied:
        await runtime.service_connection_interceptor(definition)(SimpleNamespace(name="send_message", runtime=None), rejected)
    assert denied.value.reason == "tool-not-offered"
    assert len(env.stub.bodies("/mcp")) == count
    with env.store.transaction() as db:
        assert db.get(ServiceConnectionRow, env.id).state == "connected"


def _independent_worker(db_url, entry, port, gate, result):
    engine = create_engine(db_url)
    entry = ServiceEntry.model_validate(entry)
    store = ConnectionStore(sessionmaker(engine), connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "A" * 40}), ServiceCatalog([entry], (), verification=True))
    previous = runtime.set_connection_store(store)
    try:
        with pytest.MonkeyPatch.context() as monkeypatch:
            route_service_stubs(monkeypatch, SimpleNamespace(host="sample-mail.provider.test", port=port))
            definition = runtime.stored_definitions()["sample-mail"]
            gate.wait(timeout=45)
            discovered = asyncio.run(runtime.discover_service_connection("sample-mail", expected_definition=definition))
            result.put((discovered.reason, len(discovered.tools)))
    finally:
        runtime.set_connection_store(previous)
        engine.dispose()


@pytest.mark.parametrize("installation", ["sqlite", "postgres"], indirect=True)
def test_separate_processes_renew_one_rotating_grant(installation):
    env = installation("sample-mail")
    env.stub.expire_access("access-seed")
    env.stub.renewal_delay = 0.4
    ctx = get_context("spawn")
    gate = ctx.Barrier(2)
    result = ctx.Queue()
    workers = [ctx.Process(target=_independent_worker, args=(env.db_url, env.entry.model_dump(), env.stub.port, gate, result)) for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(60)
            assert worker.exitcode == 0
        expected = (None, len(env.entry.tools.company))
        assert [result.get(timeout=3) for _ in workers] == [expected, expected]
        assert len(env.stub.bodies("/token")) == 1
        with env.store.transaction() as db:
            row = db.get(ServiceConnectionRow, env.id)
            assert row.version == 2 and row.refresh_lease_owner is None
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(5)
        result.close()


@pytest.mark.asyncio
async def test_personal_ownership_is_read_again_for_cached_tools(installation):
    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER

    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        db.add(UserRow(id="alice", email="alice@example.test"))
        row = db.get(ServiceConnectionRow, env.id)
        row.scope, row.owner_user_id = "personal", "alice"
    assert "my_sample-mail" not in runtime.stored_definitions(owner_user_id="bob")
    definition = runtime.stored_definitions(owner_user_id="alice")["my_sample-mail"]
    assert definition.service_connection["allowed_tools"] is None
    shared = runtime.stored_definitions(owner_user_id="alice", shared_synth=True)["my_sample-mail"]
    assert "send_message" not in shared.service_connection["allowed_tools"]
    discovered = await runtime.discover_service_connection("my_sample-mail", expected_definition=definition)
    assert discovered.tools
    with pytest.raises(runtime.ServiceConnectionUnavailable) as denied:
        await discovered.tools[0].ainvoke({})
    assert denied.value.reason == "not-owner"
    with env.store.transaction(write=True) as db:
        db.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject="alice", disabled_at=datetime.now(UTC)))
    assert not runtime.stored_definitions(owner_user_id="alice")["my_sample-mail"].enabled
    from deerflow.mcp.service_credentials import authorized_operation

    async def must_not_send(_):
        pytest.fail("A disabled owner reached an external service")

    with pytest.raises(runtime.ServiceConnectionUnavailable) as denied:
        await authorized_operation(definition, must_not_send, tool="send_message", user_id="alice")
    assert denied.value.reason == "account-off"


@pytest.mark.asyncio
async def test_waiting_on_a_live_lease_runs_out_without_provider_traffic(installation, monkeypatch):
    from deerflow.mcp import service_credentials as credentials

    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, env.id)
        row.access_expires_at = time.time()
        row.refresh_lease_owner = "other-worker"
        row.refresh_lease_until = time.time() + 60
    monkeypatch.setattr(credentials, "LEASE_WAIT_SECONDS", 0.08)
    monkeypatch.setattr(credentials, "LEASE_POLL_SECONDS", 0.01)
    result = await runtime.discover_service_connection("sample-mail", expected_definition=runtime.stored_definitions()["sample-mail"])
    assert result.reason == "busy"
    assert not env.stub.bodies("/mcp") and not env.stub.bodies("/token")
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        assert row.version == 1 and row.refresh_lease_owner == "other-worker"


def test_needing_reconnect_reports_what_this_owner_can_do(installation):
    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        db.add(UserRow(id="ana", email="ana@example.test"))
        row = db.get(ServiceConnectionRow, env.id)
        row.scope, row.owner_user_id, row.state, row.state_reason = "personal", "ana", "needs-reconnect", "token-refused"
    assert runtime.needing_reconnect("other") == []
    assert runtime.needing_reconnect("ana") == [("Sample Mail", "personal", False)]
    with env.store.transaction(write=True) as db:
        db.get(ConnectionClientRow, env.entry.client_key).refused_at = datetime.now(UTC)
    assert runtime.needing_reconnect("ana") == [("Sample Mail", "personal", True)]
    with env.store.transaction(write=True) as db:
        db.get(UserRow, "ana").system_role = "admin"
    assert runtime.needing_reconnect("ana") == [("Sample Mail", "personal", False)]


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "refused"), [("retired", False), ("invalid-client", True)])
async def test_old_client_and_refused_client_have_distinct_setup_effects(installation, mode, refused):
    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        db.get(ServiceConnectionRow, env.id).access_expires_at = time.time()
        if mode == "retired":
            db.get(ConnectionClientRow, env.entry.client_key).client_id = "replacement"
    env.stub.renewal_reply = Reply(400, {"error": "invalid_client"})
    result = await runtime.discover_service_connection("sample-mail", expected_definition=runtime.stored_definitions()["sample-mail"])
    assert result.reason == "needs-reconnect" and isinstance(result.unavailable, runtime.ConnectionNeedsReconnect)
    assert result.unavailable.tool_artifact["connection_card"]["service_name"] == "Sample Mail"
    assert len(env.stub.bodies("/token")) == int(refused)
    with env.store.transaction() as db:
        assert db.get(ServiceConnectionRow, env.id).state_reason == "client-replaced"
        assert (db.get(ConnectionClientRow, env.entry.client_key).refused_at is not None) == refused


@pytest.mark.asyncio
async def test_without_refresh_expiry_is_ignored_until_access_itself_is_refused(installation):
    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        row = db.get(ServiceConnectionRow, env.id)
        row.refresh_token_enc = None
        row.access_expires_at = time.time() - 100
    definition = runtime.stored_definitions()["sample-mail"]
    assert (await runtime.discover_service_connection("sample-mail", expected_definition=definition)).tools
    env.stub.expire_access("access-seed")
    assert (await runtime.discover_service_connection("sample-mail", expected_definition=definition, fresh=True)).reason == "needs-reconnect"
    assert not env.stub.bodies("/token")


@pytest.mark.asyncio
async def test_discovery_budget_also_covers_the_authenticated_retry(installation, monkeypatch):
    env = installation("sample-mail")
    env.stub.expire_access("access-seed")
    original = runtime._list_tools
    attempts = 0
    budget = asyncio.timeout(runtime.DISCOVERY_SECONDS)

    def discovery_timeout(seconds):
        assert seconds == runtime.DISCOVERY_SECONDS
        return budget

    async def list_tools(definition, headers):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            # Expire the real outer timeout only once renewal has reached the retry.
            budget.reschedule(asyncio.get_running_loop().time())
            await asyncio.sleep(0)
            pytest.fail("Discovery continued after its deadline")
        return await original(definition, headers)

    monkeypatch.setattr(runtime, "_list_tools", list_tools)
    monkeypatch.setattr(runtime, "asyncio", SimpleNamespace(timeout=discovery_timeout, to_thread=asyncio.to_thread))
    result = await runtime.discover_service_connection("sample-mail", expected_definition=runtime.stored_definitions()["sample-mail"])
    assert attempts == 2 and budget.expired() and result.reason == "busy"
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        assert row.state == "connected" and not row.refresh_lease_owner


@pytest.mark.asyncio
async def test_lease_heartbeat_and_transient_failure_preserve_connection(installation, monkeypatch):
    from deerflow.mcp import service_credentials as credentials
    from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        db.get(ServiceConnectionRow, env.id).access_expires_at = time.time()
    env.stub.renewal_delay = 0.18
    env.stub.renewal_reply = Reply(503, {"error": "invalid_client"})
    extended = []
    original = ServiceConnectionRepository.renew_refresh

    def renew(self, row_id, owner):
        written = original(self, row_id, owner)
        extended.append(written)
        return written

    monkeypatch.setattr(ServiceConnectionRepository, "renew_refresh", renew)
    monkeypatch.setattr(credentials, "LEASE_RENEW_SECONDS", 0.04)
    result = await runtime.discover_service_connection("sample-mail", expected_definition=runtime.stored_definitions()["sample-mail"])
    assert result.reason == "unreachable" and extended and all(extended)
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        assert row.state == "connected" and row.version == 1 and row.refresh_lease_owner is None
        assert db.get(ConnectionClientRow, env.entry.client_key).refused_at is None


def test_unreadable_matching_client_secret_can_recover_without_reconnect(installation):
    from deerflow.mcp.service_credentials import _read

    env = installation("sample-mail")
    with env.store.transaction(write=True) as db:
        db.add(UserRow(id="ana", email="ana@example.test"))
        row = db.get(ServiceConnectionRow, env.id)
        row.scope, row.owner_user_id = "personal", "ana"
    definition = runtime.stored_definitions(owner_user_id="ana")["my_sample-mail"]
    with env.store.transaction(write=True) as db:
        client = db.get(ConnectionClientRow, env.entry.client_key)
        wrapped = client.client_secret_enc
        client.client_secret_enc = "unreadable"
    assert not runtime.stored_definitions(owner_user_id="ana")["my_sample-mail"].enabled
    assert runtime.needing_reconnect("ana") == [("Sample Mail", "personal", True)]
    with pytest.raises(runtime.ConnectionNeedsReconnect) as denied:
        _read(definition, "read_message", "ana")
    assert "cannot read your Sample Mail connection" in denied.value.guidance
    with env.store.transaction(write=True) as db:
        assert db.get(ServiceConnectionRow, env.id).state == "connected"
        db.get(ConnectionClientRow, env.entry.client_key).client_secret_enc = wrapped
    assert runtime.stored_definitions(owner_user_id="ana")["my_sample-mail"].enabled
    assert not runtime.needing_reconnect("ana")


@pytest.mark.asyncio
async def test_changed_public_client_renews_under_its_own_registration(installation):
    env = installation("sample-notes")
    env.stub.authority.clients[env.stub.client_id] = None
    with env.store.transaction(write=True) as db:
        db.get(ServiceConnectionRow, env.id).access_expires_at = time.time()
        db.add(ConnectionClientRow(client_key=env.entry.client_key, client_id="next-registration", source="registered", redirect_uri="https://new.example/callback", set_by="admin", set_at=datetime.now(UTC)))
    result = await runtime.discover_service_connection("sample-notes", expected_definition=runtime.stored_definitions()["sample-notes"])
    assert result.tools
    assert parse_qs(env.stub.bodies("/token")[0].decode())["client_id"] == [env.stub.client_id]


@pytest.mark.asyncio
async def test_cached_call_renews_retries_once_and_records_success(installation):
    env = installation("sample-mail")
    definition = runtime.stored_definitions()["sample-mail"]
    discovery = await runtime.discover_service_connection("sample-mail", expected_definition=definition)
    tool = next(t for t in discovery.tools if t.name == "sample-mail_read_message")
    env.stub.expire_access("access-seed")
    assert await tool.ainvoke({}) is not None
    assert len(env.stub.bodies("/token")) == 1
    with env.store.transaction() as db:
        row = db.get(ServiceConnectionRow, env.id)
        stamp = row.last_ok_at
        assert stamp and row.version == 2
    assert await tool.ainvoke({}) is not None
    with env.store.transaction() as db:
        assert db.get(ServiceConnectionRow, env.id).last_ok_at == stamp
    calls = [json.loads(body) for body in env.stub.bodies("/mcp")]
    assert sum(message.get("method") == "tools/call" for message in calls) == 2


@pytest.mark.asyncio
async def test_call_result_survives_an_unavailable_last_ok_write(installation, monkeypatch):
    from deerflow.persistence.service_connections.sql import ServiceConnectionRepository

    env = installation("sample-mail")
    discovered = await runtime.discover_service_connection("sample-mail", expected_definition=runtime.stored_definitions()["sample-mail"])

    def fail_after_send(self, row_id, now):
        raise OSError("database unavailable")

    monkeypatch.setattr(ServiceConnectionRepository, "record_success", fail_after_send)
    assert await discovered.tools[0].ainvoke({}) is not None
    calls = [json.loads(body) for body in env.stub.bodies("/mcp")]
    assert sum(message.get("method") == "tools/call" for message in calls) == 1

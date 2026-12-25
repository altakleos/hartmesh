"""Witnesses for the signed bundle rehearsal, independent of Docker."""

import pytest
from _compose_connection_fixture import CONNECTION_TABLES, GRANTS, compare_upgrade, schema_tables, seed_accounts, stored_snapshot
from test_service_connection_setup import installation as installation

from app.connections.cipher import connections_cipher
from app.gateway.provider_keys.cipher import UnreadableProviderKey

SECRET = {"HARTMESH_PROVIDER_KEYS_SECRET": "test-only-wrapping-secret-for-upgrades"}


def test_rehearsal_reads_the_candidate_pack_from_the_selected_revision(tmp_path):
    import shutil
    import subprocess

    from _compose_upgrade_rehearsal import CONNECTION_SCHEMA, EXAMPLE_PACK_SOURCE, release_pack
    from support.service_examples import EXAMPLE_PACK

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    def commit(message):
        git("add", ".")
        git("-c", "user.name=fixture", "-c", "user.email=fixture@example.test", "commit", "--allow-empty", "-qm", message)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    older = commit("old")
    marker = tmp_path / CONNECTION_SCHEMA
    marker.parent.mkdir(parents=True)
    marker.touch()
    missing = commit("schema only")
    path = tmp_path / EXAMPLE_PACK_SOURCE
    shutil.copytree(EXAMPLE_PACK, path)
    candidate = commit("catalogue")
    (path / "pack.json").write_bytes(b"newer rehearsal checkout")
    extracted = tmp_path / "extracted"
    assert release_pack(older, tmp_path, extracted) is None
    selected = release_pack(candidate, tmp_path, extracted)
    assert (extracted / "pack.json").read_bytes() == (EXAMPLE_PACK / "pack.json").read_bytes()
    assert {entry.id for entry in selected.valid_entries()} == {file.stem for file in (EXAMPLE_PACK / "connections" / "services").glob("*.json")}
    for revision in (missing, "unavailable-commit"):
        with pytest.raises(subprocess.CalledProcessError):
            release_pack(revision, tmp_path, extracted)


@pytest.mark.parametrize("verified", [None, "2026-12-01"])
def test_signed_default_profile_uses_release_dates_and_real_reader_projections(installation, tmp_path, verified):
    import json
    import shutil

    from _compose_upgrade_rehearsal import default_catalogue_evidence
    from support.service_examples import EXAMPLE_PACK

    from app.connections.accounts import read_connections
    from deerflow.mcp.service_catalog import load_service_pack

    path = tmp_path / "pack"
    shutil.copytree(EXAMPLE_PACK, path)
    for file in (path / "connections" / "services").glob("*.json"):
        entry = json.loads(file.read_text(encoding="utf-8"))
        entry["verified"] = verified if entry["id"] == "sample-notes" else None
        file.write_text(json.dumps(entry), encoding="utf-8")
    source = load_service_pack(path)
    build, _, _ = installation
    service = build(verification=False, catalog=source)
    observed = [source, source.report.digest, service.feature("ana", True), service.services(), read_connections(service, "ana", True), read_connections(service, "bea", False)]
    evidence = default_catalogue_evidence(*observed, fresh=True)
    assert evidence["verified"] == ({"sample-notes": verified} if verified else {})
    assert evidence["hidden"] == sorted(entry.id for entry in source.valid_entries() if entry.verified is None)
    assert evidence["member"] == []
    for position, bad in (
        (1, "wrong image catalogue"),
        (2, {**observed[2], "verification": True}),
        (2, {**observed[2], "reason": "no-database"}),
        (3, {"services": observed[3]["services"][1:]}),
        (4, {**observed[4], "services": [{"service_id": "sample-mail", "status": "off"}]}),
        (5, {**observed[5], "services": [{"service_id": "sample-mail", "status": "off"}]}),
    ):
        mutated = observed.copy()
        mutated[position] = bad
        with pytest.raises(AssertionError):
            default_catalogue_evidence(*mutated, fresh=True)
    if verified:
        service.set_enabled("sample-notes", True, actor="ana")
        observed[3:] = [service.services(), read_connections(service, "ana", True), read_connections(service, "bea", False)]
        assert default_catalogue_evidence(*observed, fresh=False)["member"] == ["sample-notes"]
        with pytest.raises(AssertionError):
            default_catalogue_evidence(*observed, fresh=True)


def test_candidate_pack_modes_keep_seeded_connections_switches_and_client(installation):
    from _signed_sqlite_connection_upgrade import FIXTURE_ENV, OWNER, pack_projection
    from support.service_examples import EXAMPLE_PACK

    from app.connections.store import ConnectionStore
    from deerflow.mcp.service_catalog import load_service_pack

    _, sessions, _ = installation
    engine = sessions.kw["bind"]
    cipher = connections_cipher(FIXTURE_ENV)
    seed_accounts(engine, cipher, OWNER)
    store = ConnectionStore(sessions, cipher, load_service_pack(EXAMPLE_PACK))
    assert store.bind_legacy_credentials() == (2, 1)
    preserved = stored_snapshot(engine, cipher)
    reports = pack_projection(engine, True, EXAMPLE_PACK)
    assert reports["installed"]["state"] == "ready"
    assert reports["none"]["state"] == "none"
    assert stored_snapshot(engine, cipher) == preserved
    assert pack_projection(engine, True, EXAMPLE_PACK) == reports


def test_upgrade_checks_bound_hosts_and_preserves_every_earlier_field(installation):
    from support.service_examples import EXAMPLE_PACK

    from app.connections.store import ConnectionStore
    from deerflow.mcp.service_catalog import load_service_pack
    from deerflow.persistence.service_connections.model import ConnectionClientRow

    _, sessions, _ = installation
    engine = sessions.kw["bind"]
    cipher = connections_cipher(SECRET)
    seed_accounts(engine, cipher, "fixture-owner")
    saved = {"files": "unchanged", "tables": stored_snapshot(engine, cipher)}
    with pytest.raises(AssertionError, match="expected hosts"):
        stored_snapshot(engine, cipher, check_host_binding=True)

    store = ConnectionStore(sessions, cipher, load_service_pack(EXAMPLE_PACK))
    assert store.bind_legacy_credentials() == (2, 1)
    bound = {**saved, "tables": stored_snapshot(engine, cipher)}
    with pytest.raises(AssertionError, match="existing connection_clients data changed"):
        compare_upgrade(saved, bound)
    comparable = {**bound, "tables": stored_snapshot(engine, cipher, check_host_binding=True)}
    assert compare_upgrade(saved, comparable)["preserved_tables"] == sorted(saved["tables"])

    with sessions.begin() as session:
        session.get(ConnectionClientRow, "sample-suite").set_by = "other-fixture-owner"
    changed = {**bound, "tables": stored_snapshot(engine, cipher, check_host_binding=True)}
    with pytest.raises(AssertionError, match="existing connection_clients data changed"):
        compare_upgrade(saved, changed)

    with sessions.begin() as session:
        session.get(ConnectionClientRow, "sample-suite").issued_hosts = ["other.example.com"]
    with pytest.raises(AssertionError, match="expected hosts"):
        stored_snapshot(engine, cipher, check_host_binding=True)


@pytest.mark.parametrize(
    ("table", "field", "value"),
    [("service_connections", "client_origin", "provider"), ("service_connections", "private_account", False), ("service_sign_ins", "client_origin", "provider"), ("service_sign_ins", "outcome_account", "someone")],
)
def test_an_added_field_is_overlooked_only_with_the_value_an_upgrade_gives_it(installation, table, field, value):
    import sqlalchemy as sa

    _, sessions, _ = installation
    engine = sessions.kw["bind"]
    cipher = connections_cipher(SECRET)
    seed_accounts(engine, cipher, "fixture-owner")
    saved = {"files": "unchanged", "tables": stored_snapshot(engine, cipher)}
    stored = sa.Table(table, sa.MetaData(), autoload_with=engine)
    with engine.begin() as db:
        db.execute(stored.update().values({field: value}))
    with pytest.raises(AssertionError, match=f"existing {table} data changed"):
        compare_upgrade(saved, {**saved, "tables": stored_snapshot(engine, cipher)})


@pytest.mark.parametrize("choice", ["without", None])
def test_a_switch_from_before_must_still_give_everything(tmp_path, choice):
    from datetime import UTC, datetime

    import sqlalchemy as sa

    from deerflow.persistence.base import Base
    from deerflow.persistence.service_connections.model import SynthConnectionGrantRow

    engine = sa.create_engine(f"sqlite:///{tmp_path / 'grants.db'}")
    older = sa.Table(GRANTS, sa.MetaData(), *(sa.Column(column.name, column.type, primary_key=column.primary_key) for column in SynthConnectionGrantRow.__table__.columns if column.name != "choice"))
    older.create(engine)
    Base.metadata.create_all(engine, tables=[Base.metadata.tables[name] for name in CONNECTION_TABLES])
    with engine.begin() as db:
        db.execute(older.insert().values(agent_instance_id="one", connection_id="of-ana", user_id="ana", granted_at=datetime(2026, 12, 1, tzinfo=UTC)))
    saved = {"files": "unchanged", "tables": stored_snapshot(engine, None)}
    with engine.begin() as db:
        db.execute(sa.text(f"ALTER TABLE {GRANTS} ADD COLUMN choice VARCHAR(16)"))
        db.execute(sa.text(f"UPDATE {GRANTS} SET choice = 'with'"))
    assert compare_upgrade(saved, {**saved, "tables": stored_snapshot(engine, None)})["new_empty_tables"] == []
    with engine.begin() as db:
        db.execute(sa.text(f"UPDATE {GRANTS} SET choice = :choice"), {"choice": choice})
    with pytest.raises(AssertionError, match=f"existing {GRANTS} data changed"):
        compare_upgrade(saved, {**saved, "tables": stored_snapshot(engine, None)})
    engine.dispose()


def test_a_schema_transition_preserves_existing_tables_and_adds_only_empty_tables():
    old = {"files": "file-one", "tables": {}}
    empty = {name: {"count": 0, "digest": "empty"} for name in CONNECTION_TABLES}
    fresh = {"files": "file-one", "tables": empty}
    assert compare_upgrade(old, fresh)["new_empty_tables"] == sorted(CONNECTION_TABLES)
    populated = {"files": "file-one", "tables": {**empty, "service_connections": {"count": 2, "digest": "credentials"}}}
    assert compare_upgrade(populated, {"files": "file-one", "tables": {**populated["tables"], GRANTS: {"count": 0, "digest": "empty"}}})["new_empty_tables"] == [GRANTS]
    for damaged in (populated, dict(fresh, files="changed")):
        with pytest.raises(AssertionError):
            compare_upgrade(old, damaged)
    with pytest.raises(AssertionError):
        compare_upgrade(populated, fresh)


def test_fixture_data_survives_reflection_and_requires_its_actual_wrapping_key(installation):
    _, sessions, _ = installation
    engine = sessions.kw["bind"]
    cipher = connections_cipher(SECRET)
    assert set(schema_tables(engine)) == set(CONNECTION_TABLES)
    seed_accounts(engine, cipher, "fixture-owner")
    snapshot = stored_snapshot(engine, cipher)
    assert {name: item["count"] for name, item in snapshot.items()} == {"connection_clients": 1, "connection_services": 2, "service_connections": 2, "service_sign_ins": 1}
    assert not any(value in str(snapshot) for value in ("fixture-access", "fixture-client-secret", "fixture-verifier"))
    assert stored_snapshot(engine, cipher) == snapshot
    with pytest.raises(UnreadableProviderKey):
        stored_snapshot(engine, connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "the-wrong-installation-key-is-long-enough"}))


def test_the_signed_gateway_probe_uses_real_mcp_and_preserves_its_old_grant_and_files(tmp_path, monkeypatch):
    import threading
    from http.server import ThreadingHTTPServer

    import httpx
    from _compose_connection_fixture import address_files
    from _compose_upgrade_provider import Handler

    company = tmp_path / "extensions.json"
    company.write_text('{"mcpServers": {}}', encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(company))
    monkeypatch.setattr("deerflow.mcp.user_config.user_mcp_config_path", lambda owner: tmp_path / owner / "mcp.json")
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        listener = threading.Thread(target=server.serve_forever, daemon=True)
        listener.start()
        endpoint = f"http://127.0.0.1:{server.server_port}/rehearsal-mcp"
        monkeypatch.setenv("DEER_FLOW_TENANT_WRITTEN_ENDPOINTS", "on")
        monkeypatch.setenv("DEER_FLOW_PRIVATE_ENDPOINTS", f"127.0.0.1:{server.server_port}")
        try:
            assert httpx.post(endpoint, json={}).status_code == 401
            saved = address_files("participant", "synth", "owner", endpoint, seed=True)
            assert address_files("participant", "synth", "owner", endpoint) == saved
            import json

            document = json.loads(company.read_text())
            [grant] = document["agentConnections"]["agents"]["synth"].values()
            assert grant["given_by"] == "owner"
            document["mcpServers"]["rehearsal-by-address-off"]["enabled"] = True
            company.write_text(json.dumps(document), encoding="utf-8")
            assert address_files("participant", "synth", "owner", endpoint) != saved
        finally:
            server.shutdown()
            listener.join(5)


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
@pytest.mark.parametrize(
    ("before", "after"),
    [("0059_synths", "0060_connection_sign_in"), ("0060_connection_sign_in", "0061_synth_connection_grants"), ("0079_batch_item_backoff", "head")],
)
async def test_rehearsal_data_survives_the_actual_upgrade_and_native_snapshot_restore(tmp_path, backend, before, after):
    import asyncio
    import os
    import shutil
    import sqlite3
    import subprocess
    from contextlib import ExitStack, closing

    import sqlalchemy as sa
    from _compose_connection_fixture import PERSONAL_ID, candidate_change, compare_candidate_write, compare_restore, digest
    from alembic import command
    from test_migration_0060_connection_sign_in import database

    from deerflow.persistence.base import Base
    from deerflow.persistence.postgres_schema import dsn_with_search_path

    if backend == "postgres" and not all(shutil.which(binary) for binary in ("pg_dump", "pg_restore")):
        pytest.skip("requires PostgreSQL backup and restore clients")

    async with database(tmp_path, backend) as (async_engine, config):
        schema = config.get_main_option("deerflow_pg_schema")
        if backend == "postgres":
            assert schema and schema.startswith("mcp_oauth_tokens_")
            url = sa.make_url(dsn_with_search_path(os.environ["TEST_POSTGRES_URI"], schema)).set(drivername="postgresql+psycopg")
        else:
            url = async_engine.url.set(drivername="sqlite")

        def rehearse():
            backup = tmp_path / "before-upgrade"
            cipher = connections_cipher(SECRET)
            with ExitStack() as stack:
                engine = sa.create_engine(url)
                stack.callback(engine.dispose)
                command.upgrade(config, before)
                instance = ""
                if schema_tables(engine):
                    seed_accounts(engine, cipher, "participant")
                    instance = "1" * 32
                    with engine.begin() as db:
                        db.execute(Base.metadata.tables["agent_definition_revisions"].insert().values(revision="fixture-revision", owner_id="owner", config={}, soul=""))
                        db.execute(
                            Base.metadata.tables["agent_instances"]
                            .insert()
                            .values(
                                id=instance,
                                principal_id=f"agent:{instance}",
                                name="Shared synth",
                                creator_id="owner",
                                owner_id="owner",
                                creation_id=instance,
                                creation_request={},
                                definition_revision="fixture-revision",
                                status="provisioning",
                                sharing="shared",
                                generation=1,
                                owner_set_how="created",
                            )
                        )
                        db.execute(Base.metadata.tables["agent_instance_grants"].insert().values(instance_id=instance, user_id="participant", shared_by="owner"))
                saved = {"files": "checked-separately", "tables": stored_snapshot(engine, cipher)}

                def sqlite_copy(source, target):
                    with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(target)) as destination:
                        original.backup(destination)

                def pg(binary, *args):
                    target = sa.make_url(os.environ["TEST_POSTGRES_URI"])
                    settings = dict(PGHOST=target.host or target.query.get("host"), PGPORT=target.port or target.query.get("port"), PGUSER=target.username, PGPASSWORD=target.password, PGSSLMODE=target.query.get("sslmode"))
                    env = os.environ | {key: str(value) for key, value in settings.items() if value is not None}
                    subprocess.run([binary, "--dbname", target.database, *args], env=env, check=True, capture_output=True)

                if schema:
                    pg("pg_dump", "--no-owner", "--no-acl", "-Fc", "--schema", schema, "-f", str(backup))
                else:
                    sqlite_copy(url.database, backup)
                command.upgrade(config, after)
                candidate = {"files": saved["files"], "tables": stored_snapshot(engine, cipher)}
                new_tables = compare_upgrade(saved, candidate)["new_empty_tables"]
                assert new_tables == {"0059_synths": sorted(CONNECTION_TABLES), "0060_connection_sign_in": [GRANTS]}.get(before, [])
                assert candidate_change(engine, cipher, "participant", instance)
                changed = stored_snapshot(engine, cipher)
                assert changed != candidate["tables"]
                grant = compare_candidate_write(candidate["tables"], changed, "participant", instance)
                if GRANTS in changed:
                    assert grant["count"] == 1
                    assert grant["bindings_sha256"] == digest([[instance, PERSONAL_ID, "participant"]])
                    for other, synth in (("another-person", instance), ("participant", "another-synth"), ("participant", None)):
                        with pytest.raises(AssertionError, match="personal grant"):
                            compare_candidate_write(candidate["tables"], changed, other, synth)
                    with pytest.raises(AssertionError, match="personal grant"):
                        compare_candidate_write(candidate["tables"], {**changed, GRANTS: candidate["tables"][GRANTS]}, "participant", instance)
                    with pytest.raises(AssertionError, match="candidate-only"):
                        compare_restore(saved, candidate, [GRANTS])
                else:
                    assert grant is None
                if schema:
                    with engine.begin() as db:
                        db.execute(sa.schema.DropSchema(schema, cascade=True))
                engine.dispose()
                if schema:
                    pg("pg_restore", "--no-owner", "--no-acl", "--single-transaction", "--exit-on-error", str(backup))
                else:
                    sqlite_copy(backup, url.database)
                with engine.connect() as db:
                    assert db.scalar(sa.text("SELECT version_num FROM alembic_version")) == before
                restored = {"files": saved["files"], "tables": stored_snapshot(engine, cipher)}
                assert compare_restore(saved, restored, new_tables)["candidate_tables_absent"] == new_tables

        await asyncio.to_thread(rehearse)

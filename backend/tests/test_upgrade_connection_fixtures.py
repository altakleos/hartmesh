"""Witnesses for the signed bundle rehearsal, independent of Docker."""

import pytest
from _compose_connection_fixture import CONNECTION_TABLES, GRANTS, compare_upgrade, schema_tables, seed_accounts, stored_snapshot
from test_service_connection_setup import installation as installation

from app.connections.cipher import connections_cipher
from app.gateway.provider_keys.cipher import UnreadableProviderKey
from deerflow.persistence import bootstrap

SECRET = {"HARTMESH_PROVIDER_KEYS_SECRET": "test-only-wrapping-secret-for-upgrades"}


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
    ("before", "after"), [("0059_synths", "0060_connection_sign_in")] + ([("0060_connection_sign_in", "0061_synth_connection_grants")] if (bootstrap._MIGRATIONS_DIR / "versions/0061_synth_connection_grants.py").is_file() else [])
)
async def test_rehearsal_data_survives_the_actual_upgrade_and_native_snapshot_restore(tmp_path, backend, before, after):
    import asyncio
    import os
    import shutil
    import sqlite3
    import subprocess
    from contextlib import ExitStack, closing

    import sqlalchemy as sa
    from _compose_connection_fixture import candidate_change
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
                evidence = compare_upgrade(saved, candidate)
                assert evidence["new_empty_tables"] == ([GRANTS] if before == "0060_connection_sign_in" else sorted(CONNECTION_TABLES))
                assert candidate_change(engine, cipher, "participant", instance)
                changed = stored_snapshot(engine, cipher)
                assert changed != candidate["tables"]
                if GRANTS in changed:
                    assert changed[GRANTS]["count"] == 1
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
                assert stored_snapshot(engine, cipher) == saved["tables"]

        await asyncio.to_thread(rehearse)

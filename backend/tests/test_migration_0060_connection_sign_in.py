"""Service connections on both database engines and both schema bootstrap paths."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0047_mcp_oauth_tokens import _engine

from deerflow.persistence import bootstrap, models  # noqa: F401 -- register the application schema
from deerflow.persistence.base import Base

PREVIOUS = "0059_synths"
REVISION = "0060_connection_sign_in"
TABLES = {"connection_services", "connection_clients", "service_connections", "service_sign_ins"}


@asynccontextmanager
async def database(tmp_path, backend):
    engine, schema = _engine(tmp_path, backend)
    try:
        if schema:
            async with engine.begin() as connection:
                await connection.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
        yield engine, bootstrap._get_alembic_config(engine, postgres_schema=schema or "")
    finally:
        if schema:
            async with engine.begin() as connection:
                await connection.execute(sa.text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()


def snapshot(connection):
    inspector = sa.inspect(connection)
    return {
        table: {
            "columns": [(col["name"], str(col["type"]), col["nullable"], col["default"]) for col in inspector.get_columns(table)],
            "primary_key": inspector.get_pk_constraint(table)["constrained_columns"],
            "checks": sorted((check["name"], check["sqltext"]) for check in inspector.get_check_constraints(table)),
            "indexes": sorted((index["name"], index["column_names"], bool(index["unique"]), str(index.get("dialect_options", {}).get(f"{connection.dialect.name}_where", ""))) for index in inspector.get_indexes(table)),
        }
        for table in TABLES
        if inspector.has_table(table)
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
async def test_upgrading_and_reversing_connection_tables_preserves_existing_configuration(tmp_path, backend):
    """A populated predecessor gains four empty tables, matching fresh installs, and restores its old rows on downgrade."""
    async with database(tmp_path, backend) as (engine, config):
        await asyncio.to_thread(command.upgrade, config, PREVIOUS)
        async with engine.begin() as connection:
            await connection.execute(sa.text("INSERT INTO mcp_oauth_tokens (scope,owner_user_id,server_key,config_fingerprint,version,updated_at) VALUES ('deployment','','existing','unchanged',1,0)"))
        await asyncio.to_thread(command.upgrade, config, REVISION)
        async with engine.connect() as connection:
            migrated = await connection.run_sync(snapshot)
            assert migrated.keys() == TABLES
            for table in TABLES:
                assert (await connection.execute(sa.text(f"SELECT COUNT(*) FROM {table}"))).scalar_one() == 0
        await asyncio.to_thread(command.downgrade, config, PREVIOUS)
        async with engine.connect() as connection:
            assert not await connection.run_sync(snapshot)
            assert (await connection.execute(sa.text("SELECT server_key, config_fingerprint FROM mcp_oauth_tokens"))).one() == ("existing", "unchanged")
            assert (await connection.execute(sa.text("SELECT version_num FROM alembic_version"))).scalar_one() == PREVIOUS
        await asyncio.to_thread(command.upgrade, config, REVISION)
        async with engine.connect() as connection:
            assert await connection.run_sync(snapshot) == migrated
        await asyncio.to_thread(command.upgrade, config, "0064_connection_issued_hosts")
        async with engine.connect() as connection:
            current = await connection.run_sync(snapshot)
        for table in TABLES:
            expected = list(migrated[table]["columns"])
            if table in {"connection_clients", "service_connections"}:
                expected.append(("issued_hosts", "JSON", True, None))
            assert current[table] == {**migrated[table], "columns": expected}
        await asyncio.to_thread(command.downgrade, config, REVISION)
        async with engine.connect() as connection:
            assert await connection.run_sync(snapshot) == migrated
        await asyncio.to_thread(command.downgrade, config, PREVIOUS)
        tables = [Base.metadata.tables[name] for name in TABLES]
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=tables)
            fresh = await connection.run_sync(snapshot)
            await connection.run_sync(Base.metadata.drop_all, tables=tables)
        # To the newest, as the models are.
        await asyncio.to_thread(command.upgrade, config, "head")
        async with engine.connect() as connection:
            assert await connection.run_sync(snapshot) == fresh


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
async def test_company_and_personal_connections_enforce_distinct_owners_methods_and_states(tmp_path, backend):
    """One company and one row per person coexist. Invalid identities, methods and reconnect reasons are refused."""
    async with database(tmp_path, backend) as (engine, _config):
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all, tables=[Base.metadata.tables[name] for name in TABLES])
        table = Base.metadata.tables["service_connections"]
        now = datetime.now(UTC)
        company = dict(service_id="service", scope="company", method="sign-in", client_id="client", connected_by="admin", connected_at=now, scopes_granted=[], state="connected", state_since=now, access_token_enc="wrapped", version=1)
        async with engine.begin() as connection:
            for owner in (None, "alice", "ben"):
                await connection.execute(table.insert().values(company | {"id": owner or "company", "owner_user_id": owner, "scope": "personal" if owner else "company"}))
            for invalid in (
                {},  # A second company row.
                {"scope": "personal", "owner_user_id": "alice"},
                {"service_id": "another", "owner_user_id": "alice"},
                {"scope": "personal"},
                {"scope": "unrecognised", "owner_user_id": "alice"},
                {"service_id": "another", "client_id": None},
                {"service_id": "another", "method": "key"},
                {"service_id": "another", "method": "unknown", "client_id": None},
                {"service_id": "another", "state": "needs-reconnect"},
                {"service_id": "another", "state_reason": "token-refused"},
                {"service_id": "another", "state": "needs-reconnect", "state_reason": "unknown"},
                {"service_id": "another", "state": "unknown"},
            ):
                with pytest.raises(sa.exc.IntegrityError):
                    async with connection.begin_nested():
                        await connection.execute(table.insert().values(company | {"id": "invalid"} | invalid))
            await connection.execute(table.insert().values(company | {"id": "valid-key", "service_id": "another", "method": "key", "client_id": None, "state": "needs-reconnect", "state_reason": "key-refused"}))

            client = Base.metadata.tables["connection_clients"]
            with pytest.raises(sa.exc.IntegrityError):
                async with connection.begin_nested():
                    await connection.execute(client.insert().values(client_key="key", client_id="id", source="unknown", redirect_uri="return", set_by="admin", set_at=now))
            sign_in = Base.metadata.tables["service_sign_ins"]
            with pytest.raises(sa.exc.IntegrityError):
                async with connection.begin_nested():
                    await connection.execute(sign_in.insert().values(state_hash="hash", user_id="person", service_id="service", scope="unknown", client_id="id", code_verifier_enc="wrapped", return_to="/", created_at=now, expires_at=now))

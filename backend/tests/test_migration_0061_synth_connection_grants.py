"""An upgrade with existing synths and credentials starts with explicit, empty grants."""

import asyncio
import os
import shutil
import sqlite3
import subprocess
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0060_connection_sign_in import database

from deerflow.persistence.base import Base

PREVIOUS = "0060_connection_sign_in"
REVISION = "0061_synth_connection_grants"
TABLE = "synth_connection_grants"


def shape(connection):
    inspector = sa.inspect(connection)
    return (
        [(column["name"], str(column["type"]), column["nullable"]) for column in inspector.get_columns(TABLE) if column["name"] != "choice"],  # Added later.
        inspector.get_pk_constraint(TABLE)["constrained_columns"],
        [(i["name"], i["column_names"]) for i in inspector.get_indexes(TABLE)],
        {tuple(fk["constrained_columns"]): (fk["referred_table"], tuple(fk["referred_columns"]), fk["options"].get("ondelete")) for fk in inspector.get_foreign_keys(TABLE)},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
async def test_populated_upgrade_cascades_and_restores_preexisting_accounts_and_synths(tmp_path, backend):
    now = datetime.now(UTC)
    async with database(tmp_path, backend) as (engine, config):
        await asyncio.to_thread(command.upgrade, config, PREVIOUS)
        connection_table = Base.metadata.tables["service_connections"]
        synth = Base.metadata.tables["agent_instances"]
        revision = Base.metadata.tables["agent_definition_revisions"]
        async with engine.begin() as db:
            await db.execute(revision.insert().values(revision="existing", owner_id="alice", config={}, soul=""))
            for n in range(2):
                await db.execute(
                    synth.insert().values(
                        id=str(n),
                        principal_id=f"agent:{n}",
                        name="Existing",
                        creator_id="alice",
                        owner_id="alice",
                        creation_id=str(n),
                        creation_request={},
                        definition_revision="existing",
                        status="provisioning",
                        sharing="private",
                        generation=1,
                        owner_set_how="created",
                    )
                )
                await db.execute(
                    connection_table.insert().values(
                        id=str(n),
                        service_id=f"service-{n}",
                        scope="personal",
                        owner_user_id="alice",
                        method="sign-in",
                        client_id="client",
                        connected_by="alice",
                        connected_at=now,
                        state="connected",
                        state_since=now,
                        access_token_enc="wrapped",
                        scopes_granted=[],
                    )
                )
        await asyncio.to_thread(command.upgrade, config, REVISION)
        grants = Base.metadata.tables[TABLE]
        async with engine.begin() as db:
            if backend == "sqlite":
                await db.execute(sa.text("PRAGMA foreign_keys=ON"))
            layout = await db.run_sync(shape)
            assert layout[1:] == (
                ["agent_instance_id", "connection_id"],
                [("ix_synth_connection_grants_user", ["user_id"])],
                {("agent_instance_id",): ("agent_instances", ("id",), "CASCADE"), ("connection_id",): ("service_connections", ("id",), "CASCADE")},
            )
            assert list(await db.scalars(sa.select(grants.c.user_id))) == []
            for n in range(2):
                await db.execute(grants.insert().values(agent_instance_id=str(n), connection_id=str(n), user_id="alice", granted_at=now))
            await db.execute(sa.delete(synth).where(synth.c.id == "1"))
            assert list(await db.scalars(sa.select(grants.c.connection_id))) == ["0"]
            await db.execute(sa.delete(connection_table).where(connection_table.c.id == "0"))
            assert list(await db.scalars(sa.select(grants.c.connection_id))) == []
        await asyncio.to_thread(command.downgrade, config, PREVIOUS)
        async with engine.begin() as db:
            assert not await db.run_sync(lambda c: sa.inspect(c).has_table(TABLE))
            assert list(await db.scalars(sa.select(synth.c.name))) == ["Existing"]
            assert list(await db.scalars(sa.select(connection_table.c.access_token_enc))) == ["wrapped"]
            await db.run_sync(grants.create)
            assert await db.run_sync(shape) == layout
            await db.run_sync(grants.drop)
        await asyncio.to_thread(command.upgrade, config, REVISION)
        async with engine.connect() as db:
            assert await db.run_sync(shape) == layout
            assert list(await db.scalars(sa.select(grants.c.user_id))) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
async def test_a_real_preupgrade_backup_restores_the_previous_revision_and_its_personal_credentials(tmp_path, backend):
    if backend == "postgres" and not all(shutil.which(binary) for binary in ("pg_dump", "pg_restore")):
        pytest.skip("PostgreSQL client backup tools are unavailable")
    async with database(tmp_path, backend) as (engine, config):
        await asyncio.to_thread(command.upgrade, config, PREVIOUS)
        saved = tmp_path / "before-upgrade.dump"
        credentials = Base.metadata.tables["service_connections"]
        now = datetime.now(UTC)
        async with engine.begin() as db:
            await db.execute(
                credentials.insert().values(
                    id="existing",
                    service_id="mail",
                    scope="personal",
                    owner_user_id="alice",
                    method="sign-in",
                    client_id="client",
                    connected_by="alice",
                    connected_at=now,
                    state="connected",
                    state_since=now,
                    access_token_enc="preupgrade-ciphertext",
                    scopes_granted=[],
                )
            )
            if backend == "postgres":
                schema = await db.scalar(sa.text("SELECT current_schema()"))
                assert schema.startswith("mcp_oauth_tokens_")

        def sqlite_copy(source, target):
            with sqlite3.connect(source) as original, sqlite3.connect(target) as destination:
                original.backup(destination)
            original.close()
            destination.close()

        def pg(command, *arguments):
            url = sa.make_url(os.environ["TEST_POSTGRES_URI"])
            settings = dict(PGDATABASE=url.database, PGHOST=url.host or url.query.get("host"), PGPORT=url.port or url.query.get("port"), PGUSER=url.username, PGPASSWORD=url.password, PGSSLMODE=url.query.get("sslmode"))
            env = os.environ | {key: str(value) for key, value in settings.items() if value is not None}
            subprocess.run([command, *arguments], env=env, check=True, capture_output=True)

        if backend == "postgres":
            await asyncio.to_thread(pg, "pg_dump", "--no-owner", "--no-acl", "-Fc", "--schema", schema, "-f", str(saved))
        else:
            await asyncio.to_thread(sqlite_copy, engine.url.database, saved)
        await asyncio.to_thread(command.upgrade, config, REVISION)
        async with engine.begin() as db:
            await db.execute(sa.delete(credentials))
            if backend == "postgres":
                # Only this test's generated schema is restored into the disposable database.
                await db.execute(sa.schema.DropSchema(schema, cascade=True))
        await engine.dispose()
        if backend == "postgres":
            await asyncio.to_thread(pg, "pg_restore", "--no-owner", "--no-acl", "--exit-on-error", "--single-transaction", "--dbname", sa.make_url(os.environ["TEST_POSTGRES_URI"]).database, str(saved))
        else:
            await asyncio.to_thread(sqlite_copy, saved, engine.url.database)
        async with engine.connect() as db:
            assert await db.scalar(sa.text("SELECT version_num FROM alembic_version")) == PREVIOUS
            assert not await db.run_sync(lambda c: sa.inspect(c).has_table(TABLE))
            assert list(await db.scalars(sa.select(credentials.c.access_token_enc))) == ["preupgrade-ciphertext"]

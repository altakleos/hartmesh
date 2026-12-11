"""Existing credentials survive the nullable host binding migration."""

import asyncio
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from alembic import command
from test_migration_0060_connection_sign_in import database

from deerflow.persistence.base import Base

PREVIOUS = "0063_directory_name_search"
REVISION = "0064_connection_issued_hosts"


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.asyncio
async def test_adds_nullable_bindings_without_rewriting_credentials(tmp_path, backend, existing):
    clients = Base.metadata.tables["connection_clients"]
    connections = Base.metadata.tables["service_connections"]
    now = datetime.now(UTC)
    async with database(tmp_path, backend) as (engine, config):
        if existing:
            await asyncio.to_thread(command.upgrade, config, PREVIOUS)
            async with engine.begin() as db:
                await db.execute(
                    clients.insert().values(
                        client_key="sample-suite",
                        client_id="example-client",
                        client_secret_enc="wrapped-client-secret",
                        source="provided",
                        redirect_uri="https://app.example.com/callback",
                        set_at=now,
                        set_by="admin",
                    )
                )
                await db.execute(
                    connections.insert().values(
                        id="sample-connection",
                        service_id="sample-mail",
                        scope="company",
                        method="sign-in",
                        client_id="example-client",
                        connected_by="admin",
                        connected_at=now,
                        state="connected",
                        state_since=now,
                        access_token_enc="wrapped-access-token",
                        scopes_granted=[],
                    )
                )
        await asyncio.to_thread(command.upgrade, config, REVISION)
        async with engine.connect() as db:
            for table in (clients, connections):
                columns = await db.run_sync(lambda conn: sa.inspect(conn).get_columns(table.name))
                assert next(column for column in columns if column["name"] == "issued_hosts")["nullable"]
            assert (await db.execute(sa.select(clients.c.client_secret_enc, clients.c.issued_hosts))).all() == ([("wrapped-client-secret", None)] if existing else [])
            assert (await db.execute(sa.select(connections.c.access_token_enc, connections.c.issued_hosts))).all() == ([("wrapped-access-token", None)] if existing else [])

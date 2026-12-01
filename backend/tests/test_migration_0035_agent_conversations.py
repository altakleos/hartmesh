"""The new binding table is additive and used tombstones cannot be erased."""

import asyncio
from datetime import UTC, datetime

import pytest
import pytest_asyncio
import sqlalchemy as sa
from _storage_spaces_test_support import make_storage_fixture
from alembic import command
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import create_async_engine

from deerflow.persistence.bootstrap import _get_alembic_config

REVISION = "0035_agent_conversations"
PREVIOUS = "0034_agent_instances"


@pytest_asyncio.fixture(params=["sqlite", "postgres"])
async def engine(tmp_path, request):
    async for _files, sf, _catalog in make_storage_fixture(tmp_path, request):
        yield sf.kw["bind"]


def frozen_synth(connection, module):
    """One agent as the migration that added them keeps it, whatever the models become."""
    now = datetime.now(UTC)
    tables = module._metadata.tables
    connection.execute(tables["agent_definition_revisions"].insert().values(revision="d" * 64, owner_id="alice", config={"name": "analyst"}, soul="kept"))
    values = {"custody": "personal", "owner_id": "alice", "creator_id": "alice", "supervisor_id": "alice", "definition_revision": "d" * 64, "home_id": None, "status": "provisioning"}
    connection.execute(
        tables["agent_instances"].insert().values(id="a" * 32, principal_id="agent:" + "a" * 32, name="Analyst", generation=1, creation_id="e" * 32, creation_request={"name": "Analyst"}, created_at=now, updated_at=now, **values)
    )


@pytest.mark.asyncio
async def test_upgrade_matches_orm_and_preserves_prior_tables(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'upgrade.db'}")
    try:
        config = _get_alembic_config(engine)
        script = ScriptDirectory.from_config(config)
        assert script.get_revision(REVISION).down_revision == PREVIOUS
        await asyncio.to_thread(command.upgrade, config, PREVIOUS)
        async with engine.connect() as connection:
            before = await connection.run_sync(lambda c: {name: [(r["name"], str(r["type"]), r["nullable"], r["default"]) for r in sa.inspect(c).get_columns(name)] for name in sa.inspect(c).get_table_names() if name != "alembic_version"})
        await asyncio.to_thread(command.upgrade, config, REVISION)
        async with engine.connect() as connection:
            after = await connection.run_sync(lambda c: {name: [(r["name"], str(r["type"]), r["nullable"], r["default"]) for r in sa.inspect(c).get_columns(name)] for name in before})
            assert before == after
            actual = await connection.run_sync(lambda c: [(r["name"], str(r["type"]), r["nullable"]) for r in sa.inspect(c).get_columns("agent_conversations")])
            assert actual == [(c.name, str(c.type), c.nullable) for c in script.get_revision(REVISION).module._table.columns]
        await asyncio.to_thread(command.downgrade, config, PREVIOUS)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_existing_sql_shape_validates_and_used_tombstone_refuses_downgrade(engine):
    script = ScriptDirectory.from_config(_get_alembic_config(engine))

    def apply(connection):
        with Operations.context(MigrationContext.configure(connection)):
            script.get_revision(PREVIOUS).module.upgrade()
            module = script.get_revision(REVISION).module
            module.upgrade()
            frozen_synth(connection, script.get_revision(PREVIOUS).module)
            connection.execute(module._table.insert().values(thread_id="chat", instance_id="a" * 32, requester_id="alice", creation_id="c" * 32))
            module.upgrade()
            with pytest.raises(RuntimeError, match="Refusing to erase"):
                module.downgrade()
        assert connection.scalar(sa.select(module._table.c.instance_id)) == "a" * 32

    async with engine.begin() as connection:
        await connection.run_sync(apply)

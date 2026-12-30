"""Additive memory DDL preserves prior schema and refuses used downgrades."""

import asyncio

import pytest
import sqlalchemy as sa
from _storage_spaces_test_support import ALICE
from alembic import command
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.ext.asyncio import create_async_engine
from test_agent_instance_memory import setup_memory
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_migration_0035_agent_conversations import engine as engine
from test_migration_0035_agent_conversations import frozen_synth

from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.persistence.bootstrap import _get_alembic_config

# What later revisions add to the memory table and take from it.
_ADDED_LATER = {"cleared_at", "revision", "vectors_of", "vectors_at", "changed_at", "deleted_at", "deleted_said_at", "dropped"}
_GONE_LATER = {"document"}


@pytest.mark.asyncio
async def test_fresh_upgrade_keeps_previous_tables_and_matches_model(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'memory.db'}")
    try:
        config = _get_alembic_config(engine)
        await asyncio.to_thread(command.upgrade, config, "0035_agent_conversations")
        async with engine.connect() as connection:
            before = await connection.run_sync(lambda c: {n: [(r["name"], str(r["type"]), r["nullable"], r["default"]) for r in sa.inspect(c).get_columns(n)] for n in sa.inspect(c).get_table_names() if n != "alembic_version"})
        await asyncio.to_thread(command.upgrade, config, "0036_agent_instance_memory")
        async with engine.connect() as connection:
            after = await connection.run_sync(lambda c: {n: [(r["name"], str(r["type"]), r["nullable"], r["default"]) for r in sa.inspect(c).get_columns(n)] for n in before})
            assert after == before
            module = ScriptDirectory.from_config(config).get_revision("0036_agent_instance_memory").module
            for table, gone in ((AgentMemoryRow.__table__, _GONE_LATER), (module._context, set())):
                columns = await connection.run_sync(lambda c: [(r["name"], str(r["type"]), r["nullable"]) for r in sa.inspect(c).get_columns(table.name)])
                assert gone <= {name for name, _type, _nullable in columns}
                columns = [column for column in columns if column[0] not in gone]
                assert columns == [(c.name, str(c.type), c.nullable) for c in table.columns if c.name not in _ADDED_LATER]
        await asyncio.to_thread(command.downgrade, config, "0035_agent_conversations")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_existing_shape_and_used_memory_cannot_be_downgraded(instances):
    agents, authority, threads, sf, memory = await setup_memory(instances)
    agent = await create(agents)
    await memory.bind(actor=ALICE, instance_id=agent.id)
    revision = ScriptDirectory.from_config(_get_alembic_config(sf.kw["bind"])).get_revision("0036_agent_instance_memory").module

    def check(connection):
        with Operations.context(MigrationContext.configure(connection)):
            # The table as this revision knows it: the models' one is newer.
            [(instance_id, epoch)] = connection.execute(sa.select(AgentMemoryRow.instance_id, AgentMemoryRow.epoch)).all()
            AgentMemoryRow.__table__.drop(connection)
            revision._table.create(connection)
            connection.execute(revision._table.insert().values(instance_id=instance_id, epoch=epoch, document={}))
            revision.upgrade()
            with pytest.raises(RuntimeError, match="Refusing to erase"):
                revision.downgrade()

    async with sf.kw["bind"].begin() as connection:
        await connection.run_sync(check)


@pytest.mark.asyncio
async def test_used_context_marker_blocks_downgrade_even_without_memory(engine):
    script = ScriptDirectory.from_config(_get_alembic_config(engine))

    def check(connection):
        with Operations.context(MigrationContext.configure(connection)):
            for revision in ("0034_agent_instances", "0035_agent_conversations", "0036_agent_instance_memory"):
                module = script.get_revision(revision).module
                module.upgrade()
            frozen_synth(connection, script.get_revision("0034_agent_instances").module)
            bindings = script.get_revision("0035_agent_conversations").module._table
            connection.execute(bindings.insert().values(thread_id="chat", instance_id="a" * 32, requester_id="alice", creation_id="c" * 32))
            connection.execute(module._context.insert().values(thread_id="chat"))
            module.upgrade()
            with pytest.raises(RuntimeError, match="context provenance"):
                module.downgrade()
        assert "agent_instance_memory" in sa.inspect(connection).get_table_names()

    async with engine.begin() as connection:
        await connection.run_sync(check)

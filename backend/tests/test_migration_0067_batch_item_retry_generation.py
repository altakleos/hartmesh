"""Batch upgrade and rollback with foreign keys enabled on every connection."""

import asyncio

import pytest
import sqlalchemy as sa
from test_migration_0059_synths import Seed, migrated_once, schema, small
from test_migration_0059_synths import template as template

from deerflow.persistence import bootstrap

sqlite_only = pytest.mark.parametrize("template", ["sqlite"], indirect=True)
PREVIOUS = "0066_brief_changed_at"
REVISION = "0067_batch_item_retry_generation"


@pytest.fixture
def database(template):
    if template.backend == "postgres":
        yield template.copy()
        return

    # Alembic creates a separate engine for every command, including the
    # versioned upgrade that Gateway starts in a worker thread.
    def enforce(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    sa.event.listen(sa.engine.Engine, "connect", enforce)
    try:
        db = template.copy()
        assert db.execute("PRAGMA foreign_keys") == [(1,)]
        yield db
    finally:
        sa.event.remove(sa.engine.Engine, "connect", enforce)


def test_downgrade_preserves_batch_dependencies(database):
    database.upgrade(PREVIOUS)
    seed = Seed(database)
    seed.add("subagent_batches", id="batch")
    for position, key in enumerate(("a", "b", "c")):
        seed.add("subagent_batch_items", id=key, item_key=key, position=position, batch_id="batch")
    seed.add("subagent_batch_dependencies", item_id="b", prerequisite_id="a")
    seed.add("subagent_batch_dependencies", item_id="c", prerequisite_id="b")
    seed.flush()
    before = database.contents()
    database.upgrade(REVISION)
    database.write("UPDATE subagent_batch_items SET retry_generation=2 WHERE id='a'")
    database.downgrade(PREVIOUS)
    assert database.contents() == before
    database.upgrade(REVISION)
    assert database.execute("SELECT id, retry_generation FROM subagent_batch_items ORDER BY id") == [("a", None), ("b", None), ("c", None)]
    assert database.execute("SELECT item_id, prerequisite_id FROM subagent_batch_dependencies ORDER BY item_id") == [("b", "a"), ("c", "b")]
    if database.backend == "sqlite":
        assert database.execute("PRAGMA foreign_key_check") == []


@pytest.mark.parametrize("sibling", [False, True])
def test_rollback_cannot_strand_or_release_a_paused_dependency_chain(database, sibling):
    database.upgrade(REVISION)
    seed = Seed(database)
    seed.add("subagent_batches", id="batch", status="paused", total_items=3 if sibling else 2, continuation_status="pending")
    seed.add("subagent_batch_items", id="a", item_key="a", position=0, batch_id="batch", status="failed", retry_generation=2)
    seed.add("subagent_batch_items", id="b", item_key="b", position=1, batch_id="batch", status="failed", attempt=0)
    seed.add("subagent_batch_dependencies", item_id="b", prerequisite_id="a")
    if sibling:
        seed.add("subagent_batch_items", id="c", item_key="c", position=2, batch_id="batch", status="running")
    seed.flush()
    before = database.contents()
    with pytest.raises(RuntimeError, match="paused"):
        database.downgrade(PREVIOUS)
    assert database.contents() == before
    assert database.version() == [(REVISION,)]
    # A drained batch whose owner chose cancellation is safe to roll back.
    database.write("UPDATE subagent_batch_items SET status='cancelled' WHERE id='c'")
    database.write("UPDATE subagent_batches SET status='cancelled', continuation_status='cancelled'")
    database.downgrade(PREVIOUS)
    assert database.version() == [(PREVIOUS,)]
    assert database.execute("SELECT item_id, prerequisite_id FROM subagent_batch_dependencies") == [("b", "a")]


@sqlite_only
def test_gateway_upgrades_a_populated_0058(database):
    assert database.version() == [("0058_agent_proposals",)]
    small(Seed(database))
    assert database.execute("PRAGMA foreign_key_check") == []
    asyncio.run(bootstrap.bootstrap_schema(database.engine, backend="sqlite"))
    migrated_once(database, bootstrap._get_head_revision())
    assert database.execute("PRAGMA foreign_keys") == [(1,)]


@sqlite_only
def test_gateway_keeps_preexisting_unrelated_dangling_references(database):
    def seed(connection):
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.exec_driver_sql("INSERT INTO user_preferences (user_id, key, value) VALUES ('missing', 'k', 'null')")

    database.run(seed)
    before = database.execute("PRAGMA foreign_key_check")
    assert [row[0] for row in before] == ["user_preferences"]
    asyncio.run(bootstrap.bootstrap_schema(database.engine, backend="sqlite"))
    assert database.version() == [(bootstrap._get_head_revision(),)]
    assert database.execute("PRAGMA foreign_key_check") == before


@sqlite_only
@pytest.mark.parametrize("rebuild", [False, True], ids=["ordinary", "through-synths"])
def test_gateway_rejects_new_dangling_references_through_the_final_stamp(database, rebuild):
    if rebuild:
        small(Seed(database))
    else:
        database.upgrade(PREVIOUS)
    database.write(
        f"""CREATE TRIGGER invalid_reference AFTER UPDATE ON alembic_version
            WHEN NEW.version_num = '{REVISION}'
            BEGIN INSERT INTO user_preferences (user_id, key, value) VALUES ('missing', 'k', 'null'); END"""
    )
    before = database.contents(), schema(database)
    expected = RuntimeError if rebuild else sa.exc.IntegrityError
    with pytest.raises(expected, match="dangling references" if rebuild else "FOREIGN KEY constraint failed"):
        asyncio.run(bootstrap.bootstrap_schema(database.engine, backend="sqlite"))
    assert (database.contents(), schema(database)) == before
    assert database.execute("PRAGMA foreign_key_check") == []


@sqlite_only
@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
def test_direct_migration_rolls_back_schema_and_data_on_a_failed_stamp(database, direction):
    start, target = (PREVIOUS, REVISION) if direction == "upgrade" else (REVISION, PREVIOUS)
    database.upgrade(start)
    seed = Seed(database)
    seed.add("subagent_batches", id="batch", status="failed")
    seed.add("subagent_batch_items", id="item", item_key="a", batch_id="batch", status="failed")
    seed.flush()
    if direction == "downgrade":
        database.write("UPDATE subagent_batch_items SET retry_generation=2")
    database.write(
        f"""CREATE TRIGGER stop_stamp BEFORE UPDATE ON alembic_version
            WHEN NEW.version_num = '{target}'
            BEGIN SELECT RAISE(ABORT, 'cannot stamp'); END"""
    )
    before = database.contents(), schema(database)
    with pytest.raises(sa.exc.IntegrityError, match="cannot stamp"):
        getattr(database, direction)(target)
    assert database.version() == [(start,)]
    assert (database.contents(), schema(database)) == before
    database.write("DROP TRIGGER stop_stamp")
    getattr(database, direction)(target)
    assert database.version() == [(target,)]

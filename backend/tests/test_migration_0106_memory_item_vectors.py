"""An upgrade leaves existing memories alone. Only derived data goes on downgrade."""

import sqlalchemy as sa
from alembic import command
from test_migration_0059_synths import template as template
from test_migration_0105_synth_memories_in_rows import before as before
from test_migration_0105_synth_memories_in_rows import previous as previous

PREVIOUS = "0105_synth_memories_in_rows"
REVISION = "0106_memory_item_vectors"
VECTORS = "memory_item_vectors"


def test_upgrade_and_rollback_keep_every_item_and_revision(before):
    before.upgrade(PREVIOUS)
    before.write("INSERT INTO memory_clearings (user_id, agent_name, revision) VALUES ('ann', '', 8)")
    old = before.contents()
    before.upgrade(REVISION)
    assert before.rows(VECTORS) == []
    assert before.contents()["memory_items"] == old["memory_items"]
    for table in ("memory_clearings", "agent_instance_memory"):
        assert set(before.execute(f"SELECT vectors_of, vectors_at FROM {table}")) == {("", 0)}
        before.write(f"UPDATE {table} SET vectors_of = 'one', vectors_at = revision")
    [key] = before.run(lambda connection: sa.inspect(connection).get_foreign_keys(VECTORS))
    assert key["constrained_columns"] == key["referred_columns"] == ["n"]
    assert key["referred_table"] == "memory_items" and key["options"]["ondelete"] == "CASCADE"
    before.write("INSERT INTO memory_item_vectors (n, model, vector) SELECT n, 'one', :value FROM memory_items", {"value": b"mapped"})
    assert len(before.rows(VECTORS)) == 4
    command.stamp(before.config, PREVIOUS)
    before.upgrade(REVISION)
    assert len(before.rows(VECTORS)) == 4
    before.downgrade(PREVIOUS)
    assert before.contents() == old
    before.upgrade(REVISION)
    assert before.rows(VECTORS) == []

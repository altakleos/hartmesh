import pytest
from alembic import command
from test_migration_0059_synths import template as template
from test_migration_0105_synth_memories_in_rows import before as before
from test_migration_0105_synth_memories_in_rows import previous as previous

PREVIOUS = "0106_memory_item_vectors"
NEXT = "0107_teams"


def test_upgrade_seeds_once_and_preserves_adopted_policy(before):
    before.upgrade(PREVIOUS)
    old = before.contents()
    before.upgrade(NEXT)
    assert not before.rows("teams") and not before.rows("team_stays")
    assert before.execute("SELECT version,revision FROM team_policy") == [(1, 1)]
    before.downgrade(PREVIOUS)
    assert old == before.contents()
    before.upgrade(NEXT)
    before.write("UPDATE team_policy SET revision=2")
    command.stamp(before.config, PREVIOUS)
    before.upgrade(NEXT)
    assert before.execute("SELECT revision FROM team_policy") == [(2,)]
    with pytest.raises(RuntimeError, match="policy"):
        before.downgrade(PREVIOUS)

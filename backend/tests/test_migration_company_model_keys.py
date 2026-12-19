"""A running install gains empty key tables without moving old keys."""

import pytest
from test_migration_0059_synths import template as template

PREVIOUS = "0067_batch_item_retry_generation"
CURRENT = "0068_company_model_keys"


def test_upgrade_downgrade(template):
    db = template.copy()
    db.upgrade(PREVIOUS)
    before = db.contents()
    db.upgrade(CURRENT)
    for table in ("company_model_keys", "company_model_events", "company_model_checks"):
        assert db.execute(f"SELECT * FROM {table}") == []
    db.downgrade(PREVIOUS)
    assert db.contents() == before
    db.upgrade(CURRENT)
    db.write("INSERT INTO company_model_events (key_id, action, actor_id, actor, occurred_at) VALUES ('one', 'added', 'one', 'admin', CURRENT_TIMESTAMP)")
    with pytest.raises(Exception, match="company model"):
        db.downgrade(PREVIOUS)
    assert db.execute("SELECT key_id FROM company_model_events") == [("one",)]

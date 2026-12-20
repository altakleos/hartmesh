"""Revision 0069 adds ``unreadable``, ``setting``, ``own_first`` and ``company_moved_models``; existing rows keep their ciphertext."""

from test_migration_0059_synths import template as template

PREVIOUS = "0068_company_model_keys"
CURRENT = "0069_company_key_marks"


def test_0069_upgrade_adds_columns_and_downgrade_restores_the_tables(template):
    db = template.blank()
    db.upgrade(PREVIOUS)
    db.write(
        "INSERT INTO company_model_keys (sequence, id, provider, address, ciphertext, added_by_id, added_by, added_at, models, first, version)"
        " VALUES (1, 'one', 'openai', 'https://api.openai.com/v1', 'sealed', 'admin', 'admin', CURRENT_TIMESTAMP, '[]', false, 0)"
    )
    db.write("INSERT INTO company_model_events (key_id, action, actor_id, actor, occurred_at) VALUES ('one', 'added', 'admin', 'admin', CURRENT_TIMESTAMP)")
    before = db.contents()

    db.upgrade(CURRENT)
    (key,) = db.rows("company_model_keys")
    assert (key["ciphertext"], bool(key["unreadable"]), key["setting"], key["own_first"]) == ("sealed", False, None, None)
    (event,) = db.rows("company_model_events")
    assert event["setting"] is None
    assert db.execute("SELECT name, revision FROM company_moved_models") == []
    # Run again, it changes nothing.
    db.upgrade(CURRENT)

    db.downgrade(PREVIOUS)
    assert db.contents() == before

"""The display-name column upgrades existing accounts and can be removed."""

import sqlalchemy as sa
from test_migration_0059_synths import template as template

REVISION = "0062_user_display_name"
PREVIOUS = "0061_synth_connection_grants"


def test_existing_accounts_keep_their_email_when_the_name_column_changes(template):
    database = template.blank()
    database.upgrade(PREVIOUS)
    database.write("INSERT INTO users (id, email, system_role, created_at, needs_setup, token_version) VALUES ('reader', 'reader@example.com', 'user', CURRENT_TIMESTAMP, FALSE, 0)")
    database.write("INSERT INTO user_preferences (user_id, key, value) VALUES ('reader', 'notification_enabled', 'true')")
    database.upgrade(REVISION)
    assert database.execute("SELECT email, display_name FROM users WHERE id = 'reader'") == [("reader@example.com", None)]
    column = database.run(lambda connection: next(column for column in sa.inspect(connection).get_columns("users") if column["name"] == "display_name"))
    assert column["nullable"] and column["type"].length == 200
    database.write("UPDATE users SET display_name = 'Reader Name' WHERE id = 'reader'")
    database.downgrade(PREVIOUS)
    assert database.execute("SELECT id, email FROM users") == [("reader", "reader@example.com")]
    assert database.rows("user_preferences") == [{"user_id": "reader", "key": "notification_enabled", "value": True}]
    assert "display_name" not in database.rows("users")[0]

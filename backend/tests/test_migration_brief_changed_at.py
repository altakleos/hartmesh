"""An existing brief has no known adoption date."""

from test_migration_0059_synths import template as template


def test_existing_synth_keeps_its_brief_without_a_change_date(template):
    db = template.blank()
    previous = "0065_scheduled_task_web_notices"
    db.upgrade(previous)
    db.write("""INSERT INTO agent_definition_revisions (revision, owner_id, config, soul)
                VALUES ('original', 'owner', '{}', 'Check orders')""")
    db.write("""INSERT INTO agent_instances
                (id, principal_id, name, owner_id, creator_id, definition_revision, status, generation,
                 creation_id, creation_request, created_at, updated_at, sharing, owner_since, owner_set_how)
                VALUES ('one', 'agent:one', 'Inspector', 'owner', 'owner', 'original', 'provisioning', 1,
                 'create', '{}', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'private', CURRENT_TIMESTAMP, 'created')""")
    before = db.contents()
    db.upgrade("0066_brief_changed_at")
    assert db.execute("SELECT definition_revision, brief_changed_at FROM agent_instances") == [("original", None)]
    db.downgrade(previous)
    assert db.contents() == before

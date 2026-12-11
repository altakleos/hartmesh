"""Old scheduled-task history stays intact without seeding unread notices."""

from test_migration_0059_synths import template as template

BASELINE = "0063_directory_name_search"
PREVIOUS = "0064_connection_issued_hosts"
REVISION = "0065_scheduled_task_web_notices"


def test_upgrade_and_rollback_keep_existing_tasks_and_history(template):
    db = template.blank()
    db.upgrade(BASELINE)
    db.write(
        """
        INSERT INTO scheduled_tasks
            (id, user_id, title, prompt, context_mode, schedule_type, schedule_spec, timezone,
             status, overlap_policy, run_count, last_error, created_at, updated_at)
        VALUES
            ('task', 'owner', 'Daily summary', 'Summarize recent notes.', 'fresh_thread_per_run',
             'cron', '{"cron":"0 2 * * *"}', 'UTC', 'enabled', 'enqueue', 1, 'Run failed.',
             CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """
    )
    db.write(
        """
        INSERT INTO scheduled_task_runs
            (id, task_id, thread_id, scheduled_for, trigger, status, error, finished_at, created_at)
        VALUES
            ('occurrence', 'task', 'thread', CURRENT_TIMESTAMP, 'scheduled', 'failed',
             'Run failed.', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
        """
    )
    baseline = db.contents()
    db.upgrade(PREVIOUS)
    before = db.contents()
    db.upgrade(REVISION)
    assert db.execute("SELECT web_notice, unrecorded_scheduled_failure FROM scheduled_tasks") == [(None, None)]
    assert db.execute("SELECT status, last_error FROM scheduled_tasks") == [("enabled", "Run failed.")]
    assert db.execute("SELECT status, error FROM scheduled_task_runs") == [("failed", "Run failed.")]

    db.downgrade(PREVIOUS)
    assert db.contents() == before

    db.downgrade(BASELINE)
    assert db.contents() == baseline

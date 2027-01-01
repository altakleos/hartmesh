"""The upgrade does not reinterpret an existing message or move a run marker."""

from _compose_upgrade_rehearsal import row_problems
from test_migration_0059_synths import Seed
from test_migration_0059_synths import template as template
from test_migration_0105_synth_memories_in_rows import before as before
from test_migration_0105_synth_memories_in_rows import previous as previous


def test_old_conversation_keeps_only_run_progress(before):
    before.upgrade("0107_teams")
    seed = Seed(before)
    seed.add("agent_conversations", thread_id="chat", instance_id="helper", requester_id="ann", creation_id="first", kind="conversation")
    seed.add("agent_conversation_participants", thread_id="chat", user_id="ann")
    seed.add("thread_read_markers", user_id="ann", thread_id="chat", seen_change_seq=9)
    seed.add("thread_read_versions", user_id="ann", version=5)
    seed.add("run_events", thread_id="chat", run_id="older", event_type="llm.human.input", category="message", seq=3)
    seed.flush()
    original = before.contents()
    table = "agent_conversation_participants"
    saved = {table: before.rows(table)}
    before.upgrade("0108_colleagues")
    assert not row_problems(saved, {table: before.rows(table)}, [table], upgrading=True)
    assert before.execute("SELECT participation_id, seen_message_seq, colleague_version FROM agent_conversation_participants") == [(None, 0, 0)]
    assert before.execute("SELECT contribution_key, colleague_seq FROM run_events") == [(None, None)]
    assert before.execute("SELECT version FROM thread_read_versions") == [(5,)]
    assert before.execute("SELECT seen_change_seq FROM thread_read_markers") == [(9,)]
    before.downgrade("0107_teams")
    assert not row_problems(saved, {table: before.rows(table)}, [table])
    assert before.contents() == original

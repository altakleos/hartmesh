"""Examples of the distinct audiences for a memory."""

from types import SimpleNamespace

import pytest

from deerflow.access import memory
from deerflow.agent_instances.contract import AgentDenied
from deerflow.config.paths import make_safe_user_id


@pytest.mark.parametrize(("relation", "running", "allowed"), [("owner", False, True), ("shared", False, False), ("shared", True, True), (None, True, False), (None, False, False)])
def test_memory_audience(relation, running, allowed):
    scope = SimpleNamespace(execution=object() if running else None)
    if allowed:
        memory.require_audience(scope, relation)
    else:
        with pytest.raises(AgentDenied):
            memory.require_audience(scope, relation)


def test_memory_binding():
    memory.require_binding("a", "b", None, with_person=False)
    for execution in (None, SimpleNamespace(requester="a", instance=SimpleNamespace(id="b"))):
        with pytest.raises(AgentDenied):
            memory.require_binding("a", "b", execution, with_person=True)


def test_memory_owner():
    assert memory.request_owner("", lambda: "browser") == "browser"
    assert memory.request_owner("channel:1", lambda: pytest.fail("unexpected fallback")) == make_safe_user_id("channel:1")


@pytest.mark.parametrize("owner,reader,allowed", [("a", "a", True), ("a", "b", False), (None, None, False), (None, "b", False)])
def test_personal_conversation(owner, reader, allowed):
    from deerflow.access import conversations

    assert conversations.owns(owner, reader) is allowed


def test_other_audiences():
    from deerflow.access import conversations, files, schedules, synths, tasks

    assert synths.meets("shared") and not synths.manages("shared")
    assert callable(tasks.may_read_task)
    assert schedules.owned_by(SimpleNamespace(user_id="a"), "a")
    assert not schedules.owned_by(SimpleNamespace(user_id="a"), "b")
    run = SimpleNamespace(thread_id="t", user_id="a")
    assert conversations.run_in(run, "t", None)
    assert not conversations.run_in(run, "t", "b")
    assert not conversations.run_in(run, "other", "a")
    assert files.may_remove(None, user_id="b", admin=True)
    assert not files.may_remove(None, user_id="b", admin=False)
    assert files.may_remove({"published_by": "a"}, user_id="a", admin=False)
    assert not files.may_remove({"published_by": "a"}, user_id="b", admin=False)


def test_archived_space_never_allows_changes():
    from deerflow.access import files
    from deerflow.spaces.contract import Permission

    full = Permission.READ | Permission.WRITE | Permission.EXPORT
    assert files.granted(full, full, "active")
    assert files.granted(full, Permission.EXPORT, "archived")
    assert not files.granted(full, full, "archived")
    assert not files.granted(full, Permission.OPERATE, "active")


def test_internal_unclaimed_run():
    from deerflow.access import conversations

    run = SimpleNamespace(thread_id="t", user_id=None)
    assert conversations.unclaimed_run(run, "t", None)
    assert not conversations.unclaimed_run(run, "t", "a")
    assert not conversations.unclaimed_run(run, "other", None)


def test_stop_on_a_task_after_opening_the_conversation():
    from deerflow.access import conversations

    run = SimpleNamespace(user_id="sender")
    chat = SimpleNamespace(kind="assignment", owner_id="owner")
    assert conversations.may_stop(chat, run, "sender")
    assert conversations.may_stop(chat, run, "owner")
    assert not conversations.may_stop(chat, run, "reader")
    chat.kind = "conversation"
    assert conversations.may_stop(chat, run, "reader")


def test_current_grant_for_notifications():
    from deerflow.access import synths

    grant = SimpleNamespace(user_id="reader")
    assert synths.granted_to(grant, "reader")
    assert not synths.granted_to(grant, "owner")


def test_archive_and_channel_filters():
    from deerflow.access import conversations
    from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow

    assert conversations.history_of({"scope": "a"}, "a")
    assert not conversations.history_of({}, "a")
    assert not conversations.history_of({"scope": "b"}, "a")
    assert not conversations.request_for({"requester_id": "b"}, "a")
    assert conversations.request_for({"requester_id": "a"}, "a")
    predicate = conversations.participant(AgentConversationParticipantRow, "a")
    assert "left_at IS NULL" in str(predicate)
    assert "a" in predicate.compile().params.values()

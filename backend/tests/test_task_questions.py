"""Task actions on facts already read by the caller."""

from types import SimpleNamespace

import pytest

from deerflow.access import schedules, tasks


def test_personal_schedule_and_launch_owner():
    assert schedules.record_of({"user_id": "a"}, "a")
    assert not schedules.record_of({}, "a")
    assert not schedules.record_of({"user_id": "b"}, "a")
    task = SimpleNamespace(user_id="a")
    assert schedules.may_launch(task, "a", "a", "manual", "a")
    assert schedules.may_launch(task, "a", "a", "scheduled", None)
    assert not schedules.may_launch(task, "a", "a", "manual", "b")
    assert not schedules.may_launch(task, "a", "b", "scheduled", None)
    assert not schedules.may_launch(task, "b", "b", "scheduled", None)


def test_replaying_a_saved_schedule_result():
    act = SimpleNamespace(actor_id="a", action="start", request={}, task_id="one")
    assert schedules.may_replay(act, "a", "start", {}, None)
    assert schedules.may_replay(act, "a", "start", {}, "one")
    assert not schedules.may_replay(act, "b", "start", {}, "one")
    assert not schedules.may_replay(act, "a", "start", {}, "two")
    assert not schedules.may_replay(act, "a", "pause", {}, "one")
    assert not schedules.may_replay(act, "a", "start", {"other": True}, "one")


def test_attempt_receipt_and_stop_without_holding_the_task():
    attempt = SimpleNamespace(id="one", requester_id="a")
    assert tasks.just_started(attempt, "one", "a")
    assert not tasks.just_started(attempt, "two", "a")
    assert not tasks.just_started(attempt, "one", "b")
    assert not tasks.just_started(None, "one", "a")
    assert tasks.may_stop_without_holding("owner", attempt, "b", legacy=False)
    assert not tasks.may_stop_without_holding("shared", attempt, "a", legacy=False)
    assert tasks.may_stop_without_holding("shared", attempt, "a", legacy=True)
    assert not tasks.may_stop_without_holding("shared", attempt, "b", legacy=True)


@pytest.mark.parametrize("first,holder,reader", [(None, True, True), ("a", True, False), ("b", False, False)])
def test_adding_to_an_answer(first, holder, reader):
    assert tasks.may_answer_first("a", True, first) is holder
    assert tasks.may_answer_first("a", False, first) is reader


def test_a_reader_who_owns_the_synth_can_stop_but_cannot_review():
    assert tasks.may_stop("reads/owner", started=False)
    assert not tasks.may_start("reads/owner")
    assert tasks.waits_for_reader("reads/owner", "information")
    assert not tasks.waits_for_reader("reads/owner", "review")
    assert not tasks.is_told("reads/owner", "a", {"a"})
    assert tasks.is_told("owner", "a", {"a"})
    assert not tasks.is_told("owner", "a", {"b"})
    assert tasks.is_told("reads/owner", "a", {"a"}, include_previous=True)


def test_an_event_goes_only_to_the_recipient_and_skips_its_actor_by_default():
    event = SimpleNamespace(actor_kind="human", actor_id="a")
    assert not tasks.may_notify(event, "a", "a", include_actor=False)
    assert tasks.may_notify(event, "a", "a", include_actor=True)
    assert not tasks.may_notify(event, "b", "a", include_actor=True)
    assert tasks.may_notify(event, "b", "b", include_actor=False)


def test_a_notice_cannot_quote_another_persons_run():
    binding = SimpleNamespace(instance_id="s", requester_id="a")
    thread = SimpleNamespace(user_id="a")
    assert tasks.may_show_attempt_output(binding, thread, "s", "a")
    assert not tasks.may_show_attempt_output(binding, thread, "other", "a")
    thread.user_id = "b"
    assert not tasks.may_show_attempt_output(binding, thread, "s", "a")
    assert not tasks.may_show_attempt_output(binding, thread, "s", "b")

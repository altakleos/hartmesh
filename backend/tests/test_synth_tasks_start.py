"""A synth's task starts at its time because the Gateway sees to it: no test here makes the worker that does it."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from _storage_spaces_test_support import operation
from sqlalchemy import event
from support.real_gateway import installed, signed_in
from support.synth_gateway import Company, settings, stand_in

from deerflow.agent_instances import timed_tasks
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow


@pytest.fixture(params=["sqlite", "postgres"])
def company(request, tmp_path, monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    with installed(request.param, tmp_path, monkeypatch, settings(tmp_path, synth_max_run_seconds=300)) as config:
        desk = stand_in(monkeypatch, tmp_path / "disks")
        with signed_in() as browser:
            yield Company(browser, desk, config)


def give(company, **times):
    times = times or {"schedule_type": "cron", "schedule_spec": {"cron": "0 9 * * 1"}}
    body = {"operation_id": operation(), "instance_id": company.synth, "objective": "Look for unpaid invoices", "timezone": "UTC", **times}
    return company.browser.post("/api/synth-tasks", json=body)


def made(answer):
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def comes_due(company, task_id):
    company.write(ScheduledTaskRow, ScheduledTaskRow.id == task_id, next_run_at=datetime.now(UTC) - timedelta(seconds=1))


def times(company, task_id):
    return sorted(company.rows(ScheduledTaskRunRow, ScheduledTaskRunRow.task_id == task_id), key=lambda time: time.created_at)


def ended(company, task_id, count=1):
    return company.until(lambda: (found := times(company, task_id)) and len(found) == count and all(time.finished_at for time in found) and found)


def piece_of(company, time):
    (piece,) = company.rows(ScheduledTaskPieceRow, ScheduledTaskPieceRow.occurrence_id == time.id)
    return piece


def waiting(company):
    """What the owner finds in Attention."""
    answer = company.browser.get("/api/attention")
    assert answer.status_code == 200, answer.text
    return answer.json()["entries"]


def test_the_time_comes_and_the_work_is_done_in_the_owners_name(company):
    at = datetime.now(UTC) + timedelta(seconds=3)
    task_id = made(give(company, schedule_type="once", schedule_spec={"run_at": at.isoformat()}))
    assert times(company, task_id) == []

    (time,) = ended(company, task_id)
    assert (time.status, time.trigger, piece_of(company, time).outcome) == ("success", "scheduled", "result")
    (attempt,) = company.rows(AgentWorkAttemptRow)
    (run,) = company.rows(RunRow)
    assert (attempt.requester_id, attempt.run_id, attempt.status) == (company.person, run.run_id, "succeeded")
    assert (run.user_id, time.run_id) == (company.person, run.run_id)
    assert attempt.created_at.replace(tzinfo=UTC) >= at

    (work,) = company.rows(AgentWorkRow)
    assert (work.objective, work.outcome["statement"], work.review_state) == ("Look for unpaid invoices", "Three invoices are unpaid", "pending")
    (entry,) = waiting(company)
    assert (entry["task_id"], entry["request"]["work_id"], entry["request"]["purpose"]) == (task_id, work.id, "review")


def test_a_later_time_comes_after_a_restart_too(company):
    task_id = made(give(company))
    comes_due(company, task_id)
    ended(company, task_id)
    with company.restarted():
        comes_due(company, task_id)
        first, second = ended(company, task_id, 2)
        assert (first.status, second.status) == ("success", "success") and first.run_id != second.run_id
        assert company.desk.begun == 2
        (entry,) = waiting(company)
        assert (entry["kind"], entry["task"]["id"], entry["time_id"], entry["result"]) == ("result", task_id, second.id, "Three invoices are unpaid")


def test_work_cut_off_by_a_restart_gives_its_place_back(company):
    task_id = made(give(company))
    comes_due(company, task_id)
    with company.desk.closed():
        company.until(lambda: company.desk.begun == 1 and [time.status for time in times(company, task_id)] == ["running"])
        with company.restarted():
            (time,) = ended(company, task_id)
            assert (time.status, piece_of(company, time).outcome) == ("failed", "error")
            company.desk.open()
            comes_due(company, task_id)
            assert [time.status for time in ended(company, task_id, 2)][1] == "success"


def test_work_past_the_limit_of_the_configuration_is_ended(company):
    task_id = made(give(company))
    comes_due(company, task_id)
    with company.desk.closed():
        company.until(lambda: company.desk.begun == 1)
        company.write(AgentWorkAttemptRow, created_at=datetime.now(UTC) - timedelta(seconds=301))
        (time,) = ended(company, task_id)
    piece = piece_of(company, time)
    assert (time.status, piece.outcome, piece.limit_seconds) == ("failed", "time_limit", 300)


def test_with_the_scheduler_turned_off_nothing_starts_and_nothing_breaks(company):
    task_id = made(give(company))
    with company.restarted(("enabled: true\n  poll", "enabled: false\n  poll")):
        assert not company.scheduler.is_running
        comes_due(company, task_id)
        refused = give(company)
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "scheduler_not_running")
        assert company.browser.get(f"/api/synth-tasks/{task_id}").status_code == 200
        assert times(company, task_id) == [] and company.desk.begun == 0


@pytest.mark.parametrize("timed", [True, False], ids=["at a set time", "at once"])
def test_a_colleagues_answer_that_a_restart_left_lying_lets_the_work_go_on(company, monkeypatch, timed):
    from app.gateway import answer_starts

    company.synth, company.desk.asks = company.make_synth("shared"), True
    colleague_there = company.share_with_a_colleague()
    if timed:
        comes_due(company, made(give(company, schedule_type="cron", schedule_spec={"cron": "0 9 * * 1"}, open_to_everyone=True)))
    else:
        body = {"operation_id": operation(), "objective": "Look for unpaid invoices", "success_criteria": "", "open_to_everyone": True}
        made_now = company.browser.post(f"/api/agent-instances/{company.synth}/work/start", json=body)
        assert (made_now.status_code, made_now.json().get("refused")) == (201, None), made_now.text

    (question,) = company.until(lambda: company.rows(HumanInputRequestRow))
    company.until(lambda: all(attempt.settled_at for attempt in company.rows(AgentWorkAttemptRow)))
    company.desk.asks = False

    async def cut_off(*_args, **_options):
        return {}

    with monkeypatch.context() as process, colleague_there():
        process.setattr(answer_starts, "go_on", cut_off)
        said = {"operation_id": operation(), "expected_request_revision": question.request_revision, "expected_assignment_revision": question.assignment_revision, "text": "The second"}
        answered = company.browser.post(f"/api/human-input/{question.id}/responses", json=said)
    assert (answered.status_code, "started" in answered.json()) == (200, False), answered.text
    assert len(company.rows(AgentWorkAttemptRow)) == 1

    # The scheduler has no part in it.
    with company.restarted(("enabled: true\n  poll", "enabled: false\n  poll")):
        (work,) = company.until(lambda: [work for work in company.rows(AgentWorkRow) if work.outcome])
        assert work.outcome["statement"] == "Three invoices are unpaid"
        attempts = company.rows(AgentWorkAttemptRow)
        assert [attempt.requester_id for attempt in attempts] == [company.person] * 2
        assert len({attempt.run_id for attempt in attempts}) == company.desk.begun == 2


@contextmanager
def statements(company):
    said, engine = [], company.browser.app.state.scheduled_task_repo._sf.kw["bind"].sync_engine

    def hear(_connection, _cursor, statement, *_rest):
        said.append(statement)

    event.listen(engine, "before_cursor_execute", hear)
    try:
        yield said
    finally:
        event.remove(engine, "before_cursor_execute", hear)


def test_while_they_are_closed_the_scheduler_asks_nothing_more_and_leaves_them_alone(company, monkeypatch):
    task_id = made(give(company))
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    with company.restarted(("poll_interval_seconds: 1", "poll_interval_seconds: 300")):
        comes_due(company, task_id)
        with statements(company) as said:
            company.browser.portal.call(company.poll)
        assert said and not [statement for statement in said if "agent_work" in statement or "scheduled_task_pieces" in statement]
        assert times(company, task_id) == [] and company.desk.begun == 0

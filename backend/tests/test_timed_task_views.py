"""What a person reads of tasks at set times: their own, a synth's, and one with its earlier times."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import event, insert, select, update
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_worker import _no_room
from test_synth_worker import company as company
from test_synth_worker import open_tasks as open_tasks
from test_timed_piece_ends import QUESTION, RESULT
from test_timed_piece_ends import works as works
from test_timed_piece_skips import answer, resume, source, status_of
from test_timed_task_acts import STRANGER, TASKS, UNKNOWN, tomorrow
from test_timed_task_acts import act as act
from test_timed_task_acts import ask as ask
from test_timed_task_owners import give_to
from test_work_execution import execution as execution

from app.gateway import synth_worker
from app.telegram_bots.authority import AuthorityUnavailable, CeilingRefused
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import ResidentBusy
from deerflow.agent_instances.sharing import change_person
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.spaces.contract import Custody, MutationMode

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("open_tasks")]


@pytest.fixture
def read(ask):
    async def answered(path, *, by=ALICE, status=200):
        response = await ask("GET", path, by=by)
        assert response.status_code == status, response.text
        return response.json()

    return answered


def of(company):
    return f"/api/agent-instances/{company.instance.id}/tasks"


async def _new_process(company):
    company.runs = MemoryRunStore()
    company.start_gateway()


async def test_who_may_read_a_task(company, read):
    await company.give(details={"done_when": "One page", "open_to_everyone": True, "sources": [source(company.instance.home_id, "library/prices.txt")]})
    mine, seen = await read(f"{TASKS}/weekly"), await read(f"{TASKS}/weekly", by=BOB)
    assert (mine["objective"], mine["success_criteria"], mine["sources"][0]["path"], mine["given_by"]) == ("Write the weekly report", "One page", "library/prices.txt", "alice")
    assert (mine["synth"]["id"], mine["shared"], mine["status"], mine["state"], mine["piece"], mine["last"]) == (company.instance.id, True, "enabled", None, None, None)
    assert mine["acts"] == ["change", "withdraw", "pause", "run"] and seen == {**mine, "acts": [], "mine": None}
    assert (mine["open_to_everyone"], mine["giver_id"], mine["mine"]) == (True, "alice", "giver")
    assert [row["id"] for row in (await read(of(company), by=BOB))["tasks"]] == ["weekly"]

    unknown = await read(f"{TASKS}/{UNKNOWN}", status=404)
    await change_person(company.service.agents, actor=ALICE, instance_id=company.instance.id, user_id="bob", share=False)
    for path in (f"{TASKS}/weekly", f"{TASKS}/weekly/earlier", of(company)):
        for person in (STRANGER, BOB):
            assert await read(path, by=person, status=404) == unknown
    assert await read("/api/tasks/scheduled", by=BOB) == {"tasks": []}


async def test_a_reader_without_a_refused_file_is_told_its_name_nowhere(company, read):
    private = await company.service.agents.files.create(actor=ALICE, name="My files", custody=Custody.personal(ALICE), mode=MutationMode.NATIVE)
    await company.give(details={"open_to_everyone": True, "sources": [source(private.id, "salaries.txt")]})
    await company.poll()
    seen = [await read(path, by=BOB) for path in (f"{TASKS}/weekly", f"{TASKS}/weekly/earlier", of(company))]
    assert "salaries" not in json.dumps(seen)
    assert seen[0]["sources"] == [{"kind": "unavailable", "current_contents": "not_checked"}]
    assert seen[0]["last"]["detail"] == {"code": "source-not-shared"}


async def test_to_a_colleague_a_closed_task_is_one_that_does_not_exist(company, read):
    await company.give(details={"open_to_everyone": False})
    assert (await read(f"{TASKS}/weekly"))["open_to_everyone"] is False
    assert [row["id"] for row in (await read(of(company)))["tasks"]] == ["weekly"]
    unknown = await read(f"{TASKS}/{UNKNOWN}", status=404)
    for path in (f"{TASKS}/weekly", f"{TASKS}/weekly/earlier"):
        assert await read(path, by=BOB, status=404) == unknown
    assert (await read(of(company), by=BOB))["tasks"] == []


# ── How a task stands ─────────────────────────────────────────────────────


async def _works(company, works, act, monkeypatch):
    pass


async def _asks(company, works, act, monkeypatch):
    await works[0].report(**QUESTION)
    await works[0].end()


async def _is_answered(company, works, act, monkeypatch):
    await _asks(company, works, act, monkeypatch)
    await answer(works[0])


async def _is_answered_and_resumed(company, works, act, monkeypatch):
    await _is_answered(company, works, act, monkeypatch)
    await resume(works[0])


async def _fails_after_the_answer(company, works, act, monkeypatch):
    await _is_answered_and_resumed(company, works, act, monkeypatch)
    await works[1].end("error")


async def _is_changed_instead(company, works, act, monkeypatch):
    await _asks(company, works, act, monkeypatch)
    assert (await act("change", objective="Write it for last week")).status_code == 200


async def _has_a_result(company, works, act, monkeypatch):
    await works[0].report(**RESULT)
    await works[0].end()


async def _fails(company, works, act, monkeypatch):
    await works[0].end("error")


async def _says_nothing(company, works, act, monkeypatch):
    await works[0].end()


async def _is_stopped(company, works, act, monkeypatch):
    execution = await works[0].execution()
    await works[0].order("stop")
    await works[0].end("interrupted", execution=execution)


async def _fails_and_waits_again(company, works, act, monkeypatch):
    await works[0].end("error")
    await _new_process(company)
    _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 4)
    await company.poll()
    await company.come_due()
    await company.poll()


async def _asks_and_is_skipped(company, works, act, monkeypatch):
    await _asks(company, works, act, monkeypatch)
    await company.poll()
    await company.come_due()


STANDS = {
    _works: ("working", None),
    _asks: ("question", "alice"),
    _is_answered: ("answered", "alice"),
    _is_answered_and_resumed: ("working", None),
    _fails_after_the_answer: ("error", None),
    _is_changed_instead: ("changed", None),
    _has_a_result: ("result", None),
    _fails: ("error", None),
    _says_nothing: ("no_report", None),
    _is_stopped: ("stopped", None),
    _fails_and_waits_again: ("waiting", None),
    _asks_and_is_skipped: ("question", "alice"),
}


@pytest.mark.parametrize("so_far", STANDS)
async def test_a_task_says_how_its_newest_piece_stands_and_whom_it_waits_for(company, works, read, act, monkeypatch, so_far):
    await company.give()
    await company.poll()
    await so_far(company, works, act, monkeypatch)
    # Before anybody looked at the end, and after.
    for _ in range(2):
        for by in (ALICE, BOB):
            task = await read(f"{TASKS}/weekly", by=by)
            assert (task["state"], task["waits_for"]) == STANDS[so_far]
            assert task["piece"]["id"] == task["work_id"] == works[0].scope.work_id
        async with company.sf() as session, session.begin():
            held = await timed_tasks.holds_back(session, "weekly")
        task = await read(f"{TASKS}/weekly")
        assert ("run" in task["acts"]) is (held is None) and task["next_blocked"] == (held and held.reason)
        await company.poll()
    skipped = (await read(f"{TASKS}/weekly"))["last"]["skipped"]
    assert (skipped and (skipped["reason"], skipped["count"], skipped["work_id"])) == (("question", 1, works[0].scope.work_id) if so_far is _asks_and_is_skipped else None)


@pytest.mark.parametrize(("so_far", "blocked"), [(_asks, "question"), (_is_answered, None), (_works, None)], ids=["asks", "answered", "works"])
async def test_a_new_date_of_a_one_time_task_waits_only_for_an_answer(company, works, read, act, monkeypatch, so_far, blocked):
    await company.once()
    await company.poll()
    await so_far(company, works, act, monkeypatch)
    await company.poll()
    assert (await read(f"{TASKS}/once"))["next_blocked"] is None
    await company.write(ScheduledTaskRow, status="enabled", next_run_at=datetime.now(UTC) + timedelta(days=1))
    assert (await read(f"{TASKS}/once"))["next_blocked"] == blocked


async def test_an_owner_who_may_not_start_work_reads_that_no_time_will(company, read, act, monkeypatch):
    await company.give()

    async def require(owner_id, *needed):
        assert (owner_id, needed) == ("alice", ("agents:write", "runs:create"))
        raise refusal

    refusal = CeilingRefused()
    allowed = synth_worker.require
    monkeypatch.setattr(synth_worker, "require", require)
    await company.poll()
    task = await read(f"{TASKS}/weekly")
    assert (task["state"], task["last"]["detail"], task["next_blocked"]) == ("could_not_start", {"code": "ceiling"}, "ceiling")
    for path in (of(company), "/api/tasks/scheduled"):
        assert [row["next_blocked"] for row in (await read(path))["tasks"]] == ["ceiling"]
    refusal = AuthorityUnavailable()
    assert (await read(f"{TASKS}/weekly"))["next_blocked"] is None
    monkeypatch.setattr(synth_worker, "require", allowed)
    assert (await read(f"{TASKS}/weekly"))["next_blocked"] is None

    # What keeps it off comes first.
    refusal = CeilingRefused()
    monkeypatch.setattr(synth_worker, "require", require)
    await status_of(company, "suspended")
    assert (await read(f"{TASKS}/weekly"))["next_blocked"] == "synth_paused"
    assert (await act("pause")).status_code == 200
    assert (await read(f"{TASKS}/weekly"))["next_blocked"] is None


async def test_work_says_whether_a_time_or_a_person_started_it(company, works, read, act):
    async def by_schedule():
        return (await read(f"{TASKS}/weekly"))["piece"]["attempt"].get("by_schedule", False)

    await company.give()
    await company.poll()
    assert await by_schedule() is True
    await works[0].report(**QUESTION)
    await works[0].end()
    await answer(works[0])
    await resume(works[0])
    assert await by_schedule() is False
    await works[1].end("error")
    await company.poll()
    assert (await act("run")).status_code == 200
    await company.poll()
    assert len(works) == 3 and await by_schedule() is False


async def test_a_date_that_goes_on_with_answered_work_started_it(company, works, read, monkeypatch):
    await company.once()
    await company.poll()
    await _is_answered(company, works, None, monkeypatch)
    await company.poll()
    await company.write(ScheduledTaskRow, status="enabled", next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    await company.poll()
    assert len(works) == 2
    async with company.sf() as session, session.begin():
        attempt = await session.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.id == works[1].scope.attempt_id))
        # The runs of these tests are kept in memory, and this one has no number.
        attempt.run_id = "run-of-the-date"
        session.add(RunRow(run_id=attempt.run_id, thread_id=attempt.thread_id, metadata_json={"deerflow_origin": {"kind": "schedule"}}))
    assert (await read(f"{TASKS}/once"))["piece"]["attempt"]["by_schedule"] is True


async def test_a_result_of_a_one_time_task_waits_for_review(company, works, read):
    await company.once()
    await company.poll()
    await works[0].report(**RESULT)
    await works[0].end()
    task = await read(f"{TASKS}/once")
    assert (task["status"], task["state"], task["waits_for"], task["acts"]) == ("completed", "review", "alice", ["change", "withdraw", "run"])


async def test_what_never_started_says_why(company, read):
    await company.give(details={"sources": [source(company.instance.home_id, "library/gone.txt")]})
    await company.poll()
    task = await read(f"{TASKS}/weekly")
    assert (task["state"], task["last"]["detail"], task["piece"]) == ("could_not_start", {"code": "source-missing", "file": "gone.txt"}, None)
    await status_of(company, "suspended")
    await company.once()
    await company.poll()
    task = await read(f"{TASKS}/once")
    assert (task["state"], task["status"], task["synth"]["status"], "run" in task["acts"]) == ("synth_paused", "failed", "suspended", False)


async def test_off_and_withdrawn_say_by_whom(company, read, act):
    await company.give()
    await give_to(company, company.instance, "bob")
    off = await read(f"{TASKS}/weekly", by=BOB)
    assert (off["status"], off["off"]["reason"], off["off"]["previous_owner"], off["acts"]) == ("paused", "new_owner", "alice", ["change", "withdraw", "resume", "run"])
    assert (await act("withdraw", by=BOB)).status_code == 200
    gone = await read(f"{TASKS}/weekly", by=BOB)
    assert (gone["status"], gone["withdrawn"]["by"], gone["acts"], gone["given_by"]) == ("cancelled", "bob", [], "alice")


# ── The two lists ─────────────────────────────────────────────────────────


async def test_a_persons_list_has_both_kinds_and_says_who_does_each(company, read):
    private = await create(company.service.agents, name="Secretary", sharing="private")
    await company.give()
    await company.give("secret", instance=private)
    await company.give("mine", context_mode="fresh_thread_per_run")
    await company.give("bobs", user_id="bob", context_mode="fresh_thread_per_run")
    tasks = {task["id"]: task for task in (await read("/api/tasks/scheduled"))["tasks"]}
    assert set(tasks) == {"weekly", "secret", "mine"}
    assert [(tasks[key]["synth"] and tasks[key]["synth"]["name"], tasks[key]["shared"]) for key in ("weekly", "secret", "mine")] == [("Analyst", True), ("Secretary", False), (None, False)]
    released = await company.tasks.list_by_user("alice")
    assert tasks["mine"]["prompt"] == released[0]["prompt"] and tasks["mine"]["next_run_at"] == released[0]["next_run_at"]


async def test_a_synths_list_has_a_repeating_task_once_and_work_without_a_time(company, works, read):
    await company.give()
    for number in range(2):
        await company.poll()
        await works[number].report(**RESULT)
        await works[number].end()
        await _new_process(company)
        await company.come_due()
    listed = await read(of(company), by=BOB)
    assert [task["id"] for task in listed["tasks"]] == ["weekly"]
    assert [record["id"] for record in listed["work"]] == [company.other["id"]]
    finished = await read(of(company) + "?state=finished")
    assert (finished["work"], finished["total"]) == ([], 0)
    # The released list still has every piece.
    assert len((await read(f"/api/agent-instances/{company.instance.id}/work?state=finished"))["work"]) == 2


# ── Earlier times ─────────────────────────────────────────────────────────


async def many(company, tasks, times):
    """So many tasks, each with so many times that made a piece with a result."""
    start, brief = datetime.now(UTC) - timedelta(days=400), company.instance.definition_revision
    rows = {ScheduledTaskRunRow: [], AgentWorkRow: [], AgentWorkAttemptRow: [], ScheduledTaskPieceRow: []}
    for number in range(tasks):
        await company.give(f"task-{number}", next_run_at=datetime.now(UTC) + timedelta(days=1))
        for seq in range(1, times + 1):
            at, time_id, work_id, start_id = start + timedelta(days=seq), f"time-{number}-{seq:04}", operation(), operation()
            rows[ScheduledTaskRunRow].append({"id": time_id, "task_id": f"task-{number}", "thread_id": time_id, "scheduled_for": at, "trigger": "scheduled", "status": "success", "occurrence_seq": seq, "created_at": at})
            work = {"id": work_id, "instance_id": company.instance.id, "creator_id": "alice", "objective": "Write", "success_criteria": "", "definition_revision": brief, "assignment_revision": 1}
            work |= {"outcome_id": operation(), "outcome_assignment_revision": 1, "outcome": {"statement": f"Report {seq}"}}
            rows[AgentWorkRow].append(work | {"revision": 2, "status": "completed", "created_at": at, "priority": "normal", "review_required": False, "review_state": "reported"})
            rows[AgentWorkAttemptRow].append(
                {
                    "id": operation(),
                    "work_id": work_id,
                    "requester_id": "alice",
                    "activation_id": start_id,
                    "request": {},
                    "assignment_revision": 1,
                    "instance_generation": 1,
                    "definition_revision": brief,
                    "status": "succeeded",
                    "created_at": at,
                }
            )
            rows[ScheduledTaskPieceRow].append({"occurrence_id": time_id, "task_id": f"task-{number}", "work_id": work_id, "repeats": True, "due_at": at, "activation_id": start_id, "outcome": "result", "ended_at": at})
    async with company.sf() as session, session.begin():
        for table, values in rows.items():
            await session.execute(insert(table), values)
        await session.execute(update(ScheduledTaskRow).values(last_occurrence_seq=times))


async def test_earlier_times_come_in_pages_without_gaps(company, read, ask):
    await many(company, 1, 45)
    await company.come_due("task-0")
    path, seen, cursor = f"{TASKS}/task-0/earlier", [], None
    pages = 0
    while True:
        page = await read(path + (f"?cursor={quote(cursor)}" if cursor else ""), by=BOB)
        seen += [time["id"] for time in page["times"]]
        pages += 1
        if pages == 1:
            assert (page["times"][0]["state"], page["times"][0]["result"]) == ("result", "Report 44") and page["times"][0]["work_id"] is not None
            await company.poll()  # one more, while somebody reads
        cursor = page["next_cursor"]
        if cursor is None:
            break
        assert len(page["times"]) == 20
    # The newest piece stands on the page itself.
    assert seen == [f"time-0-{seq:04}" for seq in range(44, 0, -1)] and pages == 3
    first = await read(path)
    assert first["times"][0]["id"] == "time-0-0045"
    assert (await ask("GET", path + f"?cursor={quote(first['next_cursor'])}", by=BOB)).status_code == 422, "a place in one person's list is none in another's"
    assert (await ask("GET", path + "?cursor=x")).status_code == 422


async def test_one_time_is_found_by_its_id_however_old_it_is(company, read, ask):
    await many(company, 2, 130)
    oldest = await read(f"{TASKS}/task-0/earlier?time=time-0-0001", by=BOB)
    assert ([time["id"] for time in oldest["times"]], oldest["next_cursor"]) == (["time-0-0001"], None)
    assert (await read(f"{TASKS}/task-0/earlier?time=time-1-0001"))["times"] == [], "the time of another task"
    assert (await ask("GET", f"{TASKS}/task-0/earlier?time=")).status_code == 422


async def test_a_piece_names_its_task_and_its_time_once_that_is_an_earlier_one(company, works, read, ask):
    await company.give()
    await company.poll()
    path = f"/api/agent-instances/{company.instance.id}/work"
    first = (await read(f"{TASKS}/weekly"))["work_id"]
    assert (await read(f"{path}/{first}", by=BOB))["task"] == {"id": "weekly", "time": None}
    await works[0].report(**RESULT)
    await works[0].end()
    await company.poll()
    await company.come_due()
    await company.poll()
    (older,) = (await read(f"{TASKS}/weekly/earlier"))["times"]
    assert (await read(f"{path}/{first}", by=BOB))["task"] == {"id": "weekly", "time": older["id"]}
    assert (await read(f"{TASKS}/weekly"))["work_id"] != first
    alone = (await ask("POST", path, operation_id=operation(), objective="Count the shelves", success_criteria="Each once")).json()
    assert "task" not in await read(f"{path}/{alone['id']}")


async def test_ten_skips_are_one_earlier_time(company, works, read):
    await company.give()
    await company.poll()
    await works[0].report(**QUESTION)
    await works[0].end()
    await company.poll()
    asked_at = (await read(f"{TASKS}/weekly"))["last"]["at"]
    for _ in range(3):
        await company.come_due()
        await company.poll()
    (skip,) = (await read(f"{TASKS}/weekly/earlier"))["times"]
    assert skip["skipped"]["held_at"] == asked_at, "the day of the question"
    assert (skip["state"], skip["skipped"]["reason"], skip["skipped"]["count"], skip["work_id"]) == ("skipped", "question", 3, None)
    assert skip["skipped"]["first_at"] < skip["skipped"]["last_at"] == skip["at"]


async def test_the_lists_take_the_same_few_queries_for_many(company, read):
    async def queries(path):
        asked = []
        engine = company.sf.kw["bind"].sync_engine

        def count(_connection, _cursor, statement, *_rest):
            asked.append(statement)

        event.listen(engine, "before_cursor_execute", count)
        try:
            answered = await read(path)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(asked), answered

    await many(company, 1, 2)
    one = {path: (await queries(path))[0] for path in (of(company), "/api/tasks/scheduled", f"{TASKS}/task-0/earlier")}
    async with company.sf() as session, session.begin():
        for table in (ScheduledTaskPieceRow, ScheduledTaskRunRow):
            await session.execute(table.__table__.delete())
        await session.execute(ScheduledTaskRow.__table__.delete())
    company.tasks.max_active_tasks_per_user = 500
    await many(company, 200, 10)
    for path, few in one.items():
        count, answered = await queries(path)
        assert count <= few, path
        assert len(answered.get("tasks", answered.get("times"))) == (9 if "earlier" in path else 200)


async def test_a_task_that_never_ran_has_no_earlier_time(company, read):
    await tomorrow(company)
    assert await read(f"{TASKS}/once/earlier") == {"times": [], "next_cursor": None}


async def test_closed_nothing_of_it_can_be_read(company, read, monkeypatch):
    await company.give()
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    for path in (f"{TASKS}/weekly", f"{TASKS}/weekly/earlier", of(company), "/api/tasks/scheduled"):
        assert await read(path, status=404) == {"detail": "Not Found"}

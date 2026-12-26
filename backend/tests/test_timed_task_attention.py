"""What waits for a person: the questions of their synths, and what the tasks at set times came to."""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import pytest
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import event, insert, text
from test_agent_instances import instances as instances
from test_agent_work_records import work as work
from test_synth_worker import _no_room
from test_synth_worker import company as company
from test_synth_worker import open_tasks as open_tasks
from test_timed_piece_ends import LIMIT, QUESTION, RESULT, began, limited
from test_timed_piece_ends import works as works
from test_timed_piece_skips import answer, resume, source, status_of
from test_timed_task_acts import STRANGER, TASKS, UNKNOWN, said
from test_timed_task_acts import act as act
from test_timed_task_acts import ask as ask
from test_timed_task_owners import give_to
from test_timed_task_views import _new_process, many, of
from test_timed_task_views import read as read
from test_work_execution import execution as execution

from deerflow.agent_instances import timed_task_views, timed_tasks
from deerflow.agent_instances.contract import ResidentBusy
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("open_tasks")]
ATTENTION = "/api/attention"


@pytest.fixture
def waits(read):
    """What waits for a person now, each as its kind and state; the number and the list of tasks must agree."""

    async def waiting(*, by=ALICE):
        page = await read(ATTENTION, by=by)
        assert page["counts"]["pending"] == len(page["entries"])
        listed = {task["id"] for task in (await read("/api/tasks/scheduled", by=by))["tasks"] if task.get("new_result")}
        assert listed == {entry["task"]["id"] for entry in page["entries"] if entry["kind"] == "result"}
        return [(entry["kind"], entry.get("state")) for entry in page["entries"]]

    return waiting


@pytest.fixture
def opened(ask):
    async def told(key, task_id="weekly", *, by=ALICE):
        return await ask("POST", f"{TASKS}/{task_id}/opened", by=by, key=key)

    return told


async def reports(work, **changes):
    await work.report(**RESULT | changes)
    await work.end()


async def next_time(company):
    await _new_process(company)
    await company.come_due()
    await company.poll()


# ── One entry for a task ──────────────────────────────────────────────────


async def test_three_results_are_one_entry_for_the_owner_alone(company, works, read, waits):
    await company.give()
    await company.poll()
    assert await waits() == []
    for number in range(3):
        if number:
            await next_time(company)
        await reports(works[number], statement=f"Report {number}")
    page = await read(ATTENTION)
    (entry,) = page["entries"]
    assert (entry["kind"], entry["state"], entry["result"], entry["work_id"]) == ("result", "result", "Report 2", works[2].scope.work_id)
    assert (entry["task"], entry["synth"]) == ({"id": "weekly", "name": "weekly"}, {"id": company.instance.id, "name": "Analyst"})
    task = await read(f"{TASKS}/weekly")
    assert task["key"] == entry["key"] and page["counts"] == {"pending": 1, "answered": 0}
    for view in ("pending", "all"):
        assert await read(f"{ATTENTION}?view={view}", by=BOB) == {"entries": [], "counts": {"pending": 0, "answered": 0}, "next_cursor": None}
    await read(ATTENTION, by=STRANGER, status=404)
    # Each of the three stands in the list of everything, and one of them waits.
    everything = (await read(ATTENTION + "?view=all"))["entries"]
    assert [(entry["result"], entry["waits"]) for entry in everything] == [("Report 2", True), ("Report 1", False), ("Report 0", False)]


async def test_a_result_waits_while_the_next_time_works(company, works, waits):
    await company.give()
    await company.poll()
    await reports(works[0])
    await next_time(company)
    assert len(works) == 2 and await waits() == [("result", "result")]
    await works[1].report(**QUESTION)
    await works[1].end()
    assert await waits() == [("request", None)], "the question is the only one, also before a poll has seen it"


async def test_opening_it_ends_the_waiting_everywhere(company, works, read, waits, opened):
    await company.give()
    await company.poll()
    await reports(works[0])
    key = (await read(f"{TASKS}/weekly"))["key"]

    assert said(await opened(key, by=BOB))[0] == 403
    assert (await opened(key, by=STRANGER)).status_code == (await opened(key, UNKNOWN)).status_code == 404
    assert await waits() == [("result", "result")], "only its owner opens it"
    rows = [(await read(f"{TASKS}/weekly", by=by))["new_result"] for by in (ALICE, BOB)]
    assert rows == [True, False], "it is new to its owner alone"
    for _ in range(2):
        assert (await opened(key)).json() == {"id": "weekly", "waits": False}
        assert await waits() == []
    (entry,) = (await read(ATTENTION + "?view=all"))["entries"]
    assert (entry["key"], entry["waits"]) == (key, False)


async def test_opening_an_older_one_leaves_the_newer_waiting(company, works, read, waits, opened):
    await company.give()
    await company.poll()
    await reports(works[0])
    older = (await read(f"{TASKS}/weekly"))["key"]
    await next_time(company)
    await reports(works[1])
    newer = (await read(f"{TASKS}/weekly"))["key"]
    assert (await opened(older)).json() == {"id": "weekly", "waits": True}
    assert await waits() == [("result", "result")]
    assert (await opened(newer)).json() == {"id": "weekly", "waits": False}
    # Another device still shows the older page.
    assert (await opened(older)).json() == {"id": "weekly", "waits": False}
    assert await waits() == []


async def test_while_the_next_time_only_waits_the_piece_before_is_what_is_opened(company, works, read, waits, opened, monkeypatch):
    await company.give()
    await company.poll()
    await reports(works[0])
    await _new_process(company)
    _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 4)
    await company.poll()
    await company.come_due()
    await company.poll()
    task = await read(f"{TASKS}/weekly")
    assert (task["state"], task["piece"]["id"]) == ("waiting", works[0].scope.work_id)
    assert (await opened(task["key"])).json()["waits"] is False
    assert await waits() == []


async def a_file_is_gone(company):
    await company.write(ScheduledTaskDetailsRow, sources=[source(company.instance.home_id, "library/gone.txt")])


# What happens, before which of the four queries, and where it is read.
MOMENTS = [(then, point, "page") for then in ("the waiting time ends", "a later time ends", "a later time begins") for point in range(4)]
MOMENTS += [("the working time ends", 3, "page"), ("a later time begins", 1, "person"), ("a later time begins", 1, "synth")]


@pytest.mark.parametrize("then,point,where", MOMENTS)
async def test_a_task_is_shown_as_it_was_at_one_moment(company, works, read, waits, opened, monkeypatch, then, point, where):
    """Mixed, the page could name an end it does not show, which would count as seen."""
    if company.sf.kw["bind"].dialect.name == "sqlite":
        # As in the product: somebody who reads keeps nobody from writing.
        async with company.sf.kw["bind"].connect() as connection:
            await connection.exec_driver_sql("PRAGMA journal_mode=WAL")
    await company.give()
    if then == "the waiting time ends":
        _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 4)
        await company.poll()
    else:
        await company.poll()
        if then != "the working time ends":
            await reports(works[0])
            await company.poll()
            await _new_process(company)
        if then == "a later time ends":
            await a_file_is_gone(company)

    async def shown():
        if where != "page":
            (task,) = (await read("/api/tasks/scheduled" if where == "person" else of(company)))["tasks"]
            return task
        # The assignment on the page is read for itself.
        return {name: value for name, value in (await read(f"{TASKS}/weekly")).items() if name != "piece"}

    now, asked, happened = await shown(), [], []

    def before(query):
        async def asks(*args):
            # The poll asks some of them, too.
            if len(happened) != 1:
                asked.append(query)
            if len(asked) == point + 1 and not happened:
                happened.append("begun")
                if then == "the waiting time ends":
                    await company.write(ScheduledTaskPieceRow, outcome="could_not_start", ended_at=datetime.now(UTC))
                    await company.write(ScheduledTaskRunRow, status="failed")
                elif then == "the working time ends":
                    await reports(works[0])
                    await company.poll()
                else:
                    await company.come_due()
                    await company.poll()
                happened.append("over")
            return await query(*args)

        return asks

    with monkeypatch.context() as patch:
        for name in ("_came_last", "_newest", "_pieces"):
            patch.setattr(timed_task_views, name, before(getattr(timed_task_views, name)))
        crossed = await shown()
    later = await shown()
    comes_to = {"a later time begins": "working", "the working time ends": "result"}.get(then, "could_not_start")
    assert len(asked) == 4 and later["state"] == comes_to != now["state"]
    assert crossed in (now, later)
    if comes_to == "could_not_start" and crossed == now:
        if now["key"] is not None:
            await opened(now["key"])
        assert await waits() == [("unfinished", "could_not_start")]


@pytest.mark.parametrize("before", ["nothing", "an opened result"])
@pytest.mark.parametrize("then", ["skipped", "queued"])
async def test_the_page_names_what_waits_also_when_a_later_time_made_nothing(company, works, read, waits, opened, monkeypatch, before, then):
    await company.give()
    if before == "an opened result":
        await company.poll()
        await reports(works[0])
        await company.poll()
        await opened((await read(f"{TASKS}/weekly"))["key"])
        await company.come_due()
    await a_file_is_gone(company)
    await company.poll()
    if then == "skipped":
        await status_of(company, "suspended")
    else:
        await company.write(ScheduledTaskDetailsRow, sources=[])
        _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 4)
    await company.come_due()
    await company.poll()
    assert (await company.history())[-1][0].status == then

    (entry,) = (await read(ATTENTION))["entries"]
    task = await read(f"{TASKS}/weekly")
    assert (entry["state"], task["key"]) == ("could_not_start", entry["key"])
    assert (await opened(task["key"])).json()["waits"] is False
    assert await waits() == []


@pytest.mark.parametrize("ends", ["result", "question"])
async def test_a_piece_resumed_after_a_time_that_did_not_start_takes_its_place(company, works, read, waits, ends):
    await company.give()
    await company.poll()
    await works[0].end("error")
    await company.poll()
    await a_file_is_gone(company)
    await company.come_due()
    await company.poll()
    assert await waits() == [("unfinished", "could_not_start")]

    await resume(works[0])
    task = await read(f"{TASKS}/weekly")
    assert (task["state"], "run" in task["acts"]) == ("working", False)
    if ends == "result":
        await reports(works[1])
    else:
        await works[1].report(**QUESTION)
        await works[1].end()
    assert await waits() == ([("result", "result")] if ends == "result" else [("request", None)])
    task = await read(f"{TASKS}/weekly")
    assert (task["state"], task["waits_for"], "run" in task["acts"]) == (ends, None if ends == "result" else "alice", ends == "result")


# ── What makes an entry ───────────────────────────────────────────────────


async def _fails(company, works, act, monkeypatch):
    await works[0].end("error")


async def _takes_too_long(company, works, act, monkeypatch):
    execution = await works[0].execution()
    limited(company)
    await began(company, LIMIT + 60)
    await long_ago(company)
    await company.poll()
    await works[0].end("interrupted", execution=execution)


async def _says_nothing(company, works, act, monkeypatch):
    await works[0].end()


async def _is_stopped(company, works, act, monkeypatch):
    execution = await works[0].execution()
    await works[0].order("stop")
    await works[0].end("interrupted", execution=execution)


async def _asks(company, works, act, monkeypatch):
    await works[0].report(**QUESTION)
    await works[0].end()


async def _is_answered(company, works, act, monkeypatch):
    await _asks(company, works, act, monkeypatch)
    await answer(works[0])


async def _fails_and_is_resumed(company, works, act, monkeypatch):
    await works[0].end("error")
    await company.poll()
    await resume(works[0])


async def _fails_and_then_reports(company, works, act, monkeypatch):
    await _fails_and_is_resumed(company, works, act, monkeypatch)
    await reports(works[1])


async def _fails_and_is_changed(company, works, act, monkeypatch):
    await works[0].end("error")
    assert (await act("change", objective="Write it on one page")).status_code == 200


async def _reports_and_is_skipped(company, works, act, monkeypatch):
    await reports(works[0])
    await company.poll()
    await status_of(company, "suspended")
    await company.come_due()
    await company.poll()


async def _reports_and_waits_again_and_is_paused(company, works, act, monkeypatch):
    await reports(works[0])
    await _new_process(company)
    _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 4)
    await company.poll()
    await company.come_due()
    await company.poll()
    assert (await act("pause")).status_code == 200


async def _is_withdrawn(company, works, act, monkeypatch):
    await _asks(company, works, act, monkeypatch)
    assert (await act("withdraw")).status_code == 200


COMES_TO = {
    _fails: [("unfinished", "error")],
    _takes_too_long: [("unfinished", "time_limit")],
    _says_nothing: [("unfinished", "no_report")],
    _is_stopped: [],
    _asks: [("request", None)],
    _is_answered: [],
    _fails_and_is_resumed: [],
    _fails_and_then_reports: [("result", "result")],
    _fails_and_is_changed: [("unfinished", "error")],
    _reports_and_is_skipped: [("result", "result")],
    _reports_and_waits_again_and_is_paused: [("result", "result")],
    _is_withdrawn: [],
}


@pytest.mark.parametrize("so_far", COMES_TO)
async def test_what_a_time_came_to_waits_or_does_not(company, works, read, waits, act, monkeypatch, so_far):
    await company.give()
    await company.poll()
    await so_far(company, works, act, monkeypatch)
    await company.poll()
    assert await waits() == COMES_TO[so_far]
    entries = (await read(ATTENTION + "?view=all"))["entries"]
    assert [(entry["kind"], entry["state"]) for entry in entries if entry["kind"] != "request"] == [entry for entry in COMES_TO[so_far] if entry[0] != "request"]
    # The page names the limit that ended it, which may be another one by now.
    assert (await read(f"{TASKS}/weekly"))["last"]["limit_seconds"] == (LIMIT if so_far is _takes_too_long else None)


async def test_a_time_that_could_not_start_waits_until_it_is_opened(company, read, waits, opened):
    await company.give(details={"sources": [source(company.instance.home_id, "library/gone.txt")]})
    await company.poll()
    (entry,) = (await read(ATTENTION))["entries"]
    assert (entry["kind"], entry["state"], entry["detail"], entry["work_id"]) == ("unfinished", "could_not_start", {"code": "source-missing", "file": "gone.txt"}, None)
    assert (await opened((await read(f"{TASKS}/weekly"))["key"])).json()["waits"] is False
    assert await waits() == []


async def test_failing_again_after_resume_waits_again(company, works, read, waits, opened):
    await company.give()
    await company.poll()
    await works[0].end("error")
    await company.poll()
    await opened((await read(f"{TASKS}/weekly"))["key"])
    assert await waits() == []
    await resume(works[0])
    await works[1].end("error")
    assert await waits() == [("unfinished", "error")]


# ── A task for one time, and the assistant's ──────────────────────────────


async def test_a_reviewed_result_is_a_question_and_nothing_afterwards(company, works, read, waits):
    await company.once()
    await company.poll()
    await reports(works[0])
    (entry,) = (await read(ATTENTION))["entries"]
    assert (entry["kind"], entry["request"]["purpose"]) == ("request", "review") and "recipient_id" not in entry["request"]
    request = entry["request"]
    basis = {"id": request["id"], "revision": request["revision"], "request_revision": request["request_revision"], "response_ids": []}
    current = await works[0].now()
    seen = {"outcome_id": current["outcome_id"], "evidence_revision": current["outcome"]["evidence_revision"], "basis": "outcome_statement", "acknowledge_unchecked_sources": True}
    assert (await read(f"{TASKS}/once"))["ended_at"] is None
    await works[0].order("accept", **seen, request_basis=basis)
    done = await works[0].now()
    assert done["status"] == "completed" and await waits() == []
    # It was due before, and is over since now.
    assert datetime.fromisoformat((await read(f"{TASKS}/once"))["ended_at"]) == datetime.fromisoformat(done["review"]["accepted_at"])


async def test_a_time_that_was_resumed_ends_when_its_work_does(company, works, read):
    await company.once()
    await company.poll()
    await works[0].end("error")
    await company.poll()
    failed = (await read(f"{TASKS}/once"))["ended_at"]
    await company.write(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id, review_required=False)
    await resume(works[0])
    assert (await read(f"{TASKS}/once"))["ended_at"] is None
    await reports(works[1])
    task = await read(f"{TASKS}/once")
    assert task["state"] == "result" and task["last"]["at"] < failed < task["ended_at"]


async def test_a_result_that_nobody_reviews_waits_until_it_is_opened(company, works, read, waits, opened):
    await company.once()
    await company.poll()
    await company.write(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id, review_required=False)
    await reports(works[0])
    assert await waits() == [("result", "result")]
    await opened((await read(f"{TASKS}/once"))["key"], "once")
    assert await waits() == []


async def test_a_one_time_task_of_a_paused_synth_did_not_finish(company, waits):
    await status_of(company, "suspended")
    await company.once()
    await company.poll()
    assert await waits() == [("unfinished", "synth_paused")]


async def test_the_assistants_tasks_make_none(company, waits):
    await company.give("mine", context_mode="fresh_thread_per_run")
    await company.poll()
    assert company.chats == ["mine"] and await waits() == []


# ── Another owner ─────────────────────────────────────────────────────────


async def test_a_new_owner_gets_no_old_result(company, works, read, waits):
    await company.give()
    await company.poll()
    await reports(works[0])
    await company.poll()
    await give_to(company, company.instance, "bob")
    for person in (ALICE, BOB):
        assert await waits(by=person) == []
        assert (await read(ATTENTION + "?view=all", by=person))["entries"] == []


async def test_what_was_under_way_waits_for_nobody_but_can_be_found(company, works, read, waits):
    await company.give()
    await company.poll()
    execution = await works[0].execution()
    await works[0].report(**RESULT)
    await give_to(company, company.instance, "bob")
    await works[0].end(execution=execution)
    assert await waits(by=BOB) == await waits() == []
    (entry,) = (await read(ATTENTION + "?view=all", by=BOB))["entries"]
    assert (entry["kind"], entry["waits"]) == ("result", False)


@pytest.mark.parametrize("opens", [True, False])
async def test_a_new_owner_gets_the_open_question(company, works, waits, opens):
    """Whoever owned the synth before is asked like every colleague: only while the task is open."""
    company.opens = opens
    await company.give()
    await company.poll()
    await works[0].report(**QUESTION)
    await works[0].end()
    await company.poll()
    await give_to(company, company.instance, "bob")
    assert (await waits(by=BOB), await waits()) == ([("request", None)], [("request", None)] if opens else [])


async def test_a_question_names_the_task_it_belongs_to(company, works, read):
    await company.give()
    await company.poll()
    await works[0].report(**QUESTION)
    await works[0].end()
    await questions(company, [datetime.now(UTC) - timedelta(days=1)])
    for view in ("pending", "all"):
        entries = (await read(f"{ATTENTION}?view={view}"))["entries"]
        assert [entry["task_id"] for entry in entries] == ["weekly", None]


# ── Pages and counts over both ────────────────────────────────────────────


async def questions(company, moments):
    """An open question from each of these moments."""
    synth = company.instance
    works, requests = [], []
    for at in moments:
        work_id, basis_id = operation(), operation()
        blocker = {"id": basis_id, "revision": 1, "assignment_revision": 1, "kind": "information", "question": "Which?", "sources": [], "resolution": None}
        written = {"instance_id": synth.id, "creator_id": "alice", "assignment_revision": 1, "revision": 2, "created_at": at, "updated_at": at}
        works.append(
            written
            | {"id": work_id, "objective": "Look", "success_criteria": "", "definition_revision": synth.definition_revision, "status": "blocked", "blocker": blocker, "priority": "normal", "review_required": False, "review_state": "none"}
        )
        words = {"question": "Which?", "reason": "Unknown", "expected_response": "A name", "choices": [], "sources": [source(synth.home_id, f"library/{basis_id}.txt")]}
        requests.append(written | words | {"id": operation(), "source_kind": "work", "work_id": work_id, "basis_id": basis_id, "basis_revision": 1, "request_revision": 1, "purpose": "information", "state": "pending"})
    async with company.sf() as session, session.begin():
        await session.execute(insert(AgentWorkRow), works)
        await session.execute(insert(HumanInputRequestRow), requests)


async def long_ago(company):
    await company.write(ScheduledTaskDetailsRow, results_from=datetime(2020, 1, 1, tzinfo=UTC))


@pytest.mark.parametrize("view", ["pending", "all"])
async def test_pages_have_each_entry_once_while_new_ones_arrive(company, read, ask, view):
    company.tasks.max_active_tasks_per_user = 500
    await many(company, 60, 1)
    await long_ago(company)
    # Half of the questions are of the very moment of a result.
    moment = datetime.fromisoformat((await read(ATTENTION))["entries"][0]["at"])
    await questions(company, [moment] * 30 + [moment + timedelta(minutes=number) for number in range(1, 31)])

    before = {(entry["kind"], entry["key"]) for page in [await read(f"{ATTENTION}?view={view}&limit=100"), await read(f"{ATTENTION}?view={view}&limit=100")] for entry in page["entries"]}
    assert len(before) == 100
    seen, cursor, pages = [], None, 0
    while True:
        page = await read(f"{ATTENTION}?view={view}&limit=25" + (f"&cursor={quote(cursor)}" if cursor else ""))
        assert page["counts"] == {"pending": 120 + min(pages, 1), "answered": 0}
        seen += page["entries"]
        pages += 1
        if pages == 1:
            other = quote(page["next_cursor"])
            await questions(company, [datetime.now(UTC)])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert pages == 5 and len(seen) == len({(entry["kind"], entry["key"]) for entry in seen}) == 120
    assert [entry["at"] for entry in seen] == sorted((entry["at"] for entry in seen), reverse=True)
    assert {kind: sum(entry["kind"] == kind for entry in seen) for kind in ("request", "result")} == {"request": 60, "result": 60}

    another = "all" if view == "pending" else "pending"
    for path, person in ((f"?view={view}&cursor={other}", BOB), (f"?view={another}&cursor={other}", ALICE), ("?cursor=x", ALICE)):
        assert (await ask("GET", ATTENTION + path, by=person)).status_code == 422


async def test_an_answered_question_has_its_own_list(company, works, read):
    await company.give()
    await company.poll()
    await works[0].report(**QUESTION)
    await works[0].end()
    await answer(works[0])
    page = await read(ATTENTION + "?view=answered")
    assert ([entry["kind"] for entry in page["entries"]], page["counts"]) == (["request"], {"pending": 0, "answered": 1})


async def test_what_is_not_an_entry_does_not_end_a_page_early(company, works, read):
    """Assignments that rest without an entry stand between those that make one."""
    await many(company, 1, 130)
    await long_ago(company)
    async with company.sf() as session, session.begin():
        rows = list(await session.scalars(AgentWorkRow.__table__.select().with_only_columns(AgentWorkRow.id).where(AgentWorkRow.id != company.other["id"]).order_by(AgentWorkRow.created_at.desc())))
    await company.write(AgentWorkRow, AgentWorkRow.id.in_(rows[1:125]), review_required=True, review_state="accepted", review={"note": ""})
    page = await read(ATTENTION + "?view=all&limit=3")
    rest = await read(f"{ATTENTION}?view=all&limit=3&cursor={quote(page['next_cursor'])}")
    assert (len(page["entries"]), len(rest["entries"]), rest["next_cursor"]) == (3, 3, None)


async def test_it_takes_the_same_few_queries_for_many_tasks(company, read):
    async def queries(path):
        asked = []
        engine = company.sf.kw["bind"].sync_engine

        def count(_connection, _cursor, statement, *_rest):
            asked.append(statement)

        event.listen(engine, "before_cursor_execute", count)
        try:
            page = await read(path)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        return len(asked), page

    company.tasks.max_active_tasks_per_user = 500
    now = datetime.now(UTC)
    await many(company, 200, 10)
    await long_ago(company)
    await questions(company, [now])
    few = {}
    for asked, expected in ((0, 201), (60, 261)):
        if asked:
            await questions(company, [now + timedelta(seconds=number) for number in range(asked)])
        for view in ("pending", "all"):
            count, page = await queries(f"{ATTENTION}?view={view}&limit=100")
            assert (len(page["entries"]), page["counts"]["pending"]) == (100, expected)
            assert sum(entry["kind"] == "request" for entry in page["entries"]) == 1 + asked
            assert count == few.setdefault(view, count) <= 26, view


async def rows_read(company, read, path):
    """What the queries behind this answer cost: rows PostgreSQL went through, or steps SQLite took."""
    engine, asked = company.sf.kw["bind"], []

    def keep(_connection, _cursor, statement, parameters, *_rest):
        if "scheduled_task_pieces" in statement:
            asked.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", keep)
    try:
        page = await read(path)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", keep)

    def went_through(node):
        seen = node["Actual Rows"] + node.get("Rows Removed by Filter", 0) + node.get("Rows Removed by Join Filter", 0)
        return seen * node["Actual Loops"] + sum(went_through(under) for under in node.get("Plans", ()))

    cost = 0
    async with engine.connect() as connection:
        for statement, parameters in asked:
            if engine.dialect.name == "postgresql":
                plan = (await connection.exec_driver_sql("EXPLAIN (ANALYZE, FORMAT JSON) " + statement, parameters)).scalar_one()
                cost += went_through((json.loads(plan) if isinstance(plan, str) else plan)[0]["Plan"])
                continue
            steps = []
            sqlite = (await connection.get_raw_connection()).driver_connection
            await sqlite.set_progress_handler(lambda: steps.append(1) and 0, 100)
            await connection.exec_driver_sql(statement, parameters)
            await sqlite.set_progress_handler(None, 0)
            cost += len(steps)
    return page, cost


@pytest.mark.parametrize("statistics", ["", "ANALYZE scheduled_task_pieces, scheduled_task_runs", "ANALYZE"])
@pytest.mark.parametrize("view", ["pending", "all"])
async def test_a_long_history_costs_no_more_than_a_short_one(company, read, view, statistics):
    """PostgreSQL knows nothing of a table that was just made or upgraded, and at times only something of the big ones."""
    if company.sf.kw["bind"].dialect.name == "sqlite" and statistics:
        pytest.skip("SQLite plans without them")
    if company.sf.kw["bind"].dialect.name == "postgresql":
        async with company.sf() as session, session.begin():
            for table in ("scheduled_task_pieces", "scheduled_task_runs", "scheduled_tasks", "scheduled_task_details"):
                await session.execute(text(f"ALTER TABLE {table} SET (autovacuum_enabled = false)"))
    await many(company, 2, 1500)
    await long_ago(company)
    if company.sf.kw["bind"].dialect.name == "postgresql":
        async with company.sf() as session, session.begin():
            # The assignments are an old table, which the server knows.
            await session.execute(text("ANALYZE agent_work, agent_work_attempts"))
            if statistics:
                await session.execute(text(statistics))
    page, cost = await rows_read(company, read, f"{ATTENTION}?view={view}&limit=5")
    assert ([entry["result"] for entry in page["entries"]][:2], page["counts"]["pending"]) == (["Report 1500"] * 2, 2)
    assert cost < {"pending": 60, "all": 2500}[view]


async def test_closed_neither_address_exists(company, read, opened, monkeypatch):
    await company.give()
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    assert await read(ATTENTION, status=404) == {"detail": "Not Found"}
    assert (await opened("x")).json() == {"detail": "Not Found"}

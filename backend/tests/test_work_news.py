"""What an assignment without a set time came to waits for whoever has it in hand until they opened it.

Bob gives the synth of Alice something. Casey can use the synth, too.
"""

from datetime import UTC, datetime, timedelta
from importlib import import_module
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import delete, event, insert, select
from test_agent_instances import create
from test_agent_instances import instances as instances
from test_agent_work_records import submit_fixture
from test_agent_work_records import work as work
from test_others_tasks import MAY_STOP, Owner
from test_synth_worker import company as company
from test_task_in_hand import CASEY, Task, turn_off
from test_task_in_hand import task as task
from test_task_switch import given as given
from test_task_switch import turn as turn
from test_timed_task_acts import ask as ask
from test_timed_task_acts import said
from test_timed_task_attention import questions
from test_timed_task_owners import give_to
from test_work_execution import execution as execution

from deerflow.agent_instances import task_access, timed_tasks, work_news
from deerflow.agent_instances.ownership import accounts_turned_off, accounts_turned_on
from deerflow.agent_instances.sharing import change_person
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.runtime.runs.manager import GATEWAY_STOP_REASON

pytestmark = pytest.mark.asyncio
OPENING = import_module("deerflow.persistence.migrations.versions.0097_results_count_from_now")
PEOPLE = (BOB, ALICE, CASEY)


class News(Owner):
    """What each person finds of Bob's task."""

    @property
    def record(self):
        return f"/api/agent-instances/{self.company.instance.id}/work/{self.task.id}"

    def of(self, work_id):
        return News(Task(self.company, work_id), self.ask)

    async def page(self, person, view="pending"):
        answered = await self.ask("GET", f"/api/attention?view={view}", by=person)
        assert answered.status_code == 200, answered.text
        return answered.json()

    async def entries(self, person, view="pending"):
        """The entries of this task for this person. The number counts them, and the task names the same key while it waits."""
        page = await self.page(person, view)
        found = [entry for entry in page["entries"] if entry["kind"] != "request" and entry["work_id"] == self.task.id]
        assert page["counts"]["pending"] == len((await self.page(person))["entries"])
        record = await self.ask("GET", self.record, by=person)
        if record.status_code == 200:
            waits = [entry["key"] for entry in found if entry["waits"]]
            assert [record.json()["news_key"]] == (waits or [None])
            listed = (await self.ask("GET", self.record.rsplit("/", 1)[0], by=person)).json()
            assert [one["news_key"] for one in listed["work"] if one["id"] == self.task.id] == (waits or [None])
        else:
            assert not found
        return found

    async def waits(self, person):
        return [(entry["kind"], entry["state"]) for entry in await self.entries(person)]

    async def told(self):
        return [await self.waits(person) for person in PEOPLE]

    async def opens(self, key, *, by=BOB):
        return await self.ask("POST", self.record + "/opened", by=by, key=key)

    async def ended(self, status="failed", **values):
        return await self.work(status, settled_at=datetime.now(UTC), **values)

    async def reports(self):
        """A result that nobody has to look at."""
        outcome_id = await submit_fixture(self.company.sf, {"id": self.task.id, "sources": []})
        await self.company.write(AgentWorkRow, AgentWorkRow.id == self.task.id, review_required=False, review_state="reported", status="completed")
        await self.company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.work_id == self.task.id, settled_at=datetime.now(UTC))
        return outcome_id


@pytest_asyncio.fixture
async def news(task, ask, monkeypatch):
    monkeypatch.setattr("app.gateway.deps.get_config", lambda: SimpleNamespace(sandbox=SimpleNamespace(replicas=3)))
    return News(task, ask)


FAILED = [("unfinished", "error")]


# ── Whom it waits for ─────────────────────────────────────────────────────


@pytest.mark.parametrize("opened", [False, True], ids=["closed", "open"])
async def test_a_result_waits_for_the_giver_alone(news, turn, opened):
    await turn(news.task.id, opened)
    outcome_id, synth = await news.reports(), news.company.instance
    (entry,) = await news.entries(BOB)
    assert datetime.now(UTC) - datetime.fromisoformat(entry.pop("at")).replace(tzinfo=UTC) < timedelta(minutes=2)
    assert entry == {
        "kind": "result",
        "key": outcome_id,
        "task": {"id": None, "name": "Compare"},
        "synth": {"id": synth.id, "name": synth.name},
        "time_id": None,
        "work_id": news.task.id,
        "state": "result",
        "detail": None,
        "result": "Documentation checked",
        "waits": True,
    }
    assert (await news.waits(ALICE), await news.waits(CASEY)) == ([], [])


async def turn_on(company):
    async with company.sf() as session, session.begin():
        await session.execute(delete(DisabledIdentityRow))


async def owner_off_and_on(company, owner):
    """The synth has nobody for a while and then the same owner again."""
    for change, how in ((accounts_turned_off, {"identity": (LOCAL_ACCOUNT_ISSUER, owner)}), (accounts_turned_on, {})):
        async with company.sf() as session, session.begin():
            await change(session, [owner], now=datetime.now(UTC), **how)


async def test_what_nobody_opened_goes_to_the_owner_with_the_task_and_is_settled_once_they_open_it(news):
    attempt = await news.ended()
    assert await news.told() == [FAILED, [], []]
    await turn_off(news.company, "bob")
    assert await news.waits(ALICE) == FAILED
    assert (await news.opens(attempt.id, by=ALICE)).json() == {"id": news.task.id, "waits": False}
    assert await news.waits(ALICE) == []
    await turn_on(news.company)
    assert await news.told() == [[], [], []]


async def test_what_the_giver_opened_is_news_to_nobody_after_them(news):
    await news.opens((await news.ended()).id)
    await turn_off(news.company, "bob")
    assert await news.waits(ALICE) == []
    (kept,) = await news.entries(ALICE, "all")
    assert kept["waits"] is False
    await news.ended()
    assert await news.waits(ALICE) == FAILED
    await turn_on(news.company)
    assert await news.told() == [FAILED, [], []]


async def test_an_owner_who_was_off_finds_what_waited_for_them_and_nothing_from_before_their_time(news):
    company = news.company
    await turn_off(company, "bob")
    await news.ended()
    await give_to(company, company.instance, "casey")
    await owner_off_and_on(company, "casey")
    assert await news.waits(CASEY) == []
    attempt = await news.ended()
    await owner_off_and_on(company, "casey")
    assert await news.waits(CASEY) == FAILED
    await news.opens(attempt.id, by=CASEY)
    await owner_off_and_on(company, "casey")
    assert await news.waits(CASEY) == []


async def test_what_waits_for_a_giver_goes_on_waiting_when_the_synth_changes_hands(news):
    await news.ended()
    await give_to(news.company, news.company.instance, "casey")
    assert await news.told() == [FAILED, [], []]
    await turn_off(news.company, "bob")
    assert (await news.waits(ALICE), await news.waits(CASEY)) == ([], FAILED)


async def test_without_access_it_waits_for_nobody_until_it_is_given_back(news):
    await news.ended()
    for share, expected in ((False, []), (True, FAILED)):
        await change_person(news.company.service.agents, actor=ALICE, instance_id=news.company.instance.id, user_id="bob", share=share)
        assert await news.told() == [expected, [], []]


async def test_what_the_owner_before_had_is_not_new_to_the_next(news):
    await turn_off(news.company, "bob")
    await news.ended()
    assert await news.waits(ALICE) == FAILED
    await give_to(news.company, news.company.instance, "casey")
    assert (await news.waits(ALICE), await news.waits(CASEY)) == ([], [])
    await news.ended()
    assert await news.waits(CASEY) == FAILED
    await turn_on(news.company)
    assert await news.told() == [FAILED, [], []]


async def test_a_private_synths_owner_is_told_as_well(news, given, monkeypatch):
    synth = await create(news.company.service.agents, name="Private", sharing="private")
    monkeypatch.setattr(news.company, "instance", synth)
    own = news.of(await given(by=ALICE, instance=synth))
    await own.ended()
    assert await own.waits(ALICE) == FAILED


async def test_only_what_began_after_the_update_is_new(news):
    now = datetime.now(UTC)
    await news.company.write(AgentWorkRow, AgentWorkRow.id == news.task.id, news_from=now)
    attempt = await news.work("running", created_at=now - timedelta(minutes=5))
    await news.ends(attempt, "failed")
    assert await news.waits(BOB) == [] and await news.entries(BOB, "all") == []
    await news.ended(created_at=now + timedelta(seconds=1))
    assert await news.waits(BOB) == FAILED


async def _result(news):
    await news.reports()


async def _failure(news):
    await news.ended()


async def _stop(news):
    attempt = await news.work("running")
    await news.task.command(ALICE, "stop", attempt_id=attempt.id)
    await news.ends(attempt)


async def opens_tasks(news):
    """The update to the release that shows news."""
    async with news.company.sf() as session, session.begin():
        await (await session.connection()).run_sync(OPENING.count_from_now)


async def test_work_that_goes_on_across_the_update_is_news_when_it_ends(news):
    await news.ended()
    attempt = await news.work("running")
    await opens_tasks(news)
    assert await news.entries(BOB, "all") == []
    await news.ends(attempt, "failed")
    assert await news.waits(BOB) == FAILED


async def test_work_that_the_gateway_cut_as_it_stopped_for_the_update_is_news(news):
    await news.ended()
    attempt = await news.work("running", run_id="cut", thread_id="chat")
    (synth,) = await news.company.rows(AgentInstanceRow, AgentInstanceRow.id == news.company.instance.id)
    await news.company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.id == attempt.id, instance_generation=synth.generation)
    async with news.company.sf() as session, session.begin():
        session.add(RunRow(run_id="cut", thread_id="chat", status="interrupted", stop_reason=GATEWAY_STOP_REASON, created_at=attempt.created_at))
    await news.ends(attempt)
    await opens_tasks(news)
    assert await news.waits(BOB) == [("stopped", "stopped")]


@pytest.mark.parametrize("end", [_result, _failure, _stop], ids=lambda end: end.__name__[1:])
async def test_the_release_that_shows_news_begins_with_none(news, turn, end):
    """Whatever an assignment came to before, its next end is the first that waits."""
    await turn(news.task.id, True)
    await end(news)
    assert len(await news.waits(BOB)) == 1
    await opens_tasks(news)
    assert await news.told() == [[], [], []] and await news.entries(BOB, "all") == []
    reopened = dict(status="open", review_state="none", outcome_id=None, outcome_assignment_revision=None, outcome=None)
    await news.company.write(AgentWorkRow, AgentWorkRow.id == news.task.id, **reopened)
    await news.ended()
    assert await news.waits(BOB) == FAILED


# ── What makes an entry ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("status", "why", "expected"),
    [
        ("failed", None, "error"),
        ("failed", "start-failed", "error"),
        ("failed", "time-limit", "time_limit"),
        ("failed", "lifecycle", "paused"),
        ("succeeded", None, "no_report"),
        ("running", None, None),
        ("uncertain", None, None),
    ],
)
async def test_what_did_not_finish_says_why(news, status, why, expected):
    await news.ended(status, contained_reason=why)
    assert await news.waits(BOB) == ([("unfinished", expected)] if expected else [])


@pytest.mark.parametrize("person", PEOPLE[:2], ids=["giver", "owner"])
async def test_a_stop_is_told_when_somebody_else_pressed_it(news, turn, person):
    await turn(news.task.id, True)
    attempt = await news.work("running")
    await news.task.command(person, "stop", attempt_id=attempt.id)
    assert await news.waits(BOB) == []
    await news.ends(attempt)
    found = [(entry["kind"], entry["state"], entry["by"]) for entry in await news.entries(BOB)]
    assert found == ([] if person == BOB else [("stopped", "stopped", "alice")])
    assert (await news.waits(ALICE), await news.waits(CASEY)) == ([], [])


async def test_a_stop_of_a_task_the_owner_cannot_read_is_told_as_well(news):
    attempt = await news.work("running")
    key = (await super(News, news).told())["attempt"]
    assert (await news.stops(key, rights=MAY_STOP)).status_code == 200
    await news.ends(attempt)
    assert [(entry["kind"], entry["by"]) for entry in await news.entries(BOB)] == [("stopped", "alice")]


async def test_work_that_ended_without_anybody_stopping_it(news):
    """The synth was paused or got another brief while it worked; or nobody knows."""
    attempt = await news.ended("cancelled")
    (synth,) = await news.company.rows(AgentInstanceRow, AgentInstanceRow.id == news.company.instance.id)
    for generation, expected in ((synth.generation, ("stopped", "stopped", None)), (synth.generation + 1, ("unfinished", "paused", "nothing"))):
        await news.company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.id == attempt.id, instance_generation=generation)
        (entry,) = await news.entries(BOB)
        assert (entry["kind"], entry["state"], entry.get("by", "nothing")) == expected


async def test_a_review_an_accepted_result_and_a_withdrawn_task_make_none(news, given):
    assert await news.waits(BOB) == [], "it was never started"
    outcome_id = await submit_fixture(news.company.sf, {"id": news.task.id, "sources": []})
    await news.company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.work_id == news.task.id, settled_at=datetime.now(UTC))
    assert await news.waits(BOB) == []
    await news.task.command(BOB, "accept", outcome_id=outcome_id, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True)
    assert await news.waits(BOB) == []
    other = news.of(await given())
    await other.ended()
    assert await other.waits(BOB) == FAILED
    await other.task.command(BOB, "cancel")
    assert await other.waits(BOB) == []


async def test_a_question_stands_for_itself(news):
    await news.ended("succeeded")
    await news.task.asks()
    assert await news.waits(BOB) == []


# ── Opening it ────────────────────────────────────────────────────────────


async def test_opened_it_does_not_wait_until_the_next_end(news):
    first = await news.ended()
    for wrong in ("earlier", operation()):
        assert (await news.opens(wrong)).json() == {"id": news.task.id, "waits": True}
    assert await news.waits(BOB) == FAILED
    for _again in range(2):
        assert (await news.opens(first.id)).json() == {"id": news.task.id, "waits": False}
    assert await news.waits(BOB) == []
    (kept,) = await news.entries(BOB, "all")
    assert (kept["key"], kept["waits"]) == (first.id, False)
    second = await news.ended()
    assert await news.waits(BOB) == FAILED
    # A page that was open all the time does not take the later one for seen.
    assert (await news.opens(first.id)).json() == {"id": news.task.id, "waits": True}
    (entry,) = await news.entries(BOB)
    assert entry["key"] == second.id != first.id


async def test_who_opens_it(news, turn):
    attempt = await news.ended()
    before = await news.task.row()
    unknown = said(await news.of(operation()).opens(attempt.id, by=ALICE))
    assert unknown[0] == 404
    for person in (ALICE, CASEY):
        assert said(await news.opens(attempt.id, by=person)) == unknown
    await turn(news.task.id, True)
    for person in (ALICE, CASEY):
        assert said(await news.opens(attempt.id, by=person)) == (403, "not-giver")
    assert await news.waits(BOB) == FAILED
    await news.opens(attempt.id)
    after = await news.task.row()
    assert (after.revision, after.updated_at) == (before.revision, before.updated_at), "opening changes nothing of the task"


@pytest.mark.parametrize("where", ["page", "list"])
@pytest.mark.parametrize("again", [False, True], ids=["first", "again"])
async def test_an_end_that_comes_during_a_read_is_named_by_the_next_one(news, monkeypatch, where, again):
    """The read says what it saw. An end it names without showing it would count as seen."""
    before = await news.ended() if again else await news.work("running")
    standings, came = task_access.standings, []

    async def ends_first(*args):
        if not came:
            came.append(await news.ended() if again else before)
            await news.ends(came[0], "failed")
        return await standings(*args)

    monkeypatch.setattr(task_access, "standings", ends_first)
    path = news.record if where == "page" else news.record.rsplit("/", 1)[0]

    async def read():
        answered = await news.ask("GET", path, by=BOB)
        assert answered.status_code == 200, answered.text
        record = answered.json()
        (record,) = [record] if where == "page" else [one for one in record["work"] if one["id"] == news.task.id]
        return record["attempt"]["id"], record["attempt"]["status"], record["attempt"]["settled_at"] is None, record["news_key"]

    assert await read() == (before.id, *(("failed", False) if again else ("running", True)), None)
    assert await read() == (came[0].id, "failed", False, came[0].id)


async def test_what_ended_is_read_as_it_ended_also_by_who_had_read_it_before(news):
    attempt = await news.work("running")
    async with news.company.sf() as session:
        held = await session.get(AgentWorkAttemptRow, attempt.id)
        assert held.settled_at is None
        await news.ends(attempt, "failed")
        (one,) = await work_news.waiting(session, BOB.subject_id)
        assert (one.key, one.state, one.at is None) == (attempt.id, "error", False)


async def test_closed_nothing_of_it_exists(news, monkeypatch):
    attempt = await news.ended()
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    assert (await news.opens(attempt.id)).status_code == 404
    record = await news.ask("GET", news.record, by=BOB)
    assert record.status_code == 200 and "news_key" not in record.json()


# ── The page ──────────────────────────────────────────────────────────────


async def test_a_question_says_whose_task_it_is(news, turn):
    await turn(news.task.id, True)
    await news.task.asks()
    found = []
    for person in PEOPLE:
        (entry,) = (await news.page(person))["entries"]
        found.append((entry["request"]["giver_id"], entry["request"]["mine"]))
    assert found == [("bob", "giver"), ("bob", None), ("bob", None)]
    await turn_off(news.company, "bob")
    (entry,) = (await news.page(ALICE))["entries"]
    assert (entry["request"]["giver_id"], entry["request"]["mine"]) == ("bob", "account-off")


async def as_many(company, work_id, count):
    """The same assignment again and again, with all that belongs to it."""
    async with company.sf() as session, session.begin():
        found = {}
        for table, key in ((AgentWorkRow, AgentWorkRow.id), (AgentWorkAttemptRow, AgentWorkAttemptRow.work_id), (AgentWorkEventRow, AgentWorkEventRow.work_id)):
            found[table] = [dict(row._mapping) for row in await session.execute(select(table.__table__).where(key == work_id))]
        copies = {table: [] for table in found}
        for _number in range(count):
            new = {row["id"]: operation() for rows in found.values() for row in rows}
            for table, rows in found.items():
                for row in rows:
                    changed = {name: new.get(row[name], row[name]) for name in ("id", "work_id", "opened_key") if name in row}
                    copies[table].append(row | changed | ({"operation_id": operation()} if "operation_id" in row else {}))
        for table, rows in copies.items():
            if rows:
                await session.execute(insert(table.__table__), rows)


async def _accepted(news):
    outcome_id = await submit_fixture(news.company.sf, {"id": news.task.id, "sources": []})
    await news.company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.work_id == news.task.id, settled_at=datetime.now(UTC))
    await news.task.command(BOB, "accept", outcome_id=outcome_id, evidence_revision=1, basis="outcome_statement", acknowledge_unchecked_sources=True)


async def _stopped(news):
    attempt = await news.work("running")
    await news.task.command(BOB, "stop", attempt_id=attempt.id)
    await news.ends(attempt)


async def _opened_result(news):
    await news.opens(await news.reports())


async def _opened_failure(news):
    await news.opens((await news.ended()).id)


@pytest.mark.parametrize("past", [_accepted, _stopped, _opened_result, _opened_failure, None], ids=lambda past: past.__name__[1:] if past else "waiting")
async def test_the_past_costs_no_query_and_no_long_list_of_ids(news, past):
    engine, asked = news.company.sf.kw["bind"].sync_engine, []

    def keep(_connection, _cursor, _statement, parameters, *_rest):
        asked.append(len(parameters))

    async def queries(view):
        asked.clear()
        event.listen(engine, "before_cursor_execute", keep)
        try:
            page = await news.page(BOB, view)
        finally:
            event.remove(engine, "before_cursor_execute", keep)
        return page["counts"]["pending"], len(asked), max(asked)

    await (past(news) if past else news.ended())
    await as_many(news.company, news.task.id, 2)
    few = {view: (await queries(view))[:2] for view in ("pending", "all")}
    await as_many(news.company, news.task.id, 2997)
    for view in ("pending", "all"):
        waiting, took, longest = await queries(view)
        assert longest <= 1100, view
        if past:
            assert (waiting, took) == few[view] == (0, few[view][1]), view
        else:
            assert waiting == 3000


async def test_pages_have_each_once_between_the_questions_and_many_take_no_more_queries_than_one(news, given):
    company, now = news.company, datetime.now(UTC)
    engine, asked = company.sf.kw["bind"].sync_engine, []

    def count(_connection, _cursor, statement, *_rest):
        asked.append(statement)

    async def page(path):
        asked.clear()
        event.listen(engine, "before_cursor_execute", count)
        try:
            answered = await news.ask("GET", path, by=ALICE)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert answered.status_code == 200, answered.text
        return answered.json(), len(asked)

    async def one(minutes):
        made = news.of(await given(by=ALICE))
        attempt = await made.ended("cancelled" if minutes % 2 else "failed")
        await company.write(AgentWorkAttemptRow, AgentWorkAttemptRow.id == attempt.id, settled_at=now + timedelta(minutes=minutes))
        return attempt.id

    expected = [await one(1), await one(2)]
    await questions(company, [now + timedelta(minutes=1, seconds=30)])
    few = {view: (await page(f"/api/attention?view={view}"))[1] for view in ("pending", "all")}
    expected += [await one(number) for number in range(3, 9)]
    for view in ("pending", "all"):
        whole, took = await page(f"/api/attention?view={view}")
        assert took == few[view] <= 30
        assert whole["counts"]["pending"] == len(whole["entries"]) == 9
        assert [entry["key"] for entry in whole["entries"] if entry["kind"] != "request"] == expected[::-1]
        seen, cursor = [], ""
        while cursor is not None:
            shown, _took = await page(f"/api/attention?view={view}&limit=2{cursor and '&cursor=' + cursor.replace('+', '%2B')}")
            seen += [entry["key"] for entry in shown["entries"]]
            cursor = shown["next_cursor"]
        assert seen == [entry["key"] for entry in whole["entries"]]

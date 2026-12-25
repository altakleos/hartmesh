"""What an assignment without a set time came to waits for whoever has it in hand until they opened it.

Bob gives the synth of Alice something. Casey can use the synth, too.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from sqlalchemy import delete, event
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

from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.sharing import change_person
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.user.access import DisabledIdentityRow

pytestmark = pytest.mark.asyncio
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


async def test_it_goes_to_the_owner_with_the_task_and_back(news):
    attempt = await news.ended()
    assert await news.told() == [FAILED, [], []]
    await turn_off(news.company, "bob")
    assert await news.waits(ALICE) == FAILED
    assert (await news.opens(attempt.id, by=ALICE)).json() == {"id": news.task.id, "waits": False}
    assert await news.waits(ALICE) == []
    async with news.company.sf() as session, session.begin():
        await session.execute(delete(DisabledIdentityRow))
    # What the owner opened for them is still new to the giver.
    assert await news.told() == [FAILED, [], []]


async def test_without_access_it_waits_for_nobody_until_it_is_given_back(news):
    await news.ended()
    for share, expected in ((False, []), (True, FAILED)):
        await change_person(news.company.service.agents, actor=ALICE, instance_id=news.company.instance.id, user_id="bob", share=share)
        assert await news.told() == [expected, [], []]


async def test_what_ended_before_a_hand_over_is_new_to_the_giver_and_not_to_the_next_owner(news):
    await turn_off(news.company, "bob")
    await news.ended()
    assert await news.waits(ALICE) == FAILED
    await give_to(news.company, news.company.instance, "casey")
    assert (await news.waits(ALICE), await news.waits(CASEY)) == ([], [])
    await news.ended()
    assert await news.waits(CASEY) == FAILED
    async with news.company.sf() as session, session.begin():
        await session.execute(delete(DisabledIdentityRow))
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

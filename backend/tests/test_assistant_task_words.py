"""The assistant's own tasks: when one is done, and a name that comes from its words."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.orm import undefer
from test_scheduled_task_details import CHAT, MONDAYS, OWNER, RUN, _gateway, _give
from test_scheduled_task_details import stores as stores

from app.gateway.routers import scheduled_tasks
from app.scheduler.workers import RunWorker
from deerflow.agent_instances import timed_tasks
from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskActRow, ScheduledTaskDetailsRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.spaces.model import SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow

pytestmark = pytest.mark.asyncio
TASKS = "/api/scheduled-tasks"
WORDS = "Compare the prices of tea. List each change."


@pytest_asyncio.fixture
async def page(stores, monkeypatch):
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    monkeypatch.setattr(scheduled_tasks, "is_scheduler_running", lambda _request: True)
    monkeypatch.setattr(scheduled_tasks, "get_config", lambda: SimpleNamespace(scheduler=SimpleNamespace(min_once_delay_seconds=60)))
    async with _gateway(stores) as client:
        yield SimpleNamespace(client=client, stores=stores)


def given(**changes):
    return {"prompt": WORDS, "schedule_type": "cron", "schedule_spec": MONDAYS, "timezone": "UTC", **changes}


async def make(page, **changes) -> dict:
    answer = await page.client.post(TASKS, json=given(**changes))
    assert answer.status_code == 200, answer.text
    return answer.json()


async def change(page, task_id, **changes) -> dict:
    answer = await page.client.patch(f"{TASKS}/{task_id}", json=changes)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def beside(stores) -> list[ScheduledTaskDetailsRow]:
    async with stores.sf() as session:
        return list(await session.scalars(select(ScheduledTaskDetailsRow)))


async def launched(stores, task_id) -> dict:
    """What the agent is started with."""
    launch = AsyncMock(return_value={"run_id": "run-1", "thread_id": "chat-1"})
    worker = RunWorker(task_repo=stores.tasks, task_run_repo=stores.times, launch_run=launch, unwinding=AsyncMock(return_value=frozenset()), own_stop_available=False)
    occurrence = {"id": "time-1", "thread_id": "chat-1", "trigger": "manual", "scheduled_for": None}
    await worker.start(await stores.tasks.get_internal(task_id), occurrence, now=datetime.now(UTC), claim=None)
    return launch.await_args.kwargs


async def test_a_task_without_a_typed_name_has_one_from_its_words(page):
    for nothing in ({}, {"title": ""}, {"title": " \n"}):
        made = await make(page, **nothing)
        assert (made["title"], made["own_name"], made["done_when"]) == ("Compare the prices of tea", False, None)
    typed = await make(page, title="Tea")
    assert (typed["title"], typed["own_name"]) == ("Tea", True)


async def test_the_name_follows_the_words_until_somebody_types_one(page):
    task_id = (await make(page))["id"]
    assert (await change(page, task_id, prompt="Send reminders. Be kind."))["title"] == "Send reminders"
    assert (await change(page, task_id, timezone="Europe/Berlin", schedule_spec=MONDAYS))["title"] == "Send reminders"
    # The same name sent back with the rest of a form is not one that was typed.
    assert (await change(page, task_id, title="Send reminders", prompt="Pay the rent. Today."))["title"] == "Pay the rent"
    named = await change(page, task_id, title="Rent")
    assert (named["title"], named["own_name"]) == ("Rent", True)
    assert (await change(page, task_id, prompt="Pay the rent and the power."))["title"] == "Rent"
    freed = await change(page, task_id, title="")
    assert (freed["title"], freed["own_name"]) == ("Pay the rent and the power", False)


async def test_a_task_made_before_keeps_its_name_and_gets_no_row_by_itself(page):
    await _give(page.stores.tasks, "old", context_mode=RUN, title="My report")
    read = (await page.client.get(f"{TASKS}/old")).json()
    assert (read["title"], read["own_name"], read["done_when"]) == ("My report", True, None)
    assert (await change(page, "old", prompt="Something else. Entirely."))["title"] == "My report"
    assert await beside(page.stores) == []
    assert (await change(page, "old", done_when="One page"))["title"] == "My report"
    assert (await change(page, "old", prompt="And again. Entirely."))["title"] == "My report"


async def test_when_it_is_done_is_kept_shown_and_taken_away(page):
    task = await make(page, done_when="  One page \n")
    assert task["done_when"] == "One page"
    (listed,) = (await page.client.get(TASKS)).json()
    assert (listed["done_when"], listed["own_name"]) == ("One page", False)
    # What is not sent stays.
    assert (await change(page, task["id"], prompt="Something else."))["done_when"] == "One page"
    assert (await change(page, task["id"], done_when="Two pages"))["done_when"] == "Two pages"
    for nothing in ("", "  ", None):
        await change(page, task["id"], done_when="Two pages")
        assert (await change(page, task["id"], done_when=nothing))["done_when"] is None


async def test_a_character_that_shows_nowhere_is_left_out_as_it_is_of_the_words(page):
    task = await make(page, prompt="Look\x00 around.", done_when="One\x00 page")
    assert (task["prompt"], task["done_when"]) == ("Look around.", "One page")
    assert (await change(page, task["id"], done_when="Two\x00 pages"))["done_when"] == "Two pages"


async def test_the_work_starts_with_it_set_off_from_the_words_and_without_a_goal(page):
    task = await make(page, done_when="One page", stop_condition="Nobody buys tea")
    started = await launched(page.stores, task["id"])
    assert started["prompt"].startswith(f"{WORDS}\n\nThe work is done when, in the user's words: One page\n\nStop rule")
    assert "scheduled_goal_objective" not in started["metadata"] and task["goal_objective"] is None
    assert (started["origin"]["instructions"], started["origin"]["done_when"]) == (WORDS, "One page")


async def test_a_goal_stays_what_it_was_beside_it(page):
    task = await make(page, title="Tea", goal_objective="A table", done_when="One page")
    changed = await change(page, task["id"], done_when="Two pages")
    assert (changed["goal_objective"], changed["done_when"]) == ("A table", "Two pages")
    assert (await launched(page.stores, task["id"]))["metadata"]["scheduled_goal_objective"] == "A table"


async def test_another_end_of_the_work_begins_a_new_count_of_missed_goals(page):
    task = await make(page, done_when="One page")

    async def boundary(value=None):
        async with page.stores.sf() as session, session.begin():
            row = await session.get(ScheduledTaskRow, task["id"])
            row.last_occurrence_seq = value or row.last_occurrence_seq
            return row.unmet_streak_after_seq

    await boundary(7)
    await change(page, task["id"], done_when="One page")
    assert await boundary() != 7
    await change(page, task["id"], done_when="Two pages")
    assert await boundary() == 7


async def test_a_task_without_it_starts_as_released(page):
    task = await make(page, title="Tea")
    started = await launched(page.stores, task["id"])
    assert started["prompt"] == WORDS and "done_when" not in started["origin"]
    assert await beside(page.stores) == []


@pytest.mark.parametrize("words", [{"prompt": "\u200b"}, {"prompt": ""}, {"prompt": "\u200b", "title": " "}])
async def test_words_that_show_nothing_need_a_name(page, words):
    assert (await page.client.post(TASKS, json=given(**words))).status_code == 422


async def test_the_download_has_when_it_is_done(page):
    async with page.stores.sf.kw["bind"].begin() as connection:
        for table in (AgentDefinitionRevisionRow, SpaceRow, AgentInstanceRow):
            await connection.run_sync(table.__table__.create)
    await make(page, done_when="One page")
    await make(page, title="Tea")
    rows = {row["title"]: row for row in await page.stores.tasks.list_by_user_with_synths(OWNER)}
    assert rows["Compare the prices of tea"]["done_when"] == "One page"
    assert all("synth" not in row for row in rows.values()) and "done_when" not in rows["Tea"]


async def in_chat(page, monkeypatch, *tasks):
    """The chat these tasks were made in, as its agent reaches them."""
    from app.gateway import scheduled_task_access as access

    monkeypatch.setattr(access._SchedulerCapability, "_require", AsyncMock())
    monkeypatch.setattr(access, "get_config", lambda: SimpleNamespace(scheduler=SimpleNamespace(min_once_delay_seconds=60)))
    async with page.stores.sf.kw["bind"].begin() as connection:
        await connection.run_sync(ThreadMetaRow.__table__.create, checkfirst=True)
    async with page.stores.sf() as session, session.begin():
        for task in tasks:
            (await session.get(ScheduledTaskRow, task["id"])).origin_thread_id = CHAT
    return access._SchedulerCapability(
        mode="interactive",
        _origin_thread_id=CHAT,
        _run_id="now",
        _owner_id=OWNER,
        _token_version=0,
        _auth_disabled_owner=False,
        _permission_ceiling=frozenset(),
        _assistant_id="lead_agent",
        _original_user_text="",
        _task_repo=page.stores.tasks,
        _task_run_repo=page.stores.times,
        _thread_store=SimpleNamespace(take_beginning=AsyncMock()),
        _service=None,
    )


async def test_a_chat_that_changes_the_words_changes_the_name(page, monkeypatch):
    task = await make(page)
    chat = await in_chat(page, monkeypatch, task)
    answer = await chat.manage(action="update", request={"task_id": task["id"], "prompt": "Send reminders. Be kind."})
    assert answer["task"]["title"] == "Send reminders", answer


async def test_closed_nothing_of_it_is_taken_or_shown(page, monkeypatch):
    kept = await make(page, done_when="One page")
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    for nothing in ({}, {"title": ""}):
        assert (await page.client.post(TASKS, json=given(**nothing))).status_code == 422
    # A released Gateway reads past what it does not know, of whatever kind.
    made = await make(page, title="Tea", done_when=7, operation_id=7)
    assert not {"done_when", "own_name"} & made.keys()
    assert not {"done_when", "own_name"} & (await change(page, made["id"], done_when="One page")).keys()
    assert (await page.client.patch(f"{TASKS}/{made['id']}", json={"title": ""})).status_code == 422
    assert not {"done_when", "own_name"} & (await page.client.get(TASKS)).json()[0].keys()
    assert [row.task_id for row in await beside(page.stores)] == [kept["id"]]
    assert (await launched(page.stores, kept["id"]))["prompt"] == WORDS


# ── One request makes one task ────────────────────────────────────────────


async def tasks_of(page) -> list[str]:
    return [task["id"] for task in (await page.client.get(TASKS)).json()]


async def test_a_request_sent_again_finds_the_task_it_made(page):
    same = {"operation_id": uuid4().hex, "done_when": "One page"}
    first = await make(page, **same)
    # What became of the task meanwhile is what the second answer shows.
    await change(page, first["id"], title="Tea")
    again = await make(page, **same)
    assert (again["id"], again["title"], again["done_when"]) == (first["id"], "Tea", "One page")
    assert await tasks_of(page) == [first["id"]]
    assert (await make(page, operation_id=uuid4().hex, done_when="One page"))["id"] != first["id"]


async def test_it_is_found_although_it_could_not_be_made_any_more(page, monkeypatch):
    when = {"schedule_type": "once", "schedule_spec": {"run_at": (datetime.now(UTC) + timedelta(days=2)).isoformat()}}
    same = {"operation_id": uuid4().hex, **when}
    first = await make(page, **same)
    page.stores.tasks.max_active_tasks_per_user = 1
    monkeypatch.setattr(scheduled_tasks, "is_scheduler_running", lambda _request: False)
    assert (await make(page, **same))["id"] == first["id"]


async def test_two_at_once_make_one_task(page, monkeypatch):
    """Both looked and found nothing before either wrote."""
    page.stores.tasks.max_active_tasks_per_user = 1
    looked, whole = asyncio.Barrier(2), scheduled_tasks.validate_scheduled_task_create

    async def together(*args, **kwargs):
        await looked.wait()
        return await whole(*args, **kwargs)

    monkeypatch.setattr(scheduled_tasks, "validate_scheduled_task_create", together)
    same = {"operation_id": uuid4().hex}
    first, second = await asyncio.gather(make(page, **same), make(page, **same))
    assert first["id"] == second["id"]
    assert await tasks_of(page) == [first["id"]]


@pytest.mark.parametrize("other", [{"prompt": "Pay the rent."}, {"done_when": "Two pages"}, {"title": "Tea"}, {"timezone": "Europe/Berlin"}])
async def test_the_same_request_with_other_content_is_refused(page, other):
    same = {"operation_id": uuid4().hex, "done_when": "One page"}
    first = await make(page, **same)
    refused = await page.client.post(TASKS, json=given(**{**same, **other}))
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "invalid_request")
    assert await tasks_of(page) == [first["id"]]


async def test_the_same_request_of_two_people_makes_two_tasks(page, monkeypatch):
    same = {"operation_id": uuid4().hex}
    first = await make(page, **same)
    monkeypatch.setattr(scheduled_tasks, "get_optional_user_from_request", AsyncMock(return_value=SimpleNamespace(id="somebody-else")))
    assert (await make(page, **same))["id"] != first["id"]


async def test_a_request_without_an_identity_makes_a_task_each_time(page):
    assert (await make(page))["id"] != (await make(page))["id"]
    async with page.stores.sf() as session:
        assert list(await session.scalars(select(ScheduledTaskActRow))) == []
    assert (await page.client.post(TASKS, json=given(operation_id="no"))).status_code == 422


async def test_a_chat_that_changes_the_words_is_shown_when_it_is_done(page, monkeypatch):
    task = await make(page, done_when="One page")
    plain = await make(page, title="Tea")
    chat = await in_chat(page, monkeypatch, task, plain)
    listed = {row["id"]: row for row in (await chat.manage(action="list", request={}))["tasks"]}
    assert listed[task["id"]]["done_when"] == "One page" and "done_when" not in listed[plain["id"]]
    answer = await chat.manage(action="update", request={"task_id": task["id"], "prompt": "Send reminders. Be kind."})
    assert answer["task"]["done_when"] == "One page", answer
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    assert all("done_when" not in row for row in (await chat.manage(action="list", request={}))["tasks"])


async def test_a_task_that_comes_once_keeps_both(page):
    when = {"schedule_type": "once", "schedule_spec": {"run_at": (datetime.now(UTC) + timedelta(days=2)).isoformat()}}
    task = await make(page, done_when="One page", **when)
    assert (task["title"], task["done_when"]) == ("Compare the prices of tea", "One page")


@pytest.mark.parametrize(
    "kind",
    [
        {},
        {"context_mode": "reuse_thread", "thread_id": CHAT},
        {"schedule_type": "interval", "schedule_spec": {"every_seconds": 7200}, "max_runs": 5, "end_at": datetime(2099, 1, 1, tzinfo=UTC)},
        {"schedule_type": "once", "schedule_spec": {"run_at": "2098-01-01T08:00:00+00:00"}, "next_run_at": datetime(2098, 1, 1, 8, tzinfo=UTC)},
        {"goal_objective": "A table", "stop_condition": "Nobody buys tea"},
    ],
    ids=["weekly", "in-a-chat", "interval-with-bounds", "once", "goal"],
)
async def test_other_words_leave_all_the_rest_of_an_older_task(page, kind):
    async def row() -> dict:
        async with page.stores.sf() as session:
            found = await session.get(ScheduledTaskRow, "old", options=[undefer(ScheduledTaskRow.instruction_sources)])
            return {column.key: getattr(found, column.key) for column in ScheduledTaskRow.__table__.columns}

    await _give(page.stores.tasks, "old", title="My report", **{"context_mode": RUN, **kind})
    before = await row()
    started = datetime.now(UTC)
    await change(page, "old", prompt="Something else.")
    finished = datetime.now(UTC)
    after = await row()
    # Other words begin a new count of missed goals, and a launch with them begins now.
    assert {key for key in before if before[key] != after[key]} == {"prompt", "prompt_changed_at", "instructions_edited_at", "updated_at", "unmet_streak_after_seq"}
    edited = after["instructions_edited_at"]
    assert started <= (edited if edited.tzinfo else edited.replace(tzinfo=UTC)) <= finished
    assert await beside(page.stores) == []

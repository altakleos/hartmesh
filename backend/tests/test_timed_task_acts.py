"""What a person does to a synth's task, as the routes take it.

Only the synth's owner does any of it. A colleague is told so; for everybody
else the task and an unknown one are the same.
"""

import asyncio
import json
import re
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from _storage_spaces_test_support import ALICE, BOB, operation
from test_agent_instances import instances as instances
from test_agent_instances import request_app
from test_agent_work_records import work as work
from test_synth_worker import CUTS, WEEKLY, Killed, _before, _no_room
from test_synth_worker import company as company
from test_synth_worker import open_tasks as open_tasks
from test_timed_piece_ends import QUESTION, RESULT, ended
from test_timed_piece_ends import works as works
from test_timed_piece_skips import answer, folder_of, question_of, resume, source, status_of
from test_timed_task_owners import give_to
from test_work_execution import execution as execution

from app.gateway.routers.agent_work import router as assignments
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.contract import ResidentBusy
from deerflow.agent_instances.sharing import change_person
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.config.scheduler_config import SchedulerConfig
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskActRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
from deerflow.persistence.scheduled_tasks.sql import hold_active_tasks
from deerflow.persistence.user.access import IdentityHoldRow
from deerflow.runtime.run_origin import make_origin
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.spaces.contract import PrincipalRef

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("open_tasks")]
STRANGER = PrincipalRef("human", "casey")
RIGHTS = ("agents:read", "agents:write", "runs:create", "threads:read")
UNKNOWN = "task-" + "0" * 32
TASKS = "/api/synth-tasks"


def ahead(**distance):
    return (datetime.now(UTC) + timedelta(**distance)).isoformat()


def when(moment):
    return {"schedule_type": "once", "schedule_spec": {"run_at": moment}}


@pytest_asyncio.fixture
async def ask(company, monkeypatch):
    """Sends a request as a person; what the acts need beside the company is here."""
    from app.gateway.routers import agent_instances, synth_tasks

    async with company.sf.kw["bind"].begin() as connection:
        for table in (ScheduledTaskActRow, IdentityHoldRow):
            await connection.run_sync(table.__table__.create, checkfirst=True)
    monkeypatch.setattr(agent_instances, "get_agents_api_config", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr(synth_tasks, "get_config", lambda: SimpleNamespace(scheduler=SchedulerConfig()))

    async def send(method, path, *, by=ALICE, rights=RIGHTS, running=True, **body):
        app = request_app(company.service.agents, actor=by, permissions=rights)
        app.include_router(assignments)
        app.include_router(synth_tasks.router)
        app.include_router(synth_tasks.lists)
        app.state.scheduled_task_repo = company.tasks
        app.state.scheduled_task_service = SimpleNamespace(is_running=running)
        app.state.run_manager = company.app.state.run_manager
        app.state.agent_conversations = company.app.state.agent_conversations

        @app.middleware("http")
        async def bind(request, call_next):
            request.state.run_origin = make_origin("schedule")  # what the company's runs are told apart by
            return await call_next(request)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            # Written here, because the client's own writer refuses what a foreign one may send.
            return await client.request(method, path, content=json.dumps(body) if body else None, headers={"content-type": "application/json"})

    return send


@pytest.fixture
def make(company, ask):
    async def made(**changes):
        body = {"operation_id": operation(), "instance_id": company.instance.id, "objective": "Write the weekly report", "schedule_type": "cron", "schedule_spec": WEEKLY, "timezone": "UTC"}
        return await ask("POST", TASKS, **body | changes)

    return made


@pytest.fixture
def act(company, ask):
    async def done(name, task_id="weekly", /, *, by=ALICE, **body):
        changes = name == "change"
        if changes and "revision" not in body:
            body["revision"] = (await company.details.get(task_id))["revision"]
        return await ask("PATCH" if changes else "POST", f"{TASKS}/{task_id}" + ("" if changes else f"/{name}"), by=by, **{"operation_id": operation(), **body})

    return done


def said(response):
    body = response.json()
    detail = body.get("detail")
    return response.status_code, body.get("reason") or (detail["code"] if isinstance(detail, dict) else detail)


# ── Making ────────────────────────────────────────────────────────────────


async def test_the_owner_gives_a_synth_a_task_and_it_runs_at_its_time(company, make):
    answered = await make(success_criteria="One page")
    assert answered.status_code == 201, answered.text
    task = answered.json()
    assert (task["instance_id"], task["revision"], task["status"]) == (company.instance.id, 1, "enabled")
    row, details = await company.task(task["id"]), await company.details.get(task["id"])
    assert (row.user_id, row.prompt, row.schedule_spec, row.thread_id) == ("alice", "Write the weekly report", WEEKLY, None)
    assert (details["done_when"], details["given_by"], details["review"], details["own_name"]) == ("One page", "alice", None, False)
    assert datetime.fromisoformat(task["next_run_at"]) == row.next_run_at.replace(tzinfo=UTC) > datetime.now(UTC)

    await company.come_due(task["id"])
    await company.poll()
    (piece,) = await company.made()
    assert (piece.objective, piece.success_criteria, piece.status) == ("Write the weekly report", "One page", "open")


async def test_a_task_has_the_name_a_person_typed_or_one_from_its_words(company, make):
    named = (await make(name="Report")).json()["id"]
    unnamed = (await make(objective="Look at\nthe  invoices " + "and write " * 40)).json()["id"]
    assert (await company.task(named)).title == "Report" and (await company.details.get(named))["own_name"] is True
    title = (await company.task(unnamed)).title
    assert title.startswith("Look at the invoices and write") and len(title) <= 64


@pytest.mark.parametrize(
    ("schedule_type", "schedule_spec"),
    [("interval", {"every_seconds": 86400 * 2}), ("cron", {"cron": "0 * * * *"}), ("cron", {"cron": "*/5 9 * * *"}), ("cron", {"cron": "0 9,17 * * *"}), ("cron", {"cron": "0 9 1 6 *"})],
)
async def test_a_synth_works_at_most_once_on_a_day(company, make, act, schedule_type, schedule_spec):
    assert said(await make(schedule_type=schedule_type, schedule_spec=schedule_spec)) == (422, "too-often")
    assert await company.rows(ScheduledTaskRow) == []
    await company.give()
    assert said(await act("change", schedule_type=schedule_type, schedule_spec=schedule_spec)) == (422, "too-often")


async def test_a_time_that_cannot_be_is_refused_as_for_the_assistant(make):
    assert said(await make(schedule_spec={"cron": "every monday"})) == (422, "invalid_schedule")
    assert said(await make(timezone="Mars/Base")) == (422, "invalid_timezone")
    assert said(await make(**when(ahead(days=-1)))) == (422, "once_in_past")
    assert said(await make(**when(ahead(seconds=1)))) == (422, "once_too_soon")


async def test_what_no_piece_could_take_is_refused_on_saving(company, make, act):
    home = company.instance.home_id
    for changes in ({"objective": "x" * 4097}, {"success_criteria": "x" * 4097}, {"sources": [source(home, f"library/{number}.txt") for number in range(17)]}, {"objective": " "}):
        assert (await make(**changes)).status_code == 422
    missing = {"sources": [source(home, "library/old/rates.txt")]}
    refused = await make(**missing)
    assert said(refused) == (409, "source-missing") and refused.json()["file"] == "rates.txt"
    assert said(await make(sources=[source(operation(), "x.txt")])) == (409, "source-not-shared")
    assert said(await make(responsibility="billing")) == (409, "responsibility-unknown")
    assert said(await make(**when(ahead(days=1)), review_required=False)) == (409, "review-required")
    assert await company.rows(ScheduledTaskRow) == []

    await company.give()
    assert said(await act("change", **missing)) == (409, "source-missing")
    assert said(await act("change", responsibility="billing")) == (409, "responsibility-unknown")
    assert (await company.details.get("weekly"))["revision"] == 1


FREE = ["objective", "success_criteria", "name"]


@pytest.mark.parametrize("field", FREE)
async def test_a_nul_in_what_a_person_writes_is_dropped(company, make, act, field):
    """As everywhere else. The act is kept without it too, so the same request again is the same act."""
    await company.give()
    same = {"operation_id": operation(), field: "Look\x00 here"}
    made = [await make(**same) for _ in range(2)]
    change = same | {"operation_id": operation(), "revision": 1}
    changed = [await act("change", **change) for _ in range(2)]
    assert [answered.status_code for answered in made + changed] == [201, 201, 200, 200], [answered.text for answered in made + changed]
    (new,) = {answered.json()["id"] for answered in made}
    assert {row.id for row in await company.rows(ScheduledTaskRow)} == {"weekly", new}
    for task_id, revision in ((new, 1), ("weekly", 2)):
        row, details = await company.task(task_id), await company.details.get(task_id)
        assert {"objective": row.prompt, "success_criteria": details["done_when"], "name": row.title}[field] == "Look here"
        assert details["revision"] == revision
    assert (await make(objective="\x00")).status_code == (await make(name="\x00")).status_code == 422


@pytest.mark.parametrize("field", FREE)
async def test_half_a_surrogate_is_refused_with_the_field_it_is_in(make, act, company, field):
    await company.give()
    for answered in (await make(**{field: "Look \ud800"}), await act("change", **{field: "Look \ud800"})):
        assert (answered.status_code, answered.json()["detail"]) == (422, f'The text in "{field}" holds a character that cannot be stored. Remove it and try again.')
    assert (await company.details.get("weekly"))["revision"] == 1


@pytest.mark.parametrize("bad", ["\x00", "\ud800"], ids=["nul", "half a surrogate"])
@pytest.mark.parametrize(
    "sent",
    [
        lambda bad: {"responsibility": f"look{bad}"},
        lambda bad: {"timezone": f"UTC{bad}"},
        lambda bad: {"schedule_spec": {"cron": f"0 9 * * {bad}"}},
        lambda bad: {"schedule_spec": WEEKLY | {bad: 1}},
        lambda bad: {"sources": [source(operation(), f"library/{bad}.txt")]},
        lambda bad: {bad: 1},
    ],
    ids=["responsibility", "zone", "times", "unknown time", "file", "unknown field"],
)
async def test_text_the_database_cannot_hold_is_refused_in_every_other_field(company, make, act, sent, bad):
    await company.give()
    for answered in (await make(**sent(bad)), await act("change", **sent(bad))):
        assert answered.status_code == 422, answered.text
    assert [row.id for row in await company.rows(ScheduledTaskRow)] == ["weekly"]
    assert (await company.details.get("weekly"))["revision"] == 1


async def test_of_a_schedule_only_its_time_is_kept(company, ask, make, act):
    more = {"note": "x" * 100_000, "cost": float("nan"), "deep": {"er": [1]}, "every_seconds": 5}
    made = (await make(schedule_spec=WEEKLY | more)).json()["id"]
    await company.give()
    assert (await act("change", schedule_spec={"cron": "0 7 * * 2"} | more)).status_code == 200
    assert [(await company.task(task)).schedule_spec for task in (made, "weekly")] == [WEEKLY, {"cron": "0 7 * * 2"}]
    kept = [row.request["schedule_spec"] for row in await company.rows(ScheduledTaskActRow)]
    assert sorted(kept, key=str) == sorted([WEEKLY, {"cron": "0 7 * * 2"}], key=str)
    assert (await ask("GET", f"{TASKS}/{made}")).status_code == 200

    for wrong in ({"cron": 5}, {"cron": "0" * 300 + " 9 * * 1"}, {"cron": ["0 9 * * 1"]}, {"cron": float("nan")}):
        assert (await make(schedule_spec=wrong)).status_code == (await act("change", schedule_spec=wrong)).status_code == 422
    for wrong in (5, None, float("nan"), "2" * 300):
        assert (await make(schedule_type="once", schedule_spec={"run_at": wrong})).status_code == 422


async def test_a_name_is_kept_as_it_can_be_seen(company, make, act):
    await company.give()
    typed = "Rates\r\n\u202eof\u2066 the\u2028week\x07 "
    made = (await make(name=typed)).json()["id"]
    assert (await act("change", name=typed)).status_code == 200
    for task in (made, "weekly"):
        assert (await company.task(task)).title == "Rates  of the week"
    from_words = (await make(objective="\u202eLook\x07 at\nit")).json()["id"]
    assert (await company.task(from_words)).title == "Look at it"

    for unseen in ("\u200b", "\u202e\u2066", "\u3164 ", "\x07", "x" * 201):
        assert (await make(name=unseen)).status_code == (await act("change", name=unseen)).status_code == 422
    for unseen in ("\u200b\u200b", "\u200b" * 64 + "x"):
        assert (await make(objective=unseen)).status_code == (await act("change", objective=unseen)).status_code == 422
    assert (await company.details.get("weekly"))["revision"] == 2


async def test_a_file_that_was_named_before_is_not_looked_for_again(company, act):
    library = await folder_of(company, company.instance.home_id) / "library"
    library.mkdir(exist_ok=True)
    (library / "prices.txt").write_text("1")
    gone = source(company.instance.home_id, "library/gone.txt")
    await company.give(details={"sources": [gone]})
    assert (await act("change", sources=[gone, source(company.instance.home_id, "library/prices.txt")])).status_code == 200
    assert len((await company.details.get("weekly"))["sources"]) == 2


async def test_both_kinds_share_the_twenty_and_two_at_once_do_not_pass_them(company, make):
    company.tasks.max_active_tasks_per_user = 2
    await company.give("a chat", context_mode="fresh_thread_per_run")
    answers = await asyncio.gather(make(), make())
    refused = next(answered for answered in answers if answered.status_code != 201)
    assert sorted(answered.status_code for answered in answers) == [201, 409]
    assert said(refused) == (409, "limit-reached") and refused.json()["limit"] == 2


async def test_nothing_is_taken_while_no_scheduler_runs_here(company, ask, make, act, monkeypatch):
    await company.give()
    body = {"operation_id": operation(), "instance_id": company.instance.id, "objective": "Write", "schedule_type": "cron", "schedule_spec": WEEKLY, "timezone": "UTC"}
    assert said(await ask("POST", TASKS, running=False, **body)) == (409, "scheduler_not_running")
    assert said(await ask("POST", f"{TASKS}/weekly/run", running=False, operation_id=operation())) == (409, "scheduler_not_running")
    assert (await ask("POST", f"{TASKS}/weekly/pause", running=False, operation_id=operation())).status_code == 200


# ── Who ───────────────────────────────────────────────────────────────────

ACTS = {"change": {"objective": "Write it on one page"}, "pause": {}, "resume": {}, "run": {}, "withdraw": {}}


@pytest.mark.parametrize("name", ["make", *ACTS])
async def test_only_the_owner_acts_and_others_learn_nothing(company, make, act, name):
    await company.give()

    async def tried(by, task_id="weekly", instance_id=company.instance.id):
        if name == "make":
            return await make(by=by, instance_id=instance_id)
        return await act(name, task_id, by=by, **ACTS[name], **({"revision": 1} if name == "change" else {}))

    unknown = await tried(ALICE, UNKNOWN, operation())
    assert unknown.status_code == 404
    assert said(await tried(BOB)) == (403, "not-owner")
    assert (await tried(STRANGER)).json() == unknown.json()
    await change_person(company.service.agents, actor=ALICE, instance_id=company.instance.id, user_id="bob", share=False)
    former = await tried(BOB)
    assert (former.status_code, former.json()) == (404, unknown.json())

    (task,) = await company.rows(ScheduledTaskRow)
    assert (task.status, task.prompt) == ("enabled", "Write the weekly report")
    assert await company.history() == [] and await company.rows(ScheduledTaskActRow) == []


async def test_what_starts_work_needs_the_right_to_start_it(company, ask):
    await company.give()
    body = {"operation_id": operation(), "instance_id": company.instance.id, "objective": "Write", "schedule_type": "cron", "schedule_spec": WEEKLY, "timezone": "UTC"}
    without = ("agents:read", "agents:write")
    assert (await ask("POST", TASKS, rights=without, **body)).status_code == 403
    assert (await ask("POST", f"{TASKS}/weekly/run", rights=without, operation_id=operation())).status_code == 403
    assert (await ask("POST", f"{TASKS}/weekly/pause", rights=("agents:read",), operation_id=operation())).status_code == 403
    assert (await ask("POST", f"{TASKS}/weekly/pause", rights=without, operation_id=operation())).status_code == 200


# ── An answer that was lost ───────────────────────────────────────────────


@pytest.mark.parametrize("name", ["make", *ACTS])
async def test_an_act_sent_again_gets_its_first_answer(company, make, act, name):
    if name == "make":
        send = make
    else:
        await company.give()
        if name == "resume":
            await act("pause")

        async def send(**body):
            return await act(name, **ACTS[name], **({"revision": 1} if name == "change" else {}), **body)

    same = operation()
    first, second = await asyncio.gather(send(operation_id=same), send(operation_id=same))
    assert first.status_code in {200, 201} and (first.status_code, first.json()) == (second.status_code, second.json())
    third = await send(operation_id=same)
    assert third.json() == first.json()
    assert len(await company.rows(ScheduledTaskRow)) == 1 and len(await company.rows(ScheduledTaskRunRow)) == (name == "run")

    kept = next(kept for kept in await company.rows(ScheduledTaskActRow) if kept.operation_id == same)
    # Whoever is named elsewhere can have their account deleted: a kept answer names nobody.
    assert "alice" not in json.dumps(kept.result)
    other = await (make(operation_id=same, objective="Something else") if name == "make" else act("withdraw" if name != "withdraw" else "pause", operation_id=same))
    assert said(other) == (409, "operation-mismatch")

    await give_to(company, company.instance, "bob")
    assert said(await send(operation_id=same)) == (403, "not-owner")


# ── Changing ──────────────────────────────────────────────────────────────


async def test_a_change_to_what_was_read_before_another_change_is_refused(company, act):
    await company.give()
    assert (await act("change", objective="Write it on one page", revision=1)).json()["revision"] == 2
    assert said(await act("change", objective="Write it in verse", revision=1)) == (409, "task-changed")
    assert (await company.task()).prompt == "Write it on one page"


async def test_a_change_says_only_what_it_changes(company, act):
    await company.give(details={"done_when": "One page", "review": True})
    before = await company.task()
    await act("change", name="Report")
    assert (await company.details.get("weekly"))["own_name"] is True
    await act("change", success_criteria="", review_required=None, name=None)
    after, details = await company.task(), await company.details.get("weekly")
    assert (after.prompt, after.schedule_spec, after.next_run_at) == (before.prompt, before.schedule_spec, before.next_run_at)
    assert (details["done_when"], details["review"], details["own_name"], after.title) == (None, None, False, "Write the weekly report")
    assert (await act("change", objective="Write the weekly report")).json()["revision"] == 3
    assert (await act("change", objective=None)).status_code == 422 and (await act("change")).status_code == 422


async def test_new_words_leave_work_under_way_alone_and_reach_the_next_time(company, works, act):
    await company.give()
    await company.poll()
    assert (await act("change", objective="Write it on one page")).status_code == 200
    assert (await works[0].now())["objective"] == "Write the weekly report"
    await works[0].report(**RESULT)
    await works[0].end()
    assert (await act("change", success_criteria="Half a page")).status_code == 200
    now = await works[0].now()
    assert (now["objective"], now["success_criteria"], now["status"]) == ("Write the weekly report", "", "completed")
    company.runs = MemoryRunStore()
    company.start_gateway()
    await company.come_due()
    await company.poll(2)
    assert ((await works[1].now())["objective"], (await works[1].now())["success_criteria"]) == ("Write it on one page", "Half a page")


@pytest.mark.parametrize("rests", ["asking", "asked in vain", "failed"])
async def test_new_words_reach_a_piece_that_rests_and_it_holds_nothing_back(company, works, act, rests):
    await company.give()
    await company.poll()
    if rests != "failed":
        await works[0].report(**QUESTION)
    await works[0].end("error" if rests == "failed" else "success")
    if rests == "asked in vain":
        await answer(works[0], "cannot_provide")

    assert (await act("change", objective="Write it for last week", sources=[])).status_code == 200
    now = await works[0].now()
    assert (now["objective"], now["status"], now["human_input_request_id"]) == ("Write it for last week", "open", None)
    company.runs = MemoryRunStore()
    company.start_gateway()
    await company.come_due()
    await company.poll(2)
    assert len(works) == 2


async def test_another_time_leaves_an_open_question_open(company, works, act):
    await company.give()
    await company.poll()
    await works[0].report(**QUESTION)
    await works[0].end()
    assert (await act("change", timezone="America/New_York", name="Report")).status_code == 200
    assert (await question_of(works[0])).state == "pending"
    task = await company.task()
    assert task.timezone == "America/New_York" and task.next_run_at.replace(tzinfo=UTC).astimezone(UTC).hour in {13, 14}


async def test_a_finished_one_time_task_with_a_new_date_runs_again(company, works, act):
    await company.once()
    await company.poll()
    await works[0].report(**RESULT)
    await works[0].end()
    assert (await company.task("once")).status == "completed"
    assert (await act("change", "once", objective="Write it shorter")).json()["status"] == "completed"

    company.tasks.max_active_tasks_per_user = 1
    await company.give()
    moment = when(ahead(days=2))
    assert said(await act("change", "once", **moment)) == (409, "limit-reached")
    assert (await act("pause")).status_code == 200
    changed = (await act("change", "once", **moment)).json()
    assert (changed["status"], changed["next_run_at"][:16]) == ("enabled", moment["schedule_spec"]["run_at"][:16])
    company.runs = MemoryRunStore()
    company.start_gateway()
    await company.come_due("once")
    await company.poll()
    assert len(await company.history("once")) == 2


async def test_a_change_while_its_time_is_taken_out_keeps_the_task_going(company, act):
    """Another Gateway has claimed the task and not queued the time yet."""
    await company.give()
    await company.write(ScheduledTaskRow, status="running", lease_owner="other", lease_expires_at=datetime.now(UTC) + timedelta(minutes=2))
    assert (await act("change", objective="Write it on one page")).json()["status"] == "enabled"
    await company.poll()
    assert [piece.objective for piece in await company.made()] == ["Write it on one page"]


# ── Pausing and resuming ──────────────────────────────────────────────────


async def test_a_pause_lets_the_work_go_on_and_ends_what_waits(company, works, act, monkeypatch):
    await company.give()
    await company.poll()
    paused = (await act("pause")).json()
    assert (paused["status"], paused["next_run_at"]) == ("paused", None)
    await works[0].report(**RESULT)
    await works[0].end()
    await company.poll()
    assert await ended(company) == ("success", "result")

    assert (await act("resume")).json()["status"] == "enabled"
    company.runs = MemoryRunStore()
    company.start_gateway()
    _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 2)
    await company.come_due()
    await company.poll()
    await act("pause")
    time, piece = (await company.history())[-1]
    assert (time.status, time.error, piece.outcome) == ("interrupted", "task-paused", "stopped")
    await company.poll(2)
    assert len(works) == 1


@pytest.mark.parametrize("name", ["pause", "resume", "withdraw"])
async def test_what_the_owner_says_ends_the_wait_to_come_back_after_their_account_was_off(company, act, name):
    await company.give()
    async with company.sf.begin() as session:
        await hold_active_tasks(session, ["alice"], now=datetime.now(UTC))
        for task_id in ("weekly", "another"):
            session.add(IdentityHoldRow(issuer="i", subject="alice", kind="schedule", target_id=task_id, user_id="alice", held_at=datetime.now(UTC)))
    assert (await act("change", name="Weekly")).status_code == 200
    assert len(await company.rows(IdentityHoldRow)) == 2, "another title says nothing of whether it runs"
    assert (await act(name)).status_code == 200
    assert [row.target_id for row in await company.rows(IdentityHoldRow)] == ["another"]


async def test_resuming_after_the_only_time_has_passed_says_so(company, act):
    await company.once()
    assert (await act("pause", "once")).status_code == 200
    assert (await company.task("once")).next_run_at is not None
    assert said(await act("resume", "once")) == (422, "once_time_passed")
    assert (await act("change", "once", **when(ahead(days=1)))).json()["status"] == "paused"
    assert (await act("resume", "once")).json()["status"] == "enabled"


async def test_a_new_owner_resumes_what_came_to_them_within_their_twenty(company, act):
    await company.give()
    await company.give("bobs", user_id="bob", context_mode="fresh_thread_per_run")
    await give_to(company, company.instance, "bob")
    company.tasks.max_active_tasks_per_user = 1
    assert said(await act("resume", by=BOB)) == (409, "limit-reached")
    company.tasks.max_active_tasks_per_user = 2
    resumed = (await act("resume", by=BOB)).json()
    details = await company.details.get("weekly")
    assert (resumed["status"], details["off_reason"], details["off_at"], details["given_by"]) == ("enabled", None, None, "alice")
    assert datetime.fromisoformat(resumed["next_run_at"]) > datetime.now(UTC)
    assert (await act("resume", by=BOB)).json() == resumed


@pytest.mark.parametrize("way", ["on its date", "by hand", "the process ended there"])
async def test_a_one_time_task_whose_start_the_change_took_back_is_off_and_can_still_run(company, act, monkeypatch, way):
    """The synth goes to somebody else once the assignment is made and before its attempt is written."""
    await (tomorrow if way == "by hand" else type(company).once)(company)
    if way == "by hand":
        await act("run", "once")
    whole = WorkExecution.reserve

    async def cut(self, **kwargs):
        monkeypatch.setattr(WorkExecution, "reserve", whole)
        assert (await company.task("once")).status == "completed" and len(await company.made()) == 1
        if way == "the process ended there":
            raise Killed
        await give_to(company, company.instance, "bob")
        return await whole(self, **kwargs)

    monkeypatch.setattr(WorkExecution, "reserve", cut)
    with pytest.raises(Killed) if way == "the process ended there" else nullcontext():
        await company.poll()
    if way == "the process ended there":
        await give_to(company, company.instance, "bob")

    ((time, piece),) = await company.history("once")
    assert (time.status, time.error, piece.outcome) == ("interrupted", "owner-changed", "stopped")
    task, details = await company.task("once"), await company.details.get("once")
    assert (task.user_id, task.status, task.next_run_at, details["off_reason"], details["previous_owner"]) == ("bob", "paused", None, "new_owner", "alice")
    company.start_gateway()
    await company.poll(2)
    assert company.launched == [] and await company.made() == []

    assert (await act("change", "once", by=BOB, **when(ahead(days=1)))).json()["status"] == "paused"
    assert (await act("resume", "once", by=BOB)).json()["status"] == "enabled"


@pytest.mark.parametrize("moment", ["it waits", "the assignment is made", "the attempt is written"])
@pytest.mark.parametrize("before", ["a result", "nothing came of it"])
async def test_a_task_that_had_its_result_stays_finished_when_the_change_ends_another_go_at_it(company, works, act, monkeypatch, before, moment):
    await company.once()
    await company.poll()
    if before == "a result":
        await works[0].report(**RESULT)
    await works[0].end()
    await company.poll()
    assert (await act("run", "once")).status_code == 200
    if moment != "it waits":
        with monkeypatch.context() as patched:
            (_before(lambda: WorkExecution, "reserve") if moment == "the assignment is made" else CUTS[moment])(patched)
            with pytest.raises(Killed):
                await company.poll()
    await give_to(company, company.instance, "bob")
    await company.start_again_after_the_end()
    await company.poll(2)
    ended_before, time = [time.status for time, _piece in await company.history("once")]
    assert (ended_before, time, len(company.launched)) == ("success" if before == "a result" else "failed", "interrupted", 1), "only the first go had a run"
    task, details = await company.task("once"), await company.details.get("once")
    finished = before == "a result" or moment == "it waits"
    assert (task.user_id, task.status, details["off_reason"]) == ("bob", *(("completed", None) if finished else ("paused", "new_owner")))


async def test_a_finished_task_is_not_paused(company, act):
    await company.once()
    await company.poll()
    assert said(await act("pause", "once")) == (409, "task-finished")


# ── Withdrawing ───────────────────────────────────────────────────────────


async def withdrawn(company, act, task="weekly"):
    answered = await act("withdraw", task)
    assert (answered.status_code, answered.json()["status"], answered.json()["next_run_at"]) == (200, "cancelled", None)
    details = await company.details.get(task)
    assert details["withdrawn_by"] == "alice" and details["withdrawn_at"] is not None


async def test_withdrawing_stops_the_work_without_the_right_to_cancel_runs(company, works, act):
    await company.give()
    await company.poll()
    await withdrawn(company, act)
    (attempt,) = await company.rows(AgentWorkAttemptRow, AgentWorkAttemptRow.id == works[0].scope.attempt_id)
    assert attempt.status == "stopping" and (await works[0].now())["status"] == "cancelled"
    assert company.runs._runs[attempt.run_id]["status"] == "interrupted"


async def test_withdrawing_closes_a_question_and_keeps_a_result(company, works, act):
    await company.give()
    await company.poll()
    await works[0].report(**QUESTION)
    await works[0].end()
    await withdrawn(company, act)
    now = await works[0].now()
    assert (now["status"], now["human_input_request_id"]) == ("cancelled", None)

    company.runs = MemoryRunStore()
    company.start_gateway()
    await company.once()
    await company.poll(2)
    await works[1].report(**RESULT)
    await works[1].end()
    await withdrawn(company, act, "once")
    now = await works[1].now()
    assert (now["status"], now["outcome"]["statement"]) == ("submitted", RESULT["statement"])


async def test_withdrawing_ends_what_waits_and_frees_a_place(company, act, make, monkeypatch):
    company.tasks.max_active_tasks_per_user = 1
    await company.give()
    _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 3)
    await company.poll()
    await withdrawn(company, act)
    ((time, piece),) = await company.history()
    assert (time.status, time.error, piece.outcome) == ("interrupted", "task-withdrawn", "stopped")
    await company.poll(2)
    await company.nothing_is_left()
    assert (await make()).status_code == 201


@pytest.mark.parametrize("name", ACTS)
async def test_nothing_is_done_with_a_withdrawn_task(company, act, name):
    await company.give()
    await withdrawn(company, act)
    assert said(await act(name, **ACTS[name])) == (409, "task-withdrawn")


# ── "Run now" ─────────────────────────────────────────────────────────────


async def test_run_now_makes_one_piece_and_leaves_the_times(company, act):
    await company.give(next_run_at=datetime.now(UTC) + timedelta(days=1))
    before = (await company.task()).next_run_at
    answers = await asyncio.gather(act("run"), act("run"))
    assert sorted(said(answered) for answered in answers if answered.status_code != 200) == [(409, "piece-working")]
    await company.poll()
    ((time, piece),) = await company.history()
    assert (time.status, time.trigger, piece.pressed_by, len(await company.made())) == ("running", "manual", "alice", 1)
    assert (await company.task()).next_run_at == before
    assert said(await act("run")) == (409, "piece-working")


async def test_run_now_while_a_piece_waits_for_a_person_is_refused(company, works, act):
    await company.give()
    await company.poll()
    await works[0].report(**QUESTION)
    await works[0].end()
    assert said(await act("run")) == (409, "piece-waits")
    await answer(works[0])
    assert said(await act("run")) == (409, "piece-waits")


async def test_run_now_while_the_synth_is_paused_is_refused(company, act):
    await company.give()
    await status_of(company, "suspended")
    assert said(await act("run")) == (409, "agent-not-active")
    assert await company.history() == []


async def tomorrow(company, **changes):
    due = datetime.now(UTC) + timedelta(days=1)
    await company.give("once", schedule_type="once", schedule_spec={"run_at": due.isoformat()}, next_run_at=due, **changes)


@pytest.mark.parametrize("paused", [False, True])
async def test_run_now_before_the_only_time_uses_it_up(company, act, paused):
    await tomorrow(company)
    if paused:
        await act("pause", "once")
    assert (await act("run", "once")).json()["next_run_at"] is None
    await company.poll()
    await company.settle()
    await company.poll(2)
    task = await company.task("once")
    assert (task.status, task.next_run_at, len(await company.made())) == ("completed", None, 1)


USED = {
    "resumed while it waits": ("pause", "run", "resume"),
    "resumed while it works": ("run", "poll", "resume"),
    "resumed after the result": ("run", "poll", "done", "resume"),
    "another zone while it waits": ("run", "zone"),
    "another zone while it works": ("run", "poll", "zone"),
    "another zone after the result": ("run", "poll", "done", "zone"),
    "another zone, as the form sends it": ("run", "poll", "done", "form"),
    "the same moment written in another way": ("run", "poll", "done", "same"),
    "paused while it waits and resumed": ("run", "pause", "resume"),
    "the account was off meanwhile": ("run", "off and on"),
    "resumed by a new owner": ("run", "poll", "done", "hand over", "resume"),
}


@pytest.mark.parametrize("way", USED)
async def test_a_date_used_up_by_hand_never_comes_back(company, works, act, ask, way):
    await tomorrow(company)
    (due,) = [datetime.fromisoformat((await company.task("once")).schedule_spec["run_at"])]
    owner = ALICE
    for step in USED[way]:
        if step == "poll":
            await company.poll()
        elif step == "done":
            await works[0].report(**RESULT)
            await works[0].end()
            await company.poll()
        elif step == "hand over":
            await give_to(company, company.instance, "bob")
            owner = BOB
        elif step == "off and on":
            now = datetime.now(UTC)
            async with company.sf.begin() as session:
                await hold_active_tasks(session, ["alice"], now=now)
            assert (await company.task("once")).status == "paused"
            assert await company.tasks.restore_held("once", user_id="alice", now=now) == "time_passed"
        elif step == "zone":
            assert (await act("change", "once", timezone="Europe/Paris")).status_code == 200
            assert (await company.task("once")).timezone == "Europe/Paris"
        elif step == "form":
            # The clock shows the same time, which is another moment in the new zone.
            moment = due.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(UTC).isoformat()
            assert (await act("change", "once", schedule_spec={"run_at": moment}, timezone="America/New_York")).status_code == 200
        elif step == "same":
            moment = due.astimezone(timezone(timedelta(hours=2))).isoformat()
            assert (await act("change", "once", schedule_spec={"run_at": moment})).status_code == 200
        else:
            answered = await act(step, "once", by=owner)
            if step == "resume" and answered.status_code != 200:
                assert said(answered) == (409, "task-finished")
        assert (await company.task("once")).next_run_at is None or step == "pause"
    task = await company.task("once")
    # What is offered never leads into a refusal, and there is a way on.
    offered = (await ask("GET", f"{TASKS}/once", by=owner)).json()["acts"]
    assert "resume" not in offered and {"change", "withdraw"} <= set(offered)

    await company.write(ScheduledTaskRow, ScheduledTaskRow.next_run_at.is_not(None), next_run_at=datetime.now(UTC) - timedelta(minutes=1))
    company.runs = MemoryRunStore()
    company.start_gateway()
    await company.poll(2)
    assert len(await company.made()) == (0 if way.startswith("paused while") else 1)
    if task.status == "paused" and "run" in offered:
        assert (await act("run", "once", by=owner)).status_code == 200


async def test_a_new_date_after_a_used_one_is_a_new_time(company, works, act):
    await tomorrow(company)
    await act("run", "once")
    await company.poll()
    await works[0].report(**RESULT)
    await works[0].end()
    await company.poll()
    changed = (await act("change", "once", schedule_spec={"run_at": ahead(days=2)}, timezone="Europe/Paris")).json()
    assert changed["status"] == "enabled" and datetime.fromisoformat(changed["next_run_at"]) > datetime.now(UTC) + timedelta(days=1)


async def test_an_unused_date_comes_back_with_the_new_owners_resume(company, act):
    await tomorrow(company)
    due = (await company.task("once")).next_run_at
    await give_to(company, company.instance, "bob")
    await company.poll()
    assert await company.history("once") == [] and (await company.task("once")).status == "paused"
    resumed = (await act("resume", "once", by=BOB)).json()
    assert (resumed["status"], (await company.task("once")).next_run_at) == ("enabled", due)


@pytest.mark.parametrize("why", ["it could not start", "it waited too long"])
async def test_a_time_used_up_by_hand_that_never_started_keeps_no_place(company, act, monkeypatch, why):
    await tomorrow(company, details={"sources": [source(company.instance.home_id, "library/gone.txt")]} if why == "it could not start" else None)
    assert (await act("run", "once")).status_code == 200
    if why == "it waited too long":
        _no_room(company, monkeypatch, *[ResidentBusy("Analyst")] * 5)
        await company.poll()
        await company.write(ScheduledTaskRunRow, created_at=datetime.now(UTC) - timedelta(days=1))
    await company.poll()
    assert (await ended(company, "once"))[0] == "failed"
    assert (await company.task("once")).status == "failed"
    await company.nothing_is_left()


async def test_run_now_does_a_missed_one_time_task_later(company, act):
    await company.once()
    await status_of(company, "suspended")
    await company.poll()
    assert await ended(company, "once") == ("failed", "synth_paused")
    await status_of(company, "active")
    assert (await act("run", "once")).status_code == 200
    await company.poll()
    assert (await company.history("once"))[-1][0].status == "running"
    assert (await company.task("once")).status == "completed"


# ── A piece of a task ─────────────────────────────────────────────────────


async def test_only_the_owner_resumes_a_piece_of_a_task(company, works, ask):
    await company.give()
    await company.poll()
    await works[0].end("error")
    now = await works[0].now()
    body = {"operation_id": operation(), "expected_revision": now["revision"], "expected_assignment_revision": now["assignment_revision"]}
    path = f"/api/agent-instances/{company.instance.id}/work/{works[0].scope.work_id}/activate"
    assert said(await ask("POST", path, by=BOB, **body)) == (403, "not-owner")
    assert len(works) == 1
    company.runs = MemoryRunStore()
    company.start_gateway()
    assert (await ask("POST", path, **body)).status_code == 200
    assert len(works) == 2


async def test_nobody_goes_on_with_an_earlier_piece(company, works, act):
    await company.give()
    await company.poll()
    await works[0].end("error")
    company.runs = MemoryRunStore()
    company.start_gateway()
    await company.come_due()
    await company.poll(2)
    assert len(works) == 2
    from deerflow.agent_instances.contract import Refusal

    for going_on in (resume(works[0]), works[0].order("edit", objective="Write it on one page")):
        with pytest.raises(Refusal) as refused:
            await going_on
        assert refused.value.reason == "newer-piece"
    # What ends it stays possible.
    await works[0].order("cancel")


async def test_nobody_goes_on_with_a_piece_of_a_withdrawn_task(company, works, act):
    from deerflow.agent_instances.contract import Refusal

    await company.once()
    await company.poll()
    await works[0].report(**RESULT)
    await works[0].end()
    await withdrawn(company, act, "once")
    with pytest.raises(Refusal) as refused:
        await works[0].order("changes_requested", note="Shorter")
    assert refused.value.reason == "task-withdrawn"
    (piece,) = await company.rows(AgentWorkRow, AgentWorkRow.id == works[0].scope.work_id)
    assert piece.status == "submitted"


# ── The door ──────────────────────────────────────────────────────────────


async def test_closed_no_address_of_them_exists(company, make, act, monkeypatch):
    await company.give()
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    for answered in (await make(), *[await act(name, **ACTS[name], **({"revision": 1} if name == "change" else {})) for name in ACTS]):
        assert (answered.status_code, answered.json()) == (404, {"detail": "Not Found"})


async def test_the_screens_know_every_refusal():
    from deerflow.agent_instances import timed_acts
    from deerflow.agent_instances.timed_task_contract import REFUSALS

    contract = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "synth_task_refusals_contract.json").read_text(encoding="utf-8"))
    assert contract["version"] == 1 and set(contract["reasons"]) == REFUSALS and len(contract["reasons"]) == len(REFUSALS)
    written = {reason for module in (timed_acts, timed_tasks) for reason in re.findall(r'reason="([a-z-]+)"', Path(module.__file__).read_text(encoding="utf-8"))}
    assert written and written <= REFUSALS

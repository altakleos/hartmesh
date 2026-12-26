"""Whom the messages about a task wait for: whoever has it in hand, not whoever owns the synth."""

from pathlib import Path

import pytest
from _telegram_repository_test_support import db as db
from _telegram_work_test_support import before_tasks
from sqlalchemy import select
from test_telegram_work_actions import actions as actions
from test_telegram_work_event_intents import activate, intents, request, setup
from test_telegram_work_views import HELD, kinds, record

from app import telegram_bots
from app.telegram_bots import task_relations
from deerflow.agent_instances import agent_access, timed_tasks
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow

# Where a file of the Telegram app still asks whose the synth is. Everything else asks ``task_relations``.
ABOUT_THE_SYNTH = {
    "agent_list_source.py": "the list of one's own and shared synths",
    "agent_lists.py": "the list of one's own and shared synths",
    "assign.py": "only the owner sets a due date, and there is no task yet",
    "authority.py": "sharing, pausing and connecting a synth",
    "network.py": "a synth's connections",
    "pages.py": "the page of a synth's files and of its memory",
    "presentation.py": "a synth's owner, named for what only they can change",
    "publication.py": "a synth's files are full",
    "router.py": "the settings of a synth's chat",
    "task_changes.py": "a scheduled task belongs to whoever owns its synth",
    "task_relations.py": "what stays with the owner, and every task until scheduled tasks are ready",
    "work_file_exports.py": "files from before an update, which only the owner could open",
}


def test_every_other_file_asks_about_the_task():
    here = Path(telegram_bots.__file__).parent
    assert {path.name for path in here.rglob("*.py") if "agent_access.manages(" in path.read_text(encoding="utf-8")} == set(ABOUT_THE_SYNTH)


def test_a_relation_to_a_task_never_passes_for_one_to_the_synth():
    for held in ("in-hand/owner", "in-hand/shared", "reads/owner", "reads/shared"):
        assert agent_access.meets(held)
        with pytest.raises(TypeError):
            agent_access.manages(held)
    assert not agent_access.meets("reads/") and not agent_access.meets("reads")


@pytest.mark.parametrize(
    "held,hand,question,review,stop,start",
    [
        ("in-hand/owner", True, True, True, True, True),
        ("in-hand/shared", True, True, True, True, True),
        ("reads/owner", False, True, False, True, False),
        ("reads/shared", False, True, False, False, False),
        # As released.
        ("owner", True, True, True, True, True),
        ("shared", False, False, False, True, True),
    ],
)
def test_what_a_reader_does_with_a_task(held, hand, question, review, stop, start):
    waits = task_relations.waits_for_reader
    assert (task_relations.has_in_hand(held), waits(held, "information"), waits(held, "decision"), waits(held, "review")) == (hand, question, question, review)
    assert (task_relations.may_stop(held, started=True), task_relations.may_start(held)) == (stop, start)
    assert task_relations.is_told(held, "toni", ("toni",)) is (hand or "/" not in held)


@pytest.mark.parametrize(
    "held,shown",
    [
        ("in-hand/shared", ["digest_item", "work_change", "work_withdraw"]),
        ("reads/owner", ["digest_item"]),
        ("reads/shared", ["digest_item"]),
        ("shared", []),
    ],
)
def test_the_buttons_of_a_waiting_question(held, shown):
    from app.telegram_bots.work_views import work_buttons

    asked = {"id": "d" * 32, "state": "pending", "purpose": "information", "can_answer": True, "can_decide": True}
    assert kinds(work_buttons(record(status="blocked"), owner_id="toni", permissions=held, held=HELD, request=asked)) == shown


@pytest.mark.parametrize("held,shown", [("in-hand/shared", ["work_start", "work_change", "work_withdraw"]), ("reads/owner", []), ("reads/shared", [])])
def test_only_whoever_has_a_task_starts_and_changes_it(held, shown):
    from app.telegram_bots.work_views import work_buttons

    assert kinds(work_buttons(record(), owner_id="toni", permissions=held, held=HELD)) == shown


def test_until_scheduled_tasks_are_ready_no_query_changes():
    query = select(AgentWorkRow)
    with before_tasks():
        assert task_relations.with_relations(query, "toni") is query
        assert task_relations.with_relations(query, "toni", work_id="a" * 32) is query
        assert task_relations.holder_name(AgentWorkRow.id, "toni", AgentInstanceRow.owner_id) is AgentInstanceRow.owner_id


async def given(e, person, *, opened=True, off=False, sharing="shared"):
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentInstanceRow, e.instance.id)).sharing = sharing
        for work in await writer.scalars(select(AgentWorkRow).where(AgentWorkRow.instance_id == e.instance.id)):
            work.creator_id, work.giver_id, work.open_to_everyone = person.subject_id, None, opened
        for attempt in await writer.scalars(select(AgentWorkAttemptRow)):
            attempt.requester_id = person.subject_id
        if off:
            from datetime import UTC, datetime

            writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=person.subject_id, disabled_at=datetime.now(UTC)))


async def handed_over(e, person):
    """The synth is ``person``'s now, and its former owner keeps the tasks they gave."""
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.instance.id, e.actor.subject_id, "shared", next_owner=person.subject_id)


def told(rows):
    return {row.payload["work_event_intent"]["key"] for row in rows}


# Who gave the task, as the reader sees it, and whether it is open. The reader owns the synth, except where they only gave the task.
OTHERS = {"open": ({}, True), "closed": ({"opened": False}, False), "account off": ({"opened": False, "off": True}, True)}


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose,key", [("information", "ask.info"), ("decision", "ask.decision")])
@pytest.mark.parametrize("task", [*OTHERS, "mine, of another's synth"])
async def test_a_question_waits_for_everyone_who_reads_the_task(actions, monkeypatch, purpose, key, task):
    e = actions
    peer, worker = await setup(e)
    await request(e, peer, purpose)
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    if task in OTHERS:
        how, reads = OTHERS[task]
        await given(e, peer, **how)
        await worker.tick()
    else:
        await given(e, e.actor, opened=False)
        reads = True
        await handed_over(e, peer)
        await worker.tick()
    assert told(await intents(e)) == ({key} if reads else set())


@pytest.mark.asyncio
async def test_a_question_of_a_private_synth_reaches_its_owner_whoever_gave_it(actions, monkeypatch):
    e = actions
    peer, worker = await setup(e)
    await request(e, peer, "information")
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    await given(e, peer, opened=None, sharing="private")
    await worker.tick()
    assert told(await intents(e)) == {"ask.info"}


@pytest.mark.asyncio
@pytest.mark.parametrize("ends,key", [("review", "review.ready"), ("nothing", "attempt.no_result"), ("failure", "attempt.failed")])
@pytest.mark.parametrize("task", [*OTHERS, "mine, of another's synth"])
async def test_reviews_and_failures_go_to_whoever_has_the_task_only(actions, monkeypatch, ends, key, task):
    from uuid import uuid4

    from deerflow.agent_instances.work_execution_contract import ReportWork

    e = actions
    peer, worker = await setup(e)
    work, execution, scope, run = await activate(e)
    await worker.tick()
    before = told(await intents(e))
    if ends == "review":
        current = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=work["id"])
        await scope.report(execution, ReportWork(operation_id=uuid4().hex, expected_revision=current["revision"], action="outcome", statement="The findings are verified."))
    elif ends == "failure":
        run.status = "error"
    await scope.finish(execution, run, settled=True)
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    if task in OTHERS:
        await given(e, peer, **OTHERS[task][0])
        await worker.tick()
        expected = {key} if task == "account off" else set()
    else:
        await given(e, e.actor, opened=False)
        expected = {key}
        await handed_over(e, peer)
        await worker.tick()
    assert {found for found in told(await intents(e)) - before if not found.startswith("status.")} == expected

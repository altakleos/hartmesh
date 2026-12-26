"""Whoever becomes a reader of a task later is asked the question that still waits, and nobody is asked twice."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from sqlalchemy import delete, select
from test_telegram_task_relations import given, told
from test_telegram_work_actions import actions as actions
from test_telegram_work_event_intents import activate, intents, request, setup

from app.telegram_bots.work_event_intents import WorkEventIntents
from app.telegram_bots.work_question_readers import QuestionReaders
from app.telegram_bots.work_requests import WorkRequestReader, present_request
from deerflow.agent_instances import timed_tasks
from deerflow.agent_instances.human_input_contract import Respond
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramOutboxRow, TelegramPersonSettingsRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio


class Later:
    """A question to a colleague's closed task, which the owner of the synth is not told."""

    def __init__(self, e, peer, worker, work, asked):
        self.e, self.peer, self.worker, self.work, self.asked = e, peer, worker, work, asked
        self.now = datetime.now(UTC)
        self.readers = QuestionReaders(links=e.db.links, ask=WorkEventIntents(links=e.db.links, human=e.human).ask, clock=lambda: self.now)

    async def tick(self):
        await self.worker.tick()
        return await self.readers.tick()

    async def opens(self, opened=True):
        async with self.e.db.sessions.begin() as writer:
            (await writer.get(AgentWorkRow, self.work["id"])).open_to_everyone = opened

    async def wants(self, notify):
        async with self.e.db.sessions.begin() as writer:
            (await writer.get(TelegramPersonSettingsRow, self.e.actor.subject_id)).notify = notify

    async def account(self, person, *, off):
        async with self.e.db.sessions.begin() as writer:
            await writer.execute(delete(DisabledIdentityRow).where(DisabledIdentityRow.subject == person.subject_id))
            if off:
                writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=person.subject_id, disabled_at=datetime.now(UTC)))

    async def ends(self, **values):
        async with self.e.db.sessions.begin() as writer:
            row = await writer.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.request_id == self.asked["id"], TelegramOutboxRow.state == "pending"))
            for name, value in values.items():
                setattr(row, name, value)


async def later(e, monkeypatch, purpose="information"):
    peer, worker = await setup(e)
    work, asked = await request(e, peer, purpose)
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    await given(e, peer, opened=False)
    found = Later(e, peer, worker, work, asked)
    assert await found.tick() == 0 and await intents(e) == []
    return found


@pytest_asyncio.fixture
async def closed(actions, monkeypatch):
    return await later(actions, monkeypatch)


@pytest.mark.parametrize("purpose,key", [("information", "ask.info"), ("decision", "ask.decision")])
async def test_a_task_that_opens_asks_its_waiting_question_once(actions, monkeypatch, purpose, key):
    case = await later(actions, monkeypatch, purpose)
    await case.opens()
    assert await case.tick() == 1 and told(await intents(case.e)) == {key}
    await case.ends(state="sent", sent_at=case.now, closed_at=case.now)
    await case.opens(False)
    assert await case.tick() == 0
    await case.opens()
    assert await case.tick() == 0 and len(await intents(case.e)) == 1


SENT = [{"state": "sent", "message_ids": [801]}]
ENDS = {
    # How the message of the question stands, and whether it is asked again.
    "sent": ({"state": "sent", "sent": True}, 0),
    "waiting": ({"state": "pending"}, 0),
    "being sent": ({"state": "sending"}, 0),
    "sent in part": ({"state": "failed", "parts": SENT}, 0),
    "told in a digest": ({"state": "skipped", "skip_reason": "in-digest"}, 0),
    "muted": (None, 0),
    "removed after 30 days": (None, 0),
    "superseded": ({"state": "skipped", "skip_reason": "superseded"}, 1),
    "no access": ({"state": "skipped", "skip_reason": "no-access"}, 1),
    "turned off": ({"state": "skipped", "skip_reason": "disabled"}, 1),
    "failed": ({"state": "failed", "failed_reason": "invalid-payload"}, 1),
}


@pytest.mark.parametrize("stands", list(ENDS))
async def test_only_what_was_sent_or_is_on_its_way_counts_as_told(closed, stands):
    """Then the task opens again, somebody comments and the person wants messages again, each by itself."""
    e, (end, again) = closed.e, ENDS[stands]
    if stands == "muted":
        await closed.wants("none")
    await closed.opens()
    assert await closed.tick() == (stands != "muted")
    (first,) = await intents(e)
    if stands == "removed after 30 days":
        async with e.db.sessions.begin() as writer:
            await writer.execute(delete(TelegramOutboxRow).where(TelegramOutboxRow.id == first.id))
            (await writer.get(HumanInputRequestRow, closed.asked["id"])).created_at = closed.now - timedelta(days=31)
    elif end is not None:
        values = dict(end)
        await closed.ends(closed_at=None if end["state"] in {"pending", "sending"} else closed.now, sent_at=closed.now if values.pop("sent", False) else None, **values)
    for moment in ("opened again", "commented", "wants messages again"):
        if moment == "opened again":
            await closed.opens(False)
            assert await closed.tick() == 0
            await closed.opens()
        elif moment == "commented":
            async with e.db.sessions.begin() as writer:
                (await writer.get(HumanInputRequestRow, closed.asked["id"])).updated_at = closed.now
        else:
            await closed.wants("none")
            await closed.wants("all")
        assert await closed.tick() == again, moment
        assert await closed.tick() == 0, "never twice"
        async with e.db.sessions.begin() as writer:
            await writer.execute(delete(TelegramOutboxRow).where(TelegramOutboxRow.request_id == closed.asked["id"], TelegramOutboxRow.id != first.id))


@pytest.mark.parametrize("stands,changes", [("muted", 0), ("superseded", 0), ("sent", 1), ("waiting", 1)])
async def test_an_answer_changes_only_a_message_that_is_there_or_on_its_way(closed, stands, changes):
    e, end = closed.e, ENDS[stands][0]
    if stands == "muted":
        await closed.wants("none")
    await closed.opens()
    await closed.tick()
    if stands in {"superseded", "sent"}:
        await closed.ends(closed_at=closed.now, sent_at=closed.now if stands == "sent" else None, **{key: value for key, value in end.items() if key != "sent"})
    await e.human.respond(actor=closed.peer, request_id=closed.asked["id"], request=Respond(operation_id=uuid4().hex, expected_request_revision=1, expected_assignment_revision=1, text="The maintained one."))
    await closed.worker.tick()
    async with e.db.sessions() as reader:
        edits = list(await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.request_id == closed.asked["id"], TelegramOutboxRow.class_ == "question", TelegramOutboxRow.dedupe_key.startswith("edit:"))))
    assert len(edits) == changes


async def test_a_message_that_can_never_be_sent_is_not_tried_without_end(closed):
    await closed.opens()
    asked = 0
    for _turn in range(6):
        if await closed.tick():
            asked += 1
            await closed.ends(state="failed", failed_reason="invalid-payload", closed_at=closed.now)
    assert asked == 3
    closed.now += timedelta(days=1, seconds=1)
    assert await closed.tick() == 1


async def test_a_question_from_after_somebody_wants_messages_again_is_asked(closed):
    e = closed.e
    await closed.wants("none")
    await closed.opens()
    assert await closed.tick() == 0
    await closed.wants("all")
    async with e.db.sessions.begin() as writer:
        await writer.execute(delete(TelegramOutboxRow).where(TelegramOutboxRow.request_id == closed.asked["id"]))
        (await writer.get(HumanInputRequestRow, closed.asked["id"])).created_at = datetime.now(UTC)
    assert await closed.tick() == 1


async def test_a_giver_whose_account_is_turned_off_passes_the_question_to_the_synths_owner(closed):
    await closed.account(closed.peer, off=True)
    assert await closed.tick() == 1 and told(await intents(closed.e)) == {"ask.info"}


async def test_a_new_owner_is_asked_what_waits_for_the_synths_owner(closed):
    e = closed.e
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.instance.id, e.actor.subject_id, "shared", next_owner="bo")
    await closed.account(closed.peer, off=True)
    assert await closed.tick() == 0 and await intents(e) == []
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.instance.id, e.actor.subject_id, "owner")
    assert await closed.tick() == 1 and told(await intents(e)) == {"ask.info"}
    assert await closed.tick() == 0


async def test_an_account_that_is_on_again_is_asked_what_waits_since(closed):
    await closed.account(closed.e.actor, off=True)
    await closed.opens()
    assert await closed.tick() == 0
    await closed.account(closed.e.actor, off=False)
    assert await closed.tick() == 1


async def test_a_result_to_review_goes_to_the_synths_owner_only_once_the_giver_has_left(actions, monkeypatch):

    from deerflow.agent_instances.work_execution_contract import ReportWork

    e = actions
    peer, worker = await setup(e)
    work, execution, scope, run = await activate(e)
    current = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=work["id"])
    await scope.report(execution, ReportWork(operation_id=uuid4().hex, expected_revision=current["revision"], action="outcome", statement="The findings are verified."))
    await scope.finish(execution, run, settled=True)
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    await given(e, peer, opened=True)
    async with e.db.sessions() as session:
        asked = await session.scalar(select(HumanInputRequestRow).where(HumanInputRequestRow.work_id == work["id"]))
    case = Later(e, peer, worker, work, {"id": asked.id})
    assert await case.tick() == 0 and "review.ready" not in told(await intents(e))
    await case.account(peer, off=True)
    assert await case.tick() == 1 and "review.ready" in told(await intents(e))


@pytest.mark.parametrize("why", ["answered", "from before the chat", "long ago", "the switch is off"])
async def test_what_waits_no_more_or_is_from_before_is_not_asked(closed, monkeypatch, why):
    await closed.opens()
    if why == "the switch is off":
        monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", False)
    elif why == "long ago":
        closed.now += timedelta(days=31)
    else:
        async with closed.e.db.sessions.begin() as writer:
            row = await writer.get(HumanInputRequestRow, closed.asked["id"])
            if why == "answered":
                row.state = "answered"
            else:
                row.created_at = datetime(2020, 1, 1, tzinfo=UTC)
    assert await closed.tick() == 0 and await intents(closed.e) == []


@pytest.mark.parametrize("name,shown", [("Casey Miller", "Casey Miller"), (None, "a colleague"), ("casey@example.com", "a colleague")])
async def test_a_question_says_for_whom_the_synth_works_and_offers_only_what_is_allowed(closed, name, shown):
    """One line more than the giver reads, and the question itself in full."""
    e = closed.e
    async with e.db.sessions.begin() as writer:
        (await writer.get(UserRow, closed.peer.subject_id)).display_name = name
    await closed.opens()
    reader = WorkRequestReader(work=e.human.work, authority=e.live.authority, links=e.db.links)

    def card(source):
        view = present_request(source, locale="en")
        return "\n".join(part["visible_text"] for part in view.parts), {button["kind"] for row in view.keyboard for button in row}

    text, buttons = card(await reader.read_request(e.link, closed.asked["id"]))
    lines = text.splitlines()
    assert lines.pop(1) == f"{e.instance.name}, working for {shown}"
    assert lines[1] == f"{e.instance.name} asks: {closed.asked['question']}" and buttons == {"hi_answer"}
    await closed.account(closed.peer, off=True)
    text, buttons = card(await reader.read_request(e.link, closed.asked["id"]))
    assert text.splitlines()[1] == f"{e.instance.name}, working for {shown}" and buttons == {"hi_answer", "hi_cant_open"}
    await given(e, e.actor)
    text, buttons = card(await reader.read_request(e.link, closed.asked["id"]))
    assert text.splitlines() == lines and buttons == {"hi_answer", "hi_cant_open"}

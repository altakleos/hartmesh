"""What a person does in a synth's chat asks the database as often with fifty items as with one, and each check reads anew."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from _telegram_bot_test_support import make_update
from _telegram_repository_test_support import db as db
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_telegram_callback_commands import press
from test_telegram_work_chat_runtime import installed_work_runtime
from test_telegram_work_interaction_delivery import selected
from test_telegram_work_preview_recovery import dispatch
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages
from test_work_list_reads import NOW, like, queries, scene

from app.telegram_bots.authority import AuthorityUnavailable
from app.telegram_bots.work_view_reads import WorkViewsReader
from deerflow.agent_instances.contract import AgentDenied
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.persistence.agent_instances.human_input import HumanInputRequestRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramOutboxRow
from deerflow.persistence.user.access import LOCAL_ACCOUNT_ISSUER, DisabledIdentityRow

pytestmark = pytest.mark.asyncio


def reader(e):
    return WorkViewsReader(work=e.human.work, authority=e.live.authority, links=e.db.links)


@pytest.mark.parametrize("change", ["closed", "account off", "access gone", None])
async def test_a_change_between_two_checks_is_seen_by_the_next(work_pages, monkeypatch, change):
    e = work_pages
    people, names = await scene(e)
    source = reader(e)
    cursor, other = await source.open_list(e.link), next(key for key, name in names.items() if name == "ana, open")
    shown = await source.page(e.link, cursor)
    while other not in [record["id"] for record in shown["work"]]:
        cursor = shown["next"]
        shown = await source.page(e.link, cursor)
    original, changed = source._list_snapshot, []

    async def after_the_page(*args):
        # ``page`` reads the snapshot first. The second read stands before the last check.
        changed.append(True)
        if len(changed) == 2:
            async with e.db.sessions.begin() as writer:
                if change == "closed":
                    (await writer.get(AgentWorkRow, other)).open_to_everyone = False
                elif change == "account off":
                    writer.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=e.actor.subject_id, disabled_at=NOW))
                elif change == "access gone":
                    await e.db.hold(writer, e.instance.id, e.actor.subject_id, None, next_owner=people["bo"].subject_id)
        return await original(*args)

    monkeypatch.setattr(source, "_list_snapshot", after_the_page)
    if change is None:
        assert other in [detail.record["id"] for detail in (await source.read_page(e.link, cursor)).details]
        return
    with pytest.raises((AgentDenied, AuthorityUnavailable) if change == "closed" else Exception) as refused:
        await source.read_page(e.link, cursor)
    assert len(changed) == 2 and not isinstance(refused.value, AssertionError)
    if change == "closed":
        assert other not in [detail.record["id"] for detail in (await source.read_page(e.link, cursor)).details]
    else:
        with pytest.raises((AgentDenied, PermissionError, type(refused.value))):
            await source.read_page(e.link, cursor)


async def test_a_task_that_settles_while_its_page_is_read_is_shown_from_one_moment(work_pages, monkeypatch):
    """Before each statement of the read in turn: the page shows it as it was or as it is, or is refused."""
    e = work_pages
    outcome = {"id": uuid4().hex, "attempt_id": uuid4().hex, "assignment_revision": 1, "statement": "Checked", "evidence_revision": 1, "sources": []}
    running = {"status": "open", "blocker": None, "review_state": "none", "outcome_id": None, "outcome_assignment_revision": None, "outcome": None}
    settled = {"status": "submitted", "blocker": None, "review_state": "pending", "outcome_id": outcome["id"], "outcome_assignment_revision": 1, "outcome": outcome}

    async def settle(done):
        async with e.db.sessions.begin() as writer:
            work, attempt = await writer.get(AgentWorkRow, e.work["id"]), await writer.get(AgentWorkAttemptRow, outcome["attempt_id"])
            for name, value in (settled if done else running).items():
                setattr(work, name, value)
            attempt.status, attempt.settled_at = ("succeeded", NOW) if done else ("running", None)

    async with e.db.sessions.begin() as writer:
        work = await writer.get(AgentWorkRow, e.work["id"])
        values = {"activation_id": uuid4().hex, "requester_id": e.actor.subject_id, "assignment_revision": 1, "instance_generation": 1, "definition_revision": work.definition_revision, "request": {}}
        writer.add(AgentWorkAttemptRow(id=outcome["attempt_id"], work_id=work.id, status="running", created_at=NOW, **values))
        (await writer.get(HumanInputRequestRow, e.request["id"])).state = "closed"
        (await writer.get(HumanInputRequestRow, e.request["id"])).closed_reason = "superseded"
    await settle(False)
    source = reader(e)
    cursor = await source.open_list(e.link)
    execute, asked, before, seen = AsyncSession.execute, [], [], set()

    async def settles(session, *args, **kwargs):
        asked.append(True)
        if len(asked) == before[0]:
            await settle(True)
        return await execute(session, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", settles)
    for number in range(1, 200):
        before[:] = [-1]
        await settle(False)
        asked.clear()
        before[:] = [number]
        try:
            shown = {detail.record["id"]: detail.record for detail in (await source.read_page(e.link, cursor)).details}[e.work["id"]]
        except AuthorityUnavailable:
            seen.add("refused")
        else:
            seen.add((shown["status"], shown["attempt"]["status"]))
        if len(asked) < number:
            break
    assert {("open", "running"), ("submitted", "succeeded")} <= seen <= {("open", "running"), ("submitted", "succeeded"), "refused"}


async def more_items(e, count, *, asked=True):
    """Open items like the first one, each with its question."""
    async with e.db.sessions.begin() as writer:
        request = await writer.scalar(select(HumanInputRequestRow).order_by(HumanInputRequestRow.created_at).limit(1))
        work = await writer.get(AgentWorkRow, request.work_id)
        for index in range(count):
            work_id, request_id, basis = uuid4().hex, uuid4().hex, uuid4().hex
            when = work.created_at + timedelta(milliseconds=index + 1)

            writer.add(like(work, id=work_id, created_at=when, blocker={**work.blocker, "id": basis}))
            await writer.flush()
            if asked:
                writer.add(like(request, id=request_id, work_id=work_id, basis_id=basis, created_at=when))


class Chat:
    """One person who writes and presses. ``taken`` holds the queries of each thing they did, until its answer was sent."""

    def __init__(self, e):
        self.e, self.last, self.taken = e, 7000, {}

    def next(self):
        self.last += 1
        return self.last

    async def list(self):
        e, before = self.e, datetime.now(UTC) + timedelta(seconds=1)
        # What was made just now belongs to the list.
        e.clock.advance(max(5, (before - e.clock.now()).total_seconds()))
        with queries(e, self.taken, "list"):
            assert await e.channel.handle_update(make_update(self.next(), account=e.link.chat_id, text="/work"))
            await self._answered()

    async def _answered(self, *, cleanup=False, answer=True):
        e = self.e
        await e.channel._drain_ingress()
        if cleanup:
            e.channel.bot.request.enqueue("editMessageReplyMarkup", result=True)
            e.clock.advance(10)
            assert await e.sender.tick() == 1
            await e.sender.drain()
        if answer:
            self.shown = self.next()
            await dispatch(e, self.shown)
            async with e.db.sessions() as session:
                row = await session.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.message_id == self.shown))
            assert row is not None and row.state == "sent", e.dispatch_errors
            e.identity = row.id
        assert not e.dispatch_errors, e.dispatch_errors

    async def press(self, name, button, **kwargs):
        e = self.e
        assert button is not None, name
        e.clock.advance(5)
        e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        with queries(e, self.taken, name):
            assert await e.channel.handle_update(press(e, self.next(), button.id, message_id=self.shown))
            await self._answered(**kwargs)

    async def open(self, work_id):
        async with self.e.db.sessions() as session:
            button = await session.scalar(
                select(TelegramCallbackRow).where(TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == self.e.identity, TelegramCallbackRow.kind == "work_details", TelegramCallbackRow.target_id == work_id)
            )
        await self.press("open", button)

    async def done(self, button):
        """The act of the button is done, and nothing it left behind is sent into what is counted next."""
        async with self.e.db.sessions.begin() as writer:
            assert (await writer.get(TelegramActRow, button.id)).state == "done"
            await writer.execute(update(TelegramOutboxRow).where(TelegramOutboxRow.state == "pending").values(state="skipped", skip_reason="superseded"))


async def leads_the_list(e, work_id):
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(AgentWorkRow).where(AgentWorkRow.id == work_id).values(created_at=NOW))


def steady(taken, most, *, a_pass=None):
    """Not one query more for each item that is shown, and no more than ``most``: a higher number is a wait for a person.

    A list of fifty shows ten, nine more than a list of one. ``a_pass`` names
    the action into which a pass of the sender may fall, and its queries.
    """
    for name, (_warm, one, fifty) in taken.items():
        assert fifty - one - (a_pass or {}).get(name, 0) < 9, f"{name} asks more often for more items: {one} queries for one, {fifty} for fifty"
        assert one <= most[name], f"{name} takes {one} queries"


async def test_opening_and_answering_ask_as_often_for_fifty_items_as_for_one(work_delivery):
    from test_telegram_work_actions import management_request

    e = work_delivery
    owner = await installed_work_runtime(e)
    chat = Chat(e)
    try:
        for turn in range(3):
            if turn == 2:
                await more_items(e, 49)
            work, _request, _seen = await management_request(e, "review")
            await leads_the_list(e, work["id"])
            await chat.list()
            await chat.open(work["id"])
            await chat.press("open the review", await selected(e, "accept_open"), cleanup=True)
            confirm = await selected(e, "accept_confirm")
            await chat.press("answer the review", confirm, answer=False)
            await chat.done(confirm)
        steady(chat.taken, {"list": 400, "open": 330, "open the review": 740, "answer the review": 360}, a_pass={"open the review": 24})
    finally:
        await owner.stop()


async def test_starting_a_task_asks_as_often_with_fifty_items_as_with_one(work_delivery, monkeypatch):
    from test_telegram_work_start import prepare_startable

    e = work_delivery
    owner = await installed_work_runtime(e)
    e.acts, chat = owner.host.acts, Chat(e)
    await prepare_startable(e, monkeypatch)
    try:
        for turn in range(3):
            if turn == 2:
                # Without questions: what waits for an answer comes first in the list.
                await more_items(e, 49, asked=False)
            work = await e.human.work.delegate(actor=e.actor, instance_id=e.instance.id, request=DelegateWork(operation_id=uuid4().hex, objective="Start me", success_criteria="Done"))
            await leads_the_list(e, work["id"])
            await chat.list()
            await chat.open(work["id"])
            start = await selected(e, "work_start")
            await chat.press("start", start, answer=False)
            await chat.done(start)
        steady({"start": chat.taken["start"]}, {"start": 400})
    finally:
        await owner.stop()


async def test_a_message_asks_as_often_with_fifty_items_as_with_one(work_delivery, monkeypatch):
    from test_telegram_chat_turns import controlled_execution, terminal, until

    e = work_delivery
    owner = await installed_work_runtime(e)
    e.services, e.request = owner.host, e.channel.bot.request
    turns, state, _reached = await controlled_execution(e, monkeypatch)
    chat = Chat(e)
    try:
        for turn in range(3):
            if turn == 2:
                await more_items(e, 49)
            e.clock.advance(5)
            e.request.enqueue("sendChatAction", result=True)
            with queries(e, chat.taken, "message"):
                assert await e.channel.handle_update(make_update(chat.next(), account=e.link.chat_id, text="Explain the references"))
                await until(lambda expected=turn + 1: state.posts == expected)
            current = next(iter(turns._turns.values()))
            state.terminal = terminal(current.record)
            current.wake.set()
            await until(lambda: not turns._turns)
            state.terminal = None
        steady(chat.taken, {"message": 340})
    finally:
        await turns.stop()
        await owner.stop()

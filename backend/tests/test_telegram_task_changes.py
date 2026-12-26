"""Asking in Telegram for changes to what a repeating task reported: press, type, confirm, send."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from _telegram_bot_test_support import ManualClock, update_payload
from _telegram_repository_test_support import db as db
from sqlalchemy import func, select
from telegram import Update
from test_telegram_bot_adapter import message as answers
from test_telegram_callback_commands import press
from test_telegram_task_attempts import in_language, timed
from test_telegram_work_callback_dispatch import install_dispatch
from test_telegram_work_file_exports import work_exports as work_exports
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.render import render_plain
from app.telegram_bots.task_changes import TaskChanges
from app.telegram_bots.texts import catalog
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskPieceRow
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow

BASE_URL = "https://app.example.test"
NOTE = "Leave out the <old> & closed shops"


class Chat:
    """The owner's chat with the synth, after one time of the task was reported."""

    def __init__(self, e, work_id):
        self.e, self.work_id, self.last, self.updates = e, work_id, 3000, 5000
        self.services = e.channel._services

    async def deliver(self):
        """Everything that waits goes out; returns what Telegram's client was given."""
        calls = self.e.channel.bot.request.calls
        before = len(calls)
        for _ in range(4):
            self.e.clock.advance(3)
            self.last += 1
            answers(self.e.channel.bot.request, identity=self.last)
            answers(self.e.channel.bot.request, "editMessageText", identity=self.last)
            self.e.channel.bot.request.enqueue("editMessageReplyMarkup", result=True)
            await self.e.sender.tick()
            await self.e.sender.drain()
        assert not self.e.dispatch_errors, self.e.dispatch_errors
        return [call for call in calls[before:] if call.endpoint in {"sendMessage", "editMessageText"}]

    async def texts(self):
        return [call.parameters["text"] for call in await self.deliver()]

    async def button(self, kind):
        """The newest button of this kind that can still be pressed."""
        async with self.e.db.sessions() as reader:
            return await reader.scalar(
                select(TelegramCallbackRow).where(TelegramCallbackRow.kind == kind, TelegramCallbackRow.consumed_at.is_(None)).order_by(TelegramCallbackRow.created_at.desc(), TelegramCallbackRow.message_id.desc()).limit(1)
            )

    async def press(self, row, *, update=None):
        self.updates += 1
        self.e.channel.bot.request.enqueue("answerCallbackQuery", result=True)
        assert await self.e.channel.handle_update(press(self.e, update or self.updates, row.id, message_id=row.message_id))
        await self.e.channel._drain_ingress()

    def update(self, *, reply_to=None, **content):
        self.updates += 1
        payload = update_payload(self.updates, message_id=self.updates, account=self.e.link.telegram_user_id, text="x")
        payload["message"].pop("text")
        payload["message"].update(content)
        if reply_to is not None:
            payload["message"]["reply_to_message"] = {"message_id": reply_to, "date": 1_893_456_000, "chat": {"id": self.e.link.chat_id, "type": "private"}, "text": "What should change?"}
        return Update.de_json(payload, self.e.channel.bot)

    async def say(self, text=NOTE, **more):
        update = self.update(text=text, **more)
        assert await self.e.channel.handle_update(update)
        await self.e.channel._drain_ingress()
        return update

    async def asked(self):
        """Up to the open prompt."""
        await self.press(await self.button("changes_open"))
        (call,) = await self.deliver()
        return call

    async def written(self, text=NOTE):
        """Up to the note that waits for its confirmation."""
        await self.asked()
        await self.say(text)
        return (await self.deliver())[-1]

    async def changes(self):
        async with self.e.db.sessions() as reader:
            return await reader.scalar(select(func.count()).select_from(AgentWorkEventRow).where(AgentWorkEventRow.action == "changes_requested"))

    async def work(self):
        async with self.e.db.sessions() as reader:
            return await reader.get(AgentWorkRow, self.work_id)

    async def newer(self, *, status="succeeded"):
        """The task ran again, and this is what came of it."""
        async with self.e.db.sessions.begin() as writer:
            old = await writer.get(AgentWorkRow, self.work_id)
            attempt = await writer.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == self.work_id))
            fresh = {column.key: getattr(old, column.key) for column in AgentWorkRow.__mapper__.column_attrs}
            writer.add(AgentWorkRow(**{**fresh, "id": "f" * 32, **({} if status == "succeeded" else {"status": "open", "review_state": "none", "outcome_id": None, "outcome": None, "outcome_assignment_revision": None})}))
            await writer.flush()
            tried = {column.key: getattr(attempt, column.key) for column in AgentWorkAttemptRow.__mapper__.column_attrs}
            writer.add(AgentWorkAttemptRow(**{**tried, "id": "e" * 32, "work_id": "f" * 32, "activation_id": "d" * 32, "run_id": "newer-run", "status": status}))
            writer.add(ScheduledTaskRunRow(id="time-2", task_id="task-1", thread_id="", scheduled_for=datetime.now(UTC), trigger="scheduled", status="success", occurrence_seq=2))
            await writer.flush()
            writer.add(ScheduledTaskPieceRow(occurrence_id="time-2", task_id="task-1", work_id="f" * 32, repeats=True, due_at=datetime.now(UTC)))


async def reported(e, monkeypatch, *, repeats=True):
    from test_telegram_work_control_admission import admissions
    from test_telegram_work_event_intents import activate, setup

    from app.telegram_bots.callbacks import Prompts
    from app.telegram_bots.files import FileBytesBudget
    from app.telegram_bots.result_notice_delivery import ResultNoticePlans, ResultNoticeSources
    from app.telegram_bots.result_notice_sources import ResultNoticeReader
    from app.telegram_bots.settings_prompts import SettingsPrompts
    from app.telegram_bots.work_outcome_delivery import WorkOutcomePlans
    from deerflow.agent_instances.work_execution_contract import ReportWork

    e.live.config.model_extra["telegram_bots"] = {**(e.live.config.model_extra.get("telegram_bots") or {}), "public_base_url": BASE_URL}
    _peer, worker = await setup(e)
    work, execution, scope, run = await activate(e)
    async with e.db.sessions.begin() as writer:
        (await writer.get(AgentWorkRow, work["id"])).review_required = False
    options = {} if repeats else {"schedule_type": "once"}
    await timed(e, monkeypatch, work_id=work["id"], time={"status": "running", "occurrence_seq": 1}, **options)
    current = (await scope.context(execution))["work"]
    await scope.report(execution, ReportWork(operation_id=uuid4().hex, expected_revision=current["revision"], action="outcome", statement="All is well"))
    run.status = "success"
    await scope.finish(execution, run, settled=True)
    await worker.tick()
    services = e.channel._services
    async with e.db.sessions.begin() as writer:
        for row in await writer.scalars(select(TelegramOutboxRow)):
            if row.class_ == "result" and row.work_id == work["id"]:
                identity = row.id
            else:
                row.state = "sent"
    e.clock = ManualClock(services.outbox.clock())
    services.outbox.clock = services.callbacks.clock = e.clock.now
    e.channel._now = e.clock.now
    services.file_bytes_budget = FileBytesBudget(services.config.files.in_memory_max_bytes)
    services.acts = admissions(e).acts
    services.prompts = Prompts(services.callbacks)
    install_dispatch(e, WorkOutcomePlans(e.plans, services.acts))
    services.settings_prompts = SettingsPrompts(services)
    services.task_changes = TaskChanges(services)
    plans = ResultNoticePlans(reader=ResultNoticeReader(work=e.human.work, authority=e.live.authority, links=e.db.links), outbox=services.outbox, callbacks=services.callbacks)
    services.result_notice_sources = ResultNoticeSources(plans)
    assert await plans.materialize(e.link, identity)
    return Chat(e, work["id"])


@pytest_asyncio.fixture
async def chat(work_delivery, monkeypatch):
    chat = await reported(work_delivery, monkeypatch)
    chat.result = (await chat.deliver())[-1]
    return chat


def buttons(call):
    return [button for line in (call.parameters.get("reply_markup") or {}).get("inline_keyboard", []) for button in line]


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
async def test_press_type_confirm_send(work_delivery, monkeypatch, locale):
    e = work_delivery
    await in_language(e, locale)
    chat = await reported(e, monkeypatch)
    (result,) = await chat.deliver()
    name, english = e.instance.name, locale == "en-US"
    assert [button["text"] for button in buttons(result)] == (["Request changes", "Open in HartMesh"] if english else ["要求修改", "在 HartMesh 中打开"])
    assert buttons(result)[1]["url"] == f"{BASE_URL}/workspace/instances?instance={e.instance.id}&work={chat.work_id}"
    prompt = await chat.asked()
    assert prompt.parameters["text"] == (
        f"What should change? {name} gets this with the task.\nThis changes the result of today only. To change what it does every time, edit the scheduled task."
        if english
        else f"需要修改什么？{name} 会随任务一起收到此内容。\n这只会修改今天的结果。要更改每次执行的内容，请编辑定时任务。"
    )
    assert prompt.parameters["reply_markup"]["force_reply"] is True
    await chat.say()
    card = (await chat.deliver())[-1]
    assert "Leave out the &lt;old&gt; &amp; closed shops" in card.parameters["text"]
    assert [button["text"] for button in buttons(card)] == (["Request these changes", "Edit note", "Discard"] if english else ["请求这些修改", "编辑备注", "丢弃"])
    # Typing sends nothing: only the button does.
    assert await chat.changes() == 0
    await chat.press(await chat.button("changes_confirm"))
    assert await chat.changes() == 1
    work = await chat.work()
    assert (work.status, work.outcome) == ("open", None)
    async with e.db.sessions() as reader:
        event = await reader.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.action == "changes_requested"))
        assert (event.request["note"], event.actor_id) == (NOTE, e.link.owner_user_id)
    saved = (await chat.deliver())[-1]
    assert saved.parameters["text"].startswith("Changes requested: " if english else "已请求修改：")
    assert [button["text"] for button in buttons(saved)] == (["Resume", "Open in HartMesh"] if english else ["恢复执行", "在 HartMesh 中打开"])


@pytest.mark.asyncio
async def test_a_result_that_waits_for_a_review_or_comes_once_has_no_such_button(work_delivery, monkeypatch):
    chat = await reported(work_delivery, monkeypatch, repeats=False)
    (result,) = await chat.deliver()
    assert buttons(result) == []


@pytest.mark.asyncio
async def test_a_synth_whose_messages_say_nothing_shows_the_buttons_only_with_the_result(work_delivery, monkeypatch):
    from deerflow.persistence.telegram_bots.model import TelegramInstancePolicyRow

    e = work_delivery
    async with e.db.sessions.begin() as writer:
        writer.add(TelegramInstancePolicyRow(instance_id=e.instance.id, policy="protected", updated_by=e.link.owner_user_id, updated_at=datetime.now(UTC)))
    chat = await reported(e, monkeypatch)
    (result,) = await chat.deliver()
    assert [button["text"] for button in buttons(result)] == ["Show"]
    await chat.press(await chat.button("reveal"))
    shown = (await chat.deliver())[-1]
    assert [button["text"] for button in buttons(shown)] == ["Request changes", "Open in HartMesh"]
    card = await chat.written()
    assert card.parameters["protect_content"] is True


@pytest.mark.asyncio
async def test_the_same_press_twice_sends_once(chat):
    await chat.written()
    confirm = await chat.button("changes_confirm")
    await chat.press(confirm)
    await chat.press(confirm)
    assert await chat.changes() == 1
    said = await chat.texts()
    assert len([text for text in said if text.startswith("Changes requested")]) == 1 and len(said) == 1


@pytest.mark.asyncio
async def test_a_second_press_on_the_result_asks_again_and_takes_one_answer(chat):
    await chat.asked()
    await chat.asked()
    await chat.say()
    await chat.deliver()
    async with chat.e.db.sessions() as reader:
        assert await reader.scalar(select(func.count()).select_from(TelegramCallbackRow).where(TelegramCallbackRow.kind == "changes_confirm")) == 1


SINCE = [
    ("succeeded", "A newer result has come since. Ask for changes to that one.", "之后已有更新的结果。请对最新的结果提出修改。"),
    ("running", "The task has run again since and is being worked on. Wait for the new result.", "任务之后又执行了，目前正在处理。请等待新的结果。"),
]


def test_the_words_for_an_earlier_result_and_for_what_is_not_typed():
    """A chat and the page use the same words for a task that made something newer."""
    said = {
        "newer.done": ("A newer result has come since. Reopen that one if it has to change.", "之后已有更新的结果。如需修改，请重新打开最新的结果。"),
        "newer.question": ("The task has run again since and asks a question. Answer that one first.", "任务之后又执行了，并提出了一个问题。请先回答那个问题。"),
        "newer.resume": ("The task has run again since and waits for “Resume”. Go on with the newer one.", "任务之后又执行了，正在等待“恢复执行”。请从较新的一次继续。"),
        "newer.unfinished": ("The task has run again since and did not finish. Resume that one, or run the task again.", "任务之后又执行了，但未完成。请恢复那一次，或重新执行任务。"),
        "newer.stopped": ("The task has run again since and was stopped. Run it again if you still need a result.", "任务之后又执行了，但已停止。如果仍需要结果，请重新执行。"),
        "newer.coming": ("The task is about to run again. Wait for the new result.", "任务即将再次执行。请等待新的结果。"),
        "changes_typed": ("Type what should change, or open the result in Example.", "请输入需要修改的内容，或在 Example 中打开结果。"),
    }
    for key, words in said.items():
        assert tuple(render_plain("task." + key, locale, product="Example") for locale in ("en", "zh-CN")) == words
    assert not [key for key, text in catalog("en").items() if key.startswith("task.") and "piece" in text]


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["press", "type", "confirm"])
@pytest.mark.parametrize(("status", "en", "zh"), SINCE)
async def test_a_newer_piece_in_between_is_answered_with_its_sentence(chat, step, status, en, zh):
    if step == "press":
        await chat.newer(status=status)
        await chat.press(await chat.button("changes_open"))
    elif step == "type":
        await chat.asked()
        await chat.newer(status=status)
        await chat.say()
    else:
        await chat.written()
        await chat.newer(status=status)
        await chat.press(await chat.button("changes_confirm"))
    assert (await chat.texts())[-1] == en
    assert await chat.changes() == 0
    if step == "press":
        await in_language(chat.e, "zh-CN")
        await chat.press(await chat.button("changes_open"))
        assert (await chat.texts())[-1] == zh


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["press", "type", "confirm"])
async def test_only_the_synths_owner_asks_for_changes(chat, step):
    e = chat.e

    async def another_owner():
        async with e.db.sessions.begin() as writer:
            (await writer.get(AgentInstanceRow, e.instance.id)).owner_id = "somebody-else"
            await e.db.hold(writer, e.instance.id, e.link.owner_user_id, "shared")

    if step == "press":
        await another_owner()
        await chat.press(await chat.button("changes_open"))
    elif step == "type":
        await chat.asked()
        await another_owner()
        await chat.say()
    else:
        await chat.written()
        await another_owner()
        await chat.press(await chat.button("changes_confirm"))
    assert await chat.changes() == 0
    assert (await chat.texts())[-1] == "Only the person whose task this is can ask for changes."


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["press", "confirm", "sending"])
async def test_a_paused_synth_says_so_while_it_is_paused(chat, monkeypatch, step):
    """Other messages of its bot wait until it is resumed. What somebody types is answered by the chat itself."""
    e, whole = chat.e, chat.services.acts.work.command

    async def pause():
        async with e.db.sessions.begin() as writer:
            (await writer.get(AgentInstanceRow, e.instance.id)).status = "suspended"

    async def paused_meanwhile(**kwargs):
        await pause()
        return await whole(**kwargs)

    if step == "press":
        await pause()
        await chat.press(await chat.button("changes_open"))
    else:
        await chat.written()
        if step == "confirm":
            await pause()
        else:
            monkeypatch.setattr(chat.services.acts.work, "command", paused_meanwhile)
        await chat.press(await chat.button("changes_confirm"))
    assert await chat.changes() == 0
    assert await chat.texts() == [f"{e.instance.name} is paused. {e.instance.name}'s owner can resume it on the web."]


@pytest.mark.asyncio
async def test_a_result_somebody_already_sent_back_is_not_sent_back_again(chat):
    await chat.written()
    async with chat.e.db.sessions.begin() as writer:
        work = await writer.get(AgentWorkRow, chat.work_id)
        work.status, work.review_state, work.revision, work.assignment_revision = "open", "none", work.revision + 1, work.assignment_revision + 1
        work.outcome_id = work.outcome = work.outcome_assignment_revision = None
    await chat.press(await chat.button("changes_confirm"))
    assert await chat.changes() == 0
    assert (await chat.texts())[-1] == "This result has changed since. Open it to see how it stands now."


OTHER = {
    "voice": {"voice": {"file_id": "v", "file_unique_id": "v", "duration": 3}},
    "picture": {"photo": [{"file_id": "p", "file_unique_id": "p", "width": 10, "height": 10}], "caption": "like this"},
    "file": {"document": {"file_id": "d", "file_unique_id": "d", "file_name": "prices.txt"}},
    "sticker": {"sticker": {"file_id": "s", "file_unique_id": "s", "width": 10, "height": 10, "is_animated": False, "is_video": False, "type": "regular"}},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", OTHER)
@pytest.mark.parametrize("reply", [False, True])
async def test_what_is_not_typed_is_told_so_and_the_prompt_stays_open(chat, kind, reply):
    await chat.asked()
    prompt = await chat.services.prompts.current(chat.e.link, chat.e.link.chat_id, None)
    assert await chat.e.channel.handle_update(chat.update(reply_to=prompt.message_id if reply else None, **OTHER[kind]))
    await chat.e.channel._drain_ingress()
    assert await chat.texts() == ["Type what should change, or open the result in HartMesh."]
    assert (await chat.services.prompts.current(chat.e.link, chat.e.link.chat_id, None)).id == prompt.id
    await chat.say()
    assert NOTE.split("<")[0] in (await chat.texts())[-1]


@pytest.mark.asyncio
async def test_an_album_is_told_once(chat):
    await chat.asked()
    for _ in range(3):
        assert await chat.e.channel.handle_update(chat.update(media_group_id="album", **OTHER["picture"]))
        await chat.e.channel._drain_ingress()
    assert len(await chat.texts()) == 1


@pytest.mark.asyncio
async def test_an_answer_to_a_closed_prompt_is_told_so(chat):
    await chat.asked()
    prompt = await chat.services.prompts.current(chat.e.link, chat.e.link.chat_id, None)
    chat.e.clock.advance(chat.services.config.prompts.ttl_seconds + 5)
    await chat.say(reply_to=prompt.message_id)
    (call,) = await chat.deliver()
    assert call.parameters["text"] == "That question is closed, so this was not used as the answer. Reopen the question, send this as a new message, or discard it."
    assert await chat.changes() == 0
    # Reopening asks the same again, for the same result.
    await chat.press(await chat.button("prompt_reopen"))
    assert (await chat.texts())[-1].startswith("What should change?")
    await chat.say()
    await chat.deliver()
    await chat.press(await chat.button("changes_confirm"))
    assert await chat.changes() == 1


@pytest.mark.asyncio
async def test_a_note_can_be_written_again_or_discarded(chat):
    await chat.written("First thought")
    await chat.press(await chat.button("changes_open"))
    assert (await chat.texts())[-1].startswith("What should change?")
    await chat.say("Second thought")
    card = (await chat.deliver())[-1]
    assert "Second thought" in card.parameters["text"] and "First thought" not in card.parameters["text"]
    await chat.press(await chat.button("dismiss"))
    assert (await chat.texts())[-1] == "Discarded. Nothing was saved or sent."
    assert await chat.changes() == 0
    # The result itself still offers it.
    assert (await chat.written("Third thought")).parameters["text"].count("Third thought") == 1


@pytest.mark.asyncio
async def test_a_note_as_long_as_telegram_allows_goes_through_whole(chat):
    note = "x" * 4096
    card = await chat.written(note)
    assert card.parameters["text"] == "Your note above is kept and has not been sent. Request these changes to the result?"
    await chat.press(await chat.button("changes_confirm"))
    async with chat.e.db.sessions() as reader:
        assert (await reader.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.action == "changes_requested"))).request["note"] == note
    assert (await chat.texts())[-1] == f"Changes requested, as in your note above. {chat.e.instance.name} has not started on them."


@pytest.mark.asyncio
@pytest.mark.parametrize("step", ["press", "confirm", "sending"])
async def test_an_account_that_may_not_write_asks_for_nothing(chat, monkeypatch, step):
    from app.telegram_bots import task_changes

    async def reads(*args, **kwargs):
        return frozenset({"agents:read"})

    async def prepared(*args):
        async def check(*, session):
            return await reads(), ("owner", "allowed", 1, "")

        return check

    if step == "press":
        monkeypatch.setattr(task_changes, "ceilings", reads)
        await chat.press(await chat.button("changes_open"))
    else:
        await chat.written()
        monkeypatch.setattr(task_changes, *(("ceilings", reads) if step == "confirm" else ("prepare_attention", prepared)))
        await chat.press(await chat.button("changes_confirm"))
    assert await chat.changes() == 0
    assert (await chat.texts())[-1] == "Your account does not have the permission for this. Ask an administrator."


class Killed(BaseException):
    """The process ended here."""


@pytest.mark.asyncio
@pytest.mark.parametrize("moment", ["before", "after"])
async def test_a_restart_after_the_confirmation_sends_the_note_once(chat, monkeypatch, moment):
    await chat.written()
    work, whole = chat.services.acts.work, chat.services.acts.work.command

    async def killed(**kwargs):
        if moment == "after":
            await whole(**kwargs)
        raise RuntimeError("connection lost")

    monkeypatch.setattr(work, "command", killed)
    await chat.press(await chat.button("changes_confirm"))
    assert await chat.changes() == (moment == "after")
    assert await chat.texts() == []
    monkeypatch.setattr(work, "command", whole)
    # The next process has only what was saved.
    chat.services.task_changes = TaskChanges(chat.services)
    chat.services.channel = lambda link_id: chat.e.channel
    chat.e.clock.advance(120)
    await chat.services.task_changes.tick()
    await chat.services.task_changes.tick()
    assert await chat.changes() == 1
    said = await chat.texts()
    assert len(said) == 1 and said[0].startswith("Changes requested")
    async with chat.e.db.sessions() as reader:
        assert [row.state for row in await reader.scalars(select(TelegramActRow))] == ["done"]


@pytest.mark.asyncio
async def test_changes_that_cannot_be_sent_for_an_hour_are_told_so(chat, monkeypatch):
    await chat.written()

    async def lost(**kwargs):
        raise RuntimeError("connection lost")

    monkeypatch.setattr(chat.services.acts.work, "command", lost)
    await chat.press(await chat.button("changes_confirm"))
    chat.services.channel = lambda link_id: chat.e.channel
    chat.e.clock.advance(3700)
    await chat.services.task_changes.tick()
    assert await chat.texts() == ["Your changes were not sent. Press Request changes under the result again."]
    monkeypatch.undo()
    assert await chat.changes() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("bound", [True, False])
async def test_a_note_waits_for_its_bot_but_not_for_another_chat(chat, monkeypatch, bound):
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow

    await chat.written()
    work, whole = chat.services.acts.work, chat.services.acts.work.command

    async def lost(**kwargs):
        raise RuntimeError("connection lost")

    monkeypatch.setattr(work, "command", lost)
    await chat.press(await chat.button("changes_confirm"))
    monkeypatch.setattr(work, "command", whole)
    chat.services.channel = lambda link_id: None
    if not bound:
        async with chat.e.db.sessions.begin() as writer:
            (await writer.get(TelegramBotLinkRow, chat.e.link.id)).binding_generation += 1
    for _ in range(2):
        chat.e.clock.advance(3700)
        await chat.services.task_changes.tick()
    async with chat.e.db.sessions() as reader:
        assert [row.state for row in await reader.scalars(select(TelegramActRow))] == ["pending" if bound else "refused"]
    if bound:
        chat.services.channel = lambda link_id: chat.e.channel
        chat.e.clock.advance(400)
        await chat.services.task_changes.tick()
        assert (await chat.texts())[0].startswith("Changes requested")
    assert await chat.changes() == bound


@pytest.mark.asyncio
@pytest.mark.parametrize("work_exports", ["done_event"], indirect=True)
@pytest.mark.parametrize("repeats", [True, False])
async def test_a_result_opened_from_a_summary_has_the_same_buttons(work_exports, monkeypatch, repeats):
    from test_telegram_digest_item_families import one_member_digest, open_item
    from test_telegram_result_notice_delivery import prepare

    from app.telegram_bots.result_notice_delivery import ResultNoticeSources
    from app.telegram_bots.work_digest_items import DigestItems

    e = work_exports
    results, member = await prepare(e)
    async with e.db.sessions() as reader:
        work_id = (await reader.get(TelegramOutboxRow, member)).work_id
    if repeats:
        await timed(e, monkeypatch, work_id=work_id)
    digests, _batch, callback = await one_member_digest(e, member, results=results.reader)
    items = DigestItems(digests=digests, requests=e.plans, results=results)
    e.channel._services.result_notice_sources = ResultNoticeSources(results, navigation=items.navigation)
    identity = await open_item(e, items, callback)
    answers(e.channel.bot.request, "sendDocument", identity=6601)
    answers(e.channel.bot.request, identity=6602)
    for _ in range(2):
        e.delivery_clock.advance(2)
        assert await e.sender.tick() == 1
        await e.sender.drain()
    assert not e.dispatch_errors, e.dispatch_errors
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramOutboxRow, identity)
        assert row.state == "sent"
        kinds = set(await reader.scalars(select(TelegramCallbackRow.kind).where(TelegramCallbackRow.message_id == 6602)))
        assert ("changes_open" in kinds) is repeats


@pytest.mark.asyncio
async def test_a_typed_note_keeps_its_prompt_until_it_is_settled(chat, monkeypatch):
    from app.telegram_bots.retention import settings_prompt_dependencies

    await chat.asked()

    async def killed(*args, **kwargs):
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(chat.services.task_changes, "_apply", killed)
        with pytest.raises(Killed):
            await chat.services.task_changes.handle(chat.e.channel, chat.update(text=NOTE), captured_link=chat.e.link)
    prompt = await chat.button("prompt")
    async with chat.e.db.sessions() as reader:
        assert prompt.id in {identity for identity, _anchor in await settings_prompt_dependencies(reader)}


@pytest.mark.asyncio
async def test_a_restart_between_the_typed_note_and_its_card_loses_nothing(chat, monkeypatch):
    from types import SimpleNamespace

    await chat.asked()
    owner = chat.services.task_changes

    async def killed(*args, **kwargs):
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(owner, "_apply", killed)
        update = chat.update(text=NOTE)
        with pytest.raises(Killed):
            await owner.handle(chat.e.channel, update, captured_link=chat.e.link)
    assert await chat.texts() == []
    fresh = TaskChanges(chat.services)
    async with chat.e.db.sessions() as reader:
        from app.telegram_bots.inbox import InboxRow

        mark = InboxRow.from_row(await reader.get(TelegramInboundMarkRow, (chat.e.link.id, update.message.message_id, update.message.chat_id)))
    guard = chat.services.commands._guard(chat.e.channel, chat.e.link)
    for _ in range(2):
        assert await fresh.recover(chat.e.channel, chat.e.link, SimpleNamespace(origins=(mark,)), guard=guard)
    said = await chat.texts()
    assert len(said) == 1 and "Leave out the" in said[0]
    assert await chat.changes() == 0


@pytest.mark.asyncio
async def test_buttons_of_a_note_end_after_a_day(chat):
    await chat.written()
    confirm = await chat.button("changes_confirm")
    chat.e.clock.advance(timedelta(hours=25).total_seconds())
    await chat.press(confirm)
    assert await chat.changes() == 0

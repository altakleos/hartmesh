"""Going on in Telegram with the changes a repeating task's result was sent back with."""

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_task_attempts import in_language
from test_telegram_task_changes import buttons, reported
from test_telegram_work_file_exports import work_exports as work_exports
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.task_changes import TaskChanges
from app.telegram_bots.work_event_intents import WorkEventIntents
from app.telegram_bots.work_event_reader import WorkEventReader
from deerflow.agent_instances.contract import Refusal
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramOutboxRow

WAITS = 'Too much is running at once. "Report findings" starts as soon as there is room, within two minutes.'
GAVE_UP = 'Still busy after two minutes, so "Report findings" did not start.'


async def sent_back(e, monkeypatch):
    """Up to the message that says the changes were asked for."""
    from app.gateway.routers import agent_instances
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    chat = await reported(e, monkeypatch)
    await chat.deliver()
    monkeypatch.setattr(agent_instances, "get_agents_api_config", lambda: type("Config", (), {"enabled": True})())
    e.human.agents.residents = None
    manager, e.launches, e.full = RunManager(store=MemoryRunStore()), [], None

    async def launch(body, thread_id, request, *, idempotency_key, require_existing_thread, work_attempt):
        e.launches.append(work_attempt.work_id)
        return await manager.create_or_reject(thread_id, body.assistant_id, user_id=e.link.owner_user_id, idempotency_key=idempotency_key, metadata={"agent_work_id": work_attempt.work_id, "agent_work_attempt_id": work_attempt.attempt_id})

    monkeypatch.setattr("app.gateway.services.start_run", launch)
    from app.gateway import work_execution

    start = work_execution.activate_work

    async def room(*args, **kwargs):
        if e.full is not None:
            raise Refusal("There is no room", reason=e.full)
        return await start(*args, **kwargs)

    monkeypatch.setattr(work_execution, "activate_work", room)
    chat.services.channel = lambda link_id: e.channel
    await chat.written()
    await chat.press(await chat.button("changes_confirm"))
    chat.saved = (await chat.deliver())[-1]
    return chat


@pytest_asyncio.fixture
async def chat(work_delivery, monkeypatch):
    return await sent_back(work_delivery, monkeypatch)


async def attempts(chat):
    async with chat.e.db.sessions() as reader:
        return [row.status for row in await reader.scalars(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == chat.work_id).order_by(AgentWorkAttemptRow.created_at))]


async def acts(chat):
    async with chat.e.db.sessions() as reader:
        return [row.state for row in await reader.scalars(select(TelegramActRow).order_by(TelegramActRow.created_at))]


def shown(call):
    return [button["text"] for button in buttons(call)]


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
async def test_the_message_about_the_changes_offers_to_go_on(work_delivery, monkeypatch, locale):
    await in_language(work_delivery, locale)
    chat = await sent_back(work_delivery, monkeypatch)
    assert shown(chat.saved) == (["Resume", "Open in HartMesh"] if locale == "en-US" else ["恢复执行", "在 HartMesh 中打开"])


@pytest.mark.asyncio
async def test_one_press_starts_the_work_once(chat):
    resume = await chat.button("work_start")
    await chat.press(resume)
    await chat.press(resume)
    assert chat.e.launches == [chat.work_id]
    assert await attempts(chat) == ["succeeded", "starting"]
    assert await chat.texts() == []
    assert await acts(chat) == ["done", "done"]
    # That it starts is told by the message every start has.
    await WorkEventReader(links=chat.e.db.links, project=WorkEventIntents(links=chat.e.db.links, human=chat.e.human).project).tick()
    async with chat.e.db.sessions() as reader:
        told = [row.payload["work_event_intent"]["key"] for row in await reader.scalars(select(TelegramOutboxRow).where(TelegramOutboxRow.work_id == chat.work_id, TelegramOutboxRow.state == "pending"))]
    assert told == ["status.starting"]


@pytest.mark.asyncio
async def test_a_start_from_the_page_in_between_is_told(chat):
    from uuid import uuid4

    from app.gateway.work_execution import activate_work
    from app.telegram_bots.authority import internal_request
    from deerflow.agent_instances.work_execution_contract import ActivateWork

    work = await chat.work()
    body = ActivateWork(operation_id=uuid4().hex, expected_revision=work.revision, expected_assignment_revision=work.assignment_revision)
    await activate_work(internal_request(chat.services.authority.app, chat.e.link.owner_user_id), instance_id=chat.e.instance.id, work_id=chat.work_id, body=body)
    await chat.press(await chat.button("work_start"))
    (call,) = await chat.deliver()
    assert call.parameters["text"] == f"{chat.e.instance.name} is already working on this."
    assert shown(call) == ["Open in HartMesh"] and len(chat.e.launches) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("why", ["newer", "changed", "paused", "owner"])
async def test_what_stands_in_the_way_is_said_and_nothing_starts(chat, why):
    e, name = chat.e, chat.e.instance.name
    said = {
        "newer": "The task has run again since and is being worked on. Wait for the new result.",
        "changed": "This result has changed since. Open it to see how it stands now.",
        "paused": f"{name} is paused. {name}'s owner can resume it on the web.",
        "owner": f"Only {name}'s owner can do that.",
    }[why]
    if why == "newer":
        await chat.newer(status="running")
    async with e.db.sessions.begin() as writer:
        synth, work = await writer.get(AgentInstanceRow, e.instance.id), await writer.get(AgentWorkRow, chat.work_id)
        if why == "changed":
            work.revision, work.assignment_revision = work.revision + 1, work.assignment_revision + 1
        elif why == "paused":
            synth.status = "suspended"
        elif why == "owner":
            synth.owner_id = "somebody-else"
            await e.db.hold(writer, e.instance.id, e.link.owner_user_id, "shared")
    await chat.press(await chat.button("work_start"))
    assert await chat.texts() == [said]
    assert e.launches == [] and await attempts(chat) == ["succeeded"]


@pytest.mark.asyncio
@pytest.mark.parametrize("held", [{"agents:read", "agents:write"}, {"agents:read", "runs:create"}])
async def test_an_account_that_may_not_start_work_gets_no_button_and_no_start(chat, monkeypatch, held):
    from app.telegram_bots import task_changes

    async def less(*args, **kwargs):
        return frozenset(held)

    monkeypatch.setattr(task_changes, "ceilings", less)
    await chat.press(await chat.button("work_start"))
    assert await chat.texts() == ["Permission to start this assignment is missing. Ask an administrator."]
    assert chat.e.launches == []


@pytest.mark.asyncio
async def test_the_button_is_left_out_for_an_account_that_may_not_start_work(work_delivery, monkeypatch):
    from app.telegram_bots import task_changes

    async def less(*args, **kwargs):
        return frozenset({"agents:read", "agents:write"})

    monkeypatch.setattr(task_changes, "ceilings", less)
    assert shown((await sent_back(work_delivery, monkeypatch)).saved) == ["Open in HartMesh"]


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["busy", "work-limit"])
@pytest.mark.parametrize("room", [True, False])
async def test_a_start_waits_two_minutes_for_room(chat, reason, room):
    chat.e.full = reason
    await chat.press(await chat.button("work_start"))
    (call,) = await chat.deliver()
    assert call.parameters["text"] == WAITS and shown(call) == ["Cancel"]
    told = (await chat.button("cancel_wait")).message_id
    if room:
        chat.e.full = None
    chat.e.clock.advance(20 if room else 130)
    await chat.services.task_changes.tick()
    # There is nothing left to cancel.
    assert await chat.button("cancel_wait") is None
    if room:
        assert await chat.texts() == [] and chat.e.launches == [chat.work_id]
        assert [edit.parameters["message_id"] for edit in chat.e.channel.bot.request.calls if edit.endpoint == "editMessageReplyMarkup"][-1] == told
        return
    (call,) = await chat.deliver()
    assert call.parameters["text"] == GAVE_UP and shown(call) == ["Resume", "Open in HartMesh"]
    # Nothing starts by itself after that, only by another press.
    chat.e.full = None
    chat.e.clock.advance(400)
    await chat.services.task_changes.tick()
    assert chat.e.launches == []
    await chat.press(await chat.button("work_start"))
    assert chat.e.launches == [chat.work_id]


@pytest.mark.asyncio
async def test_a_wait_can_be_cancelled(chat):
    chat.e.full = "busy"
    await chat.press(await chat.button("work_start"))
    assert await chat.texts() == [WAITS]
    cancel = await chat.button("cancel_wait")
    await chat.press(cancel)
    (call,) = await chat.deliver()
    assert (call.endpoint, call.parameters["message_id"], call.parameters["text"], shown(call)) == ("editMessageText", cancel.message_id, "Not started.", ["Open in HartMesh"])
    chat.e.full = None
    chat.e.clock.advance(20)
    await chat.services.task_changes.tick()
    await chat.press(cancel)
    assert chat.e.launches == [] and await attempts(chat) == ["succeeded"] and await acts(chat) == ["done", "refused"]


async def started_on_the_page(chat, status="running"):
    async with chat.e.db.sessions.begin() as writer:
        work = await writer.get(AgentWorkRow, chat.work_id)
        old = await writer.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.work_id == chat.work_id))
        work.revision += 1
        writer.add(AgentWorkAttemptRow(**{**{column.key: getattr(old, column.key) for column in AgentWorkAttemptRow.__mapper__.column_attrs}, "id": "e" * 32, "activation_id": "d" * 32, "run_id": "from-the-page", "status": status}))


@pytest.mark.asyncio
async def test_a_cancel_after_a_start_from_the_page_does_not_say_that_nothing_runs(chat):
    chat.e.full = "busy"
    await chat.press(await chat.button("work_start"))
    await chat.deliver()
    await started_on_the_page(chat)
    cancel = await chat.button("cancel_wait")
    await chat.press(cancel)
    (call,) = await chat.deliver()
    said = (call.endpoint, call.parameters["message_id"], call.parameters["text"], shown(call))
    assert said == ("editMessageText", cancel.message_id, f"{chat.e.instance.name} is already working on this.", ["Open in HartMesh"])
    assert await acts(chat) == ["done", "refused"] and chat.e.launches == []


CANCELLED_LATE = "Further starts were cancelled, but the earlier start may have completed. Open the assignment to check."


@pytest.mark.asyncio
@pytest.mark.parametrize("begun", ["before it is admitted", "already admitted", "before a restart"])
async def test_a_cancel_beside_a_start_that_has_begun_says_so(chat, monkeypatch, begun):
    from app.gateway import work_execution

    chat.e.full = "busy"
    await chat.press(await chat.button("work_start"))
    await chat.deliver()
    cancel, whole = await chat.button("cancel_wait"), work_execution.activate_work

    async def start(*args, **kwargs):
        if begun != "before it is admitted":
            await whole(*args, **kwargs)
        if begun == "before a restart":
            raise RuntimeError("connection lost")
        await chat.press(cancel)
        if begun == "before it is admitted":
            await whole(*args, **kwargs)

    chat.e.full = None
    chat.e.clock.advance(20)
    with monkeypatch.context() as patch:
        patch.setattr(work_execution, "activate_work", start)
        await chat.services.task_changes.tick()
    if begun == "before a restart":
        chat.services.task_changes = TaskChanges(chat.services)
        await chat.press(cancel)
    assert await chat.texts() == [CANCELLED_LATE]
    chat.e.clock.advance(20)
    await chat.services.task_changes.tick()
    assert len(chat.e.launches) == (0 if begun == "before it is admitted" else 1)
    assert await chat.texts() == []


@pytest.mark.asyncio
async def test_a_wait_that_is_over_before_it_was_told_is_not_told(chat):
    chat.e.full = "busy"
    await chat.press(await chat.button("work_start"))
    chat.e.full = None
    chat.e.clock.advance(20)
    await chat.services.task_changes.tick()
    assert await chat.texts() == [] and chat.e.launches == [chat.work_id]


@pytest.mark.asyncio
async def test_a_press_answered_while_it_was_looked_at_again_is_not_started_after_all(chat, monkeypatch):
    """Two looks at the same press: the second is answered while the first still reads it."""
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession

    chat.e.full = "busy"
    await chat.press(await chat.button("work_start"))
    await chat.deliver()
    act_id = (await chat.button("cancel_wait")).payload["act_id"]
    whole, read, go = AsyncSession.get, asyncio.Event(), asyncio.Event()

    async def slowly(self, entity, ident, **kwargs):
        found = await whole(self, entity, ident, **kwargs)
        if entity is TelegramActRow and not kwargs and not read.is_set():
            read.set()
            await go.wait()
        return found

    monkeypatch.setattr(AsyncSession, "get", slowly)
    owner = chat.services.task_changes
    first = asyncio.create_task(owner._send(chat.e.channel, act_id))
    await read.wait()
    chat.e.full = "run-limit"
    await owner._send(chat.e.channel, act_id)
    chat.e.full = None
    go.set()
    await first
    assert chat.e.launches == [chat.work_id] and await chat.texts() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("room", [True, False])
@pytest.mark.parametrize("status", ["running", "stopping"])
async def test_a_start_from_the_page_during_the_wait_is_told(chat, room, status):
    chat.e.full = "busy"
    await chat.press(await chat.button("work_start"))
    await chat.deliver()
    await started_on_the_page(chat, status)
    if room:
        chat.e.full = None
    chat.e.clock.advance(20)
    await chat.services.task_changes.tick()
    (call,) = await chat.deliver()
    name = chat.e.instance.name
    if status == "running":
        assert (call.parameters["text"], shown(call)) == (f"{name} is already working on this.", ["Open in HartMesh"])
    else:
        assert call.parameters["text"].startswith(f"{name}'s last work on this is still being closed.") and shown(call) == ["Resume", "Open in HartMesh"]
    assert chat.e.launches == []


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [20, 130])
@pytest.mark.parametrize("lost", ["permission", "owner"])
async def test_a_right_lost_during_the_wait_is_told_at_once_without_the_button(chat, monkeypatch, seconds, lost):
    from app.telegram_bots import task_changes

    chat.e.full = "busy"
    await chat.press(await chat.button("work_start"))
    await chat.deliver()
    if lost == "permission":

        async def less(*args, **kwargs):
            return frozenset({"agents:read", "agents:write"})

        monkeypatch.setattr(task_changes, "ceilings", less)
        text = "Permission to start this assignment is missing. Ask an administrator."
    else:
        async with chat.e.db.sessions.begin() as writer:
            (await writer.get(AgentInstanceRow, chat.e.instance.id)).owner_id = "somebody-else"
            await chat.e.db.hold(writer, chat.e.instance.id, chat.e.link.owner_user_id, "shared")
        text = f"Only {chat.e.instance.name}'s owner can do that."
    chat.e.clock.advance(seconds)
    await chat.services.task_changes.tick()
    (call,) = await chat.deliver()
    assert (call.parameters["text"], shown(call)) == (text, ["Open in HartMesh"])


REFUSALS = {
    "run-limit": ('{name} is already working on two things. Start "Report findings" when one of them finishes.', True),
    "restarting": ('{name} has to restart. Start "Report findings" again in a few minutes.', True),
    "storage-busy": ('{name}\'s files are being changed right now. Start "Report findings" again in a few minutes.', True),
    "files-full": ('{name}\'s files are full. Start "Report findings" again when there is room.', True),
    "lifecycle-pending": ("{name}'s settings are being changed. Start this again in a minute.", True),
    "something-new": ("That did not go through. Tap again.", True),
    "attempt-running": ("{name} is already working on this.", False),
    "attempt-unsettled": ("{name}'s last work on this is still being closed. Resume when the status says Interrupted or Stopped.", True),
    "awaiting-review": ("This assignment is waiting for a review, so it cannot be started.", False),
    "work-closed": ("This assignment is finished or withdrawn. Reopening it is done in HartMesh on the web.", False),
    "brief-changed": ("{name}'s brief changed after this assignment was saved. {name}'s owner has to confirm on the web that the assignment still fits before {name} can work on it.", False),
    "source-unavailable": ("A file this assignment refers to is no longer available. Correct the assignment on the web.", False),
    "source-not-shared": ("A file this assignment refers to is no longer available. Correct the assignment on the web.", False),
    "work-changed": ("This result has changed since. Open it to see how it stands now.", False),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", REFUSALS)
async def test_each_refusal_has_its_sentence_and_the_button_if_it_passes(chat, reason):
    text, passes = REFUSALS[reason]
    chat.e.full = reason
    await chat.press(await chat.button("work_start"))
    (call,) = await chat.deliver()
    assert call.parameters["text"] == text.replace("{name}", chat.e.instance.name)
    assert shown(call) == (["Resume"] if passes else []) + ["Open in HartMesh"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("why", "text"),
    [
        ("agents-none", "Synths are not offered here."),
        ("operator-hold", "Synths are paused"),
        ("host-replaced", "{name} cannot work yet: the service moved to a new server"),
        ("space-unverified", "{name}'s files did not pass the safety check"),
        ("something-new", "{name} cannot work right now."),
    ],
)
async def test_where_synths_cannot_work_at_all_the_reason_is_said(chat, monkeypatch, why, text):
    from app.gateway import work_execution
    from deerflow.agent_instances.contract import ExecutionUnavailable

    async def unavailable(*args, **kwargs):
        raise ExecutionUnavailable(why)

    monkeypatch.setattr(work_execution, "activate_work", unavailable)
    await chat.press(await chat.button("work_start"))
    (said,) = await chat.texts()
    assert said.startswith(text.replace("{name}", chat.e.instance.name))


@pytest.mark.asyncio
async def test_a_start_that_takes_long_is_not_given_up_beside_itself(chat, monkeypatch):
    from app.gateway import work_execution

    whole = work_execution.activate_work

    async def slow(*args, **kwargs):
        chat.e.clock.advance(400)
        await chat.services.task_changes.tick()
        return await whole(*args, **kwargs)

    monkeypatch.setattr(work_execution, "activate_work", slow)
    await chat.press(await chat.button("work_start"))
    assert await chat.texts() == [] and chat.e.launches == [chat.work_id] and await acts(chat) == ["done", "done"]


@pytest.mark.asyncio
@pytest.mark.parametrize("moment", ["before", "after"])
async def test_a_restart_during_the_press_starts_the_work_once(chat, monkeypatch, moment):
    from app.gateway import work_execution

    whole = work_execution.activate_work

    async def killed(*args, **kwargs):
        if moment == "after":
            await whole(*args, **kwargs)
        raise RuntimeError("connection lost")

    with monkeypatch.context() as patch:
        patch.setattr(work_execution, "activate_work", killed)
        await chat.press(await chat.button("work_start"))
    chat.services.task_changes = TaskChanges(chat.services)
    for _ in range(2):
        chat.e.clock.advance(30)
        await chat.services.task_changes.tick()
    assert await attempts(chat) == ["succeeded", "starting"] and set(chat.e.launches) == {chat.work_id}
    assert await acts(chat) == ["done", "done"] and await chat.texts() == []


@pytest.mark.asyncio
async def test_a_press_nobody_could_carry_out_in_time_starts_nothing_later(chat, monkeypatch):
    from app.gateway import work_execution

    async def lost(*args, **kwargs):
        raise RuntimeError("connection lost")

    with monkeypatch.context() as patch:
        patch.setattr(work_execution, "activate_work", lost)
        await chat.press(await chat.button("work_start"))
    chat.e.clock.advance(3700)
    await chat.services.task_changes.tick()
    (call,) = await chat.deliver()
    assert call.parameters["text"] == "That did not go through. Tap again."
    assert shown(call) == ["Resume", "Open in HartMesh"] and chat.e.launches == []

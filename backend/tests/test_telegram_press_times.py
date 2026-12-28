"""What a press sends counts from that press, and trying it again changes nothing about that."""

from copy import deepcopy
from datetime import UTC, datetime

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import delete, select
from test_telegram_callback_publication import retry_input_environment as retry_input_environment
from test_telegram_publication_authority import attempt_environment as attempt_environment
from test_telegram_publication_coordinator import coordinator_environment as coordinator_environment
from test_telegram_submission_publication import submission_environment as submission_environment
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots.arrivals import handling
from app.telegram_bots.callbacks import CallbackRepository, Prompts
from app.telegram_bots.inbox import CALLBACK_PUBLICATION_KEY
from app.telegram_bots.threads import ThreadCoordinator
from deerflow.persistence.telegram_bots.model import TelegramCallbackRow, TelegramInboundMarkRow

pytestmark = pytest.mark.asyncio
AGAIN = [[{"label": "label.try_again", "kind": "retry_message", "target_kind": "request", "target_id": "again"}]]


async def pressed(e, identity):
    async with e.db.sessions() as reader:
        row = await reader.get(TelegramCallbackRow, identity)
        return datetime.fromisoformat(row.payload[CALLBACK_PUBLICATION_KEY]["pressed_at"]).timestamp()


async def send(e, identity, guard):
    """The message of one press as it goes to the run, and the record of it."""
    record = await e.inbox.reserve_callback_publication(e.link, identity, thread_id=e.thread_id, endpoint_id=e.http.endpoint_id, guard=guard)
    record = await e.coordinator.dispatch_record(record, e.link)
    message = e.bus.get_inbound_nowait()
    e.bus.inbound_task_done()
    return message, record


async def press_again(e, parent, message_id, guard):
    """Show "Try again" under a notice, and press it."""
    async with e.db.sessions() as reader:
        row = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "retry_message", TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == parent))
        identity, group = row.id, row.group_id
    assert await e.callbacks.adopt(e.link, group, message_id, chat_id=e.link.chat_id, message_thread_id=None, outbox_id=parent, presentation_version=0, check_current=lambda: True)
    await e.inbox.stage_callback_input(e.link, callback_id=identity, update_id=message_id + 2000, chat_id=e.link.chat_id, message_id=message_id, message_thread_id=None, callbacks=e.callbacks, guard=guard)
    return identity


async def refused_before_it_started(e, identity, guard):
    return await e.outbox.plan_input_outcome(e.link, source_id="refused:" + identity, source_ref={"key": "chat.files_full", "values": {}}, keyboard=AGAIN, callbacks=e.callbacks, guard=guard, input_owner_callback_id=identity)


async def ended_without_a_run(e, record, guard):
    return await e.outbox.plan_publication_outcome(record, no_run=True, source_ref={"key": "error.generic", "values": {}}, keyboard=AGAIN, callbacks=e.callbacks, guard=guard)


@pytest.mark.parametrize("submission_environment", [None, "network", "form"], indirect=True, ids=["option", "network", "form"])
@pytest.mark.parametrize("ending", [refused_before_it_started, ended_without_a_run])
async def test_an_answer_by_button_or_form_counts_from_its_first_press(submission_environment, ending):
    e = submission_environment
    await e.stage()
    first = await pressed(e, e.callback_id)
    assert first > max(row.accepted_at for row in e.origins).timestamp()
    if ending is ended_without_a_run:
        message, record = await send(e, e.callback_id, e.guard)
        assert message.created_at == first
        parent = await ending(e, record, e.guard)
    else:
        parent = await ending(e, e.callback_id, e.guard)
    # Twice, because the second one leads back through the first.
    again = await press_again(e, parent, 1905, e.guard)
    again = await press_again(e, await refused_before_it_started(e, again, e.guard), 1906, e.guard)
    message, _record = await send(e, again, e.guard)
    assert await pressed(e, again) > first and message.created_at == first


async def test_a_message_sent_as_new_counts_from_that_choice(coordinator_environment):
    e = coordinator_environment
    e.callbacks = CallbackRepository(e.db.sessions, config=e.db.config)
    prompts = Prompts(e.callbacks)
    attempt = await e.host.capture(e.link, thread_id=e.thread_id, endpoint_id=e.http.endpoint_id)
    origin = await e.add_origin(message_id=901, text="Something new")
    prompt = await prompts.open(e.link, "clarify_other", {"thread_id": "old", "request_id": "old"}, chat_id=e.link.chat_id, message_thread_id=None, message_id=1801)
    await prompts.close(e.link, e.link.chat_id, None, reason="expired")
    parent = await e.outbox.plan_product_keyboard(
        e.link,
        source_id="held-prompt:901",
        parts=[{"kind": "text", "source_ref": {"key": "prompt.closed", "values": {}}}],
        keyboard=[[{"label": "label.try_again", "kind": "prompt_send_new", "target_kind": "thread", "target_id": e.thread_id, "payload": {"prompt_id": prompt, "message_id": 901}}]],
        callbacks=e.callbacks,
        guard=attempt.read_guard,
        inbox_rows=(origin,),
    )
    async with e.db.sessions() as reader:
        row = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "prompt_send_new"))
        identity, group = row.id, row.group_id
    assert await e.callbacks.adopt(e.link, group, 1902, chat_id=e.link.chat_id, message_thread_id=None, outbox_id=parent, presentation_version=0, check_current=lambda: True)
    arrived = datetime.now(UTC)
    with handling(e.link.id, 3902, arrived):
        await e.inbox.stage_prompt_message(e.link, callback_id=identity, update_id=3902, chat_id=e.link.chat_id, message_id=1902, message_thread_id=None, callbacks=e.callbacks, guard=attempt.read_guard)
    first = arrived.timestamp()
    assert await pressed(e, identity) > first > origin.accepted_at.timestamp()
    await e.db.connections.set_thread_id(connection_id=e.link.connection_id, owner_user_id=e.link.owner_user_id, provider="telegram", external_conversation_id=str(e.link.chat_id), thread_id=e.thread_id)
    again = await press_again(e, await refused_before_it_started(e, identity, attempt.read_guard), 1905, attempt.read_guard)
    threads = ThreadCoordinator(links=e.db.links, authority=e.live.authority, client=e.http, channel=lambda _id: e.current[0], send_allowed=lambda: e.creating[0], outbox=e.outbox, product_name="HartMesh")
    try:
        assert await threads.ensure_callback_thread(e.link, callback_id=again) == e.thread_id
    finally:
        await threads.stop()
    message, _record = await send(e, again, attempt.read_guard)
    assert message.text == "Something new" and message.created_at == first


async def test_text_that_was_no_answer_counts_from_the_press_that_says_so(work_delivery):
    from test_telegram_work_callback_dispatch import press_work
    from test_telegram_work_untied_inputs import offer

    e = work_delivery
    *_rest, controls = await offer(e)
    await press_work(e, controls["answer_no"], message_id=901)
    async with e.db.sessions() as reader:
        press = await reader.get(TelegramCallbackRow, controls["answer_no"].id)
        mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 900, e.link.chat_id))
        said_at = await e.sender.outbox.inbox._said_at(press, [mark], reader)
    assert said_at.timestamp() == await pressed(e, press.id) > mark.accepted_at.timestamp()


async def test_a_message_tried_again_keeps_the_time_it_came_in(retry_input_environment):
    e = retry_input_environment
    await e.stage()
    came_in = e.origins[0].accepted_at.timestamp()
    again = await press_again(e, await refused_before_it_started(e, e.callback_id, e.guard_factory()), 1905, e.guard_factory())
    message, _record = await send(e, again, e.guard_factory())
    assert message.created_at == came_in < await pressed(e, e.callback_id)


@pytest.mark.parametrize("lost", ["time", "first press"])
async def test_an_answer_whose_press_is_not_known_any_more_counts_from_the_messages(submission_environment, lost):
    e = submission_environment
    await e.stage()
    again = await press_again(e, await refused_before_it_started(e, e.callback_id, e.guard), 1905, e.guard)
    async with e.db.sessions.begin() as writer:
        if lost == "time":
            # Presses that an earlier version saved have none.
            row = await writer.get(TelegramCallbackRow, e.callback_id)
            payload = deepcopy(row.payload)
            del payload[CALLBACK_PUBLICATION_KEY]["pressed_at"]
            row.payload = payload
        else:
            await writer.execute(delete(TelegramCallbackRow).where(TelegramCallbackRow.id == e.callback_id))
    message, _record = await send(e, again, e.guard)
    assert message.created_at == e.origins[0].accepted_at.timestamp()


@pytest.mark.parametrize("kind, basis", [("file_retry", "inbound_file_basis"), ("retry_message", "reply_basis"), ("retry_message", "turn_outcome_basis")])
async def test_every_kind_of_notice_leads_back_to_the_choice_that_sent_the_message(kind, basis):
    from types import SimpleNamespace

    from app.telegram_bots.inbox import InboxRepository

    choice = SimpleNamespace(id="choice", kind="prompt_send_new", payload={CALLBACK_PUBLICATION_KEY: {"pressed_at": "2026-03-04T05:06:07+00:00"}})
    again = SimpleNamespace(id="again", kind=kind, payload={CALLBACK_PUBLICATION_KEY: {"source_outbox_id": "notice", "pressed_at": "2026-03-05T05:06:07+00:00"}})
    notice = SimpleNamespace(payload={basis: {"publication": {"owner_callback_id": "choice"}}})

    async def get(_table, identity):
        return {"choice": choice, "notice": notice}[identity]

    said_at = await InboxRepository._said_at(None, again, (), SimpleNamespace(get=get))
    assert said_at.isoformat() == "2026-03-04T05:06:07+00:00"


async def test_presses_that_lead_back_to_each_other_end(retry_input_environment):
    e = retry_input_environment
    await e.stage()
    parent = await refused_before_it_started(e, e.callback_id, e.guard_factory())
    async with e.db.sessions() as session:
        press = await session.get(TelegramCallbackRow, e.callback_id)
        press.payload = {**press.payload, CALLBACK_PUBLICATION_KEY: {**press.payload[CALLBACK_PUBLICATION_KEY], "source_outbox_id": parent}}
        said_at = await e.inbox._said_at(press, e.origins, session)
        await session.rollback()
    assert said_at is not None

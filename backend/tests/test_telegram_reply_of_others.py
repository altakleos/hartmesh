"""A reply to a decision by somebody who only reads the task is refused, and its card stays usable."""

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_inbox import incoming
from test_telegram_task_readers import ready as ready
from test_telegram_work_actions import given_by_casey, management_request
from test_telegram_work_callback_dispatch import press_work
from test_telegram_work_file_inputs import file_reply
from test_telegram_work_preview_recovery import dispatch, install
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_telegram_work_typed_input import install_inputs
from test_work_attention_pages import work_pages as work_pages

from deerflow.persistence.agent_instances.work import AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow
from deerflow.persistence.user.model import UserRow

pytestmark = pytest.mark.asyncio


async def gives(e, work_id, person):
    async with e.db.sessions.begin() as writer:
        work = await writer.get(AgentWorkRow, work_id)
        work.creator_id, work.open_to_everyone = person, True


async def decision(e, _purpose="decision"):
    """The card of a decision on casey's open task, in the chat of the synth's owner."""
    async with e.db.sessions.begin() as writer:
        writer.add(UserRow(id="casey", email="casey@example.com", display_name="Casey Lind", system_role="user"))
    await given_by_casey(e)
    install(e)
    _work, request, _seen = await management_request(e, "decision")
    await gives(e, request["work_id"], "casey")
    async with e.db.sessions.begin() as writer:
        (await writer.get(TelegramOutboxRow, e.identity)).state = "skipped"
    e.identity = await e.plans.plan(e.link, request_id=request["id"], dedupe_key="decision-of-casey")
    await dispatch(e, 801)
    return request


async def buttons(e):
    async with e.db.sessions() as reader:
        return list(await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.payload["anchor_outbox_id"].as_string() == e.identity)))


async def refused(e):
    """That message 900 was refused with one sentence, and used up nothing."""
    assert all(button.consumed_at is None for button in await buttons(e))
    async with e.db.sessions() as reader:
        mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 900, e.link.chat_id))
        assert mark.route_complete and list(await reader.scalars(select(TelegramActRow))) == []
        replies = [row for row in await reader.scalars(select(TelegramOutboxRow)) if row.dedupe_key.startswith("notice:work-")]
    (reply,) = replies
    assert [part["source_ref"]["key"] for part in reply.parts] == ["denied.not_giver"]


async def replies(e, message):
    assert await e.channel.handle_update(incoming(message=message, update_id=2000 + message, account=e.link.chat_id, reply=801))
    await e.channel._drain_ingress()


async def test_the_card_is_pressed_after_a_refused_reply(work_delivery, ready):
    e = work_delivery
    await decision(e)
    _plans, inputs = install_inputs(e)
    for _again in range(2):
        await replies(e, 900)
        await refused(e)
    (own,) = [button for button in await buttons(e) if button.kind == "decide_own"]
    await press_work(e, own, message_id=801)
    async with e.db.sessions() as reader:
        assert (await reader.get(TelegramCallbackRow, own.id)).consumed_at is not None
        assert await reader.scalar(select(TelegramCallbackRow.id).where(TelegramCallbackRow.kind == "prompt")) is not None


async def test_the_givers_reply_is_a_comment_after_somebody_elses_was_refused(work_delivery, ready):
    e = work_delivery
    request = await decision(e)
    install_inputs(e)
    await replies(e, 900)
    await refused(e)
    await gives(e, request["work_id"], e.actor.subject_id)
    await replies(e, 901)
    async with e.db.sessions() as reader:
        assert [act.kind for act in await reader.scalars(select(TelegramActRow))] == ["respond"]
    assert all(button.closed_reason == "work-reply" for button in await buttons(e))


async def test_a_file_in_such_a_reply_is_not_even_fetched(work_delivery, ready, monkeypatch, tmp_path):
    monkeypatch.setattr("test_telegram_work_file_inputs.card", decision)
    _request, _update, reads = await file_reply(work_delivery, monkeypatch, tmp_path)
    assert reads == []
    await refused(work_delivery)

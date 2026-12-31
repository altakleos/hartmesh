"""Network retries own new Telegram controls and keep the original choice journal."""

from unittest.mock import AsyncMock

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_bot_handlers import sent
from test_telegram_callback_commands import drain
from test_telegram_instance_network_cards import network as network
from test_telegram_instance_publication import publication as publication
from test_telegram_network_settlement import dispatched as dispatched
from test_telegram_network_settlement import interrupt
from test_telegram_network_settlement import staged as staged

from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramOutboxRow

pytestmark = pytest.mark.asyncio


async def retry_button(e):
    e.request.enqueue("editMessageText", result=sent(e, identity=701))
    e.request.enqueue("sendMessage", result=sent(e, identity=702))
    await drain(e)
    await drain(e)
    async with e.db.sessions() as reader:
        identity = await reader.scalar(select(TelegramCallbackRow.id).where(TelegramCallbackRow.kind == "retry_message", TelegramCallbackRow.message_id == 702))
    assert identity
    return await e.services.callbacks.get(identity)


async def expire_retry(e, button):
    await e.turns.execute_callback(e.channel, button, update_id=1600, query_id="retry")
    assert e.bus.inbound_queue.empty()
    async with e.db.sessions() as reader:
        outcomes = [row for row in await reader.scalars(select(TelegramOutboxRow)) if row.payload.get("input_owner_callback_id") == button.id]
        assert len(outcomes) == 1
        assert outcomes[0].parts[0]["source_ref"]["key"] == "net.expired"
        assert not outcomes[0].payload["product_keyboard_basis"]
        assert (await reader.get(TelegramCallbackRow, button.id)).consumed_at is not None
        assert await reader.get(TelegramActRow, button.id) is None
        return await reader.get(TelegramActRow, e.stage.callback_id)


@pytest.mark.parametrize("staged", ["allow_temporary", "deny"], indirect=True)
async def test_full_queue_retry_settles_the_original_pending_act(staged, monkeypatch):
    e = staged
    expired = AsyncMock(return_value=False)
    monkeypatch.setattr("app.telegram_bots.network.expired_choice", expired)
    incoming = e.turns._inbound(e.link, e.stage.origins)
    assert e.turns.queue.admit(e.link, incoming) == "run"
    for index in range(e.turns.queue.depth):
        assert e.turns.queue.admit_callback(e.link, incoming, callback_id=f"{index:032x}") in {"first-waiting", "waiting"}
    assert await e.turns.accept_staged(e.channel, e.stage)
    button = await retry_button(e)
    async with e.db.sessions() as reader:
        act = await reader.get(TelegramActRow, e.stage.callback_id)
        assert act.state == "pending" and act.attempts == 0
        original = await reader.get(TelegramOutboxRow, button.payload["anchor_outbox_id"])
        assert original.parts[0]["source_ref"]["key"] == "busy.followup_full"
    expired.return_value = True
    act = await expire_retry(e, button)
    assert (act.state, act.reason, act.result, act.attempts) == ("refused", "network-request-expired", None, 0)


async def test_expired_retry_retains_the_original_enqueue_receipt(dispatched, monkeypatch):
    e = dispatched
    async with e.db.sessions.begin() as writer:
        await e.services.acts.confirm_network_publication(e.turn.record, session=writer)
    _, run = await interrupt(e, "run-limit", status="error")
    await e.turns._publication_outcome(e.turn, "busy.gave_up", run=run)
    button = await retry_button(e)
    monkeypatch.setattr("app.telegram_bots.network.expired_choice", AsyncMock(return_value=True))
    act = await expire_retry(e, button)
    assert (act.state, act.reason, act.attempts) == ("done", None, 1)
    assert act.result == {"turn_id": e.turn.record.turn_id, "publication_id": e.turn.record.publication_id}

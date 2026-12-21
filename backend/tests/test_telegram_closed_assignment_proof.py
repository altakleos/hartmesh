"""A reopened closed assignment prompt cannot finish without its original proof, nor become a legacy prompt."""

import pytest
from _telegram_closed_prompt_support import closed_input, dispatch_reopened
from _telegram_repository_test_support import db as db
from test_telegram_work_callback_dispatch import press_work
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from deerflow.persistence.telegram_bots.model import TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow


@pytest.mark.asyncio
@pytest.mark.parametrize("management", [False, True])
@pytest.mark.parametrize("damage", ["input", "choice", "original_ack", "source_intent", "cleanup", "primary", "write_route"])
async def test_reopened_prompt_final_sdk_refuses_lost_original_proof(work_delivery, monkeypatch, management, damage):
    from app.gateway import authz

    e = work_delivery
    async with closed_input(e, monkeypatch, management=management) as held:
        selected = held.controls["prompt_reopen"]
        await press_work(e, selected, message_id=6501, update_id=6502)
        identity = await dispatch_reopened(e, 6504, preview=False)
        sources = e.services.work_management_prompt_sources if management else e.services.assignment_prompt_sources
        original_get, original_permissions = sources.settings.get, authz.resolve_route_permissions
        changed = []

        async def permissions(*args, **kwargs):
            current = await original_permissions(*args, **kwargs)
            return frozenset(current) - {"agents:write"} if changed and damage == "write_route" else current

        async def move(*args, **kwargs):
            result = await original_get(*args, **kwargs)
            if not changed:
                changed.append(True)
                async with e.db.sessions.begin() as writer:
                    mark = await writer.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
                    parent = await writer.get(TelegramOutboxRow, identity)
                    original = await writer.get(TelegramOutboxRow, mark.route_basis["closed_typing"]["source_outbox_id"])
                    if damage == "input":
                        mark.sanitized_input = {**mark.sanitized_input, "text": "Different retained words"}
                    elif damage == "choice":
                        await writer.delete(await writer.get(TelegramCallbackRow, selected.id))
                    elif damage == "original_ack":
                        original.parts = [{**part, "message_ids": []} for part in original.parts]
                    elif damage == "source_intent":
                        family = "management_prompt_intent" if management else "assignment_prompt_intent"
                        original.payload = {**original.payload, family: {**original.payload[family], "prompt_id": "f" * 32}}
                    elif damage == "cleanup":
                        await writer.delete(await writer.get(TelegramOutboxRow, parent.payload["reopen_cleanup_id"]))
                    elif damage == "primary":
                        mark.outbox_id = held.notice.id
            return result

        monkeypatch.setattr(authz, "resolve_route_permissions", permissions)
        monkeypatch.setattr(sources.settings, "get", move)
        before = len([call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"])
        e.clock.advance(2)
        assert await e.sender.tick() == 1
        await e.sender.drain()
        assert changed
        assert len([call for call in e.channel.bot.request.calls if call.endpoint == "sendMessage"]) == before
        assert not held.calls and not held.turns._turns


@pytest.mark.asyncio
@pytest.mark.parametrize("management", [False, True])
async def test_damaged_reopen_intent_and_rendering_cannot_become_a_legacy_prompt(work_delivery, monkeypatch, management):
    from app.telegram_bots.producer import ProductSourceRetired

    e = work_delivery
    async with closed_input(e, monkeypatch, management=management) as held:
        selected = held.controls["prompt_reopen"]
        await press_work(e, selected, message_id=6501, update_id=6502)
        async with e.db.sessions.begin() as writer:
            mark = await writer.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            parent = await writer.get(TelegramOutboxRow, mark.outbox_id)
            family = "management_prompt_intent" if management else "assignment_prompt_intent"
            legacy = {key: value for key, value in parent.payload[family].items() if key != "reopen"}
            parent.payload = {**{key: value for key, value in parent.payload.items() if key not in {"work_news_basis", "product_keyboard_basis"}}, family: {**legacy, "version": 1}}
            parent.parts = []
            identity = parent.id
        plans = held.owner.chat.management_edits.prompts if management else held.owner.chat.assignment_prompts
        with pytest.raises(ProductSourceRetired):
            await plans.materialize(e.link, identity, guard=held.owner.chat.guard(e.channel, e.link))
        assert not held.calls and not held.turns._turns

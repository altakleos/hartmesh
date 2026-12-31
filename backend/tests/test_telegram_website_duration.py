"""Replay a saved website question and the separate unconfirmed choice."""

from copy import deepcopy
from dataclasses import replace

import pytest
from _telegram_human_input_test_support import source_basis
from _telegram_repository_test_support import db as db
from test_agent_network_policy import agent_context, blocked_tool
from test_sandbox_middleware import _NetworkPolicyProvider
from test_telegram_bot_handlers import sent
from test_telegram_callback_commands import drain
from test_telegram_human_input_flows import button
from test_telegram_human_input_sdk import ui as ui
from test_telegram_instance_network_cards import network as network
from test_telegram_instance_publication import publication as publication

from app.telegram_bots import human_input
from app.telegram_bots.human_input_source import validate_human_input_reply_basis
from app.telegram_bots.network import website_presentation
from app.telegram_bots.producer import SendingPart, SourceGone
from app.telegram_bots.render import render

pytestmark = pytest.mark.asyncio


def website(monkeypatch, instance):
    with monkeypatch.context() as settings:
        settings.setattr(_NetworkPolicyProvider, "sandbox_network_temporary_grant_ttl", lambda self: 90)
        _, _, result = blocked_tool(agent_context() if instance else {})
    card = result.update["messages"][-1].artifact["human_input"]
    card["tool_call_id"] = "call"  # Match the event in the remote inventory.
    return card


def earlier_planner(monkeypatch):
    """Old plans saved only whole minutes in labels and predicted an outcome."""
    original = human_input.present_request

    def present(raw, **kwargs):
        shown = deepcopy(raw)
        shown["details"]["ttl_seconds"] = 60
        view = original(shown, **kwargs)
        view.keyboard[1][0]["label"] = "label.keep_blocked"
        return view

    def previous(key, locale, **values):
        if key == "net.chose_allow":
            return render("net.allowed", locale, host=values["host"], minutes=1)
        return render("net.kept" if key == "net.chose_deny" else key, locale, **values)

    monkeypatch.setattr(human_input, "present_request", present)
    monkeypatch.setattr(human_input, "render", previous)


@pytest.mark.parametrize("option", ["allow_temporary", "deny"])
@pytest.mark.parametrize("locale,duration", [("en-US", "90 seconds"), ("zh-CN", "90 秒")])
async def test_saved_chat_website(ui, monkeypatch, locale, duration, option):
    await check_saved(ui, monkeypatch, locale, duration, option, instance=False)


@pytest.mark.parametrize("option", ["allow_temporary", "deny"])
@pytest.mark.parametrize("locale,duration", [("en-US", "90 seconds"), ("zh-CN", "90 秒")])
async def test_saved_synth_website(network, monkeypatch, locale, duration, option):
    await check_saved(network, monkeypatch, locale, duration, option, instance=True)


async def test_new_card_uses_exact_seconds_and_a_changed_source_is_not_displayed(ui, monkeypatch):
    raw = website(monkeypatch, False)
    identity = await ui.offer(raw)
    item = await ui.services.outbox.get(ui.link, identity)
    basis = item.payload["reply_basis"]
    assert basis["keyboard"][0][0]["label"] == "label.allow_site"
    assert basis["keyboard"][0][0]["label_values"] == {"minutes": 1}
    captured = SendingPart(ui.link, item, item.parts[0], "process", "c" * 32, ui.link.token_revision)
    reader = ui.services.model_source
    verified = await reader.read_part(captured)
    assert verified.website_request == raw
    assert "90 seconds" in verified.plain_text
    changed = deepcopy(raw)
    changed["details"]["ttl_seconds"] = 300
    ui.seed = source_basis(validate_human_input_reply_basis(item).record, payload=changed)
    with pytest.raises(SourceGone):
        await reader.read_part(captured)


async def check_saved(e, monkeypatch, locale, duration, option, *, instance):
    raw = website(monkeypatch, instance)
    other = "en-US" if locale == "zh-CN" else "zh-CN"
    await e.services.settings.update(e.link.owner_user_id, locale=other)
    with monkeypatch.context() as old:
        earlier_planner(old)
        if instance:
            e.seed = source_basis(e.record, payload=raw)
            identity = await e.services.human_inputs.plan_terminal(e.record, e.link)
        else:
            identity = await e.offer(raw)
    outbox = e.services.outbox
    original = await outbox.get(e.link, identity)
    callback = await button(e, "network", option_id=option)
    await e.services.settings.update(e.link.owner_user_id, locale=locale)
    assert await e.services.human_inputs.plan_terminal(e.record, e.link) == identity
    assert (await outbox.get(e.link, identity)).payload == original.payload
    e.request.enqueue("sendMessage", result=sent(e, identity=701))
    await drain(e)
    card = next(c.parameters for c in e.request.calls if c.endpoint == "sendMessage")
    assert duration in card["text"]
    rows = card["reply_markup"]["inline_keyboard"]
    assert len(rows) == 2 and duration in rows[0][0]["text"]
    assert rows[int(option == "deny")][0]["callback_data"].endswith(callback)
    await e.services.settings.update(e.link.owner_user_id, locale=other)
    with monkeypatch.context() as old:
        earlier_planner(old)
        await e.services.human_inputs.execute_callback(e.channel, await e.services.callbacks.get(callback), update_id=1502)
    answer = e.services.turns.accept_staged.await_args.args[1].human_message_kwargs["human_input_response"]
    assert answer["option_id"] == option
    assert answer["value"] == next(choice["value"] for choice in raw["options"] if choice["id"] == option)
    await e.services.settings.update(e.link.owner_user_id, locale=locale)
    # Replanning just the edit cannot replace earlier evidence or reopen the buttons.
    service = e.services.human_inputs
    link, item, source, guard = await service._callback_source(e.channel, await e.services.callbacks.get(callback))
    key = "net.chose_allow" if option == "allow_temporary" else "net.chose_deny"
    async with e.services.callbacks.writer(link, guard) as writer:
        edit = await service._receipt(link, item, source, key, {"host": "example.org", "seconds": 90}, step_id="answer:" + callback, guard=guard, writer=writer, locale=locale)
    queued = await outbox.get(link, edit)
    assert queued.payload["reply_basis"]["keyboard"] == []
    assert "90 seconds" not in queued.parts[0]["html"] and "90 秒" not in queued.parts[0]["html"]
    captured = SendingPart(link, queued, queued.parts[0], "process", "c" * 32, link.token_revision)
    verified = await e.services.model_source.read_part(captured)
    row = await e.services.callbacks.get(callback)
    with monkeypatch.context() as bad:

        async def incorrect(callback_id):
            assert callback_id == callback
            return None if option == "deny" else replace(row, payload={**row.payload, "option_id": "deny"})

        bad.setattr(e.services.callbacks, "get", incorrect)
        with pytest.raises(SourceGone):
            await website_presentation(e.services.callbacks, captured, verified.website_request, locale)
    e.request.enqueue("editMessageText", result=sent(e, identity=701))
    await drain(e)
    receipt = next(c.parameters for c in e.request.calls if c.endpoint == "editMessageText")
    assert not receipt.get("reply_markup", {}).get("inline_keyboard")
    assert receipt["text"].count(duration) == (2 if option == "allow_temporary" else 1)
    assert render("net.chose_allow" if option == "allow_temporary" else "net.chose_deny", locale, host="example.org", seconds=90) in receipt["text"]
    assert render("net.allowed", other, host="example.org", minutes=1) not in receipt["text"]
    assert (await outbox.get(link, edit)).payload == queued.payload

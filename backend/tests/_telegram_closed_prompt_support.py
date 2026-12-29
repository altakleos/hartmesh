"""Shared steps for the closed assignment prompt tests: an actual input held behind a closed prompt, and its Reopen."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from _telegram_bot_test_support import make_update
from sqlalchemy import select
from telegram import Update
from test_telegram_assignment_entrypoints import installed_prompt
from test_telegram_assignment_typing_entrypoints import reply
from test_telegram_chat_turns import controlled_execution
from test_telegram_work_callback_dispatch import press_work
from test_telegram_work_preview_recovery import dispatch

from deerflow.persistence.telegram_bots.model import TelegramCallbackRow, TelegramInboundMarkRow, TelegramOutboxRow


@asynccontextmanager
async def closed_input(e, monkeypatch, *, missing_prompt=False, management=False, voice=False, legacy_echo=False, ambiguous=False, missing_selection=False, purpose=None, large=False):
    owner, calls = await installed_management_prompt(e, monkeypatch) if management else await installed_prompt(e, monkeypatch)
    turns = None
    try:
        e.services, e.request = owner.host, e.channel.bot.request
        turns, state, reached = await controlled_execution(e, monkeypatch)

        async def callback_thread(link, *, callback_id):
            # Only the remote thread service is controlled. Reserve and commit the
            # real callback preparation before the real queue can reserve a run.
            live = await e.services.prepare_live_owner(link.owner_user_id)
            guard = e.services.links.publication_guard(link, check_live_owner=live, check_attempt_current=lambda: True)
            stage = await e.services.outbox.inbox.read_callback_input(link, callback_id, guard=guard)
            endpoint = e.services.thread_client.endpoint_id
            preparation = await e.services.links.reserve_thread_preparation(link, stage.origins[0], purpose="ensure", endpoint_id=endpoint, check_live_owner=live, check_attempt_current=lambda: True, owner_callback_id=callback_id)
            identity = preparation.selected_thread_id or preparation.expected_thread_id or preparation.creation_id
            assert await e.services.links.commit_thread_mapping(link, preparation, thread_id=identity, endpoint_id=endpoint, check_live_owner=live, check_attempt_current=lambda: True)
            return identity

        e.services.threads.ensure_callback_thread = callback_thread
        if purpose is not None:
            await prepare_assignment_variant(e, monkeypatch, owner, calls, purpose, large=large)
        baseline_calls = tuple(calls)
        quote = 6010 if management else 6132
        if ambiguous:
            assert await e.channel.handle_update(make_update(6140, account=e.link.chat_id, text="/assign"))
            await e.channel._drain_ingress()
            # A deliberately duplicated SDK receipt makes two real source
            # publications ambiguous; neither may become an answer target.
            await dispatch(e, quote)
        if voice:
            from test_telegram_voice_notes import Transcribing, voice_on

            acts = e.services.acts
            await voice_on(e, e.db, monkeypatch, agreed=True, transcriber=Transcribing(text="Review the handbook"))
            e.services.acts = acts
            if missing_selection:
                from app.telegram_bots.inbox import InboxRow

                controller = e.services.voice_inputs.owners["management" if management else "assignment"]
                actual_capture = controller.capture

                async def legacy_capture(*args, **kwargs):
                    captured = await actual_capture(*args, **kwargs)
                    if captured is None:
                        return None
                    # Keep the real V3 recording, omitting the newer companion
                    # exactly as an interrupted older capture would have done.
                    async with e.db.sessions.begin() as writer:
                        mark = await writer.get(TelegramInboundMarkRow, (captured.link_id, captured.message_id, captured.chat_id))
                        mark.route_basis = {key: value for key, value in mark.route_basis.items() if key != "work_voice_selection"}
                        await writer.flush()
                        return InboxRow.from_row(mark)

                monkeypatch.setattr(controller, "capture", legacy_capture)
            if legacy_echo:
                from app.telegram_bots.closed_voice_echo import echo_recipe

                original_offer, echoed = owner.chat.closed_prompts.offer, []

                async def old_echo(link, origin, **kwargs):
                    if not echoed:
                        echoed.append(True)
                        await e.services.outbox.plan_product(link, source_id=f"voice-heard:{origin.chat_id}:{origin.message_id}", parts=[echo_recipe(origin)], inbox_rows=[origin], finish_route=False)
                        await dispatch(e, 6499)
                    return await original_offer(link, origin, **kwargs)

                monkeypatch.setattr(owner.chat.closed_prompts, "offer", old_echo)
        if missing_prompt:
            async with e.db.sessions.begin() as writer:
                parent = await writer.get(TelegramOutboxRow, e.identity)
                await writer.delete(await writer.get(TelegramCallbackRow, parent.payload["assignment_prompt_intent"]["prompt_id"]))
        e.clock.advance(601)
        if voice:
            from test_telegram_voice_notes import arrive, note, script_file

            script_file(e, 6151)
            update = note(e, 6151, quoted=quote if ambiguous else None)
            await arrive(e, 6151, quoted=quote if ambiguous else None)
        else:
            update = reply(e, quoted=missing_prompt or ambiguous)
            if management and ambiguous:
                payload = update.to_dict()
                payload["message"]["reply_to_message"]["message_id"] = quote
                update = Update.de_json(payload, e.channel.bot)
            assert await e.channel.handle_update(update)
            await e.channel._drain_ingress()
        async with e.db.sessions() as reader:
            mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
            notice = await reader.get(TelegramOutboxRow, mark.route_basis["work_closed"]["notice_id"])
            controls = list(await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id == notice.parts[-1]["callback_group_id"])))
        for index in range(len(notice.parts)):
            await dispatch(e, 6501 + index)
        assert not e.dispatch_errors, e.dispatch_errors
        assert tuple(calls) == baseline_calls and not turns._turns
        yield SimpleNamespace(
            owner=owner, calls=calls, baseline_calls=baseline_calls, turns=turns, state=state, reached=reached, update=update, notice=notice, notice_message=6500 + len(notice.parts), controls={row.kind: row for row in controls}
        )
    finally:
        if voice:
            await e.channel._drain_ingress()
        if turns is not None:
            await turns.stop()
        await owner.stop()


async def prepare_assignment_variant(e, monkeypatch, owner, calls, purpose, *, large):
    from test_telegram_work_interaction_delivery import selected

    from app.telegram_bots.assign import DraftAssignment

    async def proposal(words, **kwargs):
        calls.append(words)
        if purpose == "assign_done":
            return None
        return DraftAssignment(objective="o" * 3000 if large and len(calls) == 1 else words, success_criteria="c" * 3000 if large and len(calls) == 1 else "Record verified corrections")

    monkeypatch.setattr("app.telegram_bots.assignment_requests.draft_assignment", proposal)
    assert await e.channel.handle_update(make_update(6133, account=e.link.chat_id, text="Original assignment"))
    await e.channel._drain_ingress()
    async with e.db.sessions() as reader:
        if purpose == "assign_done":
            parent = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_prompt_intent"]["purpose"].as_string() == purpose))
        else:
            incoming = await reader.get(TelegramInboundMarkRow, (e.link.id, 6133, e.link.chat_id))
            parent = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_intent"]["draft_id"].as_string() == incoming.route_target_id))
        assert parent is not None
        e.identity = parent.id
    for index in range(len(parent.parts)):
        await dispatch(e, 6134 + index)
    if purpose == "assign_edit":
        edit = await selected(e, "assign_edit")
        await press_work(e, edit, message_id=6133 + len(parent.parts), update_id=6140)
        async with e.db.sessions() as reader:
            parent = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["assignment_prompt_intent"]["purpose"].as_string() == purpose))
            assert parent is not None
            e.identity = parent.id
        await dispatch(e, 6141)
    assert not e.dispatch_errors, e.dispatch_errors


async def installed_management_prompt(e, monkeypatch):
    from test_telegram_work_chat_runtime import installed_work_runtime

    owner = await installed_work_runtime(e)
    try:
        return await prepare_management_prompt(e, monkeypatch, owner)
    except BaseException:
        await owner.stop()
        raise


async def prepare_management_prompt(e, monkeypatch, owner):
    from test_telegram_work_chat_management_runtime import open_detail
    from test_telegram_work_interaction_delivery import selected
    from test_telegram_work_start import prepare_startable

    from app.telegram_bots.assign import DraftAssignment
    from app.telegram_bots.producer import DeliveryRetry

    await prepare_startable(e, monkeypatch)
    e.clock.advance_past(e.work["created_at"], seconds=1)  # Include the actual newly created Work in the list horizon.
    calls = []

    async def proposal(words, **kwargs):
        calls.append(words)
        return DraftAssignment(objective=words, success_criteria="Record verified corrections")

    monkeypatch.setattr("app.telegram_bots.work_management_editing.draft_assignment", proposal)
    await open_detail(e, first=6001)
    change = await selected(e, "work_change")
    await press_work(e, change, message_id=6004, update_id=6005)
    async with e.db.sessions() as reader:
        parent = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["work_management_intent"]["kind"].as_string() == "edit"))
        e.identity = parent.id
    await dispatch(e, 6006)
    edit = await selected(e, "assign_edit")
    await press_work(e, edit, message_id=6006, update_id=6007)
    async with e.db.sessions() as reader:
        prompt = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["management_prompt_intent"]["purpose"].as_string() == "work_edit"))
        cleanup_id, e.identity = prompt.payload["management_prompt_cleanup_id"], prompt.id
    e.channel.bot.request.enqueue("editMessageReplyMarkup", body={"ok": True, "result": True})
    e.clock.advance(10)
    for _ in range(8):
        assert await e.sender.tick() in {0, 1}
        await e.sender.drain()
        async with e.db.sessions() as reader:
            if (await reader.get(TelegramOutboxRow, cleanup_id)).state == "sent":
                break
        e.clock.advance(1)
    else:
        pytest.fail("The actual editor cleanup was not acknowledged")
    assert all(isinstance(error, DeliveryRetry) for error in e.dispatch_errors), e.dispatch_errors
    e.dispatch_errors.clear()
    await dispatch(e, 6010)
    assert not e.dispatch_errors, e.dispatch_errors
    return owner, calls


async def dispatch_reopened(e, message_id, *, preview=True):
    from app.telegram_bots.notifications import aware
    from app.telegram_bots.producer import DeliveryRetry

    async with e.db.sessions() as reader:
        mark = await reader.get(TelegramInboundMarkRow, (e.link.id, 6151, e.link.chat_id))
        parent = await reader.get(TelegramOutboxRow, mark.outbox_id)
        cleanup_id = parent.payload["reopen_cleanup_id"]
    e.channel.bot.request.enqueue("editMessageReplyMarkup", body={"ok": True, "result": True})
    for _ in range(8):
        e.clock.advance(1)
        assert await e.sender.tick() in {0, 1}
        await e.sender.drain()
        async with e.db.sessions() as reader:
            if (await reader.get(TelegramOutboxRow, cleanup_id)).state == "sent":
                break
    else:
        pytest.fail("The actual Reopen keyboard cleanup was not acknowledged")
    assert all(isinstance(error, DeliveryRetry) for error in e.dispatch_errors), e.dispatch_errors
    e.dispatch_errors.clear()
    async with e.db.sessions() as reader:
        pending = await reader.get(TelegramOutboxRow, parent.id)
        e.clock.advance(max(0, (aware(pending.not_before) - e.clock.now()).total_seconds()))
    if preview:
        await dispatch(e, message_id)
    return parent.id

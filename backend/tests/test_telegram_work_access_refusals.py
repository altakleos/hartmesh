"""An actual Start press can explain lost Inspect without reading Work."""

import asyncio
from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from _run_output_capture_test_support import capture_environment as capture_environment
from _run_output_capture_test_support import output_store as output_store
from _telegram_bot_test_support import update_payload
from _telegram_compose_turn_support import PERSON, _delivered, render_compose_config
from _telegram_work_worker_support import COLLEAGUE, deny_route, installed_worker
from sqlalchemy import select
from telegram import Update
from test_telegram_callback_commands import press
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging

from app.telegram_bots.render import render
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.agent_instances.work_execution import WorkExecution
from deerflow.agent_instances.work_execution_contract import ActivateWork
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramBotLinkRow, TelegramCallbackRow, TelegramOutboxRow, TelegramPersonSettingsRow
from deerflow.persistence.user.model import UserRow
from deerflow.spaces.contract import PrincipalRef

ACCESS_CASES = [
    ("work_start", None),
    ("work_start", "owns"),
    ("work_start", "restored"),
    ("work_start", "reserved"),
    ("work_start", "ack"),
    ("work_start", "age"),
    ("work_start", "supervisor"),
    ("work_start", "quiet"),
    ("work_start", "cap:runs:create"),
    ("assign_save", "cap:agents:write"),
    ("assign_start", "cap:runs:create"),
    ("work_start", "replay-pending"),
    ("work_start", "replay-sent"),
    ("work_start", "closed-before"),
    ("work_start", "closed-other"),
    ("work_start", "closed-owner"),
    ("work_start", "force-reply"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("entry,change", ACCESS_CASES)
async def test_actual_start_press_explains_a_lost_capability(capture_environment, monkeypatch, tmp_path, entry, change):
    capability = change is not None and change.startswith("cap:")

    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={"OPENAI_API_KEY": "sk-synthetic"})
    async with installed_worker(capture_environment, monkeypatch, tmp_path) as e:
        human = HumanInput(AgentWork(e.app.state.agent_instances))
        work = await human.work.delegate(
            actor=PrincipalRef("human", e.link.owner_user_id), instance_id=e.instance.id, request=DelegateWork(operation_id=uuid4().hex, objective="Review the private guide", success_criteria="Report verified gaps")
        )
        if entry == "work_start":
            update = Update.de_json(update_payload(6800, message_id=6800, account=PERSON, text="/work"), e.channel.bot)
            assert await e.channel.handle_update(update)
            await e.channel._drain_ingress()
            await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
            async with e.e.sf() as reader:
                detail = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "work_details", TelegramCallbackRow.target_id == work["id"]))
                assert detail is not None and detail.payload["presentation_pending"] is False
            assert await e.channel.handle_update(press(e, 6801, detail.id, message_id=detail.message_id))
            await e.channel._drain_ingress()
            await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
            async with e.e.sf() as reader:
                control = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "work_start", TelegramCallbackRow.target_id == work["id"]))
                assert control is not None and control.payload["presentation_pending"] is False
        else:
            from app.telegram_bots.assign import DraftAssignment
            from app.telegram_bots.assignment_drafts import AssignmentDrafts

            incoming = Update.de_json(update_payload(6803, message_id=6803, account=PERSON, text="/assign Review the private guide"), e.channel.bot)
            origin, _created = await e.host.outbox.inbox.accept(e.link, incoming, sanitized_input={"command": "assign", "text": "Review the private guide"})
            draft = await AssignmentDrafts(e.host.acts).create(e.link, origin, draft=DraftAssignment(objective="Review the private guide", success_criteria="Report verified gaps"), source="command")
            await e.host.notifications.chat.assignments.plan(e.link, draft.id, guard=e.host.notifications.chat.guard(e.channel, e.link))
            await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
            async with e.e.sf() as reader:
                control = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == entry, TelegramCallbackRow.target_id == draft.id))
                assert control is not None and control.payload["presentation_pending"] is False
        async with e.e.sf.begin() as writer:
            # A missing account permission reads the same to the synth's owner.
            await e.hold(writer, e.instance.id, e.link.owner_user_id, "owner" if change == "owns" else "shared")
            if change == "quiet":
                preferences = await writer.get(TelegramPersonSettingsRow, e.link.owner_user_id)
                preferences.quiet_enabled, preferences.timezone = False, "UTC"
        from deerflow.config.app_config import peek_loaded_app_config

        unrestricted = peek_loaded_app_config().authorization
        deny_route(monkeypatch, change.removeprefix("cap:") if capability else "agents:write")
        source_errors = []
        source = e.host.work_callback_denials
        actual_read = source.read_part
        actual_authorize = source.authorize
        changed = []

        async def read(captured, **kwargs):
            try:
                result = await actual_read(captured, **kwargs)
                if change is not None and change != "quiet" and not capability and not change.startswith("replay-") and not changed:
                    changed.append(change)
                    if change == "restored":
                        monkeypatch.setattr(peek_loaded_app_config(), "authorization", unrestricted)
                    async with e.e.sf.begin() as writer:
                        if change == "reserved":
                            actual = await writer.get(TelegramCallbackRow, control.id)
                            actual.payload = {**actual.payload, "work_action_id": control.id}
                        elif change == "ack":
                            actual = await writer.get(TelegramOutboxRow, control.payload["anchor_outbox_id"])
                            actual.parts = [{**part, "message_ids": [control.message_id + 1]} if part.get("callback_group_id") == control.group_id else part for part in actual.parts]
                        elif change == "supervisor":
                            (await writer.get(UserRow, (await e.owner_account()).id)).email = "current-supervisor@example.com"
                        elif change.startswith("closed-"):
                            for member in await writer.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.group_id == control.group_id)):
                                member.consumed_at = captured.item.created_at - timedelta(seconds=1) if change == "closed-before" else e.clock.now()
                                member.closed_reason = "discarded" if change == "closed-other" else "superseded"
                    if change == "closed-owner":
                        actor = PrincipalRef("human", e.link.owner_user_id)
                        conversations = e.app.state.agent_conversations
                        conversation = await conversations.create(actor=actor, instance_id=e.instance.id, creation_id=uuid4().hex)
                        execution = await conversations.execution(actor=actor, thread_id=conversation["thread_id"])
                        await WorkExecution(human.work).reserve(
                            execution=execution, work_id=work["id"], request=ActivateWork(operation_id=control.id, expected_revision=work["revision"], expected_assignment_revision=work["assignment_revision"])
                        )
                    if change == "age":
                        # The final delivery check must handle an expired button before its periodic sweep.
                        e.clock.advance_wall(timedelta(days=e.host.config.callbacks.max_age_days))
                return result
            except Exception as error:
                if capability:
                    from app.telegram_bots.work_callback_denials import callback_facts

                    async with e.e.sf() as reader:
                        latest = await reader.get(TelegramCallbackRow, control.id)
                        actual = callback_facts(latest)
                    error.add_note(
                        repr(
                            {
                                "callback_differences": {
                                    key: (captured.item.payload["work_callback_denial"]["callback"].get(key), value) for key, value in actual.items() if captured.item.payload["work_callback_denial"]["callback"].get(key) != value
                                },
                                "consumed": str(latest.consumed_at),
                                "closed_reason": latest.closed_reason,
                            }
                        )
                    )
                source_errors.append(error)
                raise

        monkeypatch.setattr(source, "read_part", read)

        async def authorize(captured, **kwargs):
            if change == "quiet" and not changed:
                assert kwargs["silent"] is False
                changed.append(change)
                async with e.e.sf.begin() as writer:
                    settings = await writer.get(TelegramPersonSettingsRow, e.link.owner_user_id)
                    settings.quiet_enabled = True
                    minute = e.clock.now().hour * 60 + e.clock.now().minute
                    settings.quiet_start_minute, settings.quiet_end_minute = minute, (minute + 60) % 1440
            return await actual_authorize(captured, **kwargs)

        monkeypatch.setattr(source, "authorize", authorize)
        before = len(e.normal.calls)
        assert await e.channel.handle_update(press(e, 6802, control.id, message_id=control.message_id))
        await e.channel._drain_ingress()
        from app.telegram_bots.work_callback_denials import validate_intent

        async with e.e.sf() as reader:
            denial = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.payload["work_callback_denial"]["callback"]["id"].as_string() == control.id))
            assert denial is not None
            intent = denial.payload["work_callback_denial"]
        assert validate_intent(intent) == intent
        if change == "force-reply":
            async with e.e.sf.begin() as writer:
                saved = await writer.get(TelegramOutboxRow, denial.id)
                saved.parts = [{**part, "force_reply": True} for part in saved.parts]
            changed.append(change)
        if change is not None and change.startswith("replay-"):
            from app.telegram_bots.callbacks import _row

            if change == "replay-sent":
                await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
            async with e.e.sf() as reader:
                saved = await reader.get(TelegramOutboxRow, denial.id)
                fields = ("payload", "parts", "state", "claim_owner", "claim_id", "claimed_at", "message_id")
                original_delivery = deepcopy({key: getattr(saved, key) for key in fields})
            await source.offer(e.link, _row(control), guard=e.host.notifications.chat.guard(e.channel, e.link), query_id=intent["query_id"])
            async with e.e.sf() as reader:
                saved = await reader.get(TelegramOutboxRow, denial.id)
                assert {key: getattr(saved, key) for key in fields} == original_delivery
            changed.append(change)
            before = len(e.normal.calls)
        if change == "quiet":
            async with e.e.sf.begin() as writer:
                (await writer.get(TelegramBotLinkRow, e.link.id)).last_update_at = e.clock.now() - timedelta(seconds=e.host.config.outbox.recent_act_seconds + 1)
        withheld = change in {"restored", "reserved", "ack", "age", "replay-sent", "closed-before", "closed-other", "closed-owner", "force-reply"}
        if withheld:
            for _ in range(3):
                e.clock.advance(5)
                await e.host.sender.tick()
                await e.host.sender.drain()
            assert changed == [change]
        else:
            try:
                await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
            except TimeoutError:
                if source_errors:
                    raise source_errors[0]
                raise
        supervisor = await e.owner_account()
        sent = [call.parameters for call in e.normal.calls[before:] if call.endpoint == "sendMessage"]
        expected = render("denied.start", "en-US", name=e.instance.name, supervisor=supervisor.email)
        if withheld:
            assert not any(call["text"] == expected for call in sent)
        else:
            assert sent and sent[-1]["text"] == expected
            if change is not None and not capability:
                assert changed == [change]
            if change == "quiet":
                assert sent[-1]["disable_notification"] is True
        if change != "age":  # Advancing wall time can also make an authorized assignment reminder due.
            assert all(work["objective"] not in call["text"] for call in sent)
        async with e.e.sf() as reader:
            if change in {"restored", "force-reply", "age"}:
                retired = await reader.get(TelegramOutboxRow, denial.id)
                assert retired.state == "skipped", (retired.state, retired.skip_reason)
                if change == "age":
                    assert retired.skip_reason == "superseded"
            assert await reader.get(TelegramActRow, control.id) is None
            promise = await reader.scalar(select(AgentWorkAttemptRow).where(AgentWorkAttemptRow.activation_id == control.id))
            assert (promise is not None) is (change == "closed-owner")
            if promise is not None:
                assert promise.run_id is None and promise.work_id == work["id"]
            event = await reader.scalar(select(AgentWorkEventRow).where(AgentWorkEventRow.operation_id == control.id))
            assert (event is not None) is (change == "closed-owner")
            if event is not None:
                assert event.work_id == work["id"]
            actual = await reader.get(TelegramCallbackRow, control.id)
            assert actual is not None
            assert actual.consumed_at is None or capability and actual.closed_reason == "superseded" or change in {"closed-before", "closed-other", "closed-owner"}
            assert ("work_action_id" in actual.payload) is (change == "reserved")
        assert not e.http_errors and not e.held_errors


@pytest.mark.asyncio
@pytest.mark.parametrize("pressed", ["work_details", "work_start", "work_change", "work_withdraw"])
async def test_a_button_of_a_task_that_was_closed_meanwhile_answers_without_naming_it(capture_environment, monkeypatch, tmp_path, pressed):
    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={"OPENAI_API_KEY": "sk-synthetic"})
    async with installed_worker(capture_environment, monkeypatch, tmp_path) as e:
        request = DelegateWork(operation_id=uuid4().hex, objective="Review the private guide", success_criteria="Report verified gaps")
        work = await AgentWork(e.app.state.agent_instances).delegate(actor=PrincipalRef("human", e.link.owner_user_id), instance_id=e.instance.id, request=request)

        async def button(kind):
            async with e.e.sf() as reader:
                found = await reader.scalar(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == kind, TelegramCallbackRow.target_id == work["id"]))
            assert found is not None and found.payload["presentation_pending"] is False
            return found

        assert await e.channel.handle_update(Update.de_json(update_payload(6800, message_id=6800, account=PERSON, text="/work"), e.channel.bot))
        await e.channel._drain_ingress()
        await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
        control = await button("work_details")
        if pressed != "work_details":
            assert await e.channel.handle_update(press(e, 6801, control.id, message_id=control.message_id))
            await e.channel._drain_ingress()
            await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
            control = await button(pressed)
        async with e.e.sf.begin() as writer:
            (await writer.get(AgentInstanceRow, e.instance.id)).sharing = "shared"
            row = await writer.get(AgentWorkRow, work["id"])
            row.giver_id, row.open_to_everyone = COLLEAGUE, False

        before = len(e.normal.calls)
        assert await e.channel.handle_update(press(e, 6802, control.id, message_id=control.message_id))
        await e.channel._drain_ingress()
        await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
        sent = [call.parameters["text"] for call in e.normal.calls[before:] if "text" in call.parameters and call.endpoint in {"sendMessage", "editMessageText"}]
        assert sent == [render("stale.not_waiting", "en-US")]
        async with e.e.sf() as reader:
            assert await reader.scalar(select(AgentWorkAttemptRow.id).where(AgentWorkAttemptRow.work_id == work["id"])) is None
        assert not e.http_errors and not e.held_errors

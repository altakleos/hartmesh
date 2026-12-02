"""Installed request controls are derived from real Native request records."""

import asyncio
from uuid import uuid4

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from _run_output_capture_test_support import capture_environment as capture_environment
from _run_output_capture_test_support import output_store as output_store
from _telegram_compose_turn_support import _delivered, render_compose_config
from _telegram_work_worker_support import installed_worker
from test_telegram_retained_management_refusals import button, tap
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging

from app.telegram_bots.render import render
from deerflow.agent_instances.human_input import HumanInput
from deerflow.agent_instances.human_input_contract import CreateRequest
from deerflow.agent_instances.work import AgentWork
from deerflow.agent_instances.work_contract import DelegateWork
from deerflow.spaces.contract import PrincipalRef


async def decision_confirmation(e):
    human, actor = HumanInput(AgentWork(e.app.state.agent_instances)), PrincipalRef("human", e.link.owner_user_id)
    work = await human.work.delegate(actor=actor, instance_id=e.instance.id, request=DelegateWork(operation_id=uuid4().hex, objective="Review the guide", success_criteria="Report verified gaps"))
    request = await human.create(
        actor=actor,
        instance_id=e.instance.id,
        work_id=work["id"],
        request=CreateRequest(
            operation_id=uuid4().hex,
            expected_work_revision=work["revision"],
            expected_assignment_revision=work["assignment_revision"],
            purpose="decision",
            question="Choose a guide",
            reason="A current guide is required",
            expected_response="An explicit choice",
            choices=["Use the current guide"],
        ),
    )
    await e.host.work_callbacks.outcomes.plans.plan(e.link, request_id=request["id"], dedupe_key="actual-decision:" + request["id"])
    await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
    await tap(e, await button(e, "decide_choice"), 7060)
    await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
    return work, request, await button(e, "decide_confirm_resume")


@pytest.mark.asyncio
async def test_default_decision_offers_explicit_resume(capture_environment, monkeypatch, tmp_path):
    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={"OPENAI_API_KEY": "sk-synthetic"})
    async with installed_worker(capture_environment, monkeypatch, tmp_path) as e:
        _work, _request, control = await decision_confirmation(e)
        assert control.kind == "decide_confirm_resume" and control.message_id is not None


async def voice_confirmation(e, monkeypatch):
    from test_telegram_voice_notes import Transcribing, note

    from deerflow.persistence.telegram_bots.model import TelegramInboundMarkRow, TelegramOutboxRow

    monkeypatch.setattr("app.telegram_bots.inbox._now", e.clock.now)
    human, actor = HumanInput(AgentWork(e.app.state.agent_instances)), PrincipalRef("human", e.link.owner_user_id)
    work = await human.work.delegate(actor=actor, instance_id=e.instance.id, request=DelegateWork(operation_id=uuid4().hex, objective="Review the guide", success_criteria="Report verified gaps"))
    request = await human.create(
        actor=actor,
        instance_id=e.instance.id,
        work_id=work["id"],
        request=CreateRequest(
            operation_id=uuid4().hex,
            expected_work_revision=work["revision"],
            expected_assignment_revision=work["assignment_revision"],
            purpose="information",
            question="Which account should be used?",
            reason="An account must be selected",
            expected_response="The account name",
        ),
    )
    identity = await e.host.work_callbacks.outcomes.plans.plan(e.link, request_id=request["id"], dedupe_key="actual-question:" + request["id"])
    await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
    async with e.e.sf() as reader:
        question = await reader.get(TelegramOutboxRow, identity)
        assert question.state == "sent" and question.parts[-1]["message_ids"]
        anchor = question.parts[-1]["message_ids"][-1]
    transcriber = Transcribing(text="Use the current account.")
    monkeypatch.setattr("app.telegram_bots.voice.resolve_transcriber", lambda config, **kwargs: transcriber)

    async def audio(url, *, ceiling, max_bytes, before_dispatch, on_failed_close=None):
        await before_dispatch()
        return b"opus-audio"

    monkeypatch.setattr(e.normal, "read_file_capped", audio, raising=False)
    await e.host.settings.update(e.link.owner_user_id, voice_agreed_for="openai", voice_agreed_at=e.clock.now())
    e.normal.enqueue("getFile", result={"file_id": "voice-7061", "file_unique_id": "unique-7061", "file_size": 10, "file_path": "voice/note.oga"})
    assert await e.channel.handle_update(note(e, 7061, quoted=anchor))
    await e.channel._drain_ingress()
    await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
    async with e.e.sf() as reader:
        incoming = await reader.get(TelegramInboundMarkRow, (e.link.id, 7061, e.link.chat_id))
        assert incoming.route_kind == "work_answer" and not incoming.operation_ids
    assert len(transcriber.calls) == 1
    return work, request, await button(e, "voice_save_resume")


@pytest.mark.asyncio
async def test_default_voice_offers_explicit_resume(capture_environment, monkeypatch, tmp_path):
    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={"OPENAI_API_KEY": "sk-synthetic"})
    async with installed_worker(capture_environment, monkeypatch, tmp_path) as e:
        _work, _request, control = await voice_confirmation(e, monkeypatch)
        assert control.kind == "voice_save_resume" and control.message_id is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("entry,when,missing", [("decision", "offered", "runs:create"), ("decision", "saving", "runs:create"), ("decision", "saving", "agents:write"), ("voice", "saving", "runs:create")])
async def test_resume_without_the_permission_to_start_says_so_and_never_names_the_owner(capture_environment, monkeypatch, tmp_path, entry, when, missing):
    """The account's permission refuses, whether it was gone at the press or went while the choice was being saved."""
    import importlib

    from deerflow.config.app_config import peek_loaded_app_config
    from deerflow.config.authorization_config import AuthorizationConfig

    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={"OPENAI_API_KEY": "sk-synthetic"})
    async with installed_worker(capture_environment, monkeypatch, tmp_path) as e:
        _work, _request, control = await (decision_confirmation(e) if entry == "decision" else voice_confirmation(e, monkeypatch))
        removed = []
        if when == "offered":
            policy = {"routes": {"allow": "*", "deny": [missing]}}
            monkeypatch.setattr(
                peek_loaded_app_config(), "authorization", AuthorizationConfig.model_validate({"enabled": True, "provider": {"use": "deerflow.authz.rbac:RbacAuthorizationProvider", "config": {"roles": {"admin": policy, "user": policy}}}})
            )
        else:
            module = importlib.import_module("app.telegram_bots." + ("work_control_admission" if entry == "decision" else "work_untied_inputs"))
            prepare = module.prepare_attention

            async def prepared(*args, **kwargs):
                admission = await prepare(*args, **kwargs)

                async def checked(**options):
                    held, target = await admission(**options)
                    if options.get("session") is not None:
                        removed.append(missing)
                        held = held - {missing}
                    return held, target

                return checked

            monkeypatch.setattr(module, "prepare_attention", prepared)
        before = len(e.normal.calls)
        await tap(e, control, 7090)
        await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
        sent = [call.parameters.get("text") for call in e.normal.calls[before:] if call.endpoint == "sendMessage"]
        assert sent == [render("denied.start", "en-US")]
        assert bool(removed) is (when == "saving")


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["decision", "voice"])
@pytest.mark.parametrize("cause,key", [("brief", "start.brief_changed"), ("settings", "start.settings_changing"), ("access", "access.agent_off")])
async def test_resume_that_cannot_start_for_another_reason_says_that_reason(capture_environment, monkeypatch, tmp_path, entry, cause, key):
    """Only a missing permission to start is told as one: no access and every other obstacle say what they are."""
    from deerflow.agent_instances.contract import DefinitionSnapshot
    from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow, AgentLifecycleRow

    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={"OPENAI_API_KEY": "sk-synthetic"})
    async with installed_worker(capture_environment, monkeypatch, tmp_path) as e:
        _work, _request, control = await (decision_confirmation(e) if entry == "decision" else voice_confirmation(e, monkeypatch))
        async with e.e.sf.begin() as writer:
            if cause == "brief":
                snapshot = DefinitionSnapshot.capture(owner_id=e.link.owner_user_id, config={"name": "analyst", "skills": [], "mcp_plugins": [], "work_policy": {"enabled": True}}, soul="A brief the owner changed.")
                writer.add(AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id=snapshot.owner_id, config=snapshot.config, soul=snapshot.soul))
                await writer.flush()
                (await writer.get(AgentInstanceRow, e.instance.id)).definition_revision = snapshot.revision
            elif cause == "settings":
                writer.add(
                    AgentLifecycleRow(
                        instance_id=e.instance.id,
                        operation_id=uuid4().hex,
                        actor_id=e.link.owner_user_id,
                        generation=e.instance.generation,
                        home_generation=1,
                        home_id=e.instance.home_id,
                        request={},
                        attachment_ids=[],
                        phase="pending",
                        prior_status="active",
                    )
                )
            else:
                await e.hold(writer, e.instance.id, e.link.owner_user_id, None)
        before = len(e.normal.calls)
        await tap(e, control, 7095)
        await asyncio.wait_for(_delivered(e.e, e.host, e.clock), 30)
        said = [call.parameters.get("text") for call in e.normal.calls[before:] if call.endpoint in {"sendMessage", "answerCallbackQuery"} and call.parameters.get("text")]
        assert render(key, "en-US", name=e.instance.name, product=e.host.product_name) in said
        assert render("denied.start", "en-US") not in said

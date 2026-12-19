"""Unattended workers save an actionable result when a service refuses renewal."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from types import SimpleNamespace
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from _run_output_capture_test_support import capture_environment as capture_environment
from _run_output_capture_test_support import output_store as output_store
from _telegram_compose_turn_support import CHAT_COMPLETIONS_KEYS, _delivered, chat_completions_stream, install_provider_wire, render_compose_config
from _telegram_work_worker_support import WorkerProviderWire, installed_worker, propose
from sqlalchemy import select, text
from support.service_endpoint_stub import Reply
from test_service_connection_runtime import installation as installation
from test_telegram_callback_commands import press
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging

from app.gateway.services import launch_scheduled_thread_run
from app.scheduler.service import ScheduledTaskService
from deerflow.agent_instances import connections
from deerflow.mcp import personal_network
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkEventRow, AgentWorkRow
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_runs import ScheduledTaskRunRepository
from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
from deerflow.persistence.service_connections.model import ServiceConnectionRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramCallbackRow, TelegramOutboxRow

pytestmark = pytest.mark.parametrize(("output_store", "installation"), [("sqlite", "sqlite"), ("postgres", "postgres")], indirect=True, ids=["sqlite", "postgres"])


def _tool_text(message):
    content = message["content"]
    return content if isinstance(content, str) else "".join(part.get("text", "") for part in content)


@asynccontextmanager
async def _worker_with_refusal(environment, install, monkeypatch, tmp_path):
    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={**CHAT_COMPLETIONS_KEYS, "HARTMESH_AGENT_CONNECTIONS": "on"}, tweak=lambda c: c.setdefault("agent_connections", {}).update(enabled=True))
    # The pinned service and the model SDK share HTTPX but use independent transports.
    monkeypatch.setattr(personal_network, "httpx", SimpleNamespace(**vars(httpx)))
    env = install("sample-mail")
    wire = WorkerProviderWire([], chat_completions_stream(text_value="Mail check"))
    install_provider_wire(monkeypatch, wire, loopback_port=env.stub.port)
    env.stub.renewal_reply = Reply(400, {"error": "invalid_grant"})

    def call():
        assert "sample-mail_read_message" in {tool["function"]["name"] for tool in json.loads(wire.lead_bodies[-1])["tools"]}
        # Discovery succeeded. Expire the bearer between assembly and the actual call.
        with env.store.transaction(write=True) as db:
            db.get(ServiceConnectionRow, env.id).access_expires_at = time.time() - 1
        return chat_completions_stream(tool=("sample-mail_read_message", {}), identity="chatcmpl-read-mail")

    def refused():
        messages = json.loads(wire.lead_bodies[-1])["messages"]
        prefix = "Error: Tool 'sample-mail_read_message' failed: "
        [text] = [_tool_text(message) for message in messages if message["role"] == "tool" and prefix in _tool_text(message)]
        return text.split(prefix, 1)[1]

    async with installed_worker(environment, monkeypatch, tmp_path, custody="company") as worker:
        yield worker, wire, call, refused
        assert not wire.replies and not wire.errors
        with env.store.transaction() as db:
            row = db.get(ServiceConnectionRow, env.id)
            assert (row.state, row.state_reason) == ("needs-reconnect", "renewal-refused")
        assert [parse_qs(body.decode())["grant_type"] for body in env.stub.bodies("/token")] == [["refresh_token"]]
        requests = [json.loads(body) for body in env.stub.bodies("/mcp") if body]
        assert any(req["method"] == "tools/list" for req in requests)
        assert all(req["method"] != "tools/call" for req in requests)


async def _saved_result(reader, run_id):
    run = await reader.get(RunRow, run_id)
    assert run.status == "success", run.error
    events = await reader.scalars(select(RunEventRow.content).where(RunEventRow.run_id == run_id, RunEventRow.event_type == "llm.tool.result"))
    [refusal] = [message for message in map(json.loads, events) if message["name"] == "sample-mail_read_message"]
    assert refusal["status"] == "error"
    assert refusal["artifact"] == {"connection_card": {"kind": "reconnect", "service_id": "sample-mail", "service_name": "Sample Mail", "scope": "company", "owner_user_id": None}}
    result = run.last_ai_message
    assert "Sample Mail was not used" in result and "company's Sample Mail connection needs reconnecting" in result
    assert "administrator" in result.lower() and "Settings > Connections" in result
    assert not any(secret in result for secret in ("access-seed", "refresh-seed", "sample-mail-test-secret"))
    return result


@pytest.mark.asyncio
async def test_schedule_occurrence_saves_connection_refusal(capture_environment, installation, monkeypatch, tmp_path):
    async with _worker_with_refusal(capture_environment, installation, monkeypatch, tmp_path) as (worker, wire, call, refused):
        wire.replies = [call, lambda: chat_completions_stream(text_value=refused(), identity="chatcmpl-result")]
        tasks = ScheduledTaskRepository(capture_environment.sf)
        occurrences = ScheduledTaskRunRepository(capture_environment.sf)
        scheduler = ScheduledTaskService(task_repo=tasks, task_run_repo=occurrences, launch_run=partial(launch_scheduled_thread_run, app=worker.app), poll_interval_seconds=1, lease_seconds=60, max_concurrent_runs=1)
        worker.app.state.scheduled_task_service = scheduler
        now = datetime.now(UTC)
        task_id = uuid4().hex
        await tasks.create(
            task_id=task_id,
            user_id=worker.link.owner_user_id,
            thread_id=None,
            context_mode="fresh_thread_per_run",
            assistant_id=None,
            title="Check mail",
            prompt="Read the Sample Mail message and report what happened.",
            schedule_type="once",
            schedule_spec={"run_at": now.isoformat()},
            timezone="UTC",
            next_run_at=now,
        )
        await scheduler.run_once(now=now)
        async with asyncio.timeout(45):
            while True:
                [occurrence] = await occurrences.list_by_task(task_id)
                if occurrence["finished_at"] is not None:
                    break
                await asyncio.sleep(0.1)
        assert occurrence["status"] == "success", (occurrence, wire.errors)
        async with capture_environment.sf() as reader:
            refusal = await _saved_result(reader, occurrence["run_id"])
            assert len(refusal) > 160
            assert occurrence["summary"] == refusal[:159].rstrip() + "…"


@pytest.mark.asyncio
async def test_assignment_attempt_saves_connection_refusal(capture_environment, installation, monkeypatch, tmp_path):
    async with _worker_with_refusal(capture_environment, installation, monkeypatch, tmp_path) as (worker, wire, call, refused):
        [choice] = await asyncio.to_thread(connections.list_connections, worker.instance.id, manager=True)
        await asyncio.to_thread(connections.change_grant, worker.instance.id, choice["id"], worker.link.owner_user_id, give=True)
        operation = uuid4().hex

        revision = None

        def read_mail():
            nonlocal revision
            message = json.loads(wire.lead_bodies[-1])["messages"][-1]
            assert message["role"] == "tool"
            text = _tool_text(message)
            # Work context may be carried in a tool-result content envelope.
            value, _ = json.JSONDecoder().raw_decode(text[text.index("{") :])
            while "content" in value and "work" not in value:
                value = value["content"]
                if isinstance(value, str):
                    value = json.loads(value)
            revision = value["work"]["revision"]
            return call()

        def report():
            return chat_completions_stream(tool=("report_work", {"report": {"operation_id": operation, "expected_revision": revision, "action": "outcome", "statement": refused()}}), identity="chatcmpl-report")

        wire.replies = [
            chat_completions_stream(tool=("propose_assignment", {"proposal": {"objective": "Read Sample Mail", "success_criteria": "Report what happened"}})),
            chat_completions_stream(tool=("read_work_context", {}), identity="chatcmpl-context"),
            read_mail,
            report,
            lambda: chat_completions_stream(text_value=refused(), identity="chatcmpl-final"),
        ]
        await propose(worker)
        async with capture_environment.sf() as reader:
            if capture_environment.dialect == "sqlite":
                # Hold a real read snapshot as another client could while
                # Telegram accepts the assignment and writes its receipts.
                await reader.execute(text("BEGIN"))
            control = (await reader.scalars(select(TelegramCallbackRow).where(TelegramCallbackRow.kind == "assign_start", TelegramCallbackRow.consumed_at.is_(None)))).one()
            assert await worker.channel.handle_update(press(worker, 2702, control.id, message_id=control.message_id))
            await worker.channel._drain_ingress()
        async with capture_environment.sf() as reader:
            admitted = await reader.get(TelegramActRow, control.id)
            assert admitted is not None, "Telegram must persist the accepted assignment while its control is being observed"
            assert (admitted.kind, admitted.link_id) == ("delegate", worker.link.id)
        async with asyncio.timeout(45):
            while True:
                worker.clock.advance(1)
                async with capture_environment.sf() as reader:
                    attempt = await reader.scalar(select(AgentWorkAttemptRow))
                    if attempt is not None and attempt.settled_at is not None:
                        work = await reader.get(AgentWorkRow, attempt.work_id)
                        assert work.outcome is not None, wire.errors
                        assert work.outcome["attempt_id"] == attempt.id
                        assert work.outcome["statement"] == await _saved_result(reader, attempt.run_id)
                        break
                await asyncio.sleep(0.1)

        # Settlement precedes the Gateway output read and the Telegram receipt.
        # Shutting down here can cancel that read or race the sender's SQL writer.
        await worker.host.notifications.events.tick()
        await asyncio.wait_for(_delivered(capture_environment, worker.host, worker.clock), 30)
        async with capture_environment.sf() as reader:
            settlement = select(AgentWorkEventRow.id).where(AgentWorkEventRow.work_id == attempt.work_id, AgentWorkEventRow.action == "attempt_settled").scalar_subquery()
            receipt = await reader.scalar(select(TelegramOutboxRow).where(TelegramOutboxRow.event_id == settlement, TelegramOutboxRow.payload["work_event_intent"]["key"].as_string() == "review.ready"))
            assert receipt is not None and receipt.state == "sent"
            assert receipt.payload["work_event_intent"]["attempt_id"] == attempt.id

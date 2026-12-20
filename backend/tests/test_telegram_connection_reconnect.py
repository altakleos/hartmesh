"""Deliver a real tool refusal through the paired Telegram worker."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from _config_singleton_guard import restore_config_singletons as restore_config_singletons
from _run_output_capture_test_support import capture_environment as capture_environment
from _run_output_capture_test_support import output_store as output_store
from _telegram_compose_turn_support import CHAT_COMPLETIONS_KEYS, chat_completions_stream, install_provider_wire, render_compose_config
from _telegram_work_worker_support import WorkerProviderWire, installed_worker, propose
from sqlalchemy import select
from test_service_connection_runtime import installation as installation
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging

from deerflow.agent_instances import connections
from deerflow.mcp import personal_network
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_connections.model import ServiceConnectionRow


@pytest.mark.asyncio
async def test_telegram_delivers_the_web_reconnect_instructions_after_a_company_token_is_withdrawn(capture_environment, installation, monkeypatch, tmp_path):
    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={**CHAT_COMPLETIONS_KEYS, "HARTMESH_AGENT_CONNECTIONS": "on"}, tweak=lambda config: config.setdefault("agent_connections", {"enabled": True}))
    (tmp_path / "extensions_config.json").write_text('{"mcpServers":{}}', encoding="utf-8")
    monkeypatch.setattr(personal_network, "httpx", SimpleNamespace(**vars(httpx)))
    company = installation("sample-mail")
    wire = WorkerProviderWire([], chat_completions_stream(text_value="Review"))

    def withdraw_and_call():
        company.stub.authority.access.clear()
        company.stub.authority.refresh.clear()
        return chat_completions_stream(tool=("sample-mail_read_message", {}))

    def report_tool_result():
        # The model fixture can repeat only the guidance it actually received.
        messages = json.loads(wire.lead_bodies[-1])["messages"]
        result = next(message["content"] for message in reversed(messages) if message["role"] == "tool")
        assert "Settings > Connections" in result and "administrator" in result.lower()
        return chat_completions_stream(text_value=result, identity="chatcmpl-reconnect")

    wire.replies.extend([withdraw_and_call, report_tool_result])
    install_provider_wire(monkeypatch, wire, loopback_port=company.stub.port)
    async with installed_worker(capture_environment, monkeypatch, tmp_path, custody="company") as worker:
        [choice] = await asyncio.to_thread(connections.list_connections, worker.instance.id, manager=True)
        await asyncio.to_thread(connections.change_grant, worker.instance.id, choice["id"], worker.link.owner_user_id, give=True)
        turn = await propose(worker)
        async with capture_environment.sf() as db:
            run = await db.get(RunRow, turn.run_id)
            assert run.status == "success", run.error
            events = await db.scalars(select(RunEventRow.content).where(RunEventRow.run_id == turn.run_id, RunEventRow.event_type == "middleware:connection_call"))
            changes = [json.loads(event)["changes"] for event in events]
        assert any(change.get("reason") == "needs-reconnect" for change in changes)
        replies = [call.parameters for call in worker.normal.calls if call.endpoint in {"sendMessage", "editMessageText"} and "Settings" in call.parameters.get("text", "")]
        assert replies
        final = replies[-1]
        assert "Connections" in final["text"]
        assert "Sample Mail" in final["text"] and "administrator" in final["text"].lower()
        assert "connection_card" not in final["text"] and not final.get("reply_markup")
        with company.store.transaction() as db:
            assert db.get(ServiceConnectionRow, company.id).state == "needs-reconnect"

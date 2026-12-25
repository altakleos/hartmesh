"""A paired Telegram employee finishes a captured turn with and without a company tool."""

import asyncio
import json

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from _run_output_capture_test_support import capture_environment as capture_environment
from _run_output_capture_test_support import output_store as output_store
from _telegram_compose_turn_support import CHAT_COMPLETIONS_KEYS, chat_completions_stream, install_provider_wire, render_compose_config
from _telegram_work_worker_support import WorkerProviderWire, finish_turn, installed_worker, propose
from sqlalchemy import select
from support.mcp_endpoint_stubs import EndpointStub
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging

from deerflow.agent_instances import connections
from deerflow.config.app_config import agent_connections_enabled
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.runtime.runs.output import TextOutputReceipt, receipt_from_kwargs
from deerflow.runtime.runs.output_inventory import EventInventoryEvidence, inventory_evidence_from_kwargs
from deerflow.runtime.runs.output_inventory_source import read_durable_inventory_source


@pytest.mark.asyncio
@pytest.mark.parametrize("granted", [False, True], ids=["no-grants", "issued-call"])
async def test_telegram_employee_connection_inventory(capture_environment, monkeypatch, tmp_path, granted):
    # Source checkouts preceding the bundle switch turn the same runtime setting on in YAML.
    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={**CHAT_COMPLETIONS_KEYS, "HARTMESH_AGENT_CONNECTIONS": "on"}, tweak=lambda config: config.setdefault("agent_connections", {"enabled": True}))
    assert await asyncio.to_thread(agent_connections_enabled)
    marker = "verified-guide"
    final_text = "The guide review is complete."
    wire = WorkerProviderWire([], chat_completions_stream(text_value="Guide review"))
    if granted:
        wire.replies.append(chat_completions_stream(tool=("records_echo", {"text": marker})))
    wire.replies.append(chat_completions_stream(text_value=final_text, identity="chatcmpl-result"))

    with EndpointStub() as endpoint:
        install_provider_wire(monkeypatch, wire, loopback_port=endpoint.port)
        settings = {"mcpServers": {"records": {"type": "http", "url": endpoint.url("/mcp"), "tool_name_prefix": True}}}
        (tmp_path / "extensions_config.json").write_text(json.dumps(settings), encoding="utf-8")
        async with installed_worker(capture_environment, monkeypatch, tmp_path, custody="company") as worker:
            [choice] = await asyncio.to_thread(connections.list_connections, worker.instance.id, manager=True)
            assert choice["name"] == "records" and choice["can_give"] and not choice["given"]
            if granted:
                await asyncio.to_thread(connections.change_grant, worker.instance.id, choice["id"], worker.link.owner_user_id, give=True)

            turn = await propose(worker)
            async with worker.e.sf() as reader:
                row = await reader.get(RunRow, turn.run_id)
                assert row.status == "success", row.error
                receipt = receipt_from_kwargs(row.kwargs_json)
                assert isinstance(receipt, TextOutputReceipt)
                assert (receipt.run_id, receipt.thread_id, receipt.owner_user_id) == (turn.run_id, row.thread_id, worker.link.owner_user_id)
                evidence = inventory_evidence_from_kwargs(row.kwargs_json)
                assert isinstance(evidence, EventInventoryEvidence)
                events = await reader.scalars(select(RunEventRow.content).where(RunEventRow.run_id == turn.run_id, RunEventRow.event_type == "middleware:connection_call").order_by(RunEventRow.seq))
                calls = [json.loads(content)["changes"] for content in events]
            audit = await read_durable_inventory_source(worker.e.event_store, evidence=evidence, output_receipt=receipt)
            assert audit.state == "matched" and audit.document.coverage == "complete"
            assert any(final_text in call.parameters.get("text", "") for call in worker.normal.calls if call.endpoint in {"sendMessage", "editMessageText"})
            offered = {tool["function"]["name"] for tool in json.loads(wire.lead_bodies[0])["tools"]}
            assert ("records_echo" in offered) == granted

        requests = [json.loads(body) for body in endpoint.bodies("/mcp") if body]
        issued = [message["params"] for message in requests if message.get("method") == "tools/call"]
        assert [(params["name"], params["arguments"]) for params in issued] == ([("echo", {"text": marker})] if granted else [])
        assert [call["outcome"] for call in calls] == (["sending", "made"] if granted else [])
        if granted:
            assert calls[0]["call_id"] == calls[1]["call_id"]
            assert all(call["instance_id"] == worker.instance.id and call["origin"] == "message" for call in calls)
            assert any("echo:" + marker in body for body in wire.lead_bodies[1:])


@pytest.mark.asyncio
@pytest.mark.parametrize("disable_sender", [False, True])
async def test_shared_telegram_synth_uses_only_senders_limited_sample_mail_and_delivers_no_tool_line(capture_environment, monkeypatch, tmp_path, disable_sender):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    import httpx
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from support.service_endpoint_stub import Grant, ServiceEndpointStub, route_service_stubs
    from support.service_examples import example_catalogue

    from app.connections.cipher import connections_cipher
    from app.connections.store import ConnectionStore
    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.mcp import personal_network
    from deerflow.mcp.service_catalog import ServiceCatalog
    from deerflow.mcp.service_connections import set_connection_store
    from deerflow.mcp.service_host_binding import connection_hosts
    from deerflow.persistence.service_connections.model import ConnectionServiceRow, SynthConnectionGrantRow
    from deerflow.persistence.service_connections.sql import ServiceConnectionRepository
    from deerflow.persistence.user.access import DisabledIdentityRow

    await asyncio.to_thread(render_compose_config, tmp_path, monkeypatch, keys={**CHAT_COMPLETIONS_KEYS, "HARTMESH_AGENT_CONNECTIONS": "on"}, tweak=lambda config: config.setdefault("agent_connections", {"enabled": True}))
    (tmp_path / "extensions_config.json").write_text('{"mcpServers":{}}', encoding="utf-8")
    final = "The requested message has been read."
    wire = WorkerProviderWire([chat_completions_stream(tool=("my_sample-mail_read_message", {})), chat_completions_stream(text_value=final, identity="chatcmpl-done")], chat_completions_stream(text_value="Reading"))
    loop = asyncio.get_running_loop()
    offered = loop.create_future()
    release_reply = loop.create_future()

    async def hold_first_offer(request):
        tools = json.loads(request.content or b"{}").get("tools")
        if tools:
            if not offered.done():
                offered.set_result({tool["function"]["name"] for tool in tools})
            await asyncio.shield(release_reply)

    env = capture_environment
    with ServiceEndpointStub("sample-mail") as stub:
        entry = example_catalogue().entry("sample-mail").model_copy(update={"mcp_url": stub.endpoint("mcp"), "token_endpoint": stub.endpoint("token")})
        install_provider_wire(monkeypatch, wire, loopback_port=stub.port, before_async_reply=hold_first_offer if disable_sender else None)
        # Keep the localhost service adapter scoped to the public-only client. Model traffic has its own fake transport.
        monkeypatch.setattr(personal_network, "httpx", SimpleNamespace(**vars(httpx)))
        route_service_stubs(monkeypatch, stub)
        async with installed_worker(env, monkeypatch, tmp_path, custody="company") as worker:
            url = env.engine.url
            if url.get_backend_name() == "postgresql":
                async with env.sf() as session:
                    schema = await session.scalar(text("SELECT current_schema()"))
                engine = create_engine(url.set(drivername="postgresql+psycopg"), connect_args={"options": f"-c search_path={schema} -c lock_timeout=5s"})
            else:
                engine = create_engine(url.set(drivername="sqlite"))
            store = ConnectionStore(sessionmaker(engine), connections_cipher({"HARTMESH_PROVIDER_KEYS_SECRET": "A" * 40}), ServiceCatalog([entry], (), verification=True))
            previous = set_connection_store(store)
            try:
                owner = worker.link.owner_user_id
                stub.authority.access["telegram-access"] = Grant(stub.client_id, None)
                with store.transaction(write=True) as db:
                    now = datetime.now(UTC)
                    db.add(ConnectionServiceRow(service_id="sample-mail", enabled=True, enabled_by="admin", enabled_at=now))
                    row_id, _ = ServiceConnectionRepository(db).save_connection(
                        service_id="sample-mail",
                        issued_hosts=connection_hosts(entry),
                        scope="personal",
                        owner_user_id=owner,
                        method="sign-in",
                        client_id=stub.client_id,
                        connected_by=owner,
                        connected_at=now,
                        account_label=None,
                        scopes_granted=[],
                        access_expires_at=None,
                        wrap_for_id=lambda row_id: (store.cipher.wrap(f"service-connection:{row_id}:access", "telegram-access"), None),
                    )
                    db.add(SynthConnectionGrantRow(agent_instance_id=worker.instance.id, connection_id=row_id, user_id=owner, granted_at=now, choice="with"))
                if disable_sender:
                    acquiring = asyncio.Event()

                    def disable_account():
                        loop.call_soon_threadsafe(acquiring.set)
                        with store.transaction(write=True) as db:
                            db.add(DisabledIdentityRow(issuer=LOCAL_ACCOUNT_ISSUER, subject=owner, disabled_at=now))
                            db.delete(db.get(SynthConnectionGrantRow, (worker.instance.id, row_id)))

                    async with asyncio.TaskGroup() as tasks:
                        turn_task = tasks.create_task(finish_turn(worker))
                        try:
                            async with asyncio.timeout(45):
                                assert "my_sample-mail_read_message" in await offered
                                # Only this event loop can release the outstanding SQLite writer.
                                async with env.sf() as holder:
                                    if env.dialect == "sqlite":
                                        await holder.execute(text("BEGIN IMMEDIATE"))
                                    writer = tasks.create_task(asyncio.to_thread(disable_account))
                                    await acquiring.wait()
                                    await holder.rollback()
                                await writer
                                release_reply.set_result(None)
                        finally:
                            if not release_reply.done():
                                release_reply.cancel()
                    turn = turn_task.result()
                    async with env.sf() as db:
                        assert await db.get(DisabledIdentityRow, (LOCAL_ACCOUNT_ISSUER, owner)) is not None
                        assert await db.get(SynthConnectionGrantRow, (worker.instance.id, row_id)) is None
                        run_id = (await db.scalars(select(RunRow.run_id).where(RunRow.metadata_json["channel_turn_id"].as_string() == turn.record.publication_id))).one()
                    # Removing access can stop Telegram's observation before the worker publishes its refusal.
                    record = await worker.app.state.run_manager.get(run_id, user_id=owner)
                    if record is not None and record.task is not None:
                        await asyncio.wait_for(asyncio.shield(record.task), 15)
                else:
                    run_id = (await propose(worker)).run_id
                async with env.sf() as db:
                    row = await db.get(RunRow, run_id)
                    receipts = await db.scalars(select(RunEventRow.content).where(RunEventRow.run_id == run_id, RunEventRow.event_type == "middleware:connection_call").order_by(RunEventRow.seq))
                    changes = [json.loads(content)["changes"] for content in receipts]
                inventory = {tool["function"]["name"] for tool in json.loads(wire.lead_bodies[0])["tools"]}
                assert not wire.errors, wire.errors
                assert "my_sample-mail_read_message" in inventory and not inventory.intersection({"my_sample-mail_send_message", "my_sample-mail_reply", "my_sample-mail_forward"})
                delivered = [call.parameters.get("text", "") for call in worker.normal.calls if call.endpoint in {"sendMessage", "editMessageText"}]
                if disable_sender:
                    assert row.status in {"success", "error", "timeout", "interrupted"}, row.status
                    assert not any(b'"tools/call"' in body for body in stub.bodies("/mcp"))
                    assert [(e["outcome"], e["reason"], e["scope"], e["owner_user_id"]) for e in changes] == [("refused", "account-off", "personal", owner)]
                else:
                    assert row.status == "success", row.error
                    assert [(e["outcome"], e["scope"], e["owner_user_id"]) for e in changes] == [("sending", "personal", owner), ("made", "personal", owner)]
                    assert any(final in message for message in delivered)
                assert all("Sample Mail" not in message and "my_sample-mail_" not in message for message in delivered)
            finally:
                set_connection_store(previous)
                engine.dispose()

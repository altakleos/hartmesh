"""Exercise actual emitted files, DEBUG logs, sign-in outcomes and durable synth receipts together."""

import json
import logging
from collections import defaultdict
from dataclasses import replace
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
import yaml
from sqlalchemy import select
from support.service_endpoint_stub import Reply
from support.service_gateway import ROOT, local_gateway
from test_company_credential_authority import connected as connected
from test_compose_tenant_bundle import CATALOG, _environ, _template_pointing_at
from test_compose_tenant_bundle import render_config as render_config
from test_compose_user_assignment import account_storage as account_storage
from test_compose_user_assignment import seated_accounts as seated_accounts
from test_service_connection_acceptance import connect, enable, ordinary_tool
from test_synth_account_commands import world as world

from app.connections.service import _raw_extensions
from app.gateway.auth.accounts import AccountsCommand
from deerflow.agent_instances import connection_tools, connections
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, ConnectionOrigin
from deerflow.config.app_config import reset_app_config
from deerflow.config.extensions_config import atomic_write_extensions_config, reset_extensions_config
from deerflow.mcp import service_connections as runtime
from deerflow.mcp.user_config import user_mcp_config_path
from deerflow.persistence.models.run_event import RunEventRow, RunEventThreadSeqRow
from deerflow.persistence.service_connections.model import ServiceSignInRow
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.journal import RunJournal
from deerflow.runtime.user_context import reset_current_user, set_current_user
from deerflow.spaces.contract import PrincipalRef


def exposed_credentials(canaries, surfaces):
    # Report only the credential class and sink, including when the regression fires.
    return sorted((category, name) for category, values in canaries.items() for name, content in surfaces.items() if any(value.encode() in content for value in values))


def test_scan_reports_only_credential_class_and_surface():
    categories = ("access", "refresh", "provided secret", "verifier", "key")
    surfaces = ("logs", "config.yaml", "extensions_config.json", "mcp.json", "tenant", "sign-in outcomes", "journal")
    canaries = {category: {uuid4().hex} for category in categories}
    for category, values in canaries.items():
        for name in surfaces:
            assert exposed_credentials(canaries, {name: next(iter(values)).encode()}) == [(category, name)]


def settings(root, owner, peer, renderer, monkeypatch):
    tenant = root / "tenant"
    tenant.mkdir()
    (tenant / "brand.json").write_text('{"company_name":"Test Company"}', encoding="utf-8")
    (tenant / "report-profiles").mkdir()
    (tenant / "report-profiles" / "example.json").write_text("{}", encoding="utf-8")
    output = root / "gateway" / "config.yaml"
    for key, value in {**_environ(), "HARTMESH_CONNECTION_VERIFY": "on", "HARTMESH_PUBLIC_HOST": "workspace.example", "HARTMESH_AGENT_CONNECTIONS": "on"}.items():
        monkeypatch.setenv(key, value)
    assert renderer.main(["--template", str(_template_pointing_at(root, tenant)), "--catalog", str(CATALOG), "--output", str(output)]) == 0
    config = yaml.safe_load(output.read_text(encoding="utf-8"))
    assert config["connection_sign_in"] == {"public_base_url": "https://workspace.example", "verification": True}
    assert config["tenant_bundle"]["path"] == str(tenant)
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(output))
    extensions = root / "gateway" / "extensions_config.json"
    monkeypatch.setenv("DEER_FLOW_EXTENSIONS_CONFIG_PATH", str(extensions))
    atomic_write_extensions_config(extensions, {"mcpServers": {}})
    monkeypatch.setenv("DEER_FLOW_HOME", str(root / "home"))
    for account in (owner, peer):
        personal = user_mcp_config_path(account)
        assert personal.is_relative_to(root)
        atomic_write_extensions_config(personal, {"mcpServers": {"existing": {"enabled": False, "type": "http", "url": "https://example.test/mcp"}}})
    return output, extensions, tenant


def inspect_files(root, output, extensions, tenant):
    personal = sorted(root.rglob("mcp.json"))
    assert len(personal) >= 2
    sources = [output, extensions, *personal, *(file for file in tenant.rglob("*") if file.is_file())]
    return {str(file.relative_to(root)): file.read_bytes() for file in sources}


def issued(canaries, provider):
    canaries["access"].update(provider.authority.access)
    canaries["refresh"].update(provider.authority.refresh)
    for body in provider.bodies("/token"):
        canaries["verifier"].update(parse_qs(body.decode()).get("code_verifier", []))


async def synth_receipts(world, monkeypatch):
    # Re-enter normal synth execution, then read the committed journal through a fresh store.
    actor = PrincipalRef("human", world.owner)
    synth = await world.synth()
    chat = await world.authority.create(actor=actor, instance_id=synth.id, creation_id=uuid4().hex)
    thread = chat["thread_id"]
    bound = replace(await world.authority.execution(actor=actor, thread_id=thread), connection_origin=ConnectionOrigin("message"))
    sample_mail = next(row for row in connections.list_connections(synth.id, manager=True) if row["service_id"] == "sample-mail")
    connections.change_grant(synth.id, sample_mail["id"], world.owner, give=True)
    monkeypatch.setattr(connection_tools, "connections_enabled", lambda: True)
    tools, _ = await connection_tools.issue_connection_tools(bound)
    action = next(tool for tool in tools if tool.name == "sample-mail_write_draft")
    async with world.sf.kw["bind"].begin() as db:
        for model in (RunEventRow, RunEventThreadSeqRow):
            await db.run_sync(lambda conn: model.__table__.create(conn, checkfirst=True))
    run = uuid4().hex
    journal = RunJournal(thread_id=thread, run_id=run, event_store=DbRunEventStore(world.sf), user_id=world.owner)
    monkeypatch.setattr(connection_tools, "get_runtime", lambda: SimpleNamespace(context={AGENT_EXECUTION_CONTEXT_KEY: bound, "__run_journal": journal}))
    await action.ainvoke({"type": "tool_call", "id": "draft-receipt", "name": action.name, "args": {}}, {})
    events = await DbRunEventStore(world.sf).list_events(thread, run, user_id=world.owner)
    assert [(event["event_type"], event["content"]["changes"]["outcome"]) for event in events] == [("middleware:connection_call", "sending"), ("middleware:connection_call", "made")]
    return json.dumps(events, default=str).encode()


@pytest.fixture
def temporary_gateway_config():
    # Both loaders cache the rendered files beyond the environment overrides.
    reset_app_config()
    reset_extensions_config()
    yield
    reset_app_config()
    reset_extensions_config()


@pytest.mark.asyncio
@pytest.mark.usefixtures("temporary_gateway_config")
async def test_debug_lifecycle_keeps_credentials_out_of_storage_and_output(world, connected, render_config, tmp_path, monkeypatch, caplog):
    canaries = defaultdict(set)
    surfaces = {}
    caplog.set_level(logging.DEBUG)
    with local_gateway(connected.store.sessions, connected.store.cipher, tmp_path, monkeypatch, actor_id=world.owner) as configure:
        output, extensions, tenant = settings(tmp_path, world.owner, world.peer, render_config, monkeypatch)
        env = configure("sample-mail", "sample-notes", "sample-pay")
        service = env.app.state.connection_service
        service.read_extensions = _raw_extensions
        sample_mail, sample_notes, sample_pay = env.entries
        mail, notes, payments = env.providers.values()
        mail.client_secret = "provided-" + uuid4().hex
        mail.authority.clients[mail.client_id] = mail.client_secret
        payments.key = "key-" + uuid4().hex
        canaries["provided secret"].add(mail.client_secret)
        canaries["key"].add(payments.key)

        identity = set_current_user(SimpleNamespace(id=world.owner))
        try:
            async with env.client as client:
                for entry in env.entries:
                    await enable(client, entry, env.providers[entry.id])
                # A provider can repeat a supplied value in a failure description. Exercise the stored detail as well as the success codes.
                mail.exchange_reply = Reply(400, {"error": "invalid_grant", "error_description": f"Refused setup value {mail.client_secret}"})
                await connect(client, sample_mail, mail, "exchange-failed")
                mail.exchange_reply = None
                await connect(client, sample_mail, mail)
                issued(canaries, mail)
                await connect(client, sample_pay, payments)
                await connect(client, sample_notes, notes, scope="personal")
                issued(canaries, notes)

                action = await ordinary_tool(sample_mail, mail)
                mail.authority.access.clear()
                assert await action.ainvoke({}) is not None
                issued(canaries, mail)
                assert any(parse_qs(body.decode()).get("grant_type") == ["refresh_token"] for body in mail.bodies("/token"))
                mail.authority.access.clear()
                mail.authority.refresh.clear()
                with pytest.raises(runtime.ConnectionNeedsReconnect):
                    await action.ainvoke({})
                await connect(client, sample_mail, mail, "reconnected")
                issued(canaries, mail)
                surfaces["journal"] = await synth_receipts(world, monkeypatch)
                assert world.owner.encode() in extensions.read_bytes()
                surfaces.update(inspect_files(tmp_path, output, extensions, tenant))
                with env.sessions() as db:
                    rows = db.execute(select(ServiceSignInRow.outcome, ServiceSignInRow.outcome_detail)).tuples().all()
                assert sorted(outcome for outcome, _ in rows) == ["connected", "connected", "exchange-failed", "reconnected"]
                assert any(detail and "[redacted]" in detail for _, detail in rows)
                surfaces["sign-in outcomes"] = json.dumps([tuple(row) for row in rows]).encode()
                assert (await client.delete(f"{ROOT}/sample-mail?scope=company")).status_code == 200
                await world.disable()
                release = await AccountsCommand(world.repo, tokens=None, schedules=None, connection_service=service).run("release-seat", account_id=world.owner)
                assert release["connections"] == {"deleted": 1, "cancelled": 1}
                cancellations = [parse_qs(body.decode()) for body in notes.bodies(urlsplit(sample_notes.revocation_endpoint).path)]
                assert any(form.get("token_type_hint") == ["refresh_token"] for form in cancellations)
                assert not notes.authority.refresh
        finally:
            reset_current_user(identity)

        surfaces.update({"after seat release/" + name: data for name, data in inspect_files(tmp_path, output, extensions, tenant).items()})
        with env.sessions() as db:
            remaining = db.execute(select(ServiceSignInRow.outcome, ServiceSignInRow.outcome_detail)).tuples().all()
        surfaces["remaining sign-in outcomes"] = json.dumps([tuple(row) for row in remaining]).encode()

    assert len(canaries["access"]) >= 4 and len(canaries["refresh"]) >= 4 and len(canaries["verifier"]) == 4
    assert any(record.levelno == logging.DEBUG for record in caplog.records)
    assert any(record.name == "deerflow.runtime.journal" and "Company connection call recorded" in record.getMessage() for record in caplog.records)
    surfaces["DEBUG logs"] = (caplog.text + "\n" + "\n".join(str(vars(record)) for record in caplog.records)).encode()
    assert exposed_credentials(canaries, surfaces) == []

"""Exercise a checked call through the catalogue credential and local transport."""

import asyncio
import json
import time
from base64 import b64decode
from dataclasses import replace
from datetime import timedelta

import pytest
from _attachment_fields import arguments, inline, pack, revision
from support.asking_service import AskingService
from support.service_installation import service_installation  # noqa: F401
from test_draft_files import Authority, Host, Request, Route
from test_mcp_call_checkpoint import SERVICE, TOOL, connected, product  # noqa: F401

from deerflow.mcp import service_connections, service_credentials, wire
from deerflow.mcp.service_questions import ConnectionChangedError, ServiceAsksFirst, catalogue_account, input_responses
from deerflow.persistence.service_connections.model import ServiceConnectionRow


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [False, True, "disconnect"])
async def test_checked_loopback(service_installation, monkeypatch, tmp_path, question):  # noqa: F811
    def build(service):
        installation = service_installation(service)
        stub = installation.stub
        stub.input_schema = Host.schema

        # The catalogue stub normally lists every tool with an empty schema.
        def listing(message):
            if message["method"] == "tools/list":
                tools = [{"name": name, "description": name, "inputSchema": stub.input_schema} for name in stub.tools]
                return 200, {"jsonrpc": "2.0", "result": {"tools": tools}}

        stub.stateless_reply = listing
        return installation

    env, install, invoke, events, _ = await connected(build, monkeypatch)
    host = Host(tmp_path)
    flow = host.open()
    definition = service_connections.stored_definitions()[SERVICE]
    request = Request()
    request.name = TOOL
    host.checkpoint = lambda: (definition, request, host.schema)
    route = Route(SERVICE, definition.url, env.id, "company", TOOL)
    args = arguments(inline(b"old\0"), revision())
    host.route = route
    host.item = replace(host.item, route=route)
    approved = pack(SERVICE, TOOL)
    del approved["tools"]["inspect"]
    from deerflow.mcp.tool_descriptions import parse_descriptions

    approved_digest = parse_descriptions(approved, SERVICE).coverage
    host.qualified = lambda identity, contract, digest, schema, outbound: identity == route and contract == "pinned-v1" and digest == approved_digest and schema == Host.schema
    rule = pack(SERVICE, TOOL)["tools"][TOOL]

    # Neither catalogue configuration triggers retention.
    reply = await invoke(**args)
    install(rule)
    assert (await invoke(**args))[0]["text"] == reply[0]["text"] == "Registered"
    assert env.stub.requests[-1].headers["mcp-param-recipient"] == args["to"]
    assert not list(host.directory.iterdir())
    assert len(events) == 2 and len(env.stub.requests_of("tools/call")) == 2

    async def save(headers):
        host.authority = Authority("admin", "admin", "task", catalogue_account.get()[1], route)
        first = await asyncio.to_thread(flow.local, "note")
        pinned = await asyncio.to_thread(flow.remote, "pinned-v1", "one", "a")
        return await asyncio.to_thread(flow.prepare, "one", args, [first, pinned], time.time() + 300)

    async def authorize(callback):
        return await service_credentials.authorized_operation(definition, callback, tool=TOOL, user_id="admin")

    handle = await authorize(save)
    spare = await authorize(save)
    host.save(b"replaced")
    host.current = "b"

    async def read(headers):
        return await asyncio.to_thread(host.open().review, handle)

    view = await authorize(read)
    assert view.files[0].content == b"old\0"
    send = wire.Sender.call
    refused = []

    async def checked(sender, name, arguments, extra, input_schema):
        assert name == TOOL and input_schema == Host.schema
        request.name = name
        host.checkpoint = lambda: (definition, request, input_schema)
        try:
            payload = await asyncio.to_thread(host.open().take, handle, arguments, original=view)
        except ValueError:
            refused.append((arguments, extra.get("requestState")))
            raise
        await asyncio.to_thread(host.save, b"another")
        host.current = "c"
        return await send(sender, name, json.loads(payload), extra, input_schema)

    monkeypatch.setattr(wire.Sender, "call", checked)
    if question == "disconnect":

        def latest(*_):
            with env.store.transaction(write=True) as session:
                row = session.get(ServiceConnectionRow, env.id)
                row.connected_at += timedelta(seconds=1)
                row.version += 1
            return "b"

        host.latest = latest
        with pytest.raises(service_connections.ServiceConnectionUnavailable):
            await invoke(**args)
        assert len(env.stub.requests_of("tools/call")) == 2
        return
    if question:
        env.stub.tool_answers[TOOL] = asking = AskingService()
        with pytest.raises(ServiceAsksFirst) as caught:
            await invoke(**args)
        pending = caught.value
        replay = wire.Replay(TOOL, pending.request_state, input_responses(pending.form, "ALLOW_THIS_TIME"), pending.connection_binding, 1)
        token = wire.replaying.set(replay)
        try:
            changed = {**args, "text": "changed"}
            with pytest.raises(service_connections.ServiceConnectionUnavailable):
                await invoke(**changed)
            assert refused == [(changed, pending.request_state)]
            handle = spare
            view = await authorize(read)
            with pytest.raises(service_connections.ServiceConnectionUnavailable):
                await invoke(**args)
            assert refused[-1] == (args, pending.request_state)
            with env.store.transaction(write=True) as session:
                row = session.get(ServiceConnectionRow, env.id)
                row.connected_at += timedelta(seconds=1)
                row.version += 1
            with pytest.raises(ConnectionChangedError):
                await invoke(**args)
        finally:
            wire.replaying.reset(token)
        assert len(asking.calls) == 1 and not asking.replays
    else:
        await invoke(**args)
    assert env.stub.requests[-1].headers["mcp-param-recipient"] == args["to"]
    calls = env.stub.requests_of("tools/call")
    assert len(calls) == 3
    assert b64decode(calls[-1]["params"]["arguments"]["files"][0]["data"], validate=True) == view.files[0].content == b"old\0"
    reference = calls[-1]["params"]["arguments"]["files"][1]
    versions = {"a": b"remote", "b": b"second", "c": b"last"}
    assert versions[reference["revision"]] == view.files[1].content == b"remote"
    assert versions[host.current] != view.files[1].content
    assert all(call["params"]["arguments"] == args for call in calls)
    assert all("another" not in str(call) and handle not in str(call) for call in calls)

"""Check credentialed one-shot handoffs against a service that loses its first reply."""

import asyncio
import time
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import replace
from threading import Event

import pytest
from _attachment_fields import inline
from _recovery_fields import arguments, pack
from support.service_installation import service_installation  # noqa: F401
from test_draft_files import Authority, Host, Request, Route
from test_mcp_call_checkpoint import SERVICE, TOOL, connected, product  # noqa: F401

from deerflow.mcp import service_connections, service_credentials
from deerflow.mcp.attempt_store import Store
from deerflow.mcp.one_submission import OneSubmission, Unsupported
from deerflow.mcp.protected_calls import Calls
from deerflow.mcp.service_questions import catalogue_account
from deerflow.mcp.tool_descriptions import parse_descriptions
from deerflow.persistence.service_connections.model import ConnectionServiceRow

STATUS = "read_message"


def receiver(stub, monkeypatch, malformed, held):
    effects = {}

    def receive(params):
        args = params["arguments"]
        identity = args.get("key") or args.get("other")
        if not identity:
            return {"error": {"code": -32602, "message": "missing key"}}
        duplicate = identity in effects
        effects.setdefault(identity, b64decode(args["files"][0]["data"], validate=True))
        if held and not duplicate:
            entered, release = held
            entered.set()
            assert release.wait(15)
        return {"result": {"state": "done" if duplicate else "drop"}}

    def status(params):
        key = params["arguments"]["attempt"]
        return {"result": {"state": "done" if key in effects else "pending", "attempt": key}}

    stub.tool_answers.update({TOOL: receive, STATUS: status})
    handler = stub._server.RequestHandlerClass
    reply = handler._reply

    def interrupt(self, response):
        if response.body and response.body.get("result") == {"state": "drop"}:
            if malformed:
                self._send(200, {"broken": True})
                return
            self.close_connection = True
            return
        reply(self, response)

    monkeypatch.setattr(handler, "_reply", interrupt)
    return effects


def test_transport_binds_route_and_validates_at_departure():
    route = Host.route
    seen = []
    transport = OneSubmission.controlled(route, lambda *_: seen.append("sent"), lambda *_: seen.append("lookup"))

    def reject():
        seen.append("check")
        raise PermissionError

    with pytest.raises(Unsupported):
        transport.submit(replace(route, account="other"), b"{}", before_send=reject)
    with pytest.raises(PermissionError):
        transport.submit(route, b"{}", before_send=reject)
    with pytest.raises(PermissionError):
        transport.lookup(route, "status", {"attempt": "id"}, before_send=reject)
    assert seen == ["check", "check"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("field", "after"), [("key", "retry"), ("other", "retry"), ("key", "withdraw"), ("key", "status"), ("key", "malformed"), ("key", "held"), ("key", "replace")])
async def test_protected_delivery(service_installation, monkeypatch, tmp_path, field, after):  # noqa: F811
    env, _, invoke, events, _ = await connected(service_installation, monkeypatch)
    host = Host(tmp_path)
    definition = service_connections.stored_definitions()[SERVICE]
    route = Route(SERVICE, definition.url, env.id, "company", TOOL)
    request = Request()
    request.name = TOOL
    host.checkpoint = lambda: (definition, request, Host.schema)
    args = arguments(inline(b"old\0"))
    raw = pack(SERVICE, TOOL)
    raw["tools"][STATUS] = raw["tools"].pop("status")
    raw["tools"][TOOL]["recovery"]["status"]["tool"] = STATUS
    raw["tools"][TOOL]["recovery"]["retry"]["field"] = field
    rules = parse_descriptions(raw, SERVICE)
    directory = tmp_path / "attempts"
    reply = await invoke(**args)
    env.store.catalog.descriptions[SERVICE] = rules
    assert (await invoke(**args))[0]["text"] == reply[0]["text"] == "Registered"
    assert len(events) == len(env.stub.requests_of("tools/call")) == 2
    assert not directory.exists() and not list(host.directory.iterdir())
    assert all(call["params"]["arguments"] == args for call in env.stub.requests_of("tools/call"))

    env.stub.input_schema = Host.schema
    held = (Event(), Event()) if after == "held" else None
    effects = receiver(env.stub, monkeypatch, after == "malformed", held)
    host.qualify = lambda identity, coverage, operation: "mail-1" if identity == route and coverage == rules.coverage else None
    host.evidence = lambda *_: None
    deadline = time.time() + 300

    async def authorized(callback, tool=TOOL):
        async def run(headers):
            def allowed(identity, name):
                if identity != route or name != tool or name != STATUS:
                    return False
                live = service_credentials._read(definition, name, "admin")
                return (live.id, live.connected_at.isoformat()) == catalogue_account.get() and live.headers() == headers

            host.authority = Authority("admin", "admin", "task", catalogue_account.get()[1], route)
            host.transport = OneSubmission.loopback(route, env.stub.port, headers, tool, Host.schema, success={"state": "done"})
            host.allow_status = allowed
            return await asyncio.to_thread(callback)

        return await service_credentials.authorized_operation(definition, run, tool=tool, user_id="admin")

    def fresh():
        flow = host.open()
        return flow.prepare("one", args, [flow.local("note")], deadline)

    def first():
        draft = fresh()
        calls = Calls(Store.create(directory), host)
        handle = calls.propose(args, deadline, draft=draft)
        assert calls.assess(handle, args, draft=draft).risk == "clear"
        if held:
            entered, release = held
            with ThreadPoolExecutor(1) as pool:
                result = pool.submit(copy_context().run, calls.submit, handle, args, draft=draft)
                try:
                    assert entered.wait(10)
                    other = Calls(Store(directory), host)
                    second = fresh()
                    proposal = other.propose(args, deadline, draft=second)
                    assert other.assess(proposal, args, draft=second).risk == "wait"
                    with pytest.raises(ValueError):
                        other.submit(proposal, args, draft=second)
                finally:
                    release.set()
                assert result.result() == "lost"
        else:
            assert calls.submit(handle, args, draft=draft) == ("unknown" if after == "malformed" else "lost")
        return handle, draft

    handle, draft = await authorized(first)
    assert len(env.stub.requests_of("tools/call")) == 3
    assert list(effects.values()) == [b"old\0"]

    def retry():
        return Calls(Store(directory), host).submit(handle, args, draft=draft, retry=True)

    if after in {"withdraw", "replace"}:

        def race():
            store = Store(directory)
            calls = Calls(store, host)
            waiting = Event()
            ready, locked = Event(), Event()
            write = store.write
            depart = calls.book.depart

            @contextmanager
            def observed():
                waiting.set()
                with write() as rows:
                    yield rows

            def final_write(*positional, **keywords):
                ready.set()
                assert locked.wait(5)
                store.write = observed
                return depart(*positional, **keywords)

            calls.book.depart = final_write
            with ThreadPoolExecutor(1) as pool:
                result = pool.submit(copy_context().run, calls.submit, handle, args, draft=draft, retry=True)
                assert ready.wait(10)
                with write():
                    locked.set()
                    assert waiting.wait(5)
                    if after == "withdraw":
                        with env.store.transaction(write=True) as session:
                            session.get(ConnectionServiceRow, SERVICE).enabled = False
                    else:
                        host.save(b"new")
                with pytest.raises((ValueError, service_connections.ServiceConnectionUnavailable)):
                    result.result()

        await authorized(race)
    elif after == "malformed":
        with pytest.raises(ValueError):
            await authorized(retry)
    elif after == "status":
        second = await authorized(fresh)
        proposal = await authorized(lambda: Calls(Store(directory), host).propose(args, deadline, draft=second))

        def risk():
            return Calls(Store(directory), host).assess(proposal, args, draft=second).risk

        assert await authorized(risk) == "possible"
        await authorized(lambda: Calls(Store(directory), host).status(handle, args, draft=draft), STATUS)
        assert await authorized(risk) == "repeat"
        with pytest.raises(ValueError):
            await authorized(retry)
    elif after == "retry":
        assert await authorized(retry) == "success"
        with pytest.raises(ValueError):
            await authorized(retry)
    received = env.stub.requests_of("tools/call")[2:]
    if after == "status":
        check = received.pop()["params"]
        assert check["name"] == STATUS and check["arguments"] == {"attempt": next(iter(effects))}
    assert len(received) == (2 if after == "retry" else 1)
    assert all(call["params"]["name"] == TOOL for call in received)
    assert all(call["params"]["arguments"] == {**args, field: next(iter(effects))} for call in received)
    assert list(effects.values()) == [b"old\0"]
    assert env.stub.header_values("mcp-param-recipient") == ["reader"] * len(received)

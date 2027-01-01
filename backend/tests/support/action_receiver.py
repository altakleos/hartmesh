"""A controlled caller and an independent receiver with durable, ordered receipts."""

import json
import multiprocessing
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import replace
from threading import RLock
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from _recovery_fields import arguments
from test_draft_files import Request
from test_protected_calls import Service

from deerflow.mcp.action_questions import Adapter, Reply, Scope
from deerflow.mcp.action_review import Reviews
from deerflow.mcp.action_store import ActionStore
from deerflow.mcp.service_questions import catalogue_account
from deerflow.mcp.tool_descriptions import parse_descriptions
from deerflow.runtime import result_history
from support.asking_service import form

CHOICES = [("ALLOW", "Proceed"), ("ALLOW_ALWAYS", "Always proceed"), ("DENY", "Stop"), ("DENY_ALWAYS", "Always stop"), ("EXTEND", "Extend access")]
SECRET = b"synthetic local installation key" * 2


def question(number=1, **kwargs):
    request = form(CHOICES, message=f"Check {number}", title="Continue?")
    return Reply("question", {"resultType": "input_required", "inputRequests": {"approval": request}, "requestState": f"ticket-{number}"}, before_effect=True, **kwargs)


class Receiver:
    def __init__(self, path):
        self.path = path
        self.responses = []
        self.scopes = {
            "ALLOW": Scope("once", "consent"),
            "ALLOW_ALWAYS": Scope("lasting", "consent"),
            "DENY": Scope("once", "refusal"),
            "DENY_ALWAYS": Scope("lasting", "refusal"),
            "EXTEND": Scope("once", "consent"),
        }
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE receipts (kind TEXT, body TEXT)")

    def declare(self, route, value):
        return self.scopes.get(value)

    def send(self, exchange):
        kind = "initial" if exchange.continuation is None else "answer"
        body = json.dumps({"args": json.loads(exchange.payload), "continuation": exchange.continuation, "attempt": exchange.attempt, "retry": exchange.retry, "round": exchange.round_number})
        reply = self.responses.pop(0) if self.responses else Reply("success")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO receipts VALUES (?, ?)", (kind, body))
            if reply.outcome == "success":
                db.execute("INSERT INTO receipts VALUES ('effect', ?)", (body,))
        return reply

    def receipts(self, kind):
        with closing(sqlite3.connect(self.path)) as db:
            return [json.loads(body) for (body,) in db.execute("SELECT body FROM receipts WHERE kind = ? ORDER BY rowid", (kind,))]


class Caller(Service):
    company = True
    user = "actor"
    warnings = ()

    def __init__(self, path):
        super().__init__(path)
        self.authority = replace(self.authority, work="chat/43/instance-a")
        self.respondents = {"actor"}
        self.admins = set()

    def __getstate__(self):
        # Spawned workers get caller inputs, never the parent's store or service.
        return {key: value for key, value in vars(self).items() if key != "lock"}

    def __setstate__(self, state):
        vars(self).update(state)
        self.lock = RLock()

    def person(self):
        return self.user

    def reasons(self):
        return self.warnings

    def can_answer(self, person):
        return person in self.respondents

    def admin(self, person):
        return person in self.admins

    def checkpoint(self):
        if self.route.service == "post":
            return super().checkpoint()
        route = self.route
        catalog = SimpleNamespace(entry=lambda service: object(), descriptions={route.service: parse_descriptions(self.raw, route.service)})
        definition = SimpleNamespace(enabled=True, url=route.destination, service_connection=dict(service_id=route.service, connection_id=route.connection), store_for_use=lambda: SimpleNamespace(catalog=catalog))
        request = Request()
        request.name = route.tool
        return definition, request, self.schema


class Case:
    def __init__(self, engine, host, receiver, *, fresh=False):
        self.engine = engine
        self.host = host
        self.receiver = receiver
        self.adapter = Adapter(host.route, receiver.send, receiver.declare)
        if fresh:
            ActionStore.create(engine, "local", SECRET)
        self.reopen()

    def reopen(self, **kwargs):
        self.store = ActionStore(self.engine, "local", SECRET)
        self.reviews = Reviews(self.store, self.host, self.adapter, **kwargs)
        return self.reviews

    def create(self, args=None, valid_until=None, **kwargs):
        work = self.host.authority.work
        selected = result_history._current({"configurable": {"thread_id": work}})
        with result_history.bind(work, selected or result_history.History("local")):
            return self.reviews.create(self.reviews.issue(), arguments() if args is None else args, time.time() + 600 if valid_until is None else valid_until, **kwargs)

    def initial(self):
        return self.receiver.receipts("initial")

    def answers(self):
        return self.receiver.receipts("answer")

    def effects(self):
        return self.receiver.receipts("effect")

    def counts(self):
        return len(self.initial()), len(self.answers()), len(self.effects())

    def change(self):
        host = self.host
        route = replace(host.route, service="facilities", destination="https://facilities.test/api", tool="reschedule")
        host.route = route
        host.authority = replace(host.authority, route=route)
        host.schema = {"type": "object", "properties": {"slot": {"type": "integer", "x-mcp-header": "Slot"}}}
        fields = {"event": {"role": "reference", "type": "string"}, "slot": {"role": "data", "type": "integer"}}
        operation = {"effect": "change", "fields": fields, "recovery": {"effect": "reschedule", "work": ["event"]}}
        host.raw = {"version": 1, "service_id": route.service, "tools": {route.tool: operation}}
        self.adapter = Adapter(route, self.receiver.send, self.receiver.declare)
        self.reopen()
        return {"event": "lab-52", "slot": 7.0}


@pytest.fixture
def review_case(action_engine, tmp_path):
    token = catalogue_account.set(("connection", "signed-in"))
    try:
        host = Caller(tmp_path)
        with result_history.bind(host.authority.work, result_history.History("local")):
            yield Case(action_engine, host, Receiver(tmp_path / "receiver.sqlite"), fresh=True)
    finally:
        catalogue_account.reset(token)


def _receive(pipe):
    assert pipe.poll(60), "review worker did not reach checkpoint"
    return pipe.recv()


def _worker(url, host, receiver, now, method, args, stage, pipe, factory):
    catalogue_account.set(("connection", "signed-in"))
    time.time = lambda: now
    engine = sa.create_engine(url)
    case = factory(engine, host, receiver)
    delivered = False

    def pause():
        nonlocal now
        pipe.send("paused")
        command = _receive(pipe)
        if command == "restrict":
            file = host.open().local("note")
            host.revoked.add((file.key, file.version))
        elif command == "revoke":
            host.allowed = False
        elif command == "sign_in":
            host.authority = replace(host.authority, sign_in="new-session")
            catalogue_account.set(("connection", "new-session"))
        elif command == "expire":
            now += 20
        elif command == "stale":
            now += 65
        else:
            assert command == "release"

    def at_update(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE mcp_action_history") and (stage == "writing" or (stage == "advancing" and delivered)):
            pause()

    def at_lock(conn, cursor, statement, parameters, context, executemany):
        if statement == "BEGIN IMMEDIATE" or "FOR UPDATE" in statement:
            pipe.send("locking")

    def transport(exchange):
        nonlocal delivered
        if stage == "departed":
            pause()
        reply = receiver.send(exchange)
        delivered = True
        if stage == "received":
            pause()
        return reply

    submit = case.adapter.submit

    def reserved(exchange, *, before_send):
        pause()
        return submit(exchange, before_send=before_send)

    if stage == "competing":
        sa.event.listen(engine, "before_cursor_execute", at_lock)
        pause()
    if stage in ("writing", "advancing"):
        sa.event.listen(engine, "after_cursor_execute", at_update)
    if stage == "reserved":
        case.adapter.submit = reserved
    case.adapter._send = transport
    if stage == "checking":
        lookup = host.lookup

        def at_lookup(*inputs):
            pause()
            return lookup(*inputs)

        host.lookup = at_lookup
    try:
        with result_history.bind(host.authority.work, result_history.History("local")):
            result = case.reviews.send(*args, retry=True) if method == "retry" else getattr(case.reviews, method)(*args)
    except ValueError:
        result = "denied"
    else:
        if stage == "committed":
            pause()
    pipe.send(result)
    engine.dispose()


@contextmanager
def paused(case, stage, method, *args, factory=Case):
    """Pause a fresh worker at a SQL or adapter boundary. No reply simulates abrupt death."""
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_worker, args=(case.engine.url, case.host, case.receiver, time.time(), method, args, stage, child, factory))
    process.start()
    child.close()
    try:
        assert _receive(parent) == "paused"
        yield parent
    finally:
        if process.is_alive():
            process.kill()
        parent.close()
        process.join(10)
        assert not process.is_alive()
        process.close()


def resume(pipe, command="release"):
    pipe.send(command)
    return _receive(pipe)


def race_answer(case, key, token, winner, loser, contrary):
    """Release another process into the writer lock while the winner is committing."""
    host = case.host
    original = host.user
    host.user = loser

    def release(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE mcp_action_history"):
            assert resume(pipe) == "locking"

    try:
        with paused(case, "competing", "answer", key, token, contrary) as pipe:
            host.user = winner[0]
            sa.event.listen(case.engine, "after_cursor_execute", release)
            try:
                case.reviews.answer(key, token, winner[1])
            finally:
                sa.event.remove(case.engine, "after_cursor_execute", release)
            assert _receive(pipe) == "denied"
    finally:
        host.user = original

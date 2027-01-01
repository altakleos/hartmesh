"""Independent service receipts and callers that do not share an interpreter."""

import json
import multiprocessing
import os
import time
from contextlib import contextmanager
from uuid import uuid4

import pytest
from _recovery_fields import arguments
from test_draft_files import signed_in as signed_in
from test_protected_calls import Service, plan

from deerflow.mcp.attempt_store import Store
from deerflow.mcp.protected_calls import Calls
from deerflow.mcp.service_questions import catalogue_account

NOW = 2_000_000_000


class Receiver(Service):
    """The remote side retains each request and applies an identifier only once."""

    def __init__(self, root):
        path = root / uuid4().hex
        path.mkdir()
        super().__init__(path)
        self.root = root
        self.reply = "done"
        self.apply = True

    def record(self, kind, data):
        with (self.root / f"{kind}-{uuid4().hex}").open("xb") as receipt:
            receipt.write(data)
            receipt.flush()
            os.fsync(receipt.fileno())

    def send(self, route, payload):
        answer = super().send(route, payload)
        self.record("submission", payload)
        if self.apply and answer not in ("question", "unsent"):
            try:
                (self.root / ("effect-" + json.loads(payload)["key"])).touch(exist_ok=False)
            except FileExistsError:
                pass
        return answer

    def lookup(self, route, name, inputs):
        self.record("query", json.dumps(inputs).encode())
        return super().lookup(route, name, inputs)


def receipts(root, kind="submission"):
    return [json.loads(file.read_bytes()) for file in root.glob(f"{kind}-*")]


def connect(root):
    return Calls(Store(root / "history"), Receiver(root))


def _child(root, handle, operation, pipe):
    catalogue_account.set(("connection", "signed-in"))
    time.time = lambda: NOW
    calls = connect(root)
    args = arguments()
    calls.host.outcome = "question" if operation == "question" else "success"

    def pause():
        pipe.send("parked")
        assert pipe.poll(60)
        command = pipe.recv()
        if command == "expire":
            time.time = lambda: NOW + 70
        if command == "revoke":
            calls.host.allowed = False

    def after(original):
        def delayed(*a, **kw):
            result = original(*a, **kw)
            if operation == "crash":
                os._exit(19)
            pause()
            return result

        return delayed

    if operation == "reserve":
        calls.book.start = after(calls.book.start)
    elif operation == "reserved_retry":
        calls.book.retry = after(calls.book.retry)
    elif operation == "claim":
        calls.book.claim = after(calls.book.claim)
    elif operation in ("status", "void"):
        if operation == "void":
            calls.host.reply = "void"
        calls.host.lookup = after(calls.host.lookup)
    elif operation in ("held", "retry", "crash"):
        calls.host.send = after(calls.host.send)

    try:
        if operation in ("status", "void"):
            calls.status(handle, args)
            result = "checked"
        else:
            result = calls.submit(handle, args, retry=operation in ("retry", "claim", "reserved_retry"))
    except ValueError:
        result = "denied"
    pipe.send(result)
    pipe.close()


def receive(pipe):
    assert pipe.poll(60), "worker did not reach checkpoint"
    return pipe.recv()


@contextmanager
def worker(root, handle, operation):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_child, args=(root, handle, operation, child))
    process.start()
    child.close()
    try:
        yield parent
        process.join(60)
        assert process.exitcode == (19 if operation == "crash" else 0)
    finally:
        parent.close()
        if process.is_alive():
            process.kill()
            process.join(10)
        process.close()


@pytest.fixture
def calls(tmp_path, monkeypatch):
    monkeypatch.setattr(time, "time", lambda: NOW)
    Store.create(tmp_path / "history")
    return connect(tmp_path)


@pytest.mark.parametrize("command", ["expire", "revoke"])
def test_paused_after_reservation_cannot_submit(calls, tmp_path, command, monkeypatch):
    args = arguments()
    original = plan(calls, args)
    competitor = plan(calls, args)
    with worker(tmp_path, original, "reserve") as pipe:
        assert receive(pipe) == "parked"
        assert calls.assess(competitor, args).risk == "wait"
        assert not receipts(tmp_path)
        if command == "expire":
            monkeypatch.setattr(time, "time", lambda: NOW + 70)
            decision = calls.assess(competitor, args)
            assert decision.risk == "possible"
            calls.host.outcome = "success"
            assert calls.submit(competitor, args, decision=decision) == "success"
        pipe.send(command)
        assert receive(pipe) == "denied"
    assert [r["key"] for r in receipts(tmp_path)] == ([competitor] if command == "expire" else [])


def test_held_receipt_and_single_informed_repeat(calls, tmp_path):
    args = arguments()
    first = plan(calls, args)
    second = plan(calls, args)
    independent = args | {"work": ["other"]}
    with worker(tmp_path, first, "held") as pipe:
        assert receive(pipe) == "parked"
        assert [r["key"] for r in receipts(tmp_path)] == [first]
        assert calls.assess(second, args).risk == "wait"
        with pytest.raises(ValueError):
            calls.submit(second, args)
        unrelated = plan(calls, independent)
        calls.host.outcome = "success"
        assert calls.submit(unrelated, independent) == "success"
        pipe.send("release")
        assert receive(pipe) == "success"
    restarted = connect(tmp_path)
    informed = restarted.assess(second, args)
    assert informed.risk == "repeat"
    with pytest.raises(ValueError):
        restarted.submit(second, args)
    restarted.host.outcome = "success"
    assert restarted.submit(second, args, decision=informed) == "success"
    with pytest.raises(ValueError):
        calls.submit(second, args, decision=informed)
    assert sorted(r["key"] for r in receipts(tmp_path)) == sorted([first, second, unrelated])


def test_crash_after_receipt_keeps_uncertainty(calls, tmp_path, monkeypatch):
    args = arguments()
    key = plan(calls, args)
    with worker(tmp_path, key, "crash"):
        pass
    assert [r["key"] for r in receipts(tmp_path)] == [key]
    restarted = connect(tmp_path)
    next_key = plan(restarted, args)
    assert restarted.assess(next_key, args).risk == "wait"
    monkeypatch.setattr(time, "time", lambda: NOW + 70)
    decision = restarted.assess(next_key, args)
    assert decision.risk == "possible"
    for retry in (False, True):
        with pytest.raises(ValueError):
            restarted.submit(key, args, retry=retry)
    restarted.host.outcome = "success"
    assert restarted.submit(next_key, args, decision=decision) == "success"
    assert restarted.assess(plan(restarted, args), args).risk == "possible"
    assert len(receipts(tmp_path)) == len(list(tmp_path.glob("effect-*"))) == 2


@pytest.mark.parametrize("operation", ["retry", "status"])
def test_workers_cannot_duplicate_recovery(calls, tmp_path, operation):
    args = arguments()
    key = plan(calls, args)
    assert calls.submit(key, args) == "lost"
    competitor = plan(calls, args)

    def compete():
        contender = connect(tmp_path)
        if operation == "status":
            contender.status(key, args)
        else:
            with pytest.raises(ValueError):
                contender.submit(key, args, retry=True)

    with worker(tmp_path, key, operation) as pipe:
        assert receive(pipe) == "parked"
        compete()
        pipe.send("release")
        assert receive(pipe) == ("checked" if operation == "status" else "success")
    compete()
    assert calls.assess(competitor, args).risk == "repeat"
    submitted = receipts(tmp_path)
    assert len(submitted) == (2 if operation == "retry" else 1)
    assert all(row == args | {"key": key} for row in submitted)
    assert len(list(tmp_path.glob("effect-*"))) == 1
    assert receipts(tmp_path, "query") == ([{"attempt": key}] if operation == "status" else [])


@pytest.mark.parametrize("operation", ["claim", "void"])
def test_status_and_retry_on_different_workers(calls, tmp_path, operation):
    args = arguments()
    key = plan(calls, args)
    # A void response covers only the first exchange. The retry acts while
    # that response is still in flight.
    calls.host.apply = operation != "void"
    assert calls.submit(key, args) == "lost"
    calls.host.apply = True
    other = plan(calls, args)
    with worker(tmp_path, key, operation) as pipe:
        assert receive(pipe) == "parked"
        if operation == "claim":
            calls.status(key, args)
            expected, risk, count = "denied", "repeat", 1
        else:
            assert calls.submit(key, args, retry=True) == "lost"
            expected, risk, count = "checked", "possible", 2
        pipe.send("release")
        assert receive(pipe) == expected
    assert connect(tmp_path).assess(other, args).risk == risk
    assert receipts(tmp_path, "query") == [{"attempt": key}]
    assert len(receipts(tmp_path)) == count
    assert len(list(tmp_path.glob("effect-*"))) == 1


def test_question_cannot_resume_after_restart(calls, tmp_path):
    from deerflow.mcp.wire import replaying

    args = arguments()
    key = plan(calls, args)
    with worker(tmp_path, key, "question") as pipe:
        assert receive(pipe) == "question"
    with worker(tmp_path, key, "resume") as pipe:
        assert receive(pipe) == "denied"
    restarted = connect(tmp_path)
    with pytest.raises(ValueError):
        restarted.submit(key, args, retry=True)
    next_key = plan(restarted, args)
    decision = restarted.assess(next_key, args)
    assert decision.risk == "possible"
    token = replaying.set(object())
    try:
        with pytest.raises(ValueError):
            restarted.submit(next_key, args, decision=decision)
    finally:
        replaying.reset(token)
    assert len(receipts(tmp_path)) == 1
    assert not list(tmp_path.glob("effect-*"))


def test_failure_after_retry_reservation_stops_the_worker(calls, tmp_path):
    args = arguments()
    old = plan(calls, args)
    calls.host.apply = False
    assert calls.submit(old, args) == "lost"
    calls.host.apply = True
    fresh = plan(calls, args)
    with worker(tmp_path, old, "void") as query:
        assert receive(query) == "parked"
        with worker(tmp_path, old, "reserved_retry") as retry:
            assert receive(retry) == "parked"
            query.send("release")
            assert receive(query) == "checked"
            retry.send("release")
            assert receive(retry) == "denied"
    assert calls.assess(fresh, args).risk == "clear"
    calls.host.outcome = "success"
    assert calls.submit(fresh, args) == "success"
    assert sorted(r["key"] for r in receipts(tmp_path)) == sorted([old, fresh])
    assert len(list(tmp_path.glob("effect-*"))) == 1

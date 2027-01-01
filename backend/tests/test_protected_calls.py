"""Controlled single submissions across two private contexts."""

import json
import time
from dataclasses import replace

import pytest
from _recovery_fields import arguments, pack
from test_attempts import race
from test_draft_files import Host
from test_draft_files import signed_in as signed_in

from deerflow.mcp.attempt_store import Store
from deerflow.mcp.protected_calls import Calls, Records


class Service(Host):
    outcome = "lost"
    reply = "void"

    def __init__(self, path):
        super().__init__(path)
        self.raw = pack()
        self.sent = []
        self.effects = set()
        self.checks = []
        self.aliases = {"alias": "reader"}
        self.complete = True

    @property
    def transport(self):
        from deerflow.mcp.one_submission import OneSubmission

        return OneSubmission.controlled(self.authority.route, self.send, self.lookup)

    def qualify(self, route, coverage, operation):
        return "v1"

    def evidence(self, route, digest, work, targets):
        return Records(route, digest, work if self.complete else (), tuple(self.aliases.get(t, t) for t in targets), work, targets)

    def single(self, route):
        return True

    def send(self, route, payload):
        args = json.loads(payload)
        self.sent.append(args)
        self.effects.add(args.get("key", args.get("other")))
        return self.outcome

    def allow_status(self, route, name):
        return name == "status"

    def lookup(self, route, name, arguments):
        self.checks.append(arguments)
        return {"state": self.reply, **arguments}


@pytest.fixture
def setup(tmp_path):
    host = Service(tmp_path)
    return host, Calls(Store.create(tmp_path), host)


def plan(calls, args, approval=False):
    return calls.propose(args, time.time() + 600, approval=approval)


def test_compare(setup):
    host, calls = setup
    args = arguments()
    key = plan(calls, args)
    assert calls.submit(key, args) == "lost"
    host.authority = replace(host.authority, actor="other", work="scheduled")
    for change, risk in [({"to": "second"}, "clear"), ({"to": "second", "bcc": ["alias"]}, "possible"), ({"text": "new"}, "possible"), ({"work": ["two"]}, "clear"), ({"work": ["one", "two"]}, "possible")]:
        proposal = args | change
        assert calls.assess(plan(calls, proposal), proposal).risk == risk
    host.complete = False
    proposal = args | {"work": ["two"]}
    assert calls.assess(plan(calls, proposal), proposal).risk == "possible"
    del host.raw["tools"]["send"]["recovery"]["work"]
    host.complete = True
    assert calls.assess(plan(calls, proposal), proposal).risk == "possible"
    with pytest.raises(ValueError):
        calls.submit(key, args, retry=True)


@pytest.mark.parametrize("field", ["key", "other"])
def test_retry_once(setup, tmp_path, field):
    host, calls = setup
    host.raw["tools"]["send"]["recovery"]["retry"]["field"] = field
    args = arguments()
    key = plan(calls, args)
    calls.submit(key, args)
    race(lambda: Calls(Store(tmp_path), host).submit(key, args, retry=True))
    assert len(host.sent) == 2 and host.sent[0] == host.sent[1] and host.sent[0][field]
    assert len(host.effects) == 1


@pytest.mark.parametrize("reply,risk", [("done", "repeat"), ("void", "clear"), ("pending", "possible")])
def test_status_once(setup, tmp_path, reply, risk):
    host, calls = setup
    host.reply = reply
    args = arguments()
    first = plan(calls, args)
    calls.submit(first, args)
    second = plan(calls, args)
    race(lambda: Calls(Store(tmp_path), host).status(first, args))
    assert len(host.checks) == 1 and len(host.sent) == 1
    assert calls.assess(second, args).risk == risk


def test_lookup_must_cover_call(setup):
    host, calls = setup
    args = arguments()
    calls.submit(plan(calls, args), args)
    host.evidence = lambda route, digest, work, targets: Records(route, digest, ("unrelated",), ("reader",))
    assert calls.assess(plan(calls, args), args).risk == "possible"


@pytest.mark.parametrize("condition", ["no-grant", "expired", "cancel", "other", "changed", "protocol", "missing", "deadline", "late", "unsupported"])
def test_unavailable_retry(setup, condition, monkeypatch):
    host, calls = setup
    rule = host.raw["tools"]["send"]["recovery"]
    args = arguments()
    if condition == "missing":
        del rule["retry"]
    if condition == "expired":
        rule["retry"]["seconds"] = 1
    if condition == "protocol":
        host.outcome = "unknown"
    key = plan(calls, args)
    calls.submit(key, args)
    if condition == "no-grant":
        host.allowed = False
    if condition == "cancel":
        calls.cancel(key)
    if condition == "other":
        host.authority = replace(host.authority, route=replace(host.route, account="new"))
    if condition == "changed":
        args["text"] = "changed"
    if condition == "late":
        rule["retry"]["field"] = "other"
    if condition == "unsupported":
        host.single = lambda route: False
    if condition in {"expired", "deadline"}:
        future = time.time() + (2 if condition == "expired" else 700)
        monkeypatch.setattr(time, "time", lambda: future)
    with pytest.raises(ValueError):
        calls.submit(key, args, retry=True)
    assert len(host.sent) == 1


@pytest.mark.parametrize("condition", ["wrong", "partial", "timeout", "pending", "refusal", "removed", "different", "extra"])
def test_inconclusive_status(setup, condition):
    host, calls = setup
    args = arguments()
    rule = host.raw["tools"]["send"]["recovery"]
    if condition == "removed":
        del rule["status"]
    if condition == "different":
        rule["status"]["failure"] = {"state": "other"}
    first = plan(calls, args)
    calls.submit(first, args)
    second = plan(calls, args)
    if condition == "refusal":
        host.allow_status = lambda *_: False

    def check(route, name, inputs):
        host.checks.append(inputs)
        if condition == "timeout":
            raise TimeoutError
        result = {"state": "void", **inputs}
        if condition == "wrong":
            result["attempt"] = "different"
        if condition == "partial":
            del result["state"]
        if condition == "pending":
            result["state"] = "pending"
        if condition == "extra":
            result["other"] = True
        return result

    host.lookup = check
    calls.status(first, args)
    calls.status(first, args)
    assert len(host.checks) == int(condition not in {"refusal", "removed"})
    assert calls.assess(second, args).risk == "possible"
    assert len(host.sent) == 1


def test_group_membership_and_composed_decision(setup):
    host, calls = setup
    args = arguments() | {"to": "alias"}
    first = plan(calls, args)
    calls.submit(first, args)
    host.aliases["alias"] = "someone"
    two = arguments()
    second = plan(calls, two, approval=True)
    decision = calls.assess(second, two)
    assert decision.risk == "possible"
    with pytest.raises(ValueError):
        calls.submit(second, two)
    host.outcome = "success"
    assert calls.submit(second, two, decision=decision) == "success"
    third = plan(calls, two)
    assert calls.assess(third, two).risk == "possible"
    assert len(host.sent) == 2


def test_old_or_changed_mapping_cannot_supply_evidence(setup):
    host, calls = setup
    args = arguments()
    mapping = host.raw["tools"]["send"].pop("recovery")
    first = plan(calls, args)
    calls.submit(first, args)
    assert "key" not in host.sent[0]
    host.raw["tools"]["send"]["recovery"] = mapping
    with pytest.raises(ValueError):
        calls.submit(first, args, retry=True)
    different = arguments() | {"to": "another", "work": ["different"]}
    assert calls.assess(plan(calls, different), different).risk == "possible"


def test_retry_cannot_change_recipients(setup):
    host, calls = setup
    args = arguments() | {"to": "alias"}
    first = plan(calls, args)
    calls.submit(first, args)
    host.aliases["alias"] = "other"
    with pytest.raises(ValueError):
        calls.submit(first, args, retry=True)
    assert len(host.sent) == 1


def test_status_without_attempt_reference(setup):
    host, calls = setup
    del host.raw["tools"]["send"]["recovery"]["retry"]
    args = arguments()
    key = plan(calls, args)
    calls.submit(key, args)
    calls.status(key, args)
    assert not host.checks


def test_cancelled_and_stalled_worker(setup, monkeypatch):
    host, calls = setup
    args = arguments()
    key = plan(calls, args)
    second = plan(calls, args)

    def crash(*_):
        raise KeyboardInterrupt

    host.send = crash
    with pytest.raises(KeyboardInterrupt):
        calls.submit(key, args)
    assert calls.assess(second, args).risk == "wait"
    t = time.time() + 70
    monkeypatch.setattr(time, "time", lambda: t)
    assert calls.assess(second, args).risk == "possible"
    calls.cancel(key)
    with pytest.raises(ValueError):
        calls.submit(key, args)


def test_retry_rechecks_after_storage_wait(setup, monkeypatch):
    host, calls = setup
    args = arguments()
    handle = plan(calls, args)
    calls.submit(handle, args)
    original = calls.book.retry

    def delay(*a, **kw):
        host.allowed = False
        return original(*a, **kw)

    monkeypatch.setattr(calls.book, "retry", delay)
    with pytest.raises(ValueError):
        calls.submit(handle, args, retry=True)
    assert len(host.sent) == 1


def test_issued_attempt_receipt(setup):
    from deerflow.mcp.protected_calls import Receipt

    host, calls = setup
    del host.raw["tools"]["send"]["recovery"]["retry"]
    args = arguments()
    handle = plan(calls, args)
    calls.submit(handle, args)
    host.reference = lambda route, key, digest: Receipt(route, "wrong", digest, "issued")
    calls.status(handle, args)
    assert not host.checks
    host.reference = lambda route, key, digest: Receipt(route, key, digest, "issued")
    calls.status(handle, args)
    assert host.checks == [{"attempt": "issued"}]


def test_question_does_not_authorize_continuation(setup):
    from deerflow.mcp.wire import replaying

    host, calls = setup
    args = arguments()
    handle = plan(calls, args)
    host.outcome = "question"
    assert calls.submit(handle, args) == "question"
    with pytest.raises(ValueError):
        calls.submit(handle, args, retry=True)
    next_handle = plan(calls, args)
    assert calls.assess(next_handle, args).risk == "possible"
    token = replaying.set(object())
    try:
        with pytest.raises(ValueError):
            calls.submit(next_handle, args)
    finally:
        replaying.reset(token)
    assert len(host.sent) == 1


def test_draft_exclusive(setup):
    from _attachment_fields import inline

    host, calls = setup
    args = arguments(inline(b"old\0"))
    draft = host.open().prepare("one", args, [host.open().local("note")], time.time() + 120)
    handle = calls.propose(args, time.time() + 120, draft=draft)
    with pytest.raises(ValueError):
        calls.propose(args, time.time() + 120, draft=draft)
    with pytest.raises(ValueError):
        host.open().take(draft, args)
    assert calls.submit(handle, args, draft=draft) == "lost"
    host.save(b"replaced")
    with pytest.raises(ValueError):
        calls.submit(handle, args, draft=draft, retry=True)
    assert len(host.sent) == 1


def test_pause_after_commit(setup, monkeypatch):
    host, calls = setup
    handle = plan(calls, arguments())
    start = calls.book.start

    def pause(*args, **kwargs):
        result = start(*args, **kwargs)
        calls.cancel(handle)
        return result

    monkeypatch.setattr(calls.book, "start", pause)
    with pytest.raises(ValueError):
        calls.submit(handle, arguments())
    assert host.sent == []

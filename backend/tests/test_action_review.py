"""Offline decisions and handoff across independent processes and SQL connections."""

import time
from base64 import b64decode
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from _attachment_fields import inline
from _recovery_fields import arguments
from support.action_receiver import CHOICES, paused, question, race_answer, resume
from support.action_receiver import review_case as review_case
from test_action_store import action_engine as action_engine

from deerflow.mcp.action_questions import Reply, Scope
from deerflow.mcp.service_questions import MAX_ROUNDS
from deerflow.runtime.result_history import Contribution


def test_automatic_change(review_case):
    case = review_case
    args = case.change()
    key = case.create(args)
    view = case.reviews.view(key)
    assert view["state"] == "ready"
    assert view["deadline"] is None
    assert case.reviews.send(key) == "success"
    assert case.counts() == (1, 0, 1)
    assert case.effects()[0]["args"] == args
    assert type(case.effects()[0]["args"]["slot"]) is int
    with pytest.raises(ValueError):
        case.reopen().send(key)


def test_expiry_is_inclusive(review_case, monkeypatch):
    case = review_case
    case.host.warnings = ("outside",)
    now = datetime(2027, 1, 4, 9, tzinfo=UTC).timestamp()
    monkeypatch.setattr(time, "time", lambda: now)
    key = case.create(valid_until=now + 4 * 86400)
    view = case.reviews.view(key)
    assert view["deadline"] == datetime(2027, 1, 7, 9, tzinfo=UTC).timestamp()
    assert case.reopen(wait_seconds=3600).view(key)["deadline"] == view["deadline"]
    now += 3 * 86400
    with pytest.raises(ValueError):
        case.reviews.answer(key, view["decision"], "approve")
    expired = case.reviews.view(key)
    assert (expired["state"], expired["missing"]) == ("expired", "review")
    assert case.counts() == (0, 0, 0)


def _pending(case, continuation):
    if continuation:
        case.receiver.responses = [question()]
    else:
        case.host.warnings = ("outside",)
    key = case.create()
    if continuation:
        assert case.reviews.send(key) == "service"
    token = case.reviews.view(key)["decision"]
    return key, token, "ALLOW" if continuation else "approve"


def test_creation_reply_lost(review_case):
    case = review_case
    command = case.reviews.issue()
    args = (command, arguments(), time.time() + 600)
    with paused(case, "committed", "create", *args):
        pass
    key = case.reopen().create(*args)
    with case.store.write() as rows:
        assert len(rows["actions"]) == 1
    assert case.reviews.send(key) == "success"
    assert case.counts() == (1, 0, 1)


@pytest.mark.parametrize("continuation", [False, True])
@pytest.mark.parametrize("stage", ["writing", "committed", "reserved", "departed", "received", "advancing", "saved"])
def test_crash_boundaries(review_case, monkeypatch, continuation, stage):
    case = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    key, token, choice = _pending(case, continuation)
    if stage in ("writing", "committed"):
        with paused(case, stage, "answer", key, token, choice):
            pass
    else:
        case.reviews.answer(key, token, choice)
        if stage in ("advancing", "saved"):
            case.receiver.responses = [question(2 if continuation else 1)]
        with paused(case, "committed" if stage == "saved" else stage, "send", key):
            pass
    now += 65
    case.engine.dispose()
    reviews = case.reopen()
    view = reviews.view(key)
    if stage == "writing":
        assert view["decision"] == token
        reviews.answer(key, token, choice)
    else:
        with pytest.raises(ValueError):
            reviews.answer(key, token, choice)
    if stage in ("departed", "received", "advancing"):
        assert view["state"] == "unknown"
        with pytest.raises(ValueError):
            reviews.send(key)
        reached = stage != "departed"
        assert case.counts() == (int(continuation or reached), int(continuation and reached), int(stage == "received"))
        return
    if stage == "saved":
        assert view["state"] == "service"
        assert view["decision"] != token
        reviews.answer(key, view["decision"], "EXTEND")
        case.receiver.responses = []
    assert reviews.send(key) == "success"
    assert case.counts() == (1, int(continuation) + int(stage == "saved"), 1)


@pytest.mark.parametrize("continuation", [False, True])
def test_stale_worker_after_recovery(review_case, monkeypatch, continuation):
    case = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    key, token, choice = _pending(case, continuation)
    case.reviews.answer(key, token, choice)
    with paused(case, "reserved", "send", key) as pipe:
        now += 65
        assert case.reopen().view(key)["state"] == "ready"
        assert case.reviews.send(key) == "success"
        assert resume(pipe, "stale") != "success"
    assert case.counts() == (1, int(continuation), 1)


def test_racing_private_answers(review_case):
    case = review_case
    host, reviews = case.host, case.reviews
    host.warnings = ("outside",)
    host.respondents.add("operator")
    host.admins.add("operator")
    args, draft = _draft(case, time.time() + 600)
    key = case.create(args, draft=draft)
    review = reviews.view(key)
    assert review["state"] == "review" and review["reasons"] == ["outside"]
    for field, value in args.items():
        assert review["arguments"][field] == value
    token = review["decision"]

    host.user = "observer"
    with pytest.raises(ValueError):
        reviews.view(key)
    with pytest.raises(ValueError):
        reviews.answer(key, token, "approve")
    host.user = "actor"
    original = host.authority
    for changed in ({"owner": "unrelated"}, {"work": "chat/43/instance-b"}):
        host.authority = replace(original, **changed)
        with pytest.raises(ValueError):
            reviews.view(key)
        with pytest.raises(ValueError):
            reviews.answer(key, token, "approve")
    host.authority = original
    with pytest.raises(ValueError):
        reviews.view(key + "x")
    with pytest.raises(ValueError):
        reviews.answer(key, token + "x", "approve")
    with pytest.raises(ValueError):
        reviews.answer(key, token, "yes")
    assert case.counts() == (0, 0, 0)

    race_answer(case, key, token, ("operator", "approve"), "actor", "approve")
    case.receiver.responses = [question()]
    assert reviews.send(key) == "service"
    service = reviews.view(key)
    decision = service["decision"]
    assert decision != token
    assert "ticket-1" not in repr(service)
    assert "ALLOW_ALWAYS" not in repr(service)
    host.user = "operator"
    with pytest.raises(ValueError):
        reviews.view(key)
    with pytest.raises(ValueError):
        reviews.answer(key, decision, "ALLOW")
    host.user = "actor"
    with pytest.raises(ValueError):
        reviews.answer(key, decision, "ALLOW_ALWAYS")
    race_answer(case, key, decision, ("actor", "ALLOW"), "actor", "DENY")
    assert reviews.send(key) == "success"
    assert host.authority == original

    reviews = case.reopen()
    for old, value in [(token, "approve"), (decision, "ALLOW"), (decision, "DENY")]:
        with pytest.raises(ValueError):
            reviews.answer(key, old, value)
    with pytest.raises(ValueError):
        reviews.send(key)
    assert case.counts() == (1, 1, 1)
    (effect,) = case.effects()
    assert effect["continuation"] == _continuation(1, "ALLOW")
    assert effect["args"] == case.initial()[0]["args"]
    assert effect["args"]["to"] == "records@example.test"
    assert effect["args"]["text"] == "Archive lot 37"
    assert b64decode(effect["args"]["files"][0]["data"]) == b"old\0"


@pytest.mark.parametrize("stage", ["reserved", "departed"])
@pytest.mark.parametrize("loss", ["restrict", "revoke", "sign_in", "cancel", "replace"])
def test_last_handoff(review_case, stage, loss):
    case = review_case
    args, draft = _draft(case, time.time() + 600)
    key = case.create(args, draft=draft)
    case.receiver.responses = [question()]
    assert case.reviews.send(key) == "service"
    case.reviews.answer(key, case.reviews.view(key)["decision"], "ALLOW")
    with paused(case, stage, "send", key) as pipe:
        assert case.counts() == (1, 0, 0)
        command = loss
        if loss == "cancel":
            if stage == "reserved":
                case.reviews.cancel(key)
            else:
                with pytest.raises(ValueError):
                    case.reviews.cancel(key)
            command = "release"
        if loss == "replace":
            case.host.save(b"new version")
            command = "release"
        result = resume(pipe, command)
    if stage == "reserved":
        assert result != "success"
        assert case.counts() == (1, 0, 0)
    else:
        assert case.counts() == (1, 1, 1)
        assert case.effects()[0]["args"] == case.initial()[0]["args"]


def test_automatic_attachment_at_handoff(review_case):
    case = review_case
    case.host.save(b"capture", Contribution(frozenset(), False))
    args, draft = _draft(case, time.time() + 600)
    key = case.create(args, draft=draft)
    with paused(case, "departed", "send", key) as pipe:
        assert case.counts() == (0, 0, 0)
        case.host.save(b"future")
        assert resume(pipe) == "success"
    assert case.counts() == (1, 0, 1)
    assert case.effects()[0]["args"]["files"] == [inline(b"capture", "archive.dat")]


def test_deadline_rechecked_after_wait(review_case, monkeypatch):
    case = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    case.reopen(wait_seconds=20)
    case.host.warnings = ("outside",)
    key = case.create()
    case.reviews.answer(key, case.reviews.view(key)["decision"], "approve")
    with paused(case, "reserved", "send", key) as pipe:
        assert resume(pipe, "expire") != "success"
    now += 20
    assert case.reopen().view(key)["state"] == "expired"
    assert case.counts() == (0, 0, 0)


def _ask(case, *replies):
    args = case.change()
    case.receiver.responses = list(replies) or [question()]
    key = case.create(args)
    assert case.reviews.send(key) == "service"
    return key, case.reviews.view(key)


def _values(view):
    return [option["value"] for option in view["question"]["choices"]]


def _continuation(number, value):
    return {
        "requestState": f"ticket-{number}",
        "inputResponses": {"approval": {"action": "accept", "content": {"decision": value}}},
        "refusal": value.startswith("DENY"),
    }


def test_two_rounds_with_reopen(review_case, monkeypatch):
    case = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    key, first = _ask(case, question(), question(2))
    assert first["deadline"] == now + 72 * 3600
    assert _values(first) == ["ALLOW", "DENY", "EXTEND"]
    assert first["question"]["message"] == "Check 1"
    with pytest.raises(ValueError):
        case.reviews.answer(key, first["decision"], "forged")
    now += 30
    case.reviews.answer(key, first["decision"], "ALLOW")
    assert case.reviews.send(key) == "service"
    assert case.counts() == (1, 1, 0)
    case.engine.dispose()
    reviews = case.reopen(wait_seconds=20)
    second = reviews.view(key)
    assert second["deadline"] == first["deadline"]
    assert second["decision"] != first["decision"]
    assert second["question"]["message"] == "Check 2"
    with pytest.raises(ValueError):
        reviews.answer(key, first["decision"], "ALLOW")
    reviews.answer(key, second["decision"], "EXTEND")
    assert reviews.send(key) == "success"
    assert case.counts() == (1, 2, 1)
    assert [receipt["round"] for receipt in case.initial() + case.answers()] == [0, 1, 2]
    assert [receipt["continuation"] for receipt in case.answers()] == [_continuation(1, "ALLOW"), _continuation(2, "EXTEND")]
    for receipt in case.initial() + case.answers() + case.effects():
        assert receipt["args"] == {"event": "lab-52", "slot": 7}
        assert type(receipt["args"]["slot"]) is int


@pytest.mark.parametrize("choice", ["ALLOW_ALWAYS", "DENY_ALWAYS", "EXTEND"])
@pytest.mark.parametrize("role", ["member", "administrator", "personal", "demoted"])
def test_duration_and_refusal(review_case, choice, role):
    case = review_case
    case.host.company = role != "personal"
    if role in ("administrator", "demoted"):
        case.host.admins.add("actor")
    case.receiver.scopes["EXTEND"] = Scope("lasting", "consent")
    key, view = _ask(case)
    if role == "member":
        assert _values(view) == ["ALLOW", "DENY"]
        with pytest.raises(ValueError):
            case.reviews.answer(key, view["decision"], choice)
        assert case.counts() == (1, 0, 0)
        return
    assert _values(view) == [value for value, label in CHOICES]
    case.reviews.answer(key, view["decision"], choice)
    if role == "demoted":
        case.host.admins.clear()
        with pytest.raises(ValueError):
            case.reopen().send(key)
        assert case.counts() == (1, 0, 0)
        return
    refusal = choice.startswith("DENY")
    if refusal:
        case.receiver.responses = [Reply("unsent")]
    case.reviews.send(key)
    assert case.answers()[0]["continuation"] == _continuation(1, choice)
    assert case.counts() == (1, 1, int(not refusal))


@pytest.mark.parametrize("new", [None, Scope("lasting", "consent"), Scope("once", "refusal")])
def test_existing_round_loses_declaration(review_case, new):
    case = review_case
    key, view = _ask(case)
    case.receiver.scopes["EXTEND"] = new
    assert "EXTEND" not in _values(case.reopen().view(key))
    with pytest.raises(ValueError):
        case.reviews.answer(key, view["decision"], "EXTEND")
    assert case.counts() == (1, 0, 0)


@pytest.mark.parametrize("new", [None, Scope("lasting", "consent")])
def test_answer_loses_declaration_before_departure(review_case, new):
    case = review_case
    key, view = _ask(case)
    case.reviews.answer(key, view["decision"], "EXTEND")
    case.receiver.scopes["EXTEND"] = new
    with pytest.raises(ValueError):
        case.reopen().send(key)
    assert case.counts() == (1, 0, 0)


@pytest.mark.parametrize("choice", ["cancel", "DENY"])
def test_local_cancel_and_service_refusal(review_case, choice):
    case = review_case
    key, view = _ask(case)
    if choice == "cancel":
        case.reviews.cancel(key)
        assert case.counts() == (1, 0, 0)
    else:
        case.receiver.responses = [Reply("lost")]
        case.reviews.answer(key, view["decision"], choice)
        assert case.reviews.send(key) == "unknown"
        assert case.answers()[0]["continuation"] == _continuation(1, choice)
        assert case.counts() == (1, 1, 0)


@pytest.mark.parametrize("malformed", [False, True])
def test_bounded_forms(review_case, malformed):
    case = review_case
    args = case.change()
    key = case.create(args)
    if malformed:
        bad = question()
        bad.result["inputRequests"] = {}
        case.receiver.responses = [bad]
    else:
        case.receiver.responses = [question(n + 1) for n in range(MAX_ROUNDS + 1)]
        for n in range(MAX_ROUNDS):
            assert case.reviews.send(key) == "service"
            case.reviews.answer(key, case.reviews.view(key)["decision"], "ALLOW")
    assert case.reviews.send(key) in ("unknown", "failed")
    with pytest.raises(ValueError):
        case.reopen().send(key)
    assert case.counts() == (1, 0 if malformed else MAX_ROUNDS, 0)


@pytest.mark.parametrize("timely", [False, True])
def test_new_wait_duration(review_case, monkeypatch, timely):
    case = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    case.reopen(wait_seconds=3600)
    case.host.warnings = ("outside",)
    key = case.create(valid_until=now + 7200)
    view = case.reviews.view(key)
    assert view["deadline"] == now + 3600
    now += 3599 if timely else 3600
    if timely:
        case.reviews.answer(key, view["decision"], "approve")
        assert case.reviews.send(key) == "success"
    else:
        with pytest.raises(ValueError):
            case.reviews.answer(key, view["decision"], "approve")
    assert case.counts() == (int(timely), 0, int(timely))


@pytest.mark.parametrize("wrong", [0, -1, False, True, 1.2, "15", 2**63])
def test_invalid_duration(review_case, wrong):
    with pytest.raises(ValueError):
        review_case.reopen(wait_seconds=wrong)


def test_earlier_service_deadline(review_case, monkeypatch):
    case = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    key, view = _ask(case, question(expires=now + 20))
    now += 20
    with pytest.raises(ValueError):
        case.reopen().answer(key, view["decision"], "ALLOW")
    expired = case.reviews.view(key)
    assert (expired["state"], expired["missing"]) == ("expired", "service")
    assert case.counts() == (1, 0, 0)


def test_service_rejects_expired_answer(review_case):
    case = review_case
    key, view = _ask(case, question(), Reply("expired"))
    case.reviews.answer(key, view["decision"], "ALLOW")
    assert case.reviews.send(key) == "expired"
    assert case.counts() == (1, 1, 0)
    with pytest.raises(ValueError):
        case.reopen().send(key)


def _draft(case, until):
    flow = case.host.open()
    file = flow.local("note")
    args = arguments(inline(file.content, "archive.dat")) | {"to": "records@example.test", "text": "Archive lot 37"}
    draft = flow.prepare("original", args, [file], until)
    return args, draft


def test_shorter_file_grant(review_case, monkeypatch):
    case = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    case.host.warnings = ("outside",)
    args, draft = _draft(case, now + 10)
    key = case.create(args, draft=draft)
    view = case.reviews.view(key)
    assert view["deadline"] == now + 72 * 3600
    case.reviews.answer(key, view["decision"], "approve")
    now += 10
    with pytest.raises(ValueError):
        case.reopen().send(key)
    assert case.counts() == (0, 0, 0)

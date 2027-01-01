"""Admission changes, competing work and recovery with a local receiver."""

import time
from dataclasses import replace

import pytest
from _attachment_fields import inline
from _recovery_fields import arguments
from support.action_receiver import question
from support.action_receiver import review_case as review_case
from test_action_store import action_engine as action_engine

from deerflow.mcp.action_questions import Reply
from deerflow.mcp.protected_calls import Receipt


def approve(r, key):
    view = r.view(key)
    assert view["state"] == "review"
    r.answer(key, view["decision"], "approve")


def test_identity(review_case):
    c = review_case
    r = c.reviews
    cmd = r.issue()
    until = time.time() + 600
    key = r.create(cmd, arguments(), until)
    assert c.reopen().create(cmd, arguments(), until) == key
    with pytest.raises(ValueError):
        r.create(cmd, arguments() | {"text": "B"}, until)
    assert r.send(key) == "success"
    assert r.create(cmd, arguments(), until) == key
    with pytest.raises(ValueError):
        r.send(key)
    assert r.send(c.create()) == "success"
    assert c.counts() == (2, 0, 2)


def test_new_evidence(review_case):
    c = review_case
    r = c.reviews
    c.host.warnings = ("source",)
    first = c.create()
    second = c.create()
    approve(r, first)
    approve(r, second)
    assert r.send(first) == "success"
    assert r.view(second)["risk"] == "repeat"
    approve(r, second)
    third = c.create()
    approve(r, third)
    r.send(third)
    with pytest.raises(ValueError):
        r.send(second)
    assert r.view(second)["state"] == "review"
    c.host.warnings = ()
    assert r.view(second)["risk"] == "repeat"
    r.cancel(second)
    assert c.counts() == (2, 0, 2)


@pytest.mark.parametrize("during", [False, True])
@pytest.mark.parametrize("choice", ["keep", "edit", "cancel"])
def test_changed_material(review_case, during, choice):
    c = review_case
    flow = c.host.open()
    f = flow.local("note")
    args = arguments(inline(f.content))
    draft = flow.prepare("v1", args, [f], time.time() + 300)
    r = c.reviews
    key = c.create(args, draft=draft)
    if during:
        c.receiver.responses = [question()]
        assert r.send(key) == "service"
        r.answer(key, r.view(key)["decision"], "ALLOW")
    c.host.save(b"different")
    with pytest.raises(ValueError):
        r.send(key)
    view = c.reopen().view(key)
    assert view["state"] == "review"
    assert "changed" in view["reasons"]
    c.host.save(b"different")
    with pytest.raises(ValueError):
        r.answer(key, view["decision"], "approve")
    if choice == "cancel":
        r.cancel(key)
    elif choice == "edit":
        r.edit(key)
        with pytest.raises(ValueError):
            r.replace(key, {"bad": True}, time.time() + 300)
        assert r.view(key)["state"] == "editing"
        new = flow.local("note")
        args = arguments(inline(new.content))
        r.replace(key, args, time.time() + 300, draft=flow.prepare("v2", args, [new], time.time() + 300))
        approve(r, key)
        assert r.send(key) == "success"
        assert c.initial()[-1]["args"]["files"] == args["files"]
    else:
        approve(r, key)
        if during:
            assert r.view(key)["state"] == "service"
            r.answer(key, r.view(key)["decision"], "ALLOW")
        assert r.send(key) == "success"
        assert c.initial()[0]["args"]["files"] == args["files"]
    assert c.counts() == (int(during) + int(choice == "edit" or (not during and choice == "keep")), int(during and choice == "keep"), int(choice != "cancel"))


def test_lost_answers_and_receipts(review_case):
    c = review_case
    r = c.reviews
    sent = []

    def receive(exchange):
        sent.append(exchange)
        return c.receiver.send(exchange)

    c.adapter._send = receive
    keys = []
    for outcome in ("lost", "lost", "success"):
        key = c.create()
        if keys:
            assert r.view(key)["risk"] == "possible"
            approve(r, key)
        keys.append(key)
        c.receiver.responses = [question(), Reply(outcome)]
        assert r.send(key) == "service"
        r.answer(key, r.view(key)["decision"], "ALLOW")
        assert r.send(key) == ("success" if outcome == "success" else "unknown")
        r = c.reopen()
        with pytest.raises(ValueError):
            r.send(key, retry=True)
    assert c.counts() == (3, 3, 1)
    first, second, _ = keys
    for key in keys[:2]:
        assert r.view(key)["state"] == "unknown"
        r.status(key)
    assert not c.host.checks
    claims = {sent[1].attempt: sent[1], sent[2].attempt: sent[2]}
    c.host.reference = lambda route, attempt, digest: Receipt(route, attempt, claims[attempt].digest, "exact")
    c.host.reply = "done"
    for key in (second, first, first, second):
        r.status(key)
    assert c.host.checks == [{"attempt": "exact"}]
    assert r.view(first)["state"] == "success"
    assert r.view(second)["state"] == "unknown"
    assert c.counts() == (3, 3, 1)


@pytest.mark.parametrize("failure", ["account", "reference", "late", "expired", "permission", "partial"])
def test_inconclusive_status(review_case, monkeypatch, failure):
    c = review_case
    r = c.reviews
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    key = c.create()
    c.receiver.responses = [Reply("accepted")]
    assert r.send(key) == "submitted"
    r = c.reopen()
    assert r.view(key)["completion"] == "unknown"
    assert r.view(c.create())["risk"] == "possible"
    c.host.reference = lambda route, attempt, digest: Receipt(replace(route, account="wrong") if failure == "account" else route, attempt, digest, "verified")
    if failure == "expired":
        now += 605
    if failure == "permission":
        c.host.allow_status = lambda *_: False

    def check(route, tool, args):
        nonlocal now
        c.host.checks.append(args)
        if failure == "late":
            now += 605
        if failure == "partial":
            return {"state": "done"}
        return {"state": "done", "attempt": "wrong" if failure == "reference" else "verified"}

    c.host.lookup = check
    r.status(key)
    r.status(key)
    assert len(c.host.checks) == int(failure in ("reference", "late", "partial"))
    assert r.view(key)["state"] == "submitted"
    assert c.counts() == (1, 0, 0)


@pytest.mark.parametrize("both", [False, True])
def test_protected_question(review_case, both):
    c = review_case
    r = c.reviews
    key = c.create()
    c.receiver.responses = [Reply("lost"), question(covers_both=both)]
    assert r.send(key) == "unknown"
    with pytest.raises(ValueError):
        c.reopen().send(key)
    assert r.send(key, retry=True) == ("service" if both else "unknown")
    first, second = c.initial()
    assert first["args"] == second["args"]
    assert first["attempt"] == second["attempt"] == first["args"]["key"]
    assert not first["retry"] and second["retry"]
    r = c.reopen()
    with pytest.raises(ValueError):
        r.send(key, retry=True)
    if both:
        r.answer(key, r.view(key)["decision"], "ALLOW")
        assert r.send(key) == "success"
    else:
        assert r.view(key)["question"] is None
    assert c.counts() == (2, int(both), int(both))


@pytest.mark.parametrize("change", ["time", "risk", "definition", "permission"])
def test_protected_retry_rechecks(review_case, monkeypatch, change):
    c = review_case
    r = c.reviews
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    key = c.create()
    c.receiver.responses = [Reply("lost")]
    r.send(key)
    if change == "time":
        now += 300
    elif change == "risk":
        c.host.warnings = ("extra",)
    elif change == "definition":
        c.host.raw["tools"]["send"]["recovery"]["retry"]["field"] = "other"
    else:
        c.host.allowed = False
    with pytest.raises(ValueError):
        r.send(key, retry=True)
    assert c.counts() == (1, 0, 0)


def test_withdraw_reason_does_not_approve(review_case):
    c = review_case
    c.host.warnings = ("outside",)
    key = c.create()
    c.host.warnings = ()
    r = c.reopen()
    with pytest.raises(ValueError):
        r.send(key)
    assert c.counts() == (0, 0, 0)
    approve(r, key)
    assert r.send(key) == "success"


def test_external_overlap_during_rewrite(review_case):
    from support.action_receiver import paused, resume

    c = review_case
    r = c.reviews
    c.host.warnings = ("outside",)
    key = c.create()
    deadline = r.view(key)["deadline"]
    r.edit(key)
    c.host.warnings = ()
    original = c.host.authority
    c.host.authority = replace(original, work="other-internal-work")
    other = c.create(arguments() | {"text": "different confidential content"})
    with paused(c, "received", "send", other) as pipe:
        c.host.authority = original
        assert r.view(key)["state"] == "editing"
        assert c.counts() == (1, 0, 1)
        assert resume(pipe) == "success"
    r.cleanup()
    c.host.authority = original
    c.host.warnings = ("outside",)
    r = c.reopen()
    r.replace(key, arguments() | {"text": "new"}, time.time() + 600)
    v = r.view(key)
    assert v["reasons"] == ["outside", "repeat"]
    assert "confidential" not in str(v) and "other-internal" not in str(v)
    assert v["deadline"] == deadline
    c.host.warnings = ()
    assert r.view(key)["reasons"] == ["repeat"]
    r.cancel(key)
    assert c.counts() == (1, 0, 1)


def test_new_overlap_during_service_wait(review_case):
    c = review_case
    r = c.reviews
    key = c.create()
    c.receiver.responses = [question(), Reply("lost")]
    r.send(key)
    old = r.view(key)["decision"]
    r.answer(key, old, "ALLOW")
    other = c.create()
    approve(r, other)
    r.send(other)
    with pytest.raises(ValueError):
        r.send(key)
    assert r.view(key)["risk"] == "possible"
    approve(r, key)
    v = r.view(key)
    assert v["state"] == "service" and v["decision"] != old
    with pytest.raises(ValueError):
        r.answer(key, old, "ALLOW")
    r.answer(key, v["decision"], "ALLOW")
    assert r.send(key) == "success"
    assert c.counts() == (2, 1, 1)


@pytest.mark.parametrize(("outcome", "risk"), [("unsent", "clear"), ("lost", "possible"), ("success", "repeat")])
def test_other_worker_holds_action(review_case, outcome, risk):
    from support.action_receiver import paused, resume

    c = review_case
    r = c.reviews
    held = c.create()
    waiting = c.create()
    separate = c.create(arguments() | {"to": "different"})
    c.receiver.responses = [Reply(outcome)]
    with paused(c, "departed", "send", held) as pipe:
        assert r.view(waiting)["risk"] == "wait"
        with pytest.raises(ValueError):
            r.send(waiting)
        assert r.view(separate)["risk"] == "clear"
        resume(pipe)
    assert r.view(waiting)["risk"] == risk
    assert r.view(waiting)["state"] == ("ready" if risk == "clear" else "review")
    assert c.counts() == (1, 0, int(outcome == "success"))


@pytest.mark.parametrize("phase", ["reserved", "departed", "received"])
def test_forget_fences_workers(review_case, phase):
    from support.action_receiver import paused, resume

    c = review_case
    key = c.create(arguments() | {"text": "private-marker"})
    with paused(c, phase, "send", key) as pipe:
        c.reviews.forget(c.host.authority.binding)
        assert resume(pipe) == "denied"
    with pytest.raises(ValueError):
        c.reopen().view(key)
    with c.store.write() as db:
        assert "private-marker" not in repr(db)
    assert c.counts() == (int(phase != "reserved"), 0, int(phase != "reserved"))
    assert c.reviews.view(c.create())["risk"] == ("clear" if phase == "reserved" else "possible")


def test_remove_decision_and_form(review_case, caplog):
    c = review_case
    ticket = question()
    c.receiver.responses = [ticket]
    key = c.create(arguments() | {"text": "private-marker"})
    r = c.reviews
    r.send(key)
    v = r.view(key)
    r.answer(key, v["decision"], "ALLOW")
    c.host.allowed = False
    with pytest.raises(ValueError):
        r.view(key)
    with pytest.raises(ValueError):
        r.send(key)
    r.forget(c.host.authority.binding)
    c.host.allowed = True
    with pytest.raises(ValueError):
        r.send(key)
    with c.store.write() as db:
        for value in ("private-marker", v["decision"], "ticket-1", "ALLOW", key):
            assert value not in repr(db) + caplog.text
        assert not db["attempts"]
    assert c.counts() == (1, 0, 0)


def test_recheck_actor_and_grant(review_case):
    c = review_case
    host = c.host
    host.warnings = ("source",)
    key = c.create()
    r = c.reviews
    host.user = "delegate"
    host.respondents.add(host.user)
    approve(r, key)
    host.user = "actor"
    host.respondents.remove("delegate")
    with pytest.raises(ValueError):
        r.send(key)
    approve(r, key)
    before = host.authority
    host.authority = replace(before, actor="replacement")
    host.user = "replacement"
    with pytest.raises(ValueError):
        r.send(key)
    host.respondents.add("replacement")
    new = c.create(arguments() | {"to": "new-address"})
    approve(r, new)
    assert r.send(new) == "success"
    assert c.counts() == (1, 0, 1)


def test_grant_retired_on_edit(review_case):
    c = review_case
    r = c.reviews
    host = c.host
    host.save(b"before")
    flow = host.open()
    f = flow.local("note")
    args = arguments(inline(f.content))
    deadline = time.time() + 600
    draft = flow.prepare("first", args, [f], deadline)
    key = c.create(args, draft=draft)
    assert r.view(key)["arguments"]["files"] == [inline(b"before")]
    host.save(b"before")
    approve(r, key)
    r.edit(key)
    with pytest.raises(ValueError):
        r.replace(key, args, deadline, draft=draft)
    with pytest.raises(ValueError):
        r.send(key)
    assert c.counts() == (0, 0, 0)


def test_cancel_disables_retry(review_case):
    c = review_case
    r = c.reviews
    key = c.create()
    c.receiver.responses = [Reply("lost")]
    r.send(key)
    r.cancel(key)
    with pytest.raises(ValueError):
        c.reopen().send(key, retry=True)
    assert r.view(key)["state"] == "unknown"
    assert r.view(c.create())["risk"] == "possible"
    assert c.counts() == (1, 0, 0)


@pytest.mark.parametrize("change", ["alias", "session", "disabled"])
def test_live_inputs_at_handoff(review_case, change):
    from deerflow.mcp.service_questions import catalogue_account

    c = review_case
    r = c.reviews
    key = c.create(arguments() | {"to": "alias"})
    c.receiver.responses = [question()]
    assert r.send(key) == "service"
    r.answer(key, r.view(key)["decision"], "ALLOW")
    submit = c.adapter.submit

    def changed(exchange, *, before_send):
        if change == "alias":
            c.host.aliases["alias"] = "new-reader"
        if change == "session":
            catalogue_account.set(("connection", "new-sign-in"))
        if change == "disabled":
            definition, request, schema = c.host.checkpoint()
            definition.enabled = False
            c.host.checkpoint = lambda: (definition, request, schema)
        return submit(exchange, before_send=before_send)

    c.adapter.submit = changed
    with pytest.raises(ValueError):
        r.send(key)
    assert c.counts() == (1, 0, 0)


def test_reject_changed_target_before_initial(review_case):
    c = review_case
    key = c.create(arguments() | {"to": "alias"})
    submit = c.adapter.submit

    def changed(exchange, *, before_send):
        c.host.aliases["alias"] = "new-reader"
        return submit(exchange, before_send=before_send)

    c.adapter.submit = changed
    with pytest.raises(ValueError):
        c.reviews.send(key)
    assert c.counts() == (0, 0, 0)


def test_present_final_arguments(review_case):
    c = review_case
    c.host.warnings = ("outside",)
    key = c.create(c.change())
    assert type(c.reviews.view(key)["arguments"]["slot"]) is int


def test_first_service_wait_includes_validation(review_case, monkeypatch):
    c = review_case
    r = c.reopen(wait_seconds=2)
    now = time.time()
    start = now
    monkeypatch.setattr(time, "time", lambda: now)
    declare = c.adapter._declare

    def delayed(*args):
        nonlocal now
        now = start + 10
        return declare(*args)

    c.adapter._declare = delayed
    key = c.create()
    c.receiver.responses = [question()]
    r.send(key)
    v = r.view(key)
    assert v["deadline"] == start + 2
    assert v["state"] == "expired" and v["missing"] == "service"
    assert c.counts() == (1, 0, 0)


def test_expiry_after_decision(review_case, monkeypatch):
    c = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    c.host.warnings = ("reason",)
    key = c.create()
    r = c.reviews
    approve(r, key)
    now += 605
    view = r.view(key)
    assert view["state"] == "expired" and view["missing"] is None


def test_no_recovery_drops_body(review_case):
    c = review_case
    args = c.change() | {"event": "discard-after-use"}
    key = c.create(args)
    c.receiver.responses = [Reply("unknown")]
    assert c.reviews.send(key) == "unknown"
    with c.store.write() as db:
        assert "discard-after-use" not in str(db)
    assert c.reviews.view(c.create(args))["risk"] == "possible"


def test_retained_success_loses_owner_information(review_case):
    c = review_case
    r = c.reviews
    earlier = c.create()
    auth = c.host.authority
    c.host.authority = replace(auth, work="second-place")
    other = c.host.authority.binding
    assert r.send(c.create()) == "success"
    r.cleanup()
    r.forget(other)
    with c.store.write() as db:
        (row,) = db["attempts"].values()
        assert other not in repr(db)
        assert row["evidence"]["scope"] is None
        assert not row["evidence"]["work"] and not row["evidence"]["targets"]
    c.host.authority = auth
    assert r.view(earlier)["risk"] == "repeat"


def test_installation_wait_without_runtime_overrides(review_case, monkeypatch):
    from deerflow.config import app_config
    from deerflow.mcp.action_review import Reviews

    c = review_case
    c.host.warnings = ("outside",)

    def configured(*, use_runtime_override):
        assert not use_runtime_override
        return app_config.AppConfig.model_construct(**data)

    monkeypatch.setattr(app_config, "get_app_config", configured)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    data = {}
    c.reviews = Reviews.from_installation(c.store, c.host, c.adapter)
    first = c.create()
    data["action_review_wait_seconds"] = 60
    c.reviews = Reviews.from_installation(c.store, c.host, c.adapter)
    assert c.reviews.view(first)["deadline"] == now + 259200
    assert c.reviews.view(c.create())["deadline"] == now + 60
    data["action_review_wait_seconds"] = None
    with pytest.raises(ValueError):
        Reviews.from_installation(c.store, c.host, c.adapter)


def _verified(route, attempt, digest):
    return Receipt(route, attempt, digest, "receiver-verified")


@pytest.mark.parametrize("operation", ["retry", "status"])
def test_one_recovery_winner(review_case, operation):
    from support.action_receiver import paused, resume

    c = review_case
    r = c.reviews
    key = c.create()
    c.receiver.responses = [Reply("lost")]
    assert r.send(key) == "unknown"
    c.host.reference = _verified
    c.host.reply = "done"
    with paused(c, "reserved" if operation == "retry" else "checking", operation, key) as pipe:
        r = c.reopen()
        r.status(key)
        assert c.host.checks == []
        with pytest.raises(ValueError):
            r.send(key, retry=True)
        resume(pipe)
    assert r.view(key)["state"] == "success"
    assert c.counts() == (2 if operation == "retry" else 1, 0, int(operation == "retry"))


def test_killed_status_read_releases_material(review_case, monkeypatch):
    from support.action_receiver import paused

    c = review_case
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    key = c.create(arguments() | {"text": "drop-after-lookup"}, valid_until=now + 3000)
    c.receiver.responses = [Reply("lost")]
    assert c.reviews.send(key) == "unknown"
    c.host.reference = _verified
    with paused(c, "checking", "status", key):
        pass
    now += 61
    r = c.reopen()
    r.cleanup()
    with c.store.write() as db:
        assert "drop-after-lookup" not in repr(db)
    assert r.view(key)["state"] == "unknown"
    assert r.view(c.create())["risk"] == "possible"
    r.status(key)
    assert c.host.checks == []
    with pytest.raises(ValueError):
        r.send(key, retry=True)
    assert c.counts() == (1, 0, 0)


def test_forget_reserved_retry_keeps_initial_uncertainty(review_case):
    from support.action_receiver import paused, resume

    c = review_case
    key = c.create()
    c.receiver.responses = [Reply("lost")]
    assert c.reviews.send(key) == "unknown"
    with paused(c, "reserved", "retry", key) as pipe:
        c.reviews.forget(c.host.authority.binding)
        assert resume(pipe) == "denied"
    assert c.counts() == (1, 0, 0)
    assert c.reviews.view(c.create())["risk"] == "possible"

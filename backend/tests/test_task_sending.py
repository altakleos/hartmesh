"""Exercise the encrypted review history against an independent local receiver."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from copy import copy
from dataclasses import replace
from threading import Barrier, Event
from uuid import uuid4

import pytest
from _recovery_fields import arguments
from support.account_cases import Accounts
from support.action_receiver import SECRET, Caller, Case, Receiver, question
from support.action_receiver import review_case as review_case
from test_account_continuity import _renew
from test_action_capacity import _interrupt_flush
from test_action_store import action_engine as action_engine
from test_input_reviews import outside
from test_send_groups import batch as batch
from test_tool_trust import Trial

from deerflow.mcp.action_questions import Reply
from deerflow.mcp.action_review import Reviews
from deerflow.mcp.action_store import ActionStore, StoreUnavailable
from deerflow.mcp.protected_calls import Receipt
from deerflow.mcp.standing_choices import Limits, Task
from deerflow.mcp.task_sending import Control, Description, Launch, TaskSending
from deerflow.mcp.tool_descriptions import classify, parse_descriptions
from deerflow.runtime import result_history


def test_unscoped_task_permission_does_not_prove_a_send(review_case):
    c = review_case
    t = Trial(c)
    h = c.host
    t.limits = Limits(ordinary=frozenset({t.name}))
    t.choices.grant(t.accounts.current(), h.authority, "task", actor="manager")
    h.task_identity = lambda: Task("work", "first", "daily", "author", team="group")
    # A broken adapter cannot establish the originating run or its restrictions.
    t.choices.tasks = object()
    with pytest.raises(ValueError):
        c.reviews.send(c.create())
    assert c.counts() == (0, 0, 0)


class Plan:
    """Local versioned host records. No scheduler or live service."""

    def __init__(self, case, accounts=None):
        self.case = case
        self.trial = t = Trial(case, accounts=accounts)
        self.h = case.host
        self.person = "actor"
        t.authors.add(self.person)
        t.limits = Limits(ordinary=frozenset({t.name}))
        self.labels = {type(None): "Send a notice", bool: "Notify members", int: "Notify guests"}
        self.running = {}
        self.tasks = {
            "dates": Task("dates", "v1", "daily", "organizer", "office", max_runs=10, zone="Europe/Paris"),
            "alerts": Task("alerts", "v1", "daily", "organizer", "office", max_runs=10, zone="Europe/Paris"),
        }
        self.titles = {"dates": "Pickup times", "alerts": "Counter notices"}
        self.rights = {(self.person, scope): "initial" for scope in ["dates", "alerts", self.h.route.connection]}
        self.sender_name = "Office mailbox"
        self.settings = "first"
        self.policy = "one"
        self.h.task_identity = lambda: self.tasks.get(self.run.task.task) if self.run.task else None
        self.restart()
        self.launch()

    def restart(self):
        self.trial.restart()
        self.service = self.trial.choices.tasks = TaskSending(self.current, self.lookup, self.management, self.description, self.sender)

    def sender(self, db, auth, identity):
        assert db.in_transaction()
        return Description(identity, self.sender_name)

    def current(self, db, auth, task):
        assert db.in_transaction()
        return self.tasks.get(task)

    def lookup(self, db, auth):
        assert db.in_transaction()
        return self.running.get(auth.work)

    def management(self, db, auth, actor, task):
        assert db.in_transaction()
        return Control(
            actor,
            auth.owner,
            auth.route.connection,
            task,
            self.rights.get((actor, task.task)),
            self.rights.get((actor, auth.route.connection)),
            self.settings,
            self.policy,
            "Front desk",
            self.titles[task.task],
            "Bulletins",
        )

    def description(self, db, auth, identity, op):
        assert db.in_transaction()
        return Description(identity, self.labels.get(type(op.selector_value)))

    def inspect(self, task="dates"):
        return self.service.inspect(self.case.store, self.h, task)

    def save(self, mode, task="dates", *, reviewed=None, index=0):
        view = reviewed or self.inspect(task)
        target = view.operations[index].key if mode == "automatic" else None
        self.service.save(self.case.store, self.h, task, view.token, mode, target)

    def launch(self, task="dates", *, manual=False):
        work = ("manual/" if manual else "scheduled/") + uuid4().hex
        self.h.authority = auth = replace(self.h.authority, work=work)
        self.run = self.running[work] = Launch(auth.owner, auth.actor, work, uuid4().hex, self.tasks.get(task))

    def automatic(self, on=True):
        t = self.trial
        if on:
            t.choices.grant(t.accounts.current(), self.h.authority, "connection", actor=self.person)
        else:
            t.choices.withdraw(self.h.authority, "connection", actor=self.person)
        self.settings = uuid4().hex

    def prepare(self, *, history=None, **kw):
        with result_history.bind(self.h.authority.work, history or result_history.History("input")):
            return self.case.create(arguments() | {"work": [uuid4().hex]} | kw)

    def sent(self, key=None, **kw):
        c = self.case
        before = c.counts()
        assert c.reviews.send(key or self.prepare(**kw)) == "success"
        assert c.counts() == (before[0] + 1, before[1], before[2] + 1)

    def held(self, key=None, *, reasons=("approval",), approve=False, **kw):
        c = self.case
        before = c.counts()
        key = key or self.prepare(**kw)
        with pytest.raises(ValueError):
            c.reviews.send(key)
        assert c.counts() == before
        view = c.reviews.view(key)
        assert view["state"] == "review" and view["reasons"] == list(reasons)
        if approve:
            c.reviews.answer(key, view["decision"], "approve")
            self.sent(key)
        return key


def test_independent_work_on_one_sender(review_case):
    c = review_case
    p = Plan(c)
    p.automatic()
    p.sent(text="Confirm delivery at noon")
    p.launch("alerts")
    p.sent(text="Pickup at the main counter")
    p.save("ask")
    p.launch()
    p.held(approve=True)
    p.launch("alerts")
    p.sent()
    p.launch(None)
    p.sent()
    assert c.counts() == (5, 0, 5)
    p.launch(manual=True)
    t = p.trial
    t.set("whole")
    t.choices.grant(t.accounts.current(), c.host.authority, "outside", actor=p.person)
    p.held(history=outside(), approve=True)
    p.tasks["dates"] = replace(p.tasks["dates"], revision="changed", schedule="weekly")
    p.launch()
    p.held()
    t.accounts.save("different")
    t.install()
    p.restart()
    p.automatic()
    p.launch()
    p.held()
    p.launch("alerts")
    p.sent()
    assert c.counts() == (7, 0, 7)


def test_ordered_alternatives_and_open_reviews(review_case):
    c = review_case
    p = Plan(c)
    p.titles.update(dates="Volunteer shifts", alerts="Workshop invitations")
    p.automatic()
    view = p.inspect()
    assert (view.team, view.task, view.connection, view.account) == ("Front desk", "Volunteer shifts", "Bulletins", "Office mailbox")
    assert (view.choice, view.setting) == ("follow", "automatic")
    follow, ask, grant = view.options
    assert "sends nothing" in view.notice
    assert [option.mode for option in view.options] == ["follow", "ask", "automatic"]
    assert all(option.available and option.title and option.effect and option.later for option in view.options)
    assert follow.effect == grant.effect and follow.later != grant.later and ask.effect != grant.effect
    assert view.operations[0].title == "Send a notice"
    p.save("automatic", reviewed=view)
    p.automatic(False)
    p.launch("alerts")
    p.held(text="Join next month's workshop")
    p.launch()
    p.sent(text="Choose a shift")
    p.save("ask")
    key = p.held()
    deadline = c.reviews.view(key)["deadline"]
    p.save("follow")
    p.held(key)
    p.held()
    p.save("automatic")
    p.held(key, reasons=())
    assert c.reviews.view(key)["deadline"] == deadline
    p.sent()
    p.launch("alerts")
    p.held()
    assert c.counts() == (2, 0, 2)


def test_reconnect_and_renewal(review_case):
    p = Plan(review_case)
    t = p.trial
    p.save("automatic")
    p.sent(text="first")
    p.launch(manual=True)
    p.sent(text="new input")
    _renew(t.accounts)
    p.launch()
    p.sent()
    pending = p.prepare()
    assert t.accounts.save() == "same"
    t.install()
    with pytest.raises(ValueError):
        review_case.reviews.send(pending)
    p.launch()
    p.sent()
    p.restart()
    p.launch()
    p.sent()
    assert review_case.counts() == (5, 0, 5)


@pytest.mark.parametrize("unknown", [True, False])
def test_broken_continuity_never_revives(review_case, unknown):
    p = Plan(review_case)
    t = p.trial
    p.save("automatic")
    t.accounts.save("other", known=not unknown)
    if unknown:
        with pytest.raises(ValueError):
            p.inspect()
    else:
        t.install()
        p.held()
    t.accounts.save()
    t.install()
    p.launch()
    p.held()
    assert not p.inspect().active


@pytest.mark.parametrize("change", [dict(schedule="weekly"), dict(zone="UTC"), dict(max_runs=12), dict(end_at="2030-01-02"), dict(owner="other"), dict(revision="v2")])
def test_scope_changes_and_reversions(review_case, change):
    p = Plan(review_case)
    p.save("automatic")
    original = p.tasks["dates"]
    p.tasks["dates"] = replace(original, **change)
    p.launch()
    p.held()
    p.tasks["dates"] = replace(original, revision="v3")
    p.launch()
    p.held()
    p.tasks["copy"] = replace(original, task="copy")
    p.launch("copy")
    p.held()
    assert review_case.counts() == (0, 0, 0)


def test_stale_run_before_preparation_and_after_reservation(review_case):
    c = review_case
    p = Plan(c)
    p.save("automatic")
    p.tasks["dates"] = replace(p.tasks["dates"], revision="new")
    p.save("automatic")
    p.held()
    p.launch()
    p.sent()
    key = p.prepare()
    exchange, token = c.reviews._reserve(key, False)
    p.tasks["dates"] = replace(p.tasks["dates"], revision="later")
    p.save("automatic")
    assert c.reviews._depart(key, exchange, token) is None
    p.held(key)
    p.launch()
    p.sent()
    assert c.counts() == (2, 0, 2)


def variants(p):
    h = p.h
    tool = h.raw["tools"]["send"]
    h.raw["tools"]["send"] = {"selector": "scope", "variants": [tool | {"value": value} for value in [False, 0]]}
    p.trial.tools["send"]["inputSchema"]["properties"]["scope"] = {"type": "integer", "x-mcp-header": "Scope"}
    p.trial.install()


def test_operation_selection_after_transform(review_case):
    p = Plan(review_case)
    variants(p)
    view = p.inspect()
    assert [item.title for item in view.operations] == ["Notify members", "Notify guests"]
    p.save("automatic")
    p.sent(scope=False)
    p.held(scope=0)
    p.save("automatic", index=1)
    p.sent(scope=0.0)
    assert type(review_case.effects()[-1]["args"]["scope"]) is int
    p.held(scope=False)
    p.labels = {bool: "Send", int: "Send"}
    view = p.inspect("alerts")
    assert not view.options[-1].available and view.options[-1].reason
    with pytest.raises(ValueError):
        p.save("automatic", "alerts", reviewed=view)
    p.launch("alerts")
    p.held(scope=False, approve=True)


def test_replacement_and_unknown_tool_identity(review_case):
    p = Plan(review_case)
    t = p.trial
    p.save("automatic")
    t.identities["send"] = "replacement"
    t.install()
    p.held()
    t.identities["send"] = "primary"
    t.install()
    p.held()
    t.identities["send"] = None
    t.install()
    assert not p.inspect().options[-1].available
    with pytest.raises(ValueError):
        p.prepare()
    assert review_case.counts() == (0, 0, 0)


@pytest.mark.parametrize("lose", ["dates", "connection"])
def test_both_controls_and_stale_rights(review_case, lose):
    p = Plan(review_case)
    view = p.inspect()
    key = (p.person, p.h.route.connection if lose == "connection" else lose)
    del p.rights[key]
    with pytest.raises(ValueError):
        p.inspect()
    with pytest.raises(ValueError):
        p.save("automatic", reviewed=view)
    p.rights[key] = "granted again"
    with pytest.raises(ValueError):
        p.save("automatic", reviewed=view)
    assert p.inspect().choice == "follow"
    p.held()


@pytest.mark.parametrize("change", ["task", "person", "setting", "rule", "account", "tool", "policy", "name", "limit"])
def test_reviewed_inputs_cannot_change_under_a_save(review_case, change):
    p = Plan(review_case)
    t = p.trial
    view = p.inspect()
    if change == "task":
        p.tasks["dates"] = replace(p.tasks["dates"], schedule="later")
    elif change == "person":
        t.authors.add("another")
        p.rights.update({("another", key): "initial" for person, key in list(p.rights)})
        p.h.user = "another"
    elif change == "setting":
        p.automatic()
        p.automatic(False)
    elif change == "rule":
        p.h.raw["tools"]["send"]["fields"]["stamp"] = {"type": "string", "role": "data", "required": False}
    elif change == "account":
        t.accounts.save()
        t.install()
    elif change == "tool":
        t.install()
    elif change == "policy":
        p.policy = "two"
    elif change == "name":
        p.labels[type(None)] = "Send to more people"
    elif change == "limit":
        t.limits = Limits()
    with pytest.raises(ValueError):
        p.save("automatic", reviewed=view)
    assert p.inspect().choice == "follow"


def test_block_and_withdrawal(review_case):
    p = Plan(review_case)
    p.save("automatic")
    t = p.trial
    t.limits = replace(t.limits, drafts_only=True)
    view = p.inspect()
    assert view.choice == "automatic" and not view.active and view.reason
    assert view.options[-1].reason and not view.options[-1].available
    with pytest.raises(ValueError):
        p.save("automatic")
    with pytest.raises(ValueError):
        p.prepare()
    p.save("follow")
    t.limits = replace(t.limits, drafts_only=False)
    p.held()
    p.save("automatic")
    t.limits = replace(t.limits, always_ask=True)
    p.held(approve=True)
    t.limits = replace(t.limits, always_ask=False)
    t.set("off")
    key = p.prepare()
    assert review_case.reviews.view(key)["state"] == "wait"
    with pytest.raises(ValueError):
        review_case.reviews.send(key)
    assert review_case.counts() == (1, 0, 1)


def test_independent_reasons_and_eligibility(review_case):
    c = review_case
    p = Plan(c)
    t = p.trial
    t.choices.grant(t.accounts.current(), p.h.authority, "task", actor=p.person)
    p.held()
    p.save("automatic")
    p.held(history=outside(), reasons=("outside",), approve=True)
    material = outside()
    material.instructions.add([], True)
    t.choices.grant(t.accounts.current(), p.h.authority, "outside", actor=p.person)
    p.held(history=material, reasons=("instructions",))
    p.save("ask")
    p.held(history=outside(), approve=True)
    p.save("follow")
    p.held(history=outside())
    p.h.allowed = False
    with pytest.raises(ValueError):
        p.prepare()
    assert c.counts() == (2, 0, 2)


def test_rollback_and_competing_saves(review_case):
    c = review_case
    p = Plan(c)
    old = p.inspect()
    with _interrupt_flush(c.engine, OSError()), pytest.raises(StoreUnavailable):
        p.save("automatic")
    assert p.inspect() == old
    barrier = Barrier(2)

    def compete(mode):
        barrier.wait(timeout=10)
        try:
            p.save(mode, reviewed=old)
        except ValueError:
            return None
        return mode

    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(copy_context().run, compete, mode) for mode in ("ask", "automatic")]
        (winner,) = [m for f in futures if (m := f.result())]
    p.restart()
    assert p.inspect().choice == winner
    p.sent() if winner == "automatic" else p.held()
    p.save("follow")
    with pytest.raises(ValueError):
        p.save(winner, reviewed=old)
    p.held()


@pytest.mark.parametrize("left", [False, True])
def test_change_during_handoff(review_case, left):
    c = review_case
    p = Plan(c)
    p.automatic()
    key = p.prepare()
    arrived, release = Event(), Event()
    other = Reviews(ActionStore(c.engine, "local", SECRET), c.host, c.adapter)

    def pause():
        arrived.set()
        assert release.wait(timeout=15)

    if left:

        def receive(exchange):
            pause()
            return c.receiver.send(exchange)

        c.adapter._send = receive
    else:
        submit = c.adapter.submit

        def reserve(exchange, *, before_send):
            pause()
            return submit(exchange, before_send=before_send)

        c.adapter.submit = reserve

    with ThreadPoolExecutor(1) as pool:
        worker = pool.submit(copy_context().run, other.send, key)
        try:
            assert arrived.wait(timeout=15)
            p.save("ask")
        finally:
            release.set()
        if left:
            assert worker.result() == "success"
        else:
            with pytest.raises(ValueError):
                worker.result()
            p.held(key)
    assert c.counts() == ((1, 0, 1) if left else (0, 0, 0))


def test_group_keeps_exact_approvals_but_not_new_risks(batch):
    p = Plan(batch)
    p.automatic()
    account = p.trial.accounts.current().account

    def receive(exchange):
        assert exchange.route.account == account
        assert batch.receiver.sender == "sender@example.test"
        return Receiver.send(batch.receiver, exchange)

    batch.adapter._send = receive
    with result_history.bind(p.h.authority.work, result_history.History("group")):
        key, ids = batch.choose()
    assert batch.reviews.send(key, ids[0]) == "success"
    p.save("ask")
    p.restart()
    assert batch.reviews.send(key, ids[1]) == "success"
    p.h.warnings = ("confirm", "changed")
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[2])
    view = batch.reviews.view(key)
    assert view["rows"][2]["state"] == "review"
    assert batch.counts() == (2, 0, 2)
    batch.reviews.answer(key, ids[2], view["rows"][2]["decision"], "approve")
    assert batch.reviews.send(key, ids[2]) == "success"
    assert batch.counts() == (3, 0, 3)


def test_service_question_and_expiry(review_case, monkeypatch):
    p = Plan(review_case)
    c = review_case
    p.save("ask")
    c.receiver.responses.append(question())
    key = p.held()
    c.reviews.answer(key, c.reviews.view(key)["decision"], "approve")
    assert c.reviews.send(key) == "service"
    end = c.reviews.view(key)["expires"]
    p.save("automatic")
    p.restart()
    view = c.reviews.view(key)
    assert view["state"] == "service" and view["expires"] == end
    monkeypatch.setattr(time, "time", lambda: end)
    assert c.reviews.view(key)["missing"] == "service"
    assert c.counts() == (1, 0, 0)


def test_independent_status_and_missing_run(review_case):
    p = Plan(review_case)
    c = review_case
    p.save("automatic")
    c.receiver.responses.append(Reply("lost"))
    c.host.reference = lambda route, chain, digest: Receipt(route, chain, digest, chain)
    c.host.reply = "done"
    key = p.prepare()
    assert c.reviews.send(key) == "unknown"
    p.save("ask")
    with pytest.raises(ValueError):
        c.reviews.send(key, retry=True)
    c.reviews.status(key)
    assert c.reviews.view(key)["state"] == "success"
    assert c.counts() == (1, 0, 0) and len(c.host.checks) == 1
    p.automatic()
    key = p.prepare()
    p.running.clear()
    with pytest.raises(ValueError):
        c.reviews.send(key)
    p.trial.choices.tasks = None
    with pytest.raises(ValueError):
        c.reviews.send(key)
    with pytest.raises(ValueError):
        c.reviews.send(p.prepare())
    assert c.counts() == (1, 0, 0)


def test_same_endpoint_separate_connection(review_case, tmp_path):
    p = Plan(review_case)
    p.automatic()
    p.save("ask")
    p.held()
    root = tmp_path / "other"
    root.mkdir()
    second = Case(review_case.engine, Caller(root), review_case.receiver)
    q = Plan(second, Accounts(second, personal=True, provisioned=True))
    assert p.h.route.destination == q.h.route.destination and p.h.route.connection != q.h.route.connection
    q.automatic()
    assert q.inspect().choice == "follow"
    q.sent()
    assert review_case.counts() == (1, 0, 1)


@pytest.mark.parametrize("change", ["generic", "missing", "reword", "account", "swapped"])
def test_distinctions_still_hold_at_handoff(review_case, change):
    p = Plan(review_case)
    variants(p)
    p.save("automatic")
    key = p.prepare(scope=False)
    exchange, lease = review_case.reviews._reserve(key, False)
    if change == "generic":
        p.labels = {bool: "SEND", int: "send"}
    elif change == "missing":
        p.labels = {bool: "Notify members"}
    elif change == "reword":
        p.labels[bool] = "Notify entire team"
    elif change == "account":
        p.sender_name = None
    else:
        p.service.describe = lambda *args: Description("old", "Notify members")
    assert not p.inspect().active
    assert review_case.reviews._depart(key, exchange, lease) is None
    p.held(key)
    assert review_case.counts() == (0, 0, 0)


def test_always_ask_survives_controls_and_unavailable_target(review_case):
    p = Plan(review_case)
    p.save("ask")
    p.automatic()
    t = p.trial
    t.limits = replace(t.limits, excluded=frozenset({t.name}))
    preview = p.inspect()
    assert preview.block and all(option.effect == preview.block for option in preview.options)
    with pytest.raises(ValueError):
        p.prepare()
    t.limits = replace(t.limits, excluded=frozenset())
    p.held()
    p.save("follow")
    p.sent()


def test_pause_and_missing_input_records(review_case):
    c = review_case
    p = Plan(c)
    p.save("automatic")
    p.h.allowed = False
    with pytest.raises(ValueError):
        p.prepare()
    p.h.allowed = True
    p.launch()
    p.sent()
    key = c.reviews.create(c.reviews.issue(), arguments() | {"work": [uuid4().hex]}, time.time() + 600)
    p.held(key, reasons=("origin", "instructions"))
    p.save("ask")
    p.h.allowed = False
    with pytest.raises(ValueError):
        p.prepare()
    p.h.allowed = True
    p.automatic()
    p.launch()
    p.held()
    assert c.counts() == (1, 0, 1)


def test_separate_approver_and_corrupt_permission(review_case):
    c = review_case
    p = Plan(c)
    p.automatic()
    p.save("ask")
    key = p.held()
    p.rights.clear()
    with pytest.raises(ValueError):
        p.inspect()
    c.reviews.answer(key, c.reviews.view(key)["decision"], "approve")
    p.sent(key)
    with c.store.write() as db:
        area = next(iter(db["task_choices"].values()))
        next(iter(area.values()))["choice"] = "follow"
    with pytest.raises(ValueError):
        p.prepare()
    assert c.counts() == (1, 0, 1)


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("stale", ["current", "identity"])
def test_conflicting_current_task(review_case, late, stale):
    c = review_case
    p = Plan(c)
    t = p.trial
    h = p.h
    old = p.tasks["dates"]
    new = replace(old, revision="edited")
    if stale == "identity":
        p.automatic()
        match = classify(parse_descriptions(h.raw, h.route.service), h.route.tool, arguments())
        t.choices.grant(t.accounts.current(), h.authority, "task_outside", actor=p.person, task=old, operation=match)
    else:
        p.save("automatic")
    history = outside() if stale == "identity" else None
    if late:
        key = p.prepare(history=history)
        exchange, lease = c.reviews._reserve(key, False)
    if stale == "identity":
        h.task_identity = lambda: old
        p.tasks["dates"] = new
    else:
        h.task_identity = lambda: new
    with pytest.raises(ValueError):
        if late:
            c.reviews._depart(key, exchange, lease)
        else:
            c.reviews.send(p.prepare(history=history))
    assert c.counts() == (0, 0, 0)


@pytest.mark.parametrize("late", [False, True])
def test_restoring_task_choice_cannot_retry(review_case, late):
    c = review_case
    p = Plan(c)
    p.save("automatic")
    key = p.prepare()
    c.receiver.responses = [Reply("lost")]
    assert c.reviews.send(key) == "unknown"
    if late:
        exchange, lease = c.reviews._reserve(key, True)
    p.save("ask")
    p.save("automatic")
    with pytest.raises(ValueError):
        if late:
            c.reviews._depart(key, exchange, lease)
        else:
            c.reviews.send(key, retry=True)
    assert c.counts() == (1, 0, 0)


def two_tools(p):
    t = p.trial
    t.accounts.tool("alternate")
    t.tools["alternate"] = dict(t.tools["send"], name="alternate")
    t.identities["alternate"] = "second"
    t.limits = Limits(ordinary=frozenset({"send", "alternate"}))
    t.install()
    t.accounts.tool("send")


@pytest.mark.parametrize("blocked", [False, True])
def test_pair_across_tools(review_case, blocked):
    p = Plan(review_case)
    t = p.trial
    two_tools(p)
    labels = {"send": "Notify members", "alternate": "Post a bulletin"}
    p.service.describe = lambda db, auth, identity, op: Description(identity, labels[auth.route.tool])
    p.save("automatic")
    p.sent()
    t.accounts.tool("alternate")
    if blocked:
        t.set("off", "alternate")
    else:
        p.held()
    view = p.inspect()
    assert view.active and view.saved_operation == "Notify members"
    assert "replaces" in view.notice
    assert view.options[-1].available is not blocked
    t.accounts.tool("send")
    p.sent()
    t.accounts.tool("alternate")
    p.save("follow")
    t.accounts.tool("send")
    p.held()
    assert review_case.counts() == (2, 0, 2)


def test_duplicate_descriptions_across_tools(review_case):
    p = Plan(review_case)
    two_tools(p)
    p.labels[type(None)] = "Send"
    for name in ("send", "alternate"):
        p.trial.accounts.tool(name)
        assert not p.inspect().options[-1].available
        with pytest.raises(ValueError):
            p.save("automatic")
        p.held(approve=True)
    assert review_case.counts() == (2, 0, 2)


def test_candidate_schema_change_preserves_other_grant(review_case):
    p = Plan(review_case)
    two_tools(p)
    labels = {"send": "Notify members", "alternate": "Post a bulletin"}
    p.service.describe = lambda db, auth, identity, op: Description(identity, labels[auth.route.tool])
    p.save("automatic")
    p.trial.accounts.tool("alternate")
    previous = p.inspect()
    assert previous.options[-1].available
    schema = p.h.schema
    p.h.schema = dict(schema, title="Changed")
    current = p.inspect()
    assert current.active and current.saved_operation == "Notify members"
    assert not current.options[-1].available
    for view in (previous, current):
        with pytest.raises(ValueError):
            p.save("automatic", reviewed=view)
    p.h.schema = dict(schema, title="Changed again")
    with pytest.raises(ValueError):
        p.save("follow", reviewed=current)
    p.h.schema = schema
    p.trial.accounts.tool("send")
    p.sent()


@pytest.mark.parametrize("fault", ["second_read", "stale_choices"])
def test_outside_permission_uses_one_verified_source(review_case, fault):
    c = review_case
    p = Plan(c)
    t, h = p.trial, p.h
    p.automatic()
    old = p.tasks["dates"]
    match = classify(parse_descriptions(h.raw, h.route.service), h.route.tool, arguments())
    t.choices.grant(t.accounts.current(), h.authority, "task_outside", actor=p.person, task=old, operation=match)
    key = p.prepare(history=outside())
    exchange, lease = c.reviews._reserve(key, False)
    if fault == "second_read":
        p.tasks["dates"] = replace(old, revision="new")
        reads = []

        def identify():
            reads.append(1)
            return p.tasks["dates"] if len(reads) == 1 else old

        h.task_identity = identify
    else:
        stale = copy(t.choices)
        stale._grants = t.choices._grants.copy()
        h.input_choices = stale
        t.choices.withdraw(h.authority, "task_outside", actor=p.person)
    assert c.reviews._depart(key, exchange, lease) is None
    if fault == "second_read":
        assert len(reads) == 1
        h.task_identity = lambda: p.tasks["dates"]
    h.input_choices = t.choices
    p.held(key, reasons=("outside",), approve=True)
    assert c.counts() == (1, 0, 1)

"""Bound proposals, with a separate local service recording each handoff."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from _attachment_fields import inline
from _recovery_fields import arguments
from langchain_core.messages import AIMessage, ToolMessage
from support.account_cases import Accounts
from support.action_receiver import question
from support.action_receiver import review_case as review_case
from test_action_store import action_engine as action_engine
from test_result_history import event, restart, result

from deerflow.mcp.action_questions import Reply
from deerflow.mcp.call_checkpoint import Dispatch, Rules
from deerflow.mcp.standing_choices import Choices, Limits
from deerflow.mcp.tool_descriptions import classify, parse_descriptions
from deerflow.runtime import result_history as history
from deerflow.runtime.tool_sources import collect_sources, delivery, helper_sources


def propose(case, source, args=None, **kwargs):
    with history.bind(case.host.authority.work, source):
        return case.create(args, **kwargs)


def outside():
    h = history.History("producer")
    h.receive(result(1), (event("private-dispatch"),))
    return h


def blocked(case, key, reasons):
    before = case.counts()
    view = case.reopen().view(key)
    assert view["state"] == "review" and view["reasons"] == reasons
    with pytest.raises(ValueError):
        case.reviews.send(key)
    assert case.counts() == before
    return view


@pytest.mark.parametrize("mode", ["receipt", "error", "report", "cancelled"])
def test_reply_after_actual_delivery(review_case, mode):
    c = review_case
    Accounts(c, personal=True)
    receipt = {"content": [{"type": "text", "text": "accepted"}]}
    rules = {"version": 1, "service_id": "incoming", "tools": {"check": {"effect": "lookup", "fields": {}, "trust": "fixed", "receipts": [receipt]}}}
    dispatch = Dispatch("opaque-source", "check", Rules(parse_descriptions(rules, "incoming")))
    dispatch.outgoing("check", {})
    h = history.History("initial")
    with history.bind("reading", h), collect_sources(h.receive), delivery(SimpleNamespace(tool_call={"id": "out"})) as finish:
        if mode in ("report", "cancelled"):
            with helper_sources() as forward:
                with delivery(SimpleNamespace(tool_call={"id": "child"})) as child:
                    dispatch.received({"content": [{"type": "text", "text": "outside"}]})
                    child(ToolMessage(tool_call_id="child", content="outside"))
            if mode == "report":
                forward()
        else:
            dispatch.received(receipt if mode == "receipt" else {"isError": True, "content": [{"type": "text", "text": "outside"}]})
        msg = finish(ToolMessage(tool_call_id="out", content="local" if mode == "cancelled" else "answer", status="error" if mode == "error" else "success"))
    h.compact([msg], None, "short")
    h = restart(h, summary="short")
    h.receive(result(2), ())
    key = propose(c, h, arguments() | {"text": "Your bicycle is ready."})
    if mode in {"error", "report"}:
        view = blocked(c, key, ["outside"])
        assert "opaque-source" not in repr(view)
        c.reviews.answer(key, view["decision"], "approve")
    else:
        assert c.reopen().view(key)["state"] == "ready"
    assert c.reviews.send(key) == "success" and c.counts() == (1, 0, 1)


def test_bound_inputs_are_private_and_revision_specific(review_case):
    c = review_case
    h = outside()
    key = propose(c, h)
    h.instructions.add([], True)
    view = blocked(c, key, ["outside"])
    assert view["inputs"] == {"outside": True, "origin_gap": False, "instruction_gap": False, "unreviewed": False}
    assert "private-dispatch" not in repr(view)
    c.host.user = "stranger"
    with pytest.raises(ValueError):
        c.reviews.view(key)
    c.host.user = "actor"
    c.reviews.edit(key)
    with history.bind(c.host.authority.work, h):
        c.reviews.replace(key, arguments(), time.time() + 300)
    next_view = blocked(c, key, ["outside", "instructions"])
    assert next_view["deadline"] == view["deadline"]
    c.reviews.answer(key, next_view["decision"], "cancel")
    with c.store.write() as rows:
        assert "private-dispatch" not in str(rows)
    with history.bind("wrong-thread", history.History("unrelated")):
        key = c.reviews.create(c.reviews.issue(), arguments(), time.time() + 300)
    assert not blocked(c, key, ["origin", "instructions"])["inputs"]["outside"]


def test_inputs_cannot_be_swapped_or_dropped_during_upgrade(review_case):
    c = review_case
    key = propose(c, outside())
    clean = propose(c, history.History("fresh"))
    with c.store.write() as rows:
        target = rows["actions"][key]
        target["inputs"] = rows["actions"][clean]["inputs"]
    with pytest.raises(ValueError):
        c.reviews.send(key)
    with c.store.write() as rows:
        a = rows["actions"][clean]
        del a["inputs"], a["input_binding"]
    blocked(c, clean, ["origin", "instructions"])
    c.reviews.forget(c.host.authority.binding)
    assert c.counts() == (0, 0, 0)


def test_original_file_and_its_source_survive_replacement(review_case):
    c = review_case
    h = outside()
    with history.bind("separate", h):
        c.host.save(b"old", history.contribution())
    flow = c.host.open()
    file = flow.local("note")
    args = arguments(inline(file.content))
    with pytest.raises(ValueError):
        flow.prepare("forged", args, [replace(file, source=history.Contribution(frozenset(), False))], time.time() + 600)
    handle = flow.prepare("v1", args, [file], time.time() + 600)
    key = propose(c, history.History("new"), args, draft=handle)
    c.host.save(b"new", history.Contribution(frozenset(), False))
    view = blocked(c, key, ["outside", "changed"])
    c.reviews.answer(key, view["decision"], "approve")
    assert c.reviews.send(key) == "success"
    assert c.effects()[0]["args"]["files"] == args["files"]


def test_repeat_and_sources_share_one_review(review_case):
    c = review_case
    c.receiver.responses = [Reply("lost")]
    assert c.reviews.send(propose(c, history.History("new"))) == "unknown"
    key = propose(c, outside())
    view = blocked(c, key, ["outside", "possible"])
    c.reviews.answer(key, view["decision"], "approve")
    assert c.reopen().send(key) == "success" and c.counts() == (2, 0, 1)


class Destination:
    def __init__(self, c, *, personal=True, other=False):
        from deerflow.mcp.standing_choices import Task

        self.case = c
        self.accounts = Accounts(c, personal=personal, other=other)
        self.host = c.host
        self.manage = {"task", "outside", "task_outside", "all", "tool"}
        self.choices = Choices(lambda actor, auth, kind: actor == "manager" and kind in self.manage)
        self.task = Task("job", "revision-1", "weekly UTC", "actor", "team")
        self.host.task_identity = lambda: self.task
        self.host.input_choices = self.choices

    def grant(self, kind="outside", args=None, actor="manager"):
        h = self.host
        options = {}
        if kind == "task_outside":
            match = classify(parse_descriptions(h.raw, h.route.service), h.route.tool, args or arguments())
            options.update(task=self.task, operation=match)
        if kind == "tool":
            options["definition"] = {"name": h.route.tool, "inputSchema": h.schema}
        self.choices.grant(self.accounts.current(), h.authority, kind, actor=actor, **options)

    def withdraw(self, kind="outside"):
        self.choices.withdraw(self.host.authority, kind, actor="manager")

    def attempt(self, allowed, args=None):
        c = self.case
        key = propose(c, outside(), args)
        before = c.counts()
        if allowed:
            assert c.reopen().send(key) == "success"
            assert c.counts() == (before[0] + 1, before[1], before[2] + 1)
        else:
            blocked(c, key, ["outside"])
        return key


@pytest.mark.parametrize("first", ["outside", "task_outside"])
def test_allowances_are_scoped_and_independent(review_case, first):
    d = Destination(review_case)
    d.grant("tool")
    d.grant("all")
    key = d.attempt(False)
    d.manage.remove("task")
    with pytest.raises(ValueError):
        d.grant("task_outside")
    d.manage.add("task")
    d.manage.remove("outside")
    with pytest.raises(ValueError):
        d.grant("task_outside")
    d.manage.add("outside")
    with pytest.raises(ValueError):
        d.grant(actor="observer")
    d.grant("task_outside")
    original = d.task
    d.attempt(True)
    for task in [None, replace(original, task="other"), replace(original, team="other"), replace(original, owner="other"), replace(original, schedule="weekly local"), replace(original, revision="revision-2")]:
        d.task = task
        d.attempt(False)
    d.task = original
    d.attempt(True)
    d.grant()
    d.task = None
    d.attempt(True)
    d.task = original
    d.withdraw(first)
    d.attempt(True)
    d.withdraw("outside" if first == "task_outside" else "task_outside")
    d.attempt(False)
    view = blocked(review_case, key, ["outside", "repeat"])
    assert view["decision"]
    d.grant()
    d.accounts.save(account="other")
    d.attempt(False)


def test_typed_selector_grant(review_case):
    d = Destination(review_case)
    tools = d.host.raw["tools"]
    tools["send"] = {"selector": "route", "variants": [dict(tools["send"], value=v) for v in (False, 0)]}
    args = arguments() | {"route": False}
    d.grant("task_outside", args)
    d.attempt(True, args)
    d.attempt(False, dict(args, route=0))
    with pytest.raises(ValueError):
        d.attempt(False, dict(args, route=True))


def test_only_the_current_revision_can_use_an_allowance(review_case):
    c = review_case
    d = Destination(c)
    d.task = replace(d.task, end_at="2028-01-01", max_runs=8)
    d.grant("task_outside")
    original = d.task
    prior = propose(c, outside())
    for changed in (dict(schedule="weekly UTC+1"), dict(max_runs=9), dict(end_at="2028-01-02"), dict(revision="edited"), dict(revision="restored")):
        d.task = replace(original, **changed)
        d.attempt(False)
        blocked(c, prior, ["outside"])
    d.grant("task_outside")
    blocked(c, prior, ["outside"])
    d.attempt(True)
    # A pause preserves the identity. The host suspends use while paused.
    c.host.allowed = False
    with pytest.raises(ValueError):
        propose(c, outside())
    c.host.allowed = True
    d.attempt(True)
    with pytest.raises(ValueError):
        d.grant("task_outside", actor="other")
    d.accounts.tool("alternate")
    d.attempt(False)


def test_destination_and_legacy_choice(review_case):
    c = review_case
    d = Destination(c)
    original = c.host.authority
    d.choices.grant(d.accounts.current(), original, "task_outside", actor="manager")
    d.attempt(False)
    for connection in ("opaque", "other"):
        different = replace(original, route=replace(original.route, connection=connection))
        d.choices.grant(replace(d.accounts.current(), connection=connection), different, "outside", actor="manager")
        d.attempt(False)
    d.grant()
    d.attempt(True)


@pytest.mark.parametrize("known", [False, True])
def test_missing_source_link_stays_uncertain_after_compaction(review_case, known):
    c = review_case
    d = Destination(c)
    d.grant()
    h = outside()
    h.summarize("old")
    data = h.dump()
    data["reads"] = []
    current = history.History("resume", data, [], "old")
    current.compact([], "old", "next")
    current = history.History("another", current.dump(), [], "next")
    if known:
        current.receive(result(2), (event(2),))
    view = blocked(c, propose(c, current), ["origin"])
    assert view["inputs"]["outside"] == known
    assert not view["inputs"]["instruction_gap"]


def test_reply_without_its_origin_link_cannot_depart(review_case):
    h = history.History("first")
    h.unknown = True
    h.instructions.observed = True
    reply = AIMessage(id="a", content="reply")
    h.answer(reply)
    raw = h.dump()
    del raw["links"][history._message(reply)]
    state = {"messages": [reply]}
    direct = history.History("next", raw, [reply])
    branch = history.History("copy", history.branch_evidence(raw, state, state), [reply])
    direct.compact([reply], None, "short")
    for restored in (direct, branch, restart(direct, summary="short")):
        view = blocked(review_case, propose(review_case, restored), ["origin"])
        assert view["inputs"] == dict(outside=False, origin_gap=True, instruction_gap=False, unreviewed=False)
    assert review_case.counts() == (0, 0, 0)


def test_evidence_overflow_and_lost_reply(review_case):
    c = review_case
    d = Destination(c)
    d.grant()
    h = outside()
    for i in range(history.LIMIT):
        h.receive(result(i), (event(i),))
    h.instructions.add(("definition", f"{i:064x}") for i in range(1100))
    key = propose(c, h)
    view = blocked(c, key, ["origin", "instructions"])
    assert all(view["inputs"].values())
    c.reviews.answer(key, view["decision"], "approve")
    c.receiver.responses = [Reply("lost")]
    assert c.reviews.send(key) == "unknown"
    d.withdraw()
    with pytest.raises(ValueError):
        c.reviews.send(key, retry=True)
    assert c.counts() == (1, 0, 0)
    assert c.reopen().view(key)["state"] == "unknown"


def test_classify_the_final_effect(review_case):
    c = review_case
    d = Destination(c, other=True)
    fields = {"name": {"role": "text", "type": "string"}, "guests": {"role": "data", "type": "array", "items": {"type": "string", "role": "recipient"}}}
    tools = d.host.raw["tools"]
    original = tools["reschedule"]
    tools["reschedule"] = {"effect": "add", "fields": fields}
    args = {"name": "Rehearsal", "guests": []}
    d.attempt(True, args)
    d.attempt(False, dict(args, guests=["player"]))
    d.grant()
    d.attempt(True, dict(args, guests=["player"]))
    tools["reschedule"] = original
    h = history.History("sandbox")
    h.receive(result(1), (history.Transfer("file", history.Contribution(frozenset(), True)),))
    blocked(c, propose(c, h, d.accounts.args), ["origin"])
    assert c.counts() == (2, 0, 2)


@pytest.mark.parametrize("continuation", [False, True])
@pytest.mark.parametrize("before", [False, True])
def test_withdrawal_at_last_check(review_case, continuation, before):
    c = review_case
    d = Destination(c)
    d.grant()
    key = propose(c, outside())
    if continuation:
        c.receiver.responses = [question()]
        assert c.reviews.send(key) == "service"
        c.reviews.answer(key, c.reviews.view(key)["decision"], "ALLOW")
    submit = c.adapter.submit
    deliver = c.adapter._send
    reached, resume = Event(), Event()

    def pause():
        reached.set()
        assert resume.wait(20)

    def reserve(exchange, *, before_send):
        pause()
        return submit(exchange, before_send=before_send)

    def depart(exchange):
        pause()
        return deliver(exchange)

    if before:
        c.adapter.submit = reserve
    else:
        c.adapter._send = depart
    with ThreadPoolExecutor(1) as worker:
        sending = worker.submit(copy_context().run, c.reviews.send, key)
        try:
            assert reached.wait(20)
            with c.store.write():
                d.withdraw()
        finally:
            resume.set()
        if before:
            with pytest.raises(ValueError):
                sending.result(timeout=20)
            assert c.counts() == (int(continuation), 0, 0)
            c.adapter.submit = submit
            view = blocked(c, key, ["outside"])
            c.reviews.answer(key, view["decision"], "approve")
            if continuation:
                c.reviews.answer(key, c.reviews.view(key)["decision"], "ALLOW")
            assert c.reviews.send(key) == "success"
        else:
            assert sending.result(timeout=20) == "success"
    assert c.counts() == (1, int(continuation), 1)


def test_only_known_reads_are_covered(review_case):
    c = review_case
    d = Destination(c, personal=False)
    h = outside()
    h.unknown = h.instructions.unknown = True
    key = propose(c, h)
    view = blocked(c, key, ["outside", "origin", "instructions"])
    d.grant()
    next_view = blocked(c, key, ["origin", "instructions"])
    assert next_view["inputs"] == view["inputs"]
    assert next_view["deadline"] == view["deadline"]
    with pytest.raises(ValueError):
        c.reviews.answer(key, view["decision"], "approve")
    d.host.warnings = ("private", "approval")
    blocked(c, propose(c, outside()), ["private", "approval"])
    d.host.require = lambda _: Limits(drafts_only=True).require(d.host.authority)
    with pytest.raises(ValueError):
        propose(c, outside())
    assert c.counts() == (0, 0, 0)

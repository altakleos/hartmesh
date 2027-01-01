"""Controlled decisions at the review boundary, with separate receipts for every effect."""

import time
from dataclasses import replace

import pytest
from support.account_cases import Accounts
from support.action_receiver import review_case as review_case
from test_action_review import _draft
from test_action_store import action_engine as action_engine
from test_draft_files import Host

from deerflow.mcp.account_continuity import Current
from deerflow.mcp.action_questions import Reply
from deerflow.mcp.standing_choices import Choices, Limits
from deerflow.runtime.result_history import Contribution, Read

_INTERNAL = Contribution(frozenset(), False)
_EXTERNAL = Contribution(frozenset({Read("earlier", "read", "other", "inspect")}), False)


def test_missing_proof_cannot_authorize_an_action():
    choices = Choices(lambda *_: True)
    authority = Host.authority
    with pytest.raises(ValueError):
        choices.grant(None, authority, "connection", actor="owner")
    definition = {"name": authority.route.tool, "inputSchema": Host.schema}
    limits = Limits(ordinary=frozenset({"send"}))
    assert choices.reasons(None, authority, limits=limits, source=_EXTERNAL, definition=definition) == ("approval", "outside")
    with pytest.raises(ValueError):
        choices.reasons(None, authority, limits=replace(limits, drafts_only=True), source=_INTERNAL, definition=definition)


def test_incomplete_period_never_supports_a_grant():
    auth = replace(Host.authority, credential_sign_in="session")
    proof = Current(auth.route.connection, "", "session", auth.route.account, auth.route.service)
    with pytest.raises(ValueError):
        Choices(lambda *_: True).grant(proof, auth, "all", actor=auth.owner)


class Trial:
    source = _INTERNAL
    limits = Limits(ordinary=frozenset({"send"}))

    def __init__(self, case, **options):
        self.accounts = Accounts(case, **options)
        self.case = case
        self.host = case.host
        self.host.admins.add("manager")
        self.managed = {self.host.authority.work}
        self.choices = Choices(self.manage)
        self.host.require = lambda current: self.limits.require(self.host.authority)
        self.host.reasons = self.reasons

    def manage(self, person, auth, kind):
        manager = self.host.admin(person) if self.host.company else person == auth.owner
        return manager and auth == self.host.authority and auth.work in self.managed

    def definition(self):
        return {"name": self.host.route.tool, "inputSchema": self.host.schema}

    def reasons(self):
        return self.choices.reasons(self.accounts.current(), self.host.authority, limits=self.limits, source=self.source, definition=self.definition())

    def grant(self, kind, person="manager"):
        self.choices.grant(self.accounts.current(), self.host.authority, kind, actor=person, definition=self.definition())

    def withdraw(self, kind):
        self.choices.withdraw(self.host.authority, kind, actor="manager")

    def attempt(self, *reasons, attach=False):
        before = self.case.counts()
        if attach:
            args, draft = _draft(self.case, time.time() + 600)
            key = self.case.create(args, draft=draft)
        else:
            key = self.case.create()
        view = self.case.reviews.view(key)
        assert view["reasons"] == list(reasons)
        if reasons:
            assert view["state"] == "review"
            with pytest.raises(ValueError):
                self.case.reviews.send(key)
            assert self.case.counts() == before
        else:
            assert self.case.reviews.send(key) == "success"
            assert self.case.counts() == (before[0] + 1, before[1], before[2] + 1)

    def blocked(self):
        before = self.case.counts()
        with pytest.raises(ValueError):
            self.case.create()
        assert self.case.counts() == before


@pytest.mark.parametrize("change", [{"account": "b"}, {"org": "two"}, {"known": False}])
@pytest.mark.parametrize("method", ["sign-in", "key"])
def test_no_return_after_interruption(review_case, method, change):
    t = Trial(review_case, method=method)
    t.grant("connection")
    t.attempt(attach=True)
    assert t.case.effects()[0]["args"]["files"]
    t.accounts.save(actor="replacement")
    t.attempt()
    before = t.accounts.current()
    t.accounts.save(actor="replacement", **change)
    if change.get("known") is False:
        assert t.accounts.current() is None
        t.blocked()
        with pytest.raises(ValueError):
            t.grant("connection")
    else:
        assert t.accounts.current().account != before.account
        t.attempt("approval", attach=True)
    t.accounts.save(actor="replacement")
    t.case.engine.dispose()
    t.accounts.reopen()
    after = t.accounts.current()
    assert after.connection == before.connection and after.account == before.account
    assert after.period != before.period
    t.attempt("approval")
    assert t.case.counts() == (2, 0, 2)
    t.grant("connection")
    t.attempt()
    assert t.case.counts() == (3, 0, 3)


def test_only_the_current_owner_can_grant_for_a_personal_connection(review_case):
    t = Trial(review_case, personal=True)
    earlier = t.host.authority
    with pytest.raises(ValueError):
        t.grant("connection")
    t.grant("connection", t.host.person())
    t.accounts.save(label="Revised")
    t.attempt()
    assert earlier.sign_in == t.host.authority.sign_in
    assert earlier.credential_sign_in != t.host.authority.credential_sign_in
    t.host.authority = earlier
    with pytest.raises(ValueError):
        t.grant("all", t.host.person())
    t.blocked()


def test_management_and_use_are_independent(review_case):
    t = Trial(review_case)
    t.grant("task")
    t.accounts.save(org="two")
    t.attempt("approval")
    with pytest.raises(ValueError):
        t.grant("task", t.host.person())
    t.managed.clear()
    with pytest.raises(ValueError):
        t.grant("task")
    t.managed.add(t.host.authority.work)
    t.grant("task")
    t.attempt()
    original = t.host.authority
    t.host.authority = replace(original, work="other")
    t.attempt("approval")
    t.host.authority = original
    key = t.case.create()
    submit = t.case.adapter.submit

    def withdraw_then_submit(exchange, *, before_send):
        t.withdraw("task")
        return submit(exchange, before_send=before_send)

    t.case.adapter.submit = withdraw_then_submit
    with pytest.raises(ValueError):
        t.case.reviews.send(key)
    assert t.case.reviews.view(key)["state"] == "review"
    t.attempt("approval")
    assert t.case.counts() == (1, 0, 1)


@pytest.mark.parametrize("kind", ["connection", "task", "tool", "all"])
def test_scope_checks_each_action(review_case, kind):
    t = Trial(review_case)
    if kind == "tool":
        t.limits = Limits(ordinary=frozenset({"forward"}))
    t.grant(kind)
    t.accounts.save()
    t.attempt()
    original = t.host.authority
    t.host.authority = replace(original, work="other")
    if kind == "task":
        t.attempt("approval")
    else:
        t.attempt()
    t.host.authority = replace(original, owner="another")
    assert t.reasons() == ("approval",)
    t.host.authority = original
    t.accounts.tool("forward")
    if kind == "all":
        t.attempt()
    else:
        t.attempt("approval")
    t.accounts.tool("send")
    t.accounts.save("b")
    t.attempt("approval")
    t.grant(kind)
    t.attempt()
    t.withdraw(kind)
    t.attempt("approval")


@pytest.mark.parametrize("kind", ["outside", "task_outside"])
def test_outside_is_an_additional_choice(review_case, kind):
    t = Trial(review_case)
    t.source = _EXTERNAL
    t.grant(kind)
    t.attempt("approval")
    t.grant("all")
    t.accounts.save()
    t.attempt()
    original = t.host.authority
    t.host.authority = replace(original, work="other")
    if kind == "task_outside":
        t.attempt("outside")
    else:
        t.attempt()
    t.host.authority = original
    t.source = _EXTERNAL._replace(unknown=True)
    t.attempt("origin")
    t.source = _EXTERNAL
    t.accounts.save("b")
    t.attempt("approval", "outside")
    t.grant("all")
    t.attempt("outside")
    t.grant(kind)
    t.attempt()
    t.withdraw(kind)
    t.attempt("outside")


@pytest.mark.parametrize("restriction", [{"excluded": frozenset({"send"})}, {"drafts_only": True}, {"always_ask": True}])
def test_limits_survive_replacement(review_case, restriction):
    t = Trial(review_case)
    t.grant("all")
    t.limits = replace(t.limits, **restriction)
    check = (lambda: t.attempt("approval")) if t.limits.always_ask else t.blocked
    for account in ("a", "b"):
        t.accounts.save(account)
        check()
        t.grant("all")
        check()
    assert t.case.counts() == (0, 0, 0)
    if t.limits.excluded:
        t.accounts.tool("forward")
        t.attempt()


def test_definition_and_attempt_evidence_are_separate(review_case):
    t = Trial(review_case)
    t.grant("tool")
    t.attempt()
    t.host.schema = dict(t.host.schema, description="Revised")
    t.attempt("approval")
    t.grant("tool")
    key = t.case.create()
    t.host.schema = dict(t.host.schema, description="Changed again")
    with pytest.raises(ValueError):
        t.case.reviews.send(key)
    t.grant("all")
    t.case.receiver.responses.append(Reply("lost"))
    assert t.case.reviews.send(t.case.create()) == "unknown"
    t.accounts.save("b")
    t.grant("all")
    t.attempt("possible")
    assert t.case.counts() == (2, 0, 1)

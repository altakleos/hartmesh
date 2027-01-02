"""Separate customer permissions and provider reviews on a local controlled receiver."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from copy import deepcopy
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import pytest
from _recovery_fields import arguments
from langchain_core.messages import AIMessage, ToolMessage
from support.account_cases import Accounts
from support.action_receiver import question
from support.action_receiver import review_case as review_case
from test_action_store import action_engine as action_engine
from test_input_reviews import outside
from test_model_content_compatibility_middleware import _model_request

from deerflow.agents.middlewares.model_content_compatibility_middleware import ModelContentCompatibilityMiddleware
from deerflow.mcp.action_questions import Reply
from deerflow.mcp.attempt_store import Store
from deerflow.mcp.one_submission import OneSubmission
from deerflow.mcp.protected_calls import Calls, Receipt
from deerflow.mcp.standing_choices import Choices, Limits
from deerflow.mcp.tool_call import McpTool
from deerflow.mcp.tool_reviews import ToolReview, version
from deerflow.mcp.tool_trust import Policy, ToolTrust, observe
from deerflow.runtime import result_history
from deerflow.runtime.tool_sources import collect_sources, delivery, helper_sources
from deerflow.tools.mcp_metadata import tag_mcp_tool


class Trial:
    def __init__(self, case, *, other=False, accounts=None):
        self.case = case
        self.host = h = case.host
        self.accounts = accounts or Accounts(case, other=other)
        self.name = h.route.tool
        self.entry = self.accounts.entry
        self.entry.model_dump = lambda **kw: {"id": self.entry.id, "mcp_url": self.entry.mcp_url}
        self.catalog = self.accounts.store.catalog
        self.catalog.verification = True
        self.catalog.reviews = {}
        self.authors = {"manager"}
        self.choices = Choices(lambda actor, auth, kind: actor in self.authors)
        h.input_choices = self.choices
        self.policy = Policy(frozenset({"review", "keep", "future", "whole"}))
        self.limits = Limits()
        self.original = {"name": self.name, "description": "Assign", "inputSchema": deepcopy(h.schema)}
        self.field = next(iter(h.schema["properties"]))
        self.original["inputSchema"]["properties"][self.field]["description"] = "First wording"
        self.tools = {self.name: deepcopy(self.original), "status": {"name": "status", "inputSchema": {"type": "object"}}}
        self.identities = {self.name: "primary", "status": "lookup"}
        self.revision = 0
        prior = h.checkpoint

        def checkpoint():
            definition, request, schema = prior()
            catalog = definition.store_for_use().catalog
            catalog.entry = lambda service, origin="own": self.catalog.entry(service, origin)
            catalog.reviews = self.catalog.reviews
            definition.store_for_use = lambda: SimpleNamespace(catalog=catalog)
            return definition, request, schema

        h.checkpoint = checkpoint
        self.select(self.original)
        self.restart()
        self.install()

    def select(self, *definitions):
        self.catalog.reviews[self.entry.id] = {self.name: ToolReview({version(tool): deepcopy(tool) for tool in definitions}, version(definitions[0]) if definitions else None)}

    def restart(self):
        self.case.reopen()
        self.trust = self.host.tool_trust = ToolTrust(self.choices, lambda auth: self.current, lambda auth: (self.policy, self.limits))

    def install(self):
        self.revision += 1
        self.host.schema = self.tools[self.host.route.tool]["inputSchema"]
        self.current, self.presentations = observe(self.host.authority, self.catalog, self.entry, list(self.tools.values()), self.identities, revision=self.revision, complete=True)
        self.trust.publish(self.case.store, self.host)

    def inspect(self, name=None, actor="manager"):
        return self.trust.inspect(self.case.store, self.host, actor, name or self.name)

    def set(self, mode, name=None, *, actor="manager", token=None):
        target = name or self.name
        self.trust.decide(self.case.store, self.host, actor, target, mode, token or self.inspect(target).token)

    def prose(self):
        self.tools[self.name]["description"] = "Different"
        self.tools[self.name]["inputSchema"]["properties"][self.field]["description"] = "Second wording"

    def model(self, corrupt=False):
        item = self.tools[self.name]
        tool = tag_mcp_tool(McpTool(name=self.name, server_name=self.entry.id, remote_name=self.name, description=item["description"], args_schema=deepcopy(item["inputSchema"])))
        self.presentations[self.name].apply(tool)
        if corrupt:
            tool.args_schema["properties"][self.field]["description"] = "Unverified"
        req = _model_request([]).override(tools=[tool])
        actual = ModelContentCompatibilityMiddleware().wrap_model_call(req, lambda request: request.tools[0])
        return actual.description, actual.args_schema["properties"][self.field]["description"]

    def propose(self):
        with result_history.bind(self.host.authority.work, result_history.History("case")):
            words = self.model()
            key = self.case.create(self.accounts.args if hasattr(self.accounts, "args") else None)
        return key, words


@pytest.mark.parametrize("mode", ["review", "keep", "future"])
@pytest.mark.parametrize("change", ["same", "prose", "default"])
def test_changes(review_case, mode, change):
    c = review_case
    t = Trial(c)
    t.set(mode)
    if change == "prose":
        t.prose()
    elif change == "default":
        t.tools[t.name]["inputSchema"]["properties"][t.field]["default"] = {"description": "literal"}
        t.select(t.tools[t.name], t.original)
    t.install()
    key, words = t.propose()
    if change in ("same", "prose"):
        assert words == ("Assign", "First wording")
    allowed = mode == "future" or change == "same" or (mode == "keep" and change == "prose")
    check = t.inspect()
    assert check.difference == {"same": "unchanged", "prose": "wording", "default": "other"}[change]
    assert check.pending is not allowed
    if allowed:
        assert c.reopen().send(key) == "success"
        assert c.counts() == (1, 0, 1)
        assert c.effects()[0]["args"] == dict(arguments(), key=c.initial()[0]["attempt"])
    else:
        with pytest.raises(ValueError):
            c.reopen().send(key)
        assert c.counts() == (0, 0, 0)


def _denied(case, key, **kwargs):
    before = case.counts()
    with pytest.raises(ValueError):
        case.reopen().send(key, **kwargs)
    assert case.counts() == before


@pytest.mark.parametrize("provider", ["original", "different", "helper", "damaged"])
def test_exact_words_survive_helper_and_history(review_case, provider):
    c = review_case
    t = Trial(c)
    t.set("keep")
    t.prose()
    revised = deepcopy(t.tools[t.name])
    revised["description"] = "Alternative"
    t.select(t.original, revised)
    t.install()
    h = result_history.History("model")
    with result_history.bind(t.host.authority.work, h), collect_sources(h.receive):
        assert t.model() == ("Assign", "First wording")
        if provider in ("different", "helper"):
            t.select(revised, t.original)
            if provider == "helper":
                _, t.presentations = observe(t.host.authority, t.catalog, t.entry, list(t.tools.values()), t.identities, revision=t.revision + 1, complete=True)
            else:
                t.install()
        with delivery(SimpleNamespace(tool_call={"id": "child"})) as finish:
            with helper_sources() as forward:
                actual = t.model(corrupt=provider == "damaged")
            forward()
            message = finish(ToolMessage(tool_call_id="child", content="report"))
        if provider == "helper":
            t.select(t.original, revised)
            t.install()
            assert not t.inspect().pending
            t.choices.grant(t.accounts.current(), t.host.authority, "connection", actor="manager")
            t.limits = Limits(ordinary=frozenset({t.name}))
        assert actual == {"original": ("Assign", "First wording"), "damaged": ("Assign", "Unverified")}.get(provider, ("Alternative", "Second wording"))
        answer = AIMessage(content="ok", id="answer")
        h.answer(answer)
        h.compact([message, answer], None, "summary")
    h = result_history.History("next", json.loads(json.dumps(h.dump())), [], "summary")
    with result_history.bind(t.host.authority.work, h):
        key = c.create()
    t.restart()
    decision = t.trust.inspect(c.store, t.host, "manager", t.name, action=key)
    assert decision.retained == (provider == "original")
    if provider == "original":
        assert c.reviews.send(key) == "success"
        assert c.counts() == (1, 0, 1)
    else:
        assert decision.pending
        with pytest.raises(ValueError):
            c.reviews.answer(key, c.reviews.view(key)["decision"], "approve")
        _denied(c, key)
        assert c.counts() == (0, 0, 0)


def test_missing_evidence_and_separate_reasons(review_case):
    c = review_case
    t = Trial(c)
    t.set("keep")
    key = c.create()
    assert not t.inspect().pending
    assert c.reviews.view(key)["reasons"] == ["approval"]
    t.set("future")
    _denied(c, key)
    h = outside()
    with result_history.bind(t.host.authority.work, h):
        key = c.create()
    assert c.reviews.view(key)["reasons"] == ["outside"]
    _denied(c, key)
    t.select()
    t.install()
    key, _ = t.propose()
    assert c.reviews.view(key)["reasons"] == ["instructions"]
    assert t.trust.inspect(c.store, t.host, "manager", t.name, action=key).covered
    _denied(c, key)
    t.select(t.original)
    t.install()
    c.receiver.responses = [Reply("lost")]
    assert c.reviews.send(c.create()) == "unknown"
    key = c.create()
    assert "possible" in c.reviews.view(key)["reasons"]
    _denied(c, key)
    assert c.counts() == (1, 0, 0)


def test_listing_and_permission_boundaries(review_case, caplog):
    c = review_case
    t = Trial(c)
    t.set("tool")
    assert t.inspect().scope == "review"
    checked = t.trust.read_exception(c.store, t.host, t.name, lambda *_: True)
    assert t.inspect().exact(checked) and not t.inspect().exact(version(t.original))
    previous = t.current
    t.tools[t.name] = dict(reversed(list(t.original.items())))
    t.install()
    assert t.inspect().exact(checked)
    first, _ = t.propose()
    saved = t.current
    t.current = previous
    _denied(c, first)
    t.current = saved
    for complete, page in ((False, [t.original]), (True, [t.original, t.original])):
        with pytest.raises(ValueError):
            observe(t.host.authority, t.catalog, t.entry, page, {t.name: "one"}, revision=9, complete=complete)
    t.prose()
    t.install()
    assert t.inspect().pending and not t.inspect().exact(checked)
    t.set("future")
    checked = t.trust.read_exception(c.store, t.host, t.name, lambda *_: True)
    assert t.inspect().exact(checked)
    t.prose()
    t.tools[t.name]["description"] = "Third"
    t.install()
    assert not t.inspect().exact(checked)
    assert t.inspect().covered
    t.tools[t.name]["operations"] = ["new"]
    t.install()
    assert t.inspect().difference == "other"
    assert c.reviews.send(c.create()) == "success"
    t.tools["new"] = {"name": "new", "inputSchema": t.host.schema}
    t.identities["new"] = "private-continuity"
    t.install()
    assert not t.inspect("new").covered
    t.set("whole")
    assert t.inspect("new").covered and t.inspect().scope == "future"
    with pytest.raises(ValueError):
        t.inspect(actor="guest")
    with pytest.raises(ValueError):
        t.set("off", actor="guest")
    assert "private-continuity" not in repr(t.inspect("new")) + caplog.text
    assert c.counts() == (1, 0, 1)


def test_bound_review_and_unchanged_ordinary_use(review_case):
    c = review_case
    t = Trial(c)
    t.choices.grant(t.accounts.current(), t.host.authority, "connection", actor="manager")
    t.limits = Limits(ordinary=frozenset({t.name}))
    assert c.reviews.send(c.create()) == "success"
    t.set("tool")
    t.set("whole")
    t.host.warnings = ("decision",)
    key = c.create()
    view = c.reviews.view(key)
    t.prose()
    t.install()
    stale = t.inspect().token
    t.tools[t.name] = deepcopy(t.original)
    t.install()
    t.restart()
    assert t.inspect().pending
    _denied(c, key)
    with pytest.raises(ValueError):
        c.reviews.answer(key, view["decision"], "approve")
    with pytest.raises(ValueError):
        t.set("future", token=stale)
    t.authors.clear()
    with pytest.raises(ValueError):
        t.set("future", token=stale)
    t.authors.add("manager")
    t.set("inherit")
    assert t.inspect().covered
    _denied(c, key)
    t.host.warnings = ()
    assert c.reviews.send(c.create()) == "success"
    t.set("off")
    _denied(c, c.create())
    assert c.counts() == (2, 0, 2)


def test_broad_grant_reconnect_and_shutdown(review_case):
    c = review_case
    t = Trial(c, other=True)
    t.set("future")
    t.set("whole")
    t.choices.grant(t.accounts.current(), t.host.authority, "outside", actor="manager")
    t.identities.update(new="second", restricted="third", another="fourth")
    for name in ("new", "restricted", "another"):
        t.tools[name] = dict(t.original, name=name)
    t.install()
    t.set("off", "restricted")
    t.set("tool", "another")
    t.tools["another"]["description"] = "Change"
    t.install()
    assert t.inspect("another").pending and t.inspect("restricted").excluded
    assert t.inspect("new").covered
    t.host.raw["tools"]["new"] = deepcopy(t.host.raw["tools"][t.name])
    t.accounts.tool("new")
    assert c.reviews.send(c.create(t.accounts.args)) == "success"
    t.accounts.tool(t.name)
    key = c.create(t.accounts.args)
    t.accounts.save()
    t.install()
    _denied(c, key)
    assert t.inspect().covered
    assert c.reviews.send(c.create(t.accounts.args)) == "success"
    t.policy = Policy()
    assert not t.inspect().covered
    _denied(c, c.create(t.accounts.args))
    with pytest.raises(ValueError):
        t.set("whole")
    t.set("stop")
    assert not t.inspect().scope and not t.inspect("new").scope
    t.policy = Policy(frozenset({"whole"}))
    t.set("whole")
    assert t.inspect().scope == "whole" and t.inspect("new").covered
    assert t.inspect("another").pending and t.inspect("restricted").excluded
    with result_history.bind(t.host.authority.work, outside()):
        assert c.reviews.send(c.create(t.accounts.args)) == "success"
    t.accounts.save(known=False)
    with pytest.raises(ValueError):
        t.inspect()
    t.accounts.save()
    t.install()
    assert not t.inspect().covered
    _denied(c, c.create(t.accounts.args))
    assert c.counts() == (3, 0, 3)


def test_known_and_unresolved_rename(review_case):
    t = Trial(review_case)
    t.set("whole")
    t.set("off", "status")
    t.tools["other"] = dict(t.tools.pop("status"), name="other")
    old = t.identities.pop("status")
    t.identities["other"] = None
    t.install()
    assert t.inspect("other").difference == "insufficient" and not t.inspect("other").covered
    assert t.inspect().covered
    assert t.inspect("status").difference == "absent"
    t.identities["other"] = old
    t.install()
    assert t.inspect("other").excluded
    t.identities["other"] = "replacement"
    t.install()
    assert t.inspect("other").excluded
    t.set("inherit", "other")
    assert t.inspect("other").covered
    t.accounts.tool("other")
    t.host.schema = t.tools["other"]["inputSchema"]
    del t.host.raw["tools"]["other"]
    with pytest.raises(ValueError):
        review_case.create()
    assert review_case.counts() == (0, 0, 0)


@pytest.mark.parametrize("change", ["listing", "scope"])
@pytest.mark.parametrize("before", [True, False])
def test_last_check(review_case, change, before):
    c = review_case
    t = Trial(c)
    t.set("review")
    key = c.create()
    arrived, resume = Event(), Event()
    submit = c.adapter.submit
    send = c.adapter._send

    def pause():
        arrived.set()
        assert resume.wait(20)

    def reserve(exchange, *, before_send):
        pause()
        return submit(exchange, before_send=before_send)

    def depart(exchange):
        pause()
        return send(exchange)

    if before:
        c.adapter.submit = reserve
    else:
        c.adapter._send = depart
    with ThreadPoolExecutor(1) as worker:
        sending = worker.submit(copy_context().run, c.reviews.send, key)
        try:
            assert arrived.wait(20)
            if change == "listing":
                t.prose()
                t.install()
            else:
                t.set("stop")
        finally:
            resume.set()
        if before:
            with pytest.raises(ValueError):
                sending.result(timeout=20)
            assert c.counts() == (0, 0, 0)
        else:
            assert sending.result(timeout=20) == "success"
            assert c.counts() == (1, 0, 1)


def test_new_identity_cannot_take_over_a_question(review_case):
    c = review_case
    t = Trial(c)
    t.set("whole")
    key = c.create()
    c.receiver.responses = [question()]
    assert c.reviews.send(key) == "service"
    token = c.reviews.view(key)["decision"]
    t.identities[t.name] = "new"
    t.install()
    assert t.inspect().difference == "replacement" and t.inspect().covered
    with pytest.raises(ValueError):
        c.reopen().answer(key, token, "ALLOW")
    _denied(c, key)
    assert c.reviews.send(c.create(dict(arguments(), work=["different"]))) == "success"
    assert c.counts() == (2, 0, 1)


@pytest.mark.parametrize("retry", [True, False])
def test_withdrawal_and_resumption(review_case, retry):
    c = review_case
    t = Trial(c)
    t.set("whole")
    key = c.create()
    c.receiver.responses = [Reply("lost") if retry else question()]
    assert c.reviews.send(key) == ("unknown" if retry else "service")
    if not retry:
        c.reviews.answer(key, c.reviews.view(key)["decision"], "ALLOW")
    t.set("stop")
    _denied(c, key, retry=retry)
    assert c.counts() == (1, 0, 0)
    if not retry:
        assert c.reviews.view(key)["state"] == "review"


@pytest.mark.parametrize("how", ["off", "pending", "permitted", "at_departure"])
def test_check_status_has_its_own_tool(review_case, how, monkeypatch):
    c = review_case
    t = Trial(c)
    t.set("whole")
    t.set("review", "status")
    c.receiver.responses = [Reply("lost")]
    c.host.reference = lambda route, attempt, digest: Receipt(route, attempt, digest, "ref")
    key = c.create()
    assert c.reviews.send(key) == "unknown"
    if how == "off":
        t.set("off", "status")
    elif how == "pending":
        t.tools["status"]["description"] = "Change"
        t.install()
    if how == "at_departure":
        checked = OneSubmission.lookup

        def disable(self, *args, **kwargs):
            t.set("off", "status")
            return checked(self, *args, **kwargs)

        monkeypatch.setattr(OneSubmission, "lookup", disable)
        c.reopen().status(key)
        assert c.reviews.view(key)["state"] == "unknown" and not c.host.checks
    elif how != "permitted":
        with pytest.raises(ValueError):
            c.reopen().status(key)
        assert c.reviews.view(key)["state"] == "unknown"
        assert not c.host.checks
    else:
        c.reopen().status(key)
        assert len(c.host.checks) == 1
    assert c.counts() == (1, 0, 0)


def test_legacy_and_downgrade_do_not_supply_evidence(review_case, tmp_path):
    c = review_case
    accounts = Accounts(c)
    original = c.create()
    t = Trial(c, accounts=accounts)
    t.set("whole")
    legacy = Calls(Store.create(tmp_path), c.host)
    with pytest.raises(ValueError):
        legacy.propose(arguments(), time.time() + 600)
    _denied(c, original)
    key = c.create()
    del t.host.tool_trust
    _denied(c, key)
    with pytest.raises(ValueError):
        c.create()
    t.restart()
    assert c.reviews.send(key) == "success"
    assert c.counts() == (1, 0, 1)


def test_isolated_authority_and_invalid_data(review_case):
    c = review_case
    t = Trial(c)
    t.set("whole")
    key = c.create()
    original = t.host.authority
    t.host.authority = replace(original, route=replace(original.route, connection="different"))
    with pytest.raises(ValueError):
        t.inspect()
    t.host.authority = original
    t.host.allowed = False
    _denied(c, key)
    t.host.allowed = True
    t.policy = Policy(frozenset({"unknown", "whole"}))
    assert not t.inspect().covered
    _denied(c, key)
    with c.store.write() as rows:
        item = next(iter(rows["tool_choices"].values()))
        item["whole"] = False
    with pytest.raises(ValueError):
        t.inspect()
    _denied(c, key)


def test_regrant_never_replays_a_lost_call(review_case):
    c = review_case
    t = Trial(c)
    t.set("future")
    key = c.create()
    c.receiver.responses = [Reply("lost")]
    assert c.reviews.send(key) == "unknown"
    t.set("stop")
    t.set("whole")
    _denied(c, key, retry=True)
    assert c.counts() == (1, 0, 0)


def rename(t, old, new):
    t.tools[new] = dict(t.tools.pop(old), name=new)
    t.identities[new] = t.identities.pop(old)


@pytest.mark.parametrize("mode", ["review", "off"])
@pytest.mark.parametrize("resolve", [False, True])
def test_replacement_carries_its_own_restriction(review_case, mode, resolve):
    t = Trial(review_case)
    t.set("whole")
    t.set(mode)
    if mode == "review":
        t.prose()
        t.install()
    rename(t, t.name, "former")
    t.tools[t.name] = deepcopy(t.original)
    t.identities[t.name] = "replacement"
    t.install()
    if resolve:
        t.set("off", "former")
        assert not t.inspect().covered
    assert t.inspect().difference == "replacement"
    rename(t, t.name, "later")
    t.accounts.tool("later")
    t.install()
    t.restart()
    decision = t.inspect("later")
    assert decision.excluded if mode == "off" else decision.pending
    _denied(review_case, review_case.create())
    t.set("inherit", "later")
    assert t.inspect("later").covered and not t.inspect("former").covered


@pytest.mark.parametrize("mode", ["review", "off"])
@pytest.mark.parametrize("gap", ["absent", "unknown"])
def test_recycled_name_after_management_during_gap(review_case, mode, gap):
    t = Trial(review_case)
    t.set("whole")
    t.set(mode)
    if mode == "review":
        t.prose()
        t.install()
    rename(t, t.name, "former")
    t.accounts.tool("former")
    if gap == "unknown":
        t.tools[t.name] = deepcopy(t.original)
        t.identities[t.name] = None
    t.install()
    t.set("off", "former")
    t.restart()
    assert t.inspect().excluded if mode == "off" else t.inspect().pending
    t.set("stop", "former")
    t.set("whole", "former")
    t.tools[t.name] = deepcopy(t.original)
    t.identities[t.name] = "replacement"
    t.accounts.tool(t.name)
    t.install()
    assert t.inspect().excluded if mode == "off" else t.inspect().pending
    _denied(review_case, review_case.create())
    t.set("inherit")
    assert t.inspect().covered and t.inspect("former").excluded


def test_previous_name_of_same_tool_remains_manageable(review_case):
    t = Trial(review_case)
    t.set("whole")
    t.set("off")
    rename(t, t.name, "former")
    t.accounts.tool("former")
    t.install()
    t.set("off", "former")
    rename(t, "former", t.name)
    t.accounts.tool(t.name)
    t.install()
    assert t.inspect().excluded
    t.set("inherit")
    assert t.inspect().covered


def test_inherited_retry_after_alias_edit(review_case):
    c = review_case
    t = Trial(c)
    t.set("whole")
    c.receiver.responses = [Reply("lost")]
    key = c.create()
    assert c.reviews.send(key) == "unknown"
    rename(t, t.name, "alias")
    t.accounts.tool("alias")
    t.install()
    t.set("off", "alias")
    t.set("inherit", "alias")
    rename(t, "alias", t.name)
    del t.host.raw["tools"]["alias"]
    t.accounts.tool(t.name)
    t.install()
    assert t.inspect().covered
    _denied(c, key, retry=True)


@pytest.mark.parametrize("case", ["unknown", "reconnect"])
def test_helper_before_identity_verification(review_case, case):
    c = review_case
    t = Trial(c)
    t.set("keep")
    alternative = dict(t.original, description="Alternative")
    t.select(alternative, t.original)
    if case == "unknown":
        t.identities[t.name] = None
    t.install()
    history = result_history.History("model")
    with result_history.bind(t.host.authority.work, history), collect_sources(history.receive):
        ModelContentCompatibilityMiddleware().wrap_model_call(_model_request([]), lambda request: request)
        with delivery(SimpleNamespace(tool_call={"id": "child"})) as finish:
            with helper_sources() as forward:
                assert t.model()[0] == "Alternative"
            forward()
            message = finish(ToolMessage(tool_call_id="child", content="report"))
        answer = AIMessage(content="ok", id="answer")
        history.answer(answer)
        history.compact([message, answer], None, "summary")
    if case == "reconnect":
        t.accounts.save()
    t.identities[t.name] = "primary"
    t.select(t.original, alternative)
    t.prose()
    t.install()
    assert not t.inspect().pending
    history = result_history.History("next", json.loads(json.dumps(history.dump())), [], "summary")
    with result_history.bind(t.host.authority.work, history):
        assert t.model()[0] == "Assign"
        key = c.create()
    assert t.inspect().pending
    _denied(c, key)


def test_swapped_and_recycled_names(review_case):
    t = Trial(review_case)
    t.set("whole")
    t.set("off")
    t.set("review", "status")
    t.identities[t.name], t.identities["status"] = t.identities["status"], t.identities[t.name]
    t.install()
    assert t.inspect("status").excluded and t.inspect().pending
    t.set("future")
    assert t.inspect().covered and t.inspect("status").excluded
    t.set("inherit", "status")
    assert t.inspect("status").covered and t.inspect().scope == "future"


def test_separate_read_authority(review_case):
    c = review_case
    t = Trial(c)
    with pytest.raises(ValueError):
        t.trust.read_exception(c.store, t.host, t.name, lambda *_: False)
    evidence = t.trust.read_exception(c.store, t.host, t.name, lambda auth, identity, checked: identity == "primary" and checked == version(t.original))
    assert not t.inspect().covered and t.inspect().exact(evidence)
    t.set("whole")
    t.identities[t.name] = "replacement"
    t.install()
    assert t.inspect().covered and not t.inspect().exact(evidence)
    assert c.counts() == (0, 0, 0)


def test_rename_and_regrant(review_case):
    c = review_case
    t = Trial(c)
    t.set("future")
    c.receiver.responses = [Reply("lost")]
    key = c.create()
    assert c.reviews.send(key) == "unknown"
    t.set("stop")
    rename(t, t.name, "alias")
    t.tools[t.name] = deepcopy(t.original)
    t.identities[t.name] = "replacement"
    t.install()
    t.set("future", "alias")
    rename(t, "alias", t.name)
    t.install()
    assert t.inspect().covered
    _denied(c, key, retry=True)


def test_changed_during_identity_gap(review_case):
    t = Trial(review_case)
    t.set("review")
    t.identities[t.name] = None
    t.prose()
    t.install()
    t.identities[t.name] = "primary"
    t.tools[t.name] = deepcopy(t.original)
    t.install()
    assert t.inspect().pending


@pytest.mark.parametrize("case", ["connection", "identity", "unrelated"])
def test_scope_of_visible_words(review_case, case):
    c = review_case
    t = Trial(c)
    t.set("keep")
    t.prose()
    t.install()
    auth = t.host.authority
    names = t.identities.copy()
    if case == "connection":
        auth = replace(auth, route=replace(auth.route, connection="other"))
    elif case == "identity":
        names[t.name] = "other"
    history = result_history.History("model")
    with result_history.bind(t.host.authority.work, history):
        if case == "unrelated":
            t.model()
            t.name = "status"
            t.tools[t.name] = dict(t.original, name=t.name)
        _, t.presentations = observe(auth, t.catalog, t.entry, list(t.tools.values()), names, revision=t.revision + 1, complete=True)
        t.model()
        key = c.create()
    if case == "unrelated":
        assert not t.inspect("send").pending
        assert c.reviews.view(key)["reasons"] == ["instructions"]
    else:
        assert t.inspect().pending
    _denied(c, key)

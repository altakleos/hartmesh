"""Version-aware edits through the local review owner and an independent receiver."""

import json
import multiprocessing
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from copy import deepcopy
from dataclasses import replace
from threading import Barrier, Event, RLock

import pytest
import sqlalchemy as sa
from support.account_cases import Accounts
from support.action_receiver import SECRET, Caller, Case, question
from support.action_receiver import Receiver as BaseReceiver
from support.action_receiver import review_case as review_case
from support.provider_app import build, write_pack
from test_action_store import action_engine as action_engine
from test_service_actions import sessions as sessions
from test_service_description_files import describe

from app.connections import pack_report
from deerflow.mcp.action_questions import Adapter, Reply
from deerflow.mcp.action_review import Reviews
from deerflow.mcp.action_store import ActionStore, _local_transaction
from deerflow.mcp.item_versions import Intent, ItemReviews, ReadReply, Support
from deerflow.mcp.service_catalog import load_service_pack
from deerflow.mcp.tool_descriptions import _canonical, _digest, classify, parse_descriptions
from deerflow.runtime import result_history

SERVICE = "fern-calendar"
URL = f"https://{SERVICE}.example.test/mcp"
REF = dict(type="string", role="reference")
OPTION = dict(REF, required=False)
SCHEMA = {"type": "object", "properties": {"code": {"type": "string"}, "mode": {"type": "string"}}}
CONDITIONS = ("guard", "ifCurrent")


def tools(*, rental=False, selected="inspect"):
    edit = {
        "effect": "change",
        "value": "revise",
        "fields": {
            "key": REF,
            "guard": OPTION,
            "ifCurrent": OPTION,
            "attempt": {"type": "string", "role": "data", "required": False},
            "notifyList": {"type": "array", "role": "data", "required": False, "items": {"type": "string", "role": "recipient"}},
            **({"release": {"type": "boolean", "role": "data"}} if rental else {"start": {"type": "integer", "role": "data"}}),
        },
        "lookup": {"tool": "fetch", "value": selected, "from": "key", "to": "code", "recipients": ["item", "people"]},
        "recovery": {
            "effect": "modify",
            "work": ["key"],
            "targets": ["notifyList"],
            "retry": {"field": "attempt", "seconds": 300},
            "status": {"tool": "status", "field": "attempt", "echo": "attempt", "success": {"state": "done"}, "failure": {"state": "void"}},
        },
    }
    return {
        "revise": {"selector": "action", "variants": [edit]},
        "fetch": {
            "selector": "mode",
            "variants": [
                {"value": selected, "effect": "lookup", "fields": {"code": REF}},
                {"value": 2, "effect": "change", "fields": {"code": REF}},
            ],
        },
        "status": {"effect": "lookup", "fields": {"attempt": REF}},
    }


def writing(definitions):
    fields = definitions["revise"]["variants"][0]["fields"]
    properties = {key: {"type": spec["type"]} for key, spec in fields.items()}
    properties["action"] = {"type": "string"}
    properties["notifyList"]["items"] = {"type": "string"}
    return {"type": "object", "properties": properties, "required": ["action", "key"]}


def declaration(definitions, schema=SCHEMA):
    desc = parse_descriptions(dict(version=1, service_id=SERVICE, tools=definitions), SERVICE)
    return dict(
        contract="edit-v1",
        value="revise",
        coverage=desc.coverage,
        trust=desc.trust,
        read_schema=_digest(schema),
        write_schema=_digest(writing(definitions)),
        condition="guard",
        reference="id",
        instance="instance",
        allocation="lease",
        revision="serial",
        terms=["reserved" if "release" in definitions["revise"]["variants"][0]["fields"] else "start"],
        replacement="notifyList",
    )


def install(root, definitions, entry):
    describe(root, tools=definitions)
    path = root / "connections/item-versions" / f"{SERVICE}.json"
    path.parent.mkdir(exist_ok=True)
    body = dict(version=1, service_id=SERVICE, destination=URL, tools={"revise": entry})
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def test_restart_changes_and_faults(tmp_path, sessions, capsys):
    root = write_pack(tmp_path / "pack")
    definitions = tools()
    describe(root, tools=definitions)
    old = build(root, sessions)
    entry = declaration(definitions)
    path = install(root, definitions, entry)
    active = load_service_pack(root)
    assert active.entries() == old.catalog.entries()
    assert active.report.digest != old.catalog.report.digest
    assert old.pack(active)["description_changes"] == [f"{SERVICE}: item conditions added"]
    assert not active.description_faults
    install(root, definitions, dict(entry, condition="ifCurrent"))
    newer = load_service_pack(root)
    assert newer.description_changes(active) == [f"{SERVICE}: item conditions changed"]
    assert newer.report.digest != active.report.digest
    data = path.read_text(encoding="utf-8")
    for invalid in [
        data.replace('"version": 1', '"version": true'),
        data.replace('"version": 1', '"version": 1, "version": 1'),
        data.replace(URL, "https://elsewhere.test/mcp"),
        data.replace("ifCurrent", "private-marker"),
        data.replace('"serial"', '"id"'),
        data.replace(entry["coverage"], "0" * 64),
        data.replace('"revise",', '"other",'),
        " " * 65536 + data,
    ]:
        path.write_text(invalid, encoding="utf-8")
        bad = load_service_pack(root)
        assert bad.description_faults and not bad.item_versions.get(SERVICE)
        assert old.pack(bad)["verdict"] == "attention"
        assert bad.entries() == old.catalog.entries()
        assert bad.descriptions[SERVICE].coverage == active.descriptions[SERVICE].coverage
        assert pack_report.main([str(root)]) != 0
        assert "private-marker" not in capsys.readouterr().out
    path.unlink()
    assert load_service_pack(root).report.digest == old.catalog.report.digest
    assert old.catalog.description_changes(active) == [f"{SERVICE}: item conditions removed"]


class Receiver:
    """Only this service owns revision issuance, the actual update and notifications."""

    def __init__(self, rental):
        self.lock = RLock()
        self.row = {"id": "unit", "instance": "one", "lease": "initial", "people": [], "serial": "v1", **({"reserved": True} if rental else {"start": 5})}
        self.reads, self.submissions, self.answers, self.effects = [], [], [], []
        self.issued = {}
        self.lookup_code = "unit"
        self.steps = []
        self.change_result = lambda result: result
        self.before = lambda: None
        self.held = None
        self.tokens = set()
        self.pending = {}

    def read(self, request):
        assert _local_transaction.get() is None
        self.reads.append(request)
        assert request.tool == "fetch" and json.loads(request.payload) == {"mode": "inspect", "code": self.lookup_code}
        with self.lock:
            result = {"content": [], "structuredContent": {"item": deepcopy(self.row)}}
            self.issued[request.identity] = _digest(result)
        return self.change_result(ReadReply(request, result))

    def verify(self, request, digest):
        return self.issued.get(request.identity) == digest

    def advance(self, **edits):
        with self.lock:
            self.row.update(edits)
            self.row["serial"] = f"v{int(self.row['serial'][1:]) + 1}"

    def apply(self, inputs):
        with self.lock:
            (condition,) = set(inputs).intersection(CONDITIONS)
            if inputs[condition] != self.row["serial"] or inputs["key"] != self.row["id"]:
                return False
            previous = self.row["people"]
            people = inputs.get("notifyList", previous)
            notified = sorted(set(people + previous))
            if "start" in inputs:
                self.advance(start=inputs["start"], people=people)
            else:
                assert inputs["release"]
                self.advance(reserved=False, people=people)
            self.effects.append((deepcopy(self.row), notified))
            self.tokens.add(inputs["attempt"])
            return True

    def send(self, exchange):
        assert _local_transaction.get() is None
        args = json.loads(exchange.payload)
        (self.answers if exchange.continuation else self.submissions).append(exchange)
        self.before()
        with self.lock:
            assert len(set(args).intersection(CONDITIONS)) == 1
            assert exchange.attempt == args["attempt"]
            if exchange.continuation:
                assert self.pending.pop(exchange.continuation["requestState"]) == exchange.payload
                if exchange.continuation["refusal"]:
                    return Reply("unsent", before_effect=True)
            mode = self.steps.pop(0) if self.steps else "apply"
            if mode == "question":
                q = question(exchange.round_number + 1, expires=time.time() + 100)
                self.pending[q.result["requestState"]] = exchange.payload
                return q
            if mode in ("hold", "drop"):
                self.held = args
                return Reply("lost")
            if mode == "conflict":
                return Reply("stale")
            if mode == "wrong":
                return Reply("stale", before_effect=True, exchange="other")
            if mode == "race":
                assert self.apply(self.held)
            if not self.apply(args):
                return Reply("stale", before_effect=True, exchange=exchange.digest)
            return Reply("lost" if mode == "lost" else "success")


class Trial:
    def __init__(self, c, tmp_path, *, rental=False, schema=SCHEMA, selected="inspect", existing=None):
        self.root = write_pack(tmp_path / "catalogue")
        self.case = c
        self.s = Receiver(rental)
        self.args = {"action": "revise", "key": "unit", **({"release": True} if rental else {"start": 8})}
        self.tools = tools(rental=rental, selected=selected)
        self.entry = declaration(self.tools, schema)
        self.path = install(self.root, self.tools, self.entry)
        self.catalog = load_service_pack(self.root)
        h = self.h = c.host
        h.route = replace(h.route, service=SERVICE, tool="revise", destination=URL)
        h.authority = replace(h.authority, route=h.route)
        h.raw = dict(version=1, service_id=SERVICE, tools=self.tools)
        h.schema = writing(self.tools)
        self.schema = deepcopy(schema)
        self.accounts = Accounts(c, personal=True, existing=existing)
        checkpoint = h.checkpoint

        def current():
            definition, request, write = checkpoint()
            definition.store_for_use = lambda: self
            return definition, request, write

        h.checkpoint = current
        self.intent = Intent(h.authority.binding, "unit", "one", "initial", False)
        expected = declaration(tools(rental=rental, selected=selected), schema)
        expected.pop("condition")
        self.support = Support(h.authority.binding, _digest([SERVICE, URL, "revise", expected]), frozenset(CONDITIONS), self.s.read, self.s.verify, self.s.send)
        self.permission = "allow"
        self.readable = self.visible = True
        h.intent = lambda auth: self.intent
        h.allow_lookup = lambda auth, person, name, inputs: self.readable and name == "fetch" and person == "actor"
        h.allow_result = lambda auth, person, terms: self.visible and person == "actor" and "unknown" not in terms["audience"]
        h.item_policy = lambda auth, effect, targets, args: self.permission if effect == "send" or self.permission == "ask" else "allow"
        h.read_schema = lambda auth, name: self.schema
        h.reference = self.receipt
        h.lookup = self.status
        self.references = {}
        self.reopen()

    def receipt(self, route, handle, digest):
        from deerflow.mcp.protected_calls import Receipt

        if self.references.get(handle) == digest:
            return Receipt(route, handle, digest, handle)

    def status(self, route, tool, args):
        self.h.checks.append(args)
        return dict(args, state="done" if args["attempt"] in self.s.tokens else "pending")

    def reopen(self):
        c = self.case
        c.adapter = Adapter(self.h.route, self.support.send if self.support else self.s.send, c.receiver.declare, items=self.support)
        c.store = ActionStore(c.engine, "local", SECRET)
        c.reviews = self.r = ItemReviews(c.store, self.h, c.adapter)
        return self.r

    def create(self, **changes):
        return self.case.create(self.args | changes)

    def answer(self, key, choice="approve"):
        self.r.answer(key, self.r.view(key)["decision"], choice)


@pytest.fixture
def trial(review_case, tmp_path):
    return Trial(review_case, tmp_path)


def _resume(url, path, account, key, pipe):
    def relay(name, *args):
        pipe.send((name, args))
        assert pipe.poll(30)
        return pipe.recv()

    engine = sa.create_engine(url)
    try:
        case = Case(engine, Caller(path), BaseReceiver(path / "local.db"))
        t = Trial(case, path, existing=account)
        t.intent = replace(t.intent, deliver=True)
        t.support = replace(t.support, read=lambda request: relay("read", request), verify=lambda request, digest: relay("verify", request, digest), send=lambda exchange: relay("send", exchange))
        t.reopen()
        t.answer(key, "ALLOW")
        pipe.send(("complete", t.r.send(key)))
    finally:
        engine.dispose()


def test_service_answer_on_fresh_worker(trial, tmp_path):
    t = trial
    t.intent = replace(t.intent, deliver=True)
    t.s.steps = ["question"]
    key = t.create()
    t.answer(key)
    assert t.r.send(key) == "service"
    account = (t.accounts.connection, t.accounts.contract)
    path = tmp_path / "next"
    path.mkdir()
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    worker = ctx.Process(target=_resume, args=(t.case.engine.url, path, account, key, child))
    worker.start()
    child.close()
    try:
        for _ in range(16):
            assert parent.poll(60)
            name, args = parent.recv()
            if name == "complete":
                assert args == "success"
                break
            assert name in ("read", "verify", "send")
            parent.send(getattr(t.s, name)(*args))
        else:
            pytest.fail("worker did not finish")
    finally:
        parent.close()
        worker.join(10)
        if worker.is_alive():
            worker.kill()
            worker.join(10)
    assert worker.exitcode == 0
    worker.close()
    assert t.reopen().view(key)["state"] == "success"
    assert len(t.s.effects) == len(t.s.submissions) == len(t.s.answers) == 1


def test_patient_visit(trial):
    t = trial
    key = t.create()
    assert t.r.view(key)["item"]["effect"] == "change"
    assert t.r.send(key) == "success"
    assert t.s.effects[0][1] == []
    assert t.s.row["start"] == 8
    assert len(t.s.submissions) == 1


@pytest.mark.parametrize("new_list", [None, [], ["added"], ["earlier", "added"]])
def test_notification_review(trial, new_list):
    t = trial
    t.permission = "ask"
    key = t.create(**({} if new_list is None else {"notifyList": new_list}))
    view = t.r.view(key)
    t.s.advance(people=["earlier"])
    with pytest.raises(ValueError):
        t.reopen().answer(key, view["decision"], "approve")
    view2 = t.r.view(key)
    expected = sorted(set(["earlier"] + (new_list or [])))
    assert view2["item"]["audience"] == expected
    assert view2["item"]["effect"] == "send"
    assert view2["decision"] != view["decision"] and view2["deadline"] == view["deadline"]
    assert not t.s.submissions
    t.answer(key)
    assert t.r.send(key) == "success"
    assert t.s.effects[0][1] == expected


@pytest.mark.parametrize("condition", CONDITIONS)
def test_mapping_moves_the_condition(trial, condition):
    t = trial
    install(t.root, t.tools, dict(t.entry, condition=condition))
    t.catalog = load_service_pack(t.root)
    t.permission = "ask"
    key = t.create()
    t.answer(key)
    t.s.before = lambda: t.s.advance(people=["new"])
    assert t.r.send(key) == "review"
    assert not t.s.effects
    assert json.loads(t.s.submissions[0].payload)[condition] == "v1"
    t.s.before = lambda: None
    view = t.reopen().view(key)
    assert view["item"]["audience"] == ["new"]
    t.answer(key)
    assert t.r.send(key) == "success"
    assert json.loads(t.s.submissions[1].payload)[condition] == "v2"
    assert t.s.effects[0][1] == ["new"]


def test_ordinary_denial_on_new_send(trial):
    t = trial
    t.permission = "deny"
    key = t.create()
    t.s.advance(people=["new"])
    with pytest.raises(ValueError):
        t.r.send(key)
    assert not t.s.submissions
    assert t.r.view(key)["state"] == "failed"


@pytest.mark.parametrize("mode", ["omitted", "incompatible", "unsupported", "drift", "selector", "write", "read", "actor", "intent", "guard", "alias", "null", "hidden", "unknown", "account"])
def test_unqualified_before_departure(trial, mode):
    t = trial
    extra = {}
    if mode == "omitted":
        t.path.unlink()
        t.catalog = load_service_pack(t.root)
    if mode == "incompatible":
        install(t.root, t.tools, dict(t.entry, contract="unsupported"))
        t.catalog = load_service_pack(t.root)
    if mode == "unsupported":
        t.support = None
    if mode == "drift":
        t.schema["changed"] = True
    if mode == "write":
        t.h.allowed = False
    if mode == "read":
        t.readable = False
    if mode == "hidden":
        t.visible = False
    if mode == "actor":
        t.h.user = "other"
    if mode == "intent":
        t.intent = None
    if mode == "guard":
        extra["guard"] = "forged"
    if mode == "alias":
        extra["ifCurrent"] = "forged"
    if mode == "null":
        extra["notifyList"] = None
    if mode == "unknown":
        t.s.advance(people=["unknown"])
    if mode == "account":
        t.support = replace(t.support, owner="elsewhere")
    if mode == "selector":
        extra["action"] = "alter"
    with pytest.raises(ValueError):
        t.reopen()
        t.create(**extra)
    assert not t.s.submissions and len(t.s.reads) == int(mode in {"hidden", "unknown"})


def test_selector_conversion(review_case, tmp_path):
    schema = deepcopy(SCHEMA)
    schema["properties"]["mode"] = {"type": "number", "x-mcp-header": "Mode"}
    t = Trial(review_case, tmp_path, schema=schema, selected=2.0)
    descriptions = t.catalog.descriptions[SERVICE]
    assert classify(descriptions, "fetch", {"mode": 2.0, "code": "unit"}).effect == "lookup"
    assert classify(descriptions, "fetch", {"mode": 2, "code": "unit"}).effect == "change"
    with pytest.raises(ValueError):
        t.create()
    assert not t.s.reads


@pytest.mark.parametrize("mode", ["wrong", "forged", "reference", "recipient", "partial", "page", "error", "question", "unexpected", "missing", "oversize"])
def test_invalid_read(trial, mode, caplog):
    t = trial

    def corrupt(reply):
        data = reply.result
        row = data["structuredContent"]["item"]
        if mode == "wrong":
            return replace(reply, request=replace(reply.request, identity="private-marker"))
        if mode == "forged":
            row["serial"] = "private-marker"
            return reply
        if mode == "recipient":
            del row["people"]
        if mode == "reference":
            row["id"] = "other"
        if mode == "partial":
            data["partial"] = True
        if mode == "page":
            data["next"] = "private-marker"
        if mode == "error":
            data["isError"] = True
        if mode == "question":
            data["resultType"] = "input_required"
        if mode == "unexpected":
            row["hidden"] = "private-marker"
        if mode == "missing":
            row.pop("start")
        if mode == "oversize":
            row["serial"] = "x" * 65537
        t.s.issued[reply.request.identity] = _digest(data)
        return reply

    t.s.change_result = corrupt
    with pytest.raises(ValueError) as exc:
        t.create()
    assert not t.s.submissions and "private-marker" not in str(exc.value) + caplog.text


def test_read_definition_disagrees_with_selected_operation(review_case, tmp_path):
    schema = deepcopy(SCHEMA)
    schema["properties"]["code"]["type"] = "integer"
    t = Trial(review_case, tmp_path, schema=schema)
    with pytest.raises(ValueError):
        t.create()
    assert not t.s.reads


def test_proposal_survives_lost_delegate_read_permission(trial):
    t = trial
    t.permission = "ask"
    key = t.create()
    t.h.user = "delegate"
    t.h.respondents.add(t.h.user)
    permitted = {"actor", "delegate"}
    t.h.allow_lookup = lambda auth, person, *ignored: person in permitted
    t.h.allow_result = lambda auth, person, *ignored: person in permitted
    t.answer(key)
    t.h.user = "actor"
    permitted.remove("delegate")
    with pytest.raises(ValueError):
        t.r.send(key)
    assert t.r.view(key)["state"] == "review"
    assert not t.s.submissions
    t.answer(key)
    assert t.r.send(key) == "success"


def test_waiting_action_admits_no_mixed_evidence(trial):
    t = trial
    t.intent = replace(t.intent, deliver=True)
    t.h.warnings = ("first",)
    key = t.create()
    t.answer(key)
    t.s.advance(start=3)
    with pytest.raises(ValueError):
        t.r.send(key)
    with t.case.store.write() as db:
        rows = db["actions"][key]["inputs"]["material"][0]
        assert [row[3] for row in rows] == ["fetch", "fetch"]
    assert t.r.view(key)["reasons"] == ["first", "outside"]


@pytest.mark.parametrize("mode", ["plain", "respondent", "sender", "catalog", "identity", "rule"])
def test_cannot_borrow_prepared_action(trial, mode):
    t = trial
    t.permission = "ask"
    key = t.create()
    view = t.r.view(key)
    prior = t.case.adapter._send
    reads = len(t.s.reads)
    if mode == "plain":
        other = Reviews(t.case.store, t.h, t.case.adapter)
        with pytest.raises(ValueError):
            other.answer(key, view["decision"], "approve")
        with pytest.raises(ValueError):
            other.send(key)
    if mode == "respondent":
        t.h.respondents.add("guest")
        t.h.user = "guest"
        with pytest.raises(ValueError):
            t.r.view(key)
        t.h.user = "actor"
        assert t.r.view(key)["decision"] == view["decision"]
    if mode == "sender":
        t.case.adapter._send = lambda exchange: Reply("success")
    if mode == "catalog":
        changed = tools()
        changed["fetch"]["variants"][0]["trust"] = "internal"
        t.catalog.descriptions[SERVICE] = parse_descriptions(dict(version=1, service_id=SERVICE, tools=changed), SERVICE)
    if mode == "identity":
        t.h.authority = replace(t.h.authority, work="other")
    if mode == "rule":
        t.s.advance(lease="other")
    if mode not in {"plain", "respondent"}:
        with pytest.raises(ValueError):
            t.r.answer(key, view["decision"], "approve")
        assert len(t.s.reads) == reads + int(mode == "rule")
    assert not t.s.submissions
    t.case.adapter._send = prior


def test_automatic_retry_exactly_once(trial):
    t = trial
    key = t.create()
    t.s.steps = ["drop"]
    assert t.r.send(key) == "unknown"
    before = len(t.s.reads)
    assert t.reopen().send(key, retry=True) == "success"
    assert len(t.s.reads) == before + 1
    assert len(t.s.effects) == 1
    first, retry = t.s.submissions
    assert first.payload == retry.payload and retry.retry and not first.retry
    with pytest.raises(ValueError):
        t.r.send(key, retry=True)


def test_status_after_two_submissions(trial):
    t = trial
    key = t.create()
    t.s.steps = ["hold", "race"]
    assert t.r.send(key) == "unknown"
    assert t.r.send(key, retry=True) == "unknown"
    initial, retry = t.s.submissions
    t.references[initial.attempt] = retry.digest
    t.r.status(key)
    assert not t.h.checks
    t.references[initial.attempt] = _digest([initial.digest, retry.digest])
    t.s.advance(lease="other")
    t.intent = None
    t.reopen().status(key)
    assert t.r.view(key)["state"] == "success"
    assert len(t.h.checks) == 1 and len(t.s.effects) == 1


def test_invalidate_the_old_question_after_replacement(trial):
    t = trial
    t.permission = "ask"
    key = t.create()
    old = t.r.view(key)
    t.r.edit(key)
    t.r.replace(key, dict(t.args, start=12), time.time() + 600)
    with pytest.raises(ValueError):
        t.r.answer(key, old["decision"], "approve")
    assert t.r.view(key)["deadline"] == old["deadline"]
    t.answer(key)
    assert t.r.send(key) == "success"
    assert t.s.row["start"] == 12


def test_denial_during_read_and_concurrent_cancel(trial):
    t = trial
    t.permission = "ask"
    key = t.create()
    peer = t.reopen()

    def stop(reply):
        peer.cancel(key)
        return reply

    t.s.change_result = stop
    with pytest.raises(ValueError):
        t.r.view(key)
    assert t.r.view(key)["state"] == "cancelled"
    assert not t.s.effects


@pytest.mark.parametrize("race", ["before", "reassign", "reuse", "release", "external", "overlap"])
def test_equipment(review_case, tmp_path, race):
    t = Trial(review_case, tmp_path, rental=True)
    if race == "before":
        t.s.advance(lease="other")
        with pytest.raises(ValueError):
            t.create()
        assert not t.s.submissions
        return
    key = t.create()
    if race in ("reassign", "reuse"):
        t.s.advance(**({"lease": "new"} if race == "reassign" else {"instance": "other"}))
        with pytest.raises(ValueError):
            t.r.send(key)
        assert not t.s.effects and not t.s.submissions
    elif race == "external":
        gate = Barrier(2, timeout=10)
        t.s.before = gate.wait

        def independent():
            gate.wait()
            return t.s.apply(dict(t.args, guard="v1", attempt="someone-else"))

        with ThreadPoolExecutor(1) as pool:
            other = pool.submit(independent)
            state = t.r.send(key)
            assert other.result() != (state == "success")
        assert len(t.s.effects) == 1
    elif race == "overlap":
        peer = t.reopen()
        key2 = t.create()
        seen, done = Event(), Event()

        def pause():
            seen.set()
            assert done.wait(10)

        t.s.before = pause
        with ThreadPoolExecutor(1) as pool:
            sender = pool.submit(copy_context().run, peer.send, key)
            try:
                assert seen.wait(10)
                assert t.reopen().view(key2)["state"] == "wait"
                with pytest.raises(ValueError):
                    t.r.send(key2)
            finally:
                done.set()
            assert sender.result() == "success"
        assert t.r.view(key2)["risk"] == "repeat"
        assert len(t.s.effects) == len(t.s.submissions) == 1
    else:
        assert t.reopen().send(key) == "success"
        assert t.s.row["reserved"] is False and len(t.s.effects) == 1


@pytest.mark.parametrize("mode", ["none", "outside", "instructions", "gap"])
def test_read_contribution_and_review(trial, mode):
    t = trial
    t.intent = replace(t.intent, deliver=mode != "none")
    h = result_history.History("origin")
    if mode == "instructions":
        h.instructions.add([("definition", "e" * 64)])
    if mode == "gap":
        h.unknown = True
    with result_history.bind(t.h.authority.work, h):
        key = t.create()
    view = t.reopen().view(key)
    assert view["inputs"]["outside"] == (mode != "none")
    if mode != "none":
        assert "outside" in view["reasons"]
        if mode == "instructions":
            assert "instructions" in view["reasons"]
        if mode == "gap":
            assert "origin" in view["reasons"]
        with t.case.store.write() as rows:
            assert t.s.reads[0].identity in str(rows["actions"][key]["inputs"])
        t.r.answer(key, view["decision"], "approve")
    assert t.reopen().view(key)["state"] == "ready"
    assert t.r.send(key) == "success" and len(t.s.effects) == 1


@pytest.mark.parametrize("extra", [0, 1])
def test_size_of_mapped_read(review_case, tmp_path, extra):
    selector = "s" * 80
    t = Trial(review_case, tmp_path, selected=selector)
    code = "c" * (65536 + extra - len(_canonical(dict(mode=selector, code=""))))
    t.intent = replace(t.intent, reference=code)
    with pytest.raises(ValueError):
        t.create(key=code)
    # The stand-in rejects this selector, but records every arrival.
    assert len(t.s.reads) == (0 if extra else 1)
    assert not t.s.submissions


@pytest.mark.parametrize("extra", [0, 1])
def test_size_includes_condition_and_retry_fields(trial, extra):
    t = trial
    people = [str(i).ljust(1024, "x") for i in range(63)] + ["tail"]
    args = dict(t.args, notifyList=people, guard="v1", attempt="a" * 32)
    people[-1] += "x" * (65536 + extra - len(_canonical(args)))
    assert len(_canonical(args)) == 65536 + extra
    if extra:
        with pytest.raises(ValueError):
            t.create(notifyList=people)
        assert not t.s.submissions
    else:
        key = t.create(notifyList=people)
        assert t.r.send(key) == "success"
        assert len(t.s.submissions[0].payload) == 65536


@pytest.mark.parametrize("same", [True, False])
def test_read_run_belongs_to_originating_work(trial, same):
    t = trial
    t.intent = replace(t.intent, deliver=True)
    with result_history.bind(t.h.authority.work if same else "unrelated", result_history.History("active-run")):
        key = t.r.create(t.r.issue(), t.args, time.time() + 600)
    with t.case.store.write() as rows:
        action = rows["actions"][key]
        assert action["item"]["source"][0] == ("active-run" if same else t.h.authority.binding)
        assert ("active-run" in str(action["inputs"])) == same


@pytest.mark.parametrize("mode", ["new", "risk", "unchanged-revision"])
def test_changed_basis(trial, mode):
    t = trial
    t.intent = replace(t.intent, deliver=True)
    key = t.create()
    t.answer(key)
    if mode == "risk":
        t.h.warnings = ("another",)
    elif mode == "new":
        t.s.advance(start=12)
    else:
        t.s.row["start"] = 11
    with pytest.raises(ValueError):
        t.r.send(key)
    assert t.r.view(key)["state"] in ("failed", "review")
    assert not t.s.effects


def test_unchanged_refusal_never_edits_or_notifies(trial):
    t = trial
    t.s.advance(people=["guest"])
    t.s.steps = ["question"]
    key = t.create()
    assert t.r.send(key) == "service"
    t.reopen()
    t.answer(key, "DENY")
    state = t.reopen().send(key)
    assert len(t.s.answers) == 1 and not t.s.effects
    assert state == "failed"


@pytest.mark.parametrize("choice", ["ALLOW", "DENY"])
def test_replaced_service_answer_never_becomes_an_automatic_call(trial, choice):
    t = trial
    t.s.steps = ["question"]
    key = t.create()
    assert t.r.send(key) == "service"
    t.answer(key, choice)
    t.s.advance(start=13)
    with pytest.raises(ValueError):
        t.r.send(key)
    assert t.r.view(key)["state"] == "review"
    assert len(t.s.submissions) == 1 and not t.s.answers and not t.s.effects


@pytest.mark.parametrize("mode", ["stable", "lost", "race", "changed"])
def test_service_rounds(trial, mode):
    t = trial
    t.permission = "ask"
    t.s.steps = ["question", "question"]
    key = t.create()
    t.answer(key)
    assert t.r.send(key) == "service"
    t.reopen()
    t.answer(key, "ALLOW")
    assert t.r.send(key) == "service"
    before = t.reopen().view(key)
    t.r.answer(key, before["decision"], "ALLOW")
    if mode == "race":
        t.s.before = lambda: t.s.advance(people=["someone"])
        assert t.r.send(key) == "review"
    elif mode == "changed":
        t.s.advance(start=13)
        with pytest.raises(ValueError):
            t.r.send(key)
    else:
        if mode == "lost":
            t.s.steps = ["lost"]
        assert t.r.send(key) == ("unknown" if mode == "lost" else "success")
        assert len(t.s.effects) == 1 and len(t.s.answers) == 2
        assert all(json.loads(x.payload)["guard"] == "v1" for x in t.s.submissions + t.s.answers)
        return
    v = t.reopen().view(key)
    assert v["state"] == "review" and v["question"] is None
    assert v["expires"] <= before["expires"]
    with pytest.raises(ValueError):
        t.r.answer(key, before["decision"], "ALLOW")
    assert len(t.s.answers) == (2 if mode == "race" else 1) and not t.s.effects


@pytest.mark.parametrize("mode", ["lost", "drop", "race", "wrong", "conflict", "no-status"])
def test_unknowns(trial, mode):
    t = trial
    key = t.create()
    t.s.steps = [{"race": "hold", "no-status": "lost"}.get(mode, mode)]
    assert t.r.send(key) == "unknown"
    original = t.s.submissions[0]
    if mode == "drop":
        t.s.advance(start=6)
    if mode == "race":
        t.s.steps = ["race"]
        assert t.reopen().send(key, retry=True) == "unknown"
        assert t.s.submissions[1].payload == original.payload
        assert len(t.s.effects) == 1
    with pytest.raises(ValueError):
        t.reopen().send(key, retry=True)
    assert t.r.view(key)["state"] == "unknown"
    assert len(t.s.submissions) == 1 + int(mode == "race")
    if mode in ("lost", "no-status"):
        assert len(t.s.effects) == 1
        t.intent = None
        t.references[original.attempt] = original.digest
        reads = len(t.s.reads)
        if mode == "no-status":
            t.h.allow_status = lambda *args: False
        t.reopen().status(key)
        t.r.status(key)
        assert t.r.view(key)["state"] == ("success" if mode == "lost" else "unknown")
        assert len(t.s.reads) == reads and len(t.h.checks) == int(mode == "lost")
        assert len(t.s.submissions) == 1


@pytest.mark.parametrize("during", [True, False])
def test_two_codes_can_refer_to_one_allocation(review_case, tmp_path, during):
    t = Trial(review_case, tmp_path, rental=True)
    t.s.steps = ["lost"]
    original = t.create()
    states = []

    def other_reference():
        # The same allocation can be selected by its number or a short code.
        t.s.lookup_code = t.s.row["id"] = "311"
        t.intent = replace(t.intent, reference="311")
        alternate = t.create(key="311")
        states.append(t.reopen().view(alternate)["state"])
        t.s.lookup_code = t.s.row["id"] = "unit"
        t.intent = replace(t.intent, reference="unit")

    if during:
        t.s.before = other_reference
    assert t.r.send(original) == "unknown"
    if not during:
        other_reference()
    assert states == ["wait" if during else "review"]
    assert len(t.s.effects) == len(t.s.submissions) == 1


@pytest.mark.parametrize("initial", [[], ["old"]])
def test_guests_cannot_separate_edits(trial, initial):
    t = trial
    t.s.advance(people=initial)
    t.s.steps = ["lost"]
    key = t.create()
    assert t.r.send(key) == "unknown"
    t.s.advance(people=["new"])
    new = t.create()
    view = t.reopen().view(new)
    assert view["risk"] == "possible" and view["state"] == "review"
    assert "old" not in repr(view)
    with pytest.raises(ValueError):
        t.r.send(new)
    t.answer(new)
    assert t.r.send(new) == "success"
    assert t.r.view(key)["state"] == "unknown"


@pytest.mark.parametrize("mode", ["signin", "right", "read", "mapping", "actor"])
def test_last_local_check(trial, mode):
    t = trial
    key = t.create()
    prior = t.case.adapter.submit

    def submit(exchange, *, before_send):
        if mode == "signin":
            t.accounts.save()
        if mode == "right":
            t.h.allowed = False
        if mode == "read":
            t.readable = False
        if mode == "mapping":
            install(t.root, t.tools, dict(t.entry, condition="ifCurrent"))
            t.catalog = load_service_pack(t.root)
        if mode == "actor":
            t.h.user = "other"
        return prior(exchange, before_send=before_send)

    t.case.adapter.submit = submit

    with pytest.raises(ValueError):
        t.r.send(key)
    assert not t.s.submissions

"""Controlled selections on a private primary and an independent receipt log."""

import json
import time
from dataclasses import replace

import pytest
import sqlalchemy as sa
from _attachment_fields import inline
from _recovery_fields import arguments
from support.account_cases import Accounts
from support.action_receiver import SECRET, Caller, Case, Receiver, _receive, paused, question, resume
from test_action_capacity import _bytes, _interrupt_flush
from test_action_store import action_engine as action_engine

from deerflow.mcp.action_questions import Reply
from deerflow.mcp.action_review import Reviews
from deerflow.mcp.action_store import ActionStore, StoreUnavailable
from deerflow.mcp.attempts import Evidence
from deerflow.mcp.protected_calls import Receipt
from deerflow.mcp.send_groups import Groups
from deerflow.mcp.send_previews import Delivery, preview, search
from deerflow.mcp.service_questions import catalogue_account
from deerflow.runtime import result_history


class Directory(Caller):
    warnings = ("confirm",)
    mode = "separate"
    layout = None
    hidden = None
    mapping = True
    roles = {"to": "to", "cc": "cc", "bcc": "bcc"}

    def __init__(self, path):
        super().__init__(path)
        fields = self.raw["tools"]["send"]["fields"]
        fields.update(subject={"type": "string", "role": "text"}, priority={"type": "integer", "role": "data"})
        self.schema = {"type": "object", "properties": {"priority": {"type": "integer", "x-mcp-header": "Priority"}}}
        self.people = {f"user{i}@example.test": f"Member {i:03}" for i in range(150)}

    def delivery(self, route, coverage, operation):
        if self.mapping and operation.effect == "send":
            return Delivery("envelope", 2, coverage, self.mode, self.roles, "text", "subject")

    def reviewers(self):
        return sorted(self.respondents)

    def work_authority(self):
        return self.authority

    def inspect_send(self, person, source):
        return self.hidden != (person, source) and person in self.respondents

    def display_name(self, person, address):
        return self.people.get(address)

    def presentation(self):
        return self.layout

    def reference(self, route, chain, digest):
        return Receipt(route, chain, digest, "receipt")


class Mailbox(Receiver):
    sender = "sender@example.test"
    supported = ("envelope", 2)
    mode = "separate"

    def certify(self, route, declaration, payload):
        if declaration.roles != {"to": "to", "cc": "cc", "bcc": "bcc"}:
            return None
        if route.service != "post" or (declaration.contract, declaration.version) != self.supported or declaration.form != self.mode or (declaration.text, declaration.subject) != ("text", "subject"):
            return None
        args = json.loads(payload)
        recipients = [("to", args["to"]), *(("cc", cc) for cc in args["cc"]), *(("bcc", bcc) for bcc in args["bcc"])]
        return self.sender, [(role, address, address == "group@example.test") for role, address in recipients]

    def send(self, exchange):
        assert exchange.route.account == "account"
        assert self.sender == "sender@example.test"
        return super().send(exchange)


class Batch(Case):
    def reopen(self, **kwargs):
        self.store = ActionStore(self.engine, "local", SECRET)
        self.reviews = Groups(self.store, self.host, self.adapter, self.receiver.certify, **kwargs)
        return self.reviews

    def items(self, count=3, *, files=False):
        until = time.time() + 900
        rows = []
        for i in range(count):
            args = arguments() | {"to": f"user{i}@example.test", "subject": "Opening hours", "text": "  New hours\nMonday to Friday\n", "priority": 2.0}
            draft = None
            if files:
                flow = self.host.open()
                file = flow.local("note")
                args["files"] = [inline(file.content, "schedule.dat")]
                draft = flow.prepare(str(i), args, [file], until)
            rows.append(dict(source=f"instruction-{i}", args=args, valid=until, draft=draft))
        return rows

    def prepare(self, items=None):
        if items is None:
            items = self.items()
        groups = self.reviews
        key = groups.create(groups.issue(items), items)
        view = groups.view(key)
        return key, view, [row["id"] for row in view["rows"]]

    def choose(self, items=None):
        key, view, ids = self.prepare(items)
        self.reviews.select(key, view["version"], ids)
        return key, ids

    def single(self):
        return Reviews(self.store, self.host, self.adapter)


@pytest.fixture
def batch(action_engine, tmp_path):
    token = catalogue_account.set(("connection", "signed-in"))
    try:
        host = Directory(tmp_path)
        with result_history.bind(host.authority.work, result_history.History("local")):
            yield Batch(action_engine, host, Mailbox(tmp_path / "mail.db"), fresh=True)
    finally:
        catalogue_account.reset(token)


def states(view):
    return [row["state"] for row in view["rows"]]


def expected(batch, rows):
    assert batch.counts() == (len(rows), 0, len(rows))
    for effect, item in zip(batch.effects(), rows, strict=True):
        actual = effect["args"]
        assert actual.pop("key") == effect["attempt"]
        assert actual == item["args"]
        assert type(actual["priority"]) is int


def test_many_reopen(batch, monkeypatch):
    calls, sql = [], []
    compare = Evidence.separate

    def count(proof, old):
        calls.append(1)
        return compare(proof, old)

    monkeypatch.setattr(Evidence, "separate", count)
    items = batch.items(100, files=True)
    groups = batch.reviews
    sa.event.listen(batch.engine, "before_cursor_execute", lambda *args: sql.append(1))
    start = time.perf_counter()
    key, review, ids = batch.prepare(items)
    opened = time.perf_counter()
    assert review["common"]["arguments"]["text"] == items[0]["args"]["text"]
    assert json.dumps(review).count("New hours") == 1
    assert len(calls) >= 4950
    assert review["account"] == "account" and review["form"] == "separate"
    assert review["sender"] == "sender@example.test"
    assert search(review, "member 017") == search(review, "user17@") == [ids[17]]
    selected = ids.copy()
    selected.remove(ids[17])
    assert search(review, "user79") == [ids[79]]
    assert search(review, "unmatched") == []
    assert len(selected) == 99
    groups.select(key, review["version"], selected)
    approved = time.perf_counter()
    first = _bytes(batch.engine)
    for member in selected[:40]:
        assert groups.send(key, member) == "success"
    midway = _bytes(batch.engine)
    assert batch.counts() == (40, 0, 40)
    batch.engine.dispose()
    resume_at = time.perf_counter()
    with paused(batch, "committed", "view", key, factory=Batch) as pipe:
        recovered_worker = resume(pipe)
    restart = time.perf_counter()
    groups = batch.reopen()
    after = groups.view(key)
    assert recovered_worker == after
    recovered = time.perf_counter()
    assert states(after) == ["success"] * 17 + ["excluded"] + ["success"] * 23 + ["ready"] * 59
    assert [r["id"] for r in after["rows"]] == ids
    for member in selected[40:]:
        assert groups.send(key, member) == "success"
    expected(batch, items[:17] + items[18:])
    assert len({r["attempt"] for r in batch.effects()}) == 99
    print(batch.engine.dialect.name, first, midway, _bytes(batch.engine), len(calls), len(sql), opened - start, approved - opened, restart - resume_at, recovered - restart, time.perf_counter() - start)


@pytest.mark.parametrize("mode", ["whole", "shared"])
def test_one_call(batch, mode):
    batch.host.mode = batch.receiver.mode = mode
    rows = batch.items(1)
    rows[0]["args"].update(cc=["a@example.test"], bcc=["b@example.test"])
    key, view, ids = batch.prepare(rows)
    assert view["form"] == mode and len(ids) == 1
    assert [r["role"] for r in view["rows"][0]["recipients"]] == ["to", "cc", "bcc"]
    assert preview(view, ids[0])["arguments"] == rows[0]["args"]
    with pytest.raises(ValueError):
        batch.reviews.select(key, view["version"], ["a@example.test"])
    with pytest.raises(ValueError):
        batch.prepare(batch.items(2))
    batch.reviews.select(key, view["version"], ids)
    assert batch.reviews.send(key, ids[0]) == "success"
    expected(batch, rows)


@pytest.mark.parametrize("fault", ["absent", "adapter", "form", "role", "copy", "unknown", "address", "text", "permission", "automatic", "operation"])
def test_delivery_must_be_proven(batch, fault):
    items = batch.items()
    host = batch.host
    if fault == "absent":
        host.mapping = False
    elif fault == "adapter":
        batch.receiver.supported = ("envelope", 1)
    elif fault == "form":
        host.mode = "shared"
    elif fault == "role":
        host.roles = host.roles | {"bcc": "cc"}
    elif fault == "copy":
        host.roles = {"to": "to", "bcc": "bcc"}
    elif fault == "unknown":
        host.roles = host.roles | {"cc": "unclassified"}
    elif fault == "address":
        items[1]["args"]["to"] = ""
    elif fault == "text":
        del items[1]["args"]["text"]
    elif fault == "permission":
        host.hidden = ("actor", items[1]["source"])
    elif fault == "automatic":
        host.warnings = ()
    else:
        host.raw["tools"]["send"]["effect"] = "change"
    with pytest.raises(ValueError):
        batch.prepare(items)
    assert batch.counts() == (0, 0, 0)


@pytest.mark.parametrize(
    "words,labels,values",
    [
        (["Visit ", " at ", ".\n"], ["Room", "Time"], [["Lab A", "09:15"], ["Hall", "12:22"], ["Desk", "11:50"]]),
        (["Balance for ", " is ", ".\n"], ["Number", "Amount"], [["B123", "11.20"], ["B544", "22.49"], ["B099", "31.88"]]),
    ],
)
def test_supplied_fields(batch, words, labels, values):
    items = batch.items()
    for item, (left, right) in zip(items, values, strict=True):
        item["args"]["text"] = words[0] + left + words[1] + right + words[2]
    batch.host.layout = dict(words=words, labels=labels, values=values)
    key, view, ids = batch.prepare(items)
    assert view["common"]["labels"] == labels and view["common"]["words"] == words
    assert [row["differences"] for row in view["rows"]] == values
    assert search(view, words[0] + values[1][0]) == [ids[1]]
    for member, item in zip(ids, items, strict=True):
        assert preview(view, member)["arguments"] == item["args"]
    batch.reviews.select(key, view["version"], [ids[0], ids[2]])
    for member in (ids[0], ids[2]):
        assert batch.reviews.send(key, member) == "success"
    expected(batch, items[::2])


@pytest.mark.parametrize("fault", ["extra", "missing", "copy", "type", "attachment", "space", "order"])
def test_inexact_layout(batch, fault):
    items = batch.items(2)
    args = items[1]["args"]
    batch.host.layout = dict(words=["", ""], labels=["Notice"], values=[[args["text"]], [args["text"]]])
    if fault == "extra":
        args["text"] += "Use the west gate."
    elif fault == "missing":
        batch.host.layout["values"][1] = []
    elif fault == "space":
        args["text"] += "\t"
    elif fault == "copy":
        args["cc"] = ["desk@example.test"]
    elif fault == "type":
        batch.host.raw["tools"]["send"]["fields"]["option"] = {"type": "number", "role": "data"}
        items[0]["args"]["option"] = 1
        args["option"] = 1.0
    elif fault == "order":
        items[0]["args"]["bcc"] = ["a", "b"]
        args["bcc"] = ["b", "a"]
    else:
        for i, item in enumerate(items):
            batch.host.save(bytes([i]))
            made = batch.items(2, files=True)[i]
            item.update(made)
        batch.host.layout = None
    key, view, ids = batch.prepare(items)
    assert view["common"] is None
    for item, member in zip(items, ids, strict=True):
        assert preview(view, member)["arguments"] == item["args"]
    batch.reviews.select(key, view["version"], ids)
    for member in ids:
        if fault == "order" and member == ids[1]:
            row = batch.reviews.view(key)["rows"][1]
            assert row["risk"] == "repeat"
            batch.reviews.answer(key, member, row["decision"], "approve")
        assert batch.reviews.send(key, member) == "success"
    expected(batch, items)


def test_one_selection(batch):
    batch.host.respondents.add("helper")
    key, view, ids = batch.prepare()
    version = view["version"]
    groups = batch.reviews
    other_key, other, foreign = batch.prepare()
    for invalid in [[], [ids[0], ids[0]], ["unknown"], [foreign[0]], ids[::-1], [1], ["user1@example.test"]]:
        with pytest.raises(ValueError):
            groups.select(key, version, invalid)
    with pytest.raises(ValueError):
        groups.select(key, other["version"], ids)
    with pytest.raises(ValueError):
        groups.select(other_key, version, foreign)
    with pytest.raises(ValueError):
        groups.send(key, ids[0])
    batch.host.user = "reader"
    for person in ("reader", "helper"):
        batch.host.user = person
        batch.host.hidden = ("helper", "instruction-2")
        with pytest.raises(ValueError):
            groups.view(key)
        with pytest.raises(ValueError):
            groups.select(key, version, ids[:2])
    batch.host.hidden = None
    batch.host.user = "actor"
    origin = batch.host.authority
    for changed in (dict(owner="unrelated"), dict(work="chat/43/instance-b")):
        batch.host.authority = replace(origin, **changed)
        with pytest.raises(ValueError):
            groups.view(key)
        with pytest.raises(ValueError):
            groups.select(key, version, ids)
    batch.host.authority = origin
    groups.select(key, version, ids[1:])
    for member in ids:
        with pytest.raises(ValueError):
            batch.single().send(member)
        with pytest.raises(ValueError):
            batch.single().answer(member, view["rows"][0]["decision"], "approve")
    for member in (ids[0], ids[2]):
        with pytest.raises(ValueError):
            groups.send(key, member)
    assert batch.counts() == (0, 0, 0)
    assert groups.send(key, ids[1]) == "success"
    groups.select(key, version, ids[1:])
    with pytest.raises(ValueError):
        groups.select(key, version, ids)
    assert states(groups.view(key)) == ["excluded", "success", "ready"]


@pytest.mark.parametrize("winner", ["select", "cancel"])
def test_concurrent_decisions(batch, winner):
    host = batch.host
    host.respondents.add("helper")
    key, view, ids = batch.prepare()
    version = view["version"]
    host.user = "helper"
    with paused(batch, "competing", "select", key, version, ids[1:], factory=Batch) as pipe:
        host.user = "actor"

        def compete(connection, cursor, statement, *args):
            if statement.startswith("UPDATE mcp_action_history"):
                assert resume(pipe) == "locking"

        sa.event.listen(batch.engine, "after_cursor_execute", compete)
        try:
            if winner == "select":
                batch.reviews.select(key, version, ids[:2])
            else:
                batch.reviews.cancel(key)
        finally:
            sa.event.remove(batch.engine, "after_cursor_execute", compete)
        assert _receive(pipe) == "denied"
    groups = batch.reopen()
    if winner == "select":
        assert states(groups.view(key)) == ["ready", "ready", "excluded"]
        for member in ids[:2]:
            assert groups.send(key, member) == "success"
        assert batch.counts() == (2, 0, 2)
    else:
        assert groups.view(key)["stop"] == "cancelled"
        assert batch.counts() == (0, 0, 0)


def test_stale_selection_and_edit(batch):
    items = batch.items(files=True)
    groups = batch.reviews
    key, view, ids = batch.prepare(items)
    deadlines = [row["deadline"] for row in view["rows"]]
    batch.host.save(b"updated")
    with pytest.raises(ValueError):
        groups.select(key, view["version"], ids)
    changed = groups.view(key)
    assert "changed" in changed["rows"][0]["reasons"]
    batch.host.warnings = ()
    with pytest.raises(ValueError):
        groups.select(key, changed["version"], ids)
    changed = groups.view(key)
    assert states(changed) == ["review"] * 3
    groups.select(key, changed["version"], ids)
    assert groups.send(key, ids[0]) == "success"
    batch.host.save(b"again")
    with pytest.raises(ValueError):
        groups.send(key, ids[1])
    review = groups.view(key)
    assert review["rows"][1]["state"] == "review"
    assert [row["deadline"] for row in review["rows"]] == deadlines
    groups.edit(key, ids[1])
    with pytest.raises(ValueError):
        groups.replace(key, ids[1], items[1])
    with pytest.raises(ValueError):
        groups.answer(key, ids[1], review["rows"][1]["decision"], "approve")
    replacement = batch.items(files=True)[1]
    groups.replace(key, ids[1], replacement)
    new = groups.view(key)["rows"][1]
    assert new["deadline"] == deadlines[1]
    assert new["decision"] != review["rows"][1]["decision"]
    groups.answer(key, ids[1], new["decision"], "approve")
    assert groups.send(key, ids[1]) == "success"
    expected(batch, [items[0], replacement])


def test_verified_account_change(batch):
    accounts = Accounts(batch)
    key, view, ids = batch.prepare()
    old = [item["deadline"] for item in view["rows"]]
    accounts.save("new")
    batch.receiver.sender = "new@example.test"
    with pytest.raises(ValueError):
        batch.reviews.select(key, view["version"], ids)
    batch.reviews.change_sender(key, batch.items())
    new = batch.reviews.view(key)
    assert view["account"] != new["account"]
    assert view["sender"] != new["sender"] == "new@example.test"
    assert [item["deadline"] for item in new["rows"]] == old
    with pytest.raises(ValueError):
        batch.reviews.select(key, view["version"], ids)
    batch.reviews.select(key, new["version"], ids)
    batch.adapter._send = lambda exchange: Reply("success")
    assert batch.reviews.send(key, ids[0]) == "success"
    accounts.save("other")
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[1])
    with pytest.raises(ValueError):
        batch.reviews.change_sender(key, batch.items())


@pytest.mark.parametrize("stage", ["prepare", "select", "confirmed", "reserved", "departed", "received", "answer", "lost_answer"])
def test_interruption(batch, monkeypatch, stage):
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    groups = batch.reviews
    items = batch.items(files=True)
    intent = groups.issue(items)
    if stage == "prepare":
        with paused(batch, "writing", "create", intent, items, factory=Batch):
            pass
        with pytest.raises(ValueError):
            batch.host.open().review(items[0]["draft"])
        with pytest.raises(ValueError):
            batch.single().create(batch.single().issue(), items[0]["args"], items[0]["valid"], draft=items[0]["draft"])
    key = groups.create(intent, items)
    assert groups.create(intent, items) == key
    for invalid in (items[::-1], items[:2], [items[0]] * 3):
        with pytest.raises(ValueError):
            groups.create(intent, invalid)
    view = groups.view(key)
    ids = [r["id"] for r in view["rows"]]
    selected = ids[:2]
    if stage == "select":
        with paused(batch, "committed", "select", key, view["version"], selected, factory=Batch):
            pass
    groups.select(key, view["version"], selected)
    if stage == "confirmed":
        with paused(batch, "committed", "send", key, ids[0], factory=Batch):
            pass
    elif stage == "reserved":
        with paused(batch, "reserved", "send", key, ids[0], factory=Batch) as pipe:
            now += 61
            assert batch.reopen().send(key, ids[0]) == "success"
            assert resume(pipe, "stale") != "success"
    elif stage in ("departed", "received"):
        with paused(batch, stage, "send", key, ids[0], factory=Batch):
            pass
        now += 61
        result = batch.reopen().view(key)
        assert states(result) == ["unknown", "skipped", "excluded"] and result["stop"] == "unknown"
        for member in ids:
            with pytest.raises(ValueError):
                batch.reviews.send(key, member)
        assert batch.counts() == ((1, 0, 1) if stage == "received" else (0, 0, 0))
        return
    elif stage in ("answer", "lost_answer"):
        batch.receiver.responses = [question()]
        assert groups.send(key, ids[0]) == "service"
        decision = groups.view(key)["rows"][0]["decision"]
        with paused(batch, "committed", "answer", key, ids[0], decision, "ALLOW", factory=Batch):
            pass
        with pytest.raises(ValueError):
            groups.answer(key, ids[0], decision, "ALLOW")
        if stage == "lost_answer":
            batch.receiver.responses = [Reply("lost")]
            assert groups.send(key, ids[0]) == "unknown"
            with pytest.raises(ValueError):
                groups.send(key, ids[0], retry=True)
            assert batch.counts() == (1, 1, 0)
            assert states(groups.view(key)) == ["unknown", "skipped", "excluded"]
            return
        assert groups.send(key, ids[0]) == "success"
    else:
        assert groups.send(key, ids[0]) == "success"
    groups = batch.reopen()
    assert states(groups.view(key)) == ["success", "ready", "excluded"]
    assert groups.send(key, ids[1]) == "success"
    assert batch.counts() == (2, int(stage == "answer"), 2)


@pytest.mark.parametrize("stage", ["reserved", "departed", "received"])
def test_cancellation_after_reservation(batch, stage):
    key, ids = batch.choose()
    with paused(batch, stage, "send", key, ids[0], factory=Batch) as pipe:
        batch.reviews.cancel(key)
        resume(pipe)
    view = batch.reopen().view(key)
    assert view["stop"] == "cancelled"
    assert states(view)[1:] == ["skipped", "skipped"]
    if stage == "reserved":
        assert batch.counts() == (0, 0, 0)
    else:
        assert states(view)[0] == "success" and batch.counts() == (1, 0, 1)
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[1])


@pytest.mark.parametrize("outcome", ["accepted", "lost", "unknown", "unsent"])
def test_recovery_evidence(batch, outcome):
    groups = batch.reviews
    key, ids = batch.choose()
    batch.receiver.responses = [Reply(outcome)]
    first = groups.send(key, ids[0])
    assert first == {"accepted": "submitted", "lost": "unknown", "unknown": "unknown", "unsent": "failed"}[outcome]
    if outcome == "lost":
        assert groups.send(key, ids[0], retry=True) == "success"
        with pytest.raises(ValueError):
            groups.send(key, ids[0], retry=True)
        assert batch.counts() == (2, 0, 1)
        assert batch.initial()[0]["args"] == batch.initial()[1]["args"]
        assert groups.send(key, ids[1]) == "success"
        return
    view = batch.reopen().view(key)
    assert view["stop"] and states(view) == [first, "skipped", "skipped"]
    if outcome != "unsent":
        new, review, _ = batch.prepare()
        assert review["rows"][0]["risk"] == "possible"
        batch.reviews.cancel(new)
        batch.host.reply = "done"
        batch.reviews.status(key, ids[0])
        assert len(batch.host.checks) == 1
        later = batch.reopen().view(key)
        assert later["stop"] == view["stop"] and states(later) == ["success", "skipped", "skipped"]
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[1])
    fresh, untouched = batch.choose(batch.items()[1:])
    for member in untouched:
        assert batch.reviews.send(fresh, member) == "success"
    assert [item["args"]["to"] for item in batch.effects()] == ["user1@example.test", "user2@example.test"]


def test_limits_cleanup_and_membership(batch):
    items = batch.items(100)
    groups = batch.reviews
    for invalid in (batch.items(101), items + [items[0]], [items[0]] * 2, []):
        with pytest.raises(ValueError):
            groups.issue(invalid)
    items[0]["args"]["text"] = "a" * (4 * 1024 * 1024)
    with pytest.raises(ValueError):
        groups.issue(items)
    items = batch.items()
    single = batch.single()
    pending = single.create(single.issue(), items[0]["args"], items[0]["valid"])
    token = single.view(pending)["decision"]
    intent = groups.issue(items)
    key = groups.create(intent, items)
    view = groups.view(key)
    ids = [row["id"] for row in view["rows"]]
    for change in ("drop", "duplicate", "swap", "result", "approval"):
        with pytest.raises(StoreUnavailable), batch.store.write() as db:
            members = db["groups"][key]["members"]
            if change == "drop":
                members.pop()
            elif change == "duplicate":
                members[0] = members[1]
            elif change == "result":
                members[0]["state"] = "success"
            elif change == "approval":
                members[0]["approver"] = None
                members[0]["state"] = "ready"
            else:
                members.reverse()
    with _interrupt_flush(batch.engine, OSError()), pytest.raises(StoreUnavailable):
        groups.select(key, view["version"], ids)
    groups.select(key, view["version"], ids)
    with _interrupt_flush(batch.engine, OSError()), pytest.raises(StoreUnavailable):
        groups.send(key, ids[0])
    assert batch.counts() == (0, 0, 0)
    assert groups.send(key, ids[0]) == "success"
    single.cleanup()
    assert states(groups.view(key)) == ["success", "ready", "ready"]
    groups.cancel(key)
    single.cleanup()
    with pytest.raises(ValueError):
        groups.create(intent, items)
    with pytest.raises(ValueError):
        single.answer(pending, token, "approve")
    assert single.view(pending)["risk"] == "repeat"
    fresh, ids = batch.choose()
    batch.receiver.responses = [Reply("unknown")]
    assert groups.send(fresh, ids[0]) == "unknown"
    single.forget(batch.host.authority.binding)
    with pytest.raises(ValueError):
        groups.view(fresh)
    with batch.store.write() as db:
        assert not db.get("groups")
        assert "example.test" not in repr(db) and "instruction-" not in repr(db)
        assert any(r["state"] == "unknown" for r in db["attempts"].values())


def test_expired_selection(batch, monkeypatch):
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    key, view, ids = batch.prepare()
    now += 901
    with pytest.raises(ValueError):
        batch.reviews.select(key, view["version"], ids)
    result = batch.reviews.view(key)
    assert result["stop"] == "expired"
    assert [row["missing"] for row in result["rows"]] == ["review"] * 3
    assert batch.counts() == (0, 0, 0)


@pytest.mark.parametrize("ending", ["continue", "stop", "deny", "sign_in", "expire", "next_expired", "withdraw", "read_lost"])
def test_question_blocks_later_rows(batch, monkeypatch, ending):
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    host = batch.host
    host.respondents.add("helper")
    groups = batch.reopen(wait_seconds=100)
    items = batch.items(4)
    if ending == "next_expired":
        items[2]["valid"] = now + 5
    key, initial, ids = batch.prepare(items)
    host.user = "helper"
    groups.select(key, initial["version"], ids[:3])
    host.user = "actor"
    batch.receiver.responses = [Reply("success"), question(expires=now + 15)]
    assert groups.send(key, ids[0]) == "success"
    assert groups.send(key, ids[1]) == "service"
    first = groups.view(key)["rows"][1]
    assert first["expires"] == now + 15 and first["deadline"] == now + 100
    assert "ALLOW_ALWAYS" not in repr(first)
    with pytest.raises(ValueError):
        groups.answer(key, ids[1], first["decision"], "ALLOW_ALWAYS")
    host.user = "helper"
    hidden = groups.view(key)["rows"][1]
    assert hidden["question"] is hidden["decision"] is None
    with pytest.raises(ValueError):
        groups.answer(key, ids[1], first["decision"], "ALLOW")
    host.user = "actor"
    with pytest.raises(ValueError):
        groups.send(key, ids[2])
    with pytest.raises(ValueError):
        groups.select(key, first["decision"], ids[:3])
    now += 6
    groups = batch.reopen(wait_seconds=200)
    assert batch.prepare()[1]["rows"][0]["deadline"] == now + 200
    assert groups.view(key)["rows"][1]["deadline"] == first["deadline"]
    if ending == "continue":
        batch.receiver.responses = [question(2)]
        groups.answer(key, ids[1], first["decision"], "ALLOW")
        assert groups.send(key, ids[1]) == "service"
        groups = batch.reopen()
        second = groups.view(key)["rows"][1]
        assert second["deadline"] == first["deadline"] and second["decision"] != first["decision"]
        with pytest.raises(ValueError):
            groups.answer(key, ids[1], first["decision"], "ALLOW")
        groups.answer(key, ids[1], second["decision"], "ALLOW")
        assert groups.send(key, ids[1]) == groups.send(key, ids[2]) == "success"
        assert states(groups.view(key)) == ["success"] * 3 + ["excluded"]
        assert [item["continuation"]["requestState"] for item in batch.answers()] == ["ticket-1", "ticket-2"]
        assert batch.counts() == (3, 2, 3)
        return
    if ending == "deny":
        batch.receiver.responses = [Reply("unsent")]
        groups.answer(key, ids[1], first["decision"], "DENY")
        assert groups.send(key, ids[1]) == "failed"
        assert batch.answers()[0]["continuation"]["refusal"]
        assert groups.view(key)["stop"] == "refused"
    elif ending == "stop":
        groups.cancel(key)
    elif ending == "next_expired":
        groups.answer(key, ids[1], first["decision"], "ALLOW")
        assert groups.send(key, ids[1]) == "success"
    else:
        previous = host.authority
        if ending == "expire":
            now += 9
        if ending == "sign_in":
            host.authority = replace(previous, sign_in="different")
        if ending == "withdraw":
            host.respondents.remove("helper")
        if ending == "read_lost":
            host.hidden = ("helper", "instruction-2")
        with pytest.raises(ValueError):
            groups.answer(key, ids[1], first["decision"], "ALLOW")
        host.authority = previous
        host.respondents.add("helper")
        host.hidden = None
    with pytest.raises(ValueError):
        groups.send(key, ids[2])
    result = batch.reopen().view(key)
    assert result["stop"]
    assert states(result)[0] == "success" and states(result)[3] == "excluded"
    if ending == "next_expired":
        assert states(result)[1:3] == ["success", "expired"]
    else:
        assert states(result)[2] == "skipped"
    if ending == "expire":
        assert result["rows"][1]["missing"] == "service"
        assert result["rows"][1]["expires"] == first["expires"]
    assert batch.counts() == (2, int(ending in ("deny", "next_expired")), 1 + int(ending == "next_expired"))


@pytest.mark.parametrize("change", ["alias", "cc", "bcc", "list", "same", "exclude", "separate"])
def test_foreseen_overlap_needs_new_consent(batch, change):
    items = batch.items()
    one, two = [i["args"] for i in items[:2]]
    if change == "alias":
        batch.host.aliases[two["to"]] = one["to"]
    elif change in ("cc", "bcc"):
        two[change].append(one["to"])
    elif change == "list":
        two["to"] = "group@example.test"
    else:
        two.update(one)
        if change == "separate":
            two["work"] = ["different"]
    key, view, ids = batch.prepare(items)
    assert view["rows"][1]["overlap"] is (change != "separate")
    if change == "list":
        assert view["rows"][1]["recipients"][0]["unverified_members"] is True
    groups = batch.reviews
    groups.select(key, view["version"], ids[1:] if change == "exclude" else ids)
    if change != "exclude":
        assert groups.send(key, ids[0]) == "success"
    if change in ("separate", "exclude"):
        assert groups.send(key, ids[1]) == "success"
        return
    with pytest.raises(ValueError):
        groups.send(key, ids[1])
    current = groups.view(key)["rows"][1]
    assert current["state"] == "review" and current["risk"] == "repeat"
    with pytest.raises(ValueError):
        groups.send(key, ids[2])
    groups.cancel(key)
    assert batch.counts() == (1, 0, 1)


@pytest.mark.parametrize("outcome", ["unknown", "success", "unsent"])
def test_private_overlap(batch, outcome):
    key, ids = batch.choose()
    original = batch.host.authority
    batch.host.authority = replace(original, work="separate-private-job")
    single = batch.single()
    rival = single.create(single.issue(), batch.items()[0]["args"], time.time() + 100)
    single.answer(rival, single.view(rival)["decision"], "approve")
    exchange, token = single._reserve(rival, False)
    assert single._depart(rival, exchange, token)
    batch.host.authority = original
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[0])
    assert states(batch.reviews.view(key))[0] == "wait"
    batch.host.authority = replace(original, work="separate-private-job")
    batch.receiver.responses = [Reply(outcome)]
    single._finish(rival, token, exchange, batch.receiver.send(exchange))
    batch.host.authority = original
    view = batch.reopen().view(key)
    assert "separate-private-job" not in repr(view) and rival not in repr(view)
    row = view["rows"][0]
    assert row["risk"] == {"unknown": "possible", "success": "repeat", "unsent": "clear"}[outcome]
    if row["state"] == "review":
        batch.reviews.answer(key, ids[0], row["decision"], "approve")
    assert batch.reviews.send(key, ids[0]) == "success"


def test_same_operation_binds_typed_variant(batch):
    send = batch.host.raw["tools"]["send"]
    batch.host.raw["tools"]["send"] = {"selector": "version", "variants": [send | {"value": True}, send | {"value": 1}]}
    items = batch.items(2)
    items[0]["args"]["version"] = 1
    items[1]["args"]["version"] = True
    with pytest.raises(ValueError):
        batch.prepare(items)
    items[0]["args"]["version"] = True
    key, ids = batch.choose(items)
    assert batch.reviews.send(key, ids[0]) == "success"
    assert batch.effects()[0]["args"]["version"] is True


def test_lost_grant_at_boundary_and_reopened_account(batch):
    key, ids = batch.choose()
    host = batch.host
    original = host.authority
    batch.adapter._send = batch.receiver.send
    with paused(batch, "reserved", "send", key, ids[0], factory=Batch) as pipe:
        assert resume(pipe, "revoke") == "denied"
    host.authority = original
    assert batch.reopen().view(key)["stop"] == "withdrawn"
    assert batch.counts() == (0, 0, 0)


def test_restricted_after_change(batch):
    key, ids = batch.choose()
    assert batch.reviews.send(key, ids[0]) == "success"
    batch.host.mapping = False
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[1])
    batch.host.mapping = True
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[1])
    assert batch.reopen().view(key)["stop"] == "withdrawn"
    assert batch.counts() == (1, 0, 1)


def test_different_open_times(batch, monkeypatch):
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    groups = batch.reopen(wait_seconds=30)
    items = batch.items()
    single = batch.single()
    competitor = single.create(single.issue(), items[1]["args"], now + 300)
    single.answer(competitor, single.view(competitor)["decision"], "approve")
    exchange, token = single._reserve(competitor, False)
    assert single._depart(competitor, exchange, token)
    key, view, ids = batch.prepare(items)
    assert view["version"] is None and states(view) == ["review", "wait", "review"]
    now += 5
    single._finish(competitor, token, exchange, Reply("unsent"))
    view = groups.view(key)
    assert view["rows"][1]["deadline"] == now + 30
    groups.select(key, view["version"], ids)
    batch.receiver.responses = [Reply("success"), question()]
    assert groups.send(key, ids[0]) == "success"
    assert groups.send(key, ids[1]) == "service"
    now += 26
    view = groups.view(key)
    assert states(view) == ["success", "service", "expired"]
    groups.answer(key, ids[1], view["rows"][1]["decision"], "ALLOW")
    assert groups.send(key, ids[1]) == "success"
    assert groups.view(key)["stop"] == "expired"
    assert batch.counts() == (2, 1, 2)


def test_changed_file_while_service_waits(batch):
    key, ids = batch.choose(batch.items(2, files=True))
    batch.receiver.responses = [question()]
    groups = batch.reviews
    assert groups.send(key, ids[0]) == "service"
    old = groups.view(key)["rows"][0]
    batch.host.save(b"replaced")
    new = groups.view(key)["rows"][0]
    assert new["state"] == "review" and "changed" in new["reasons"]
    groups.answer(key, ids[0], new["decision"], "approve")
    again = groups.view(key)["rows"][0]
    assert again["state"] == "service" and again["decision"] != old["decision"]
    with pytest.raises(ValueError):
        groups.answer(key, ids[0], old["decision"], "ALLOW")
    groups.answer(key, ids[0], again["decision"], "ALLOW")
    assert groups.send(key, ids[0]) == "success"
    assert batch.counts() == (1, 1, 1)
    assert batch.effects()[0]["args"] == batch.initial()[0]["args"]


def legacy_reader(monkeypatch):
    from deerflow.mcp import action_store

    # Earlier installations used exactly this root-key check.
    validate = action_store._validate

    def legacy(rows, *counters):
        if set(rows) != {"serial", "floor", "actions", "attempts"}:
            raise StoreUnavailable()
        validate(rows, *counters)

    monkeypatch.setattr(action_store, "_validate", legacy)


def test_mixed_reader_and_restore(batch, monkeypatch):
    old = batch.single()
    items = batch.items(2)
    pending = old.create(old.issue(), items[0]["args"], items[0]["valid"])
    before = old.view(pending)
    key, ids = batch.choose(items)
    with monkeypatch.context() as saved:
        legacy_reader(saved)
        with pytest.raises(StoreUnavailable):
            old.send(ids[0])
        with pytest.raises(StoreUnavailable):
            ActionStore(batch.engine, "local", SECRET)
    assert old.view(pending) == before
    old.answer(pending, before["decision"], "approve")
    with batch.engine.begin() as conn:
        revision = conn.exec_driver_sql("SELECT revision FROM mcp_action_head").scalar_one()
        raw = conn.exec_driver_sql("SELECT payload FROM mcp_action_history").scalar_one()
    assert batch.reviews.send(key, ids[0]) == "success"
    with batch.engine.begin() as conn:
        conn.execute(sa.text("UPDATE mcp_action_head SET revision=:revision"), {"revision": revision})
        conn.execute(sa.text("UPDATE mcp_action_history SET payload=:body"), {"body": raw})
    with pytest.raises(StoreUnavailable):
        batch.reviews.send(key, ids[0])
    assert batch.counts() == (1, 0, 1)


def test_largest_input(batch):
    from deerflow.mcp.action_store import _encode

    items = batch.items(100)
    limit = 4 * 1024 * 1024
    items[0]["args"]["text"] += "z" * (limit - len(_encode(items)))
    assert len(_encode(items)) == limit
    start = time.perf_counter()
    key, view, ids = batch.prepare(items)
    prepared = time.perf_counter()
    size = _bytes(batch.engine)
    batch.engine.dispose()
    assert batch.reopen().view(key)["version"] == view["version"]
    resumed = time.perf_counter()
    batch.reviews.select(key, view["version"], ids[1:])
    assert batch.counts() == (0, 0, 0)
    print(batch.engine.dialect.name, size, prepared - start, resumed - prepared, time.perf_counter() - resumed)


def test_custody_is_atomic(batch):
    rows = batch.items(2, files=True)
    vault = batch.host.open().vault
    owner = batch.host.authority.binding
    first, second = [row["draft"] for row in rows]
    body = vault.read(owner, first)
    with pytest.raises(ValueError):
        vault.claim_many(owner, [(first, "a" * 64, body), (second, "b" * 64, b"wrong")])
    draft = rows[0]["draft"]
    rows[1]["draft"] = draft
    rows[1]["args"] = rows[0]["args"]
    with pytest.raises(ValueError):
        batch.reviews.issue(rows)
    assert batch.host.open().review(draft).files[0].content == b"old\0"
    with batch.store.write() as db:
        assert not db.get("groups")


def test_storage_at_capacity(batch):
    key, view, ids = batch.prepare()
    batch.reviews.select(key, view["version"], ids)
    with batch.store.write() as db:
        for i in range(1024):
            db["attempts"][f"earlier-{i}"] = dict(owner="other", state="unknown", seq=1, evidence=Evidence(None, None, None).record())
    view = batch.reopen().view(key)
    assert view["rows"][0]["risk"] == "possible"
    batch.reviews.answer(key, ids[0], view["rows"][0]["decision"], "approve")
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[0])
    assert batch.counts() == (0, 0, 0)


def test_wait_source(batch, monkeypatch):
    from deerflow.config import app_config

    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    data = {}

    def read(*, use_runtime_override):
        assert use_runtime_override is False
        return app_config.AppConfig.model_construct(**data)

    monkeypatch.setattr(app_config, "get_app_config", read)
    params = batch.store, batch.host, batch.adapter, batch.receiver.certify
    batch.reviews = Groups.from_installation(*params)
    first, _, _ = batch.prepare()
    data["action_review_wait_seconds"] = 50
    batch.reviews = Groups.from_installation(*params)
    assert batch.reviews.view(first)["rows"][0]["deadline"] == now + 259200
    assert batch.prepare()[1]["rows"][0]["deadline"] == now + 50


@pytest.mark.parametrize("complete", [True, False])
def test_only_work_attestation_varies(batch, complete):
    items = batch.items(2)
    items[1]["args"].update(to=items[0]["args"]["to"], work=["another"])
    batch.host.complete = complete
    key, view, ids = batch.prepare(items)
    assert view["rows"][1]["overlap"] is not complete
    batch.reviews.select(key, view["version"], ids)
    assert batch.reviews.send(key, ids[0]) == "success"
    if complete:
        assert batch.reviews.send(key, ids[1]) == "success"
    else:
        with pytest.raises(ValueError):
            batch.reviews.send(key, ids[1])
        assert batch.reviews.view(key)["rows"][1]["risk"] == "repeat"
    assert batch.counts() == (1 + int(complete), 0, 1 + int(complete))


def test_lost_visibility_after_fresh_approval(batch):
    host = batch.host
    host.respondents.add("second")
    groups = batch.reviews
    key, ids = batch.choose()
    host.warnings = ("changed",)
    host.user = "second"
    pending = groups.view(key)["rows"][0]
    groups.answer(key, ids[0], pending["decision"], "approve")
    host.user = "actor"
    host.hidden = ("second", "instruction-2")
    with pytest.raises(ValueError):
        groups.send(key, ids[0])
    host.hidden = None
    assert batch.reopen().view(key)["stop"] == "withdrawn"
    assert batch.counts() == (0, 0, 0)


def test_recheck_entire_review_after_adapter(batch):
    groups = batch.reviews
    key, ids = batch.choose()
    attest = groups.certify
    checks = 0

    def certify(*args):
        nonlocal checks
        checks += 1
        if checks == 2:
            batch.host.hidden = ("actor", "instruction-2")
        return attest(*args)

    groups.certify = certify
    with pytest.raises(ValueError):
        groups.send(key, ids[0])
    assert checks == 2 and batch.counts() == (0, 0, 0)
    batch.host.hidden = None
    assert batch.reopen().view(key)["stop"] == "withdrawn"


def test_sender_not_attested(batch):
    batch.receiver.sender = ""
    with pytest.raises(ValueError):
        batch.prepare()
    assert batch.counts() == (0, 0, 0)


def test_incomplete_preparation(batch, caplog):
    items = batch.items()
    items[1]["args"]["bcc"] = [""]
    groups = batch.reviews
    intent = groups.issue(items)
    with pytest.raises(ValueError):
        groups.create(intent, items)
    with batch.store.write() as db:
        assert not db["actions"] and not db["attempts"]
        ((key, group),) = db["groups"].items()
        assert not group["prepared"]
        ids = [a["key"] for a in group["members"]]
    with pytest.raises(ValueError):
        groups.view(key)
    for identifier in ids:
        with pytest.raises(ValueError):
            groups.send(key, identifier)
        with pytest.raises(ValueError):
            batch.single().send(identifier)
    assert batch.counts() == (0, 0, 0)
    assert "user0@example.test" not in caplog.text and key not in caplog.text


@pytest.mark.parametrize("round_number", [1, 2])
def test_delegate_loses_a_row_during_answer(batch, round_number):
    host = batch.host
    host.respondents.add("helper")
    key, ids = batch.choose()
    groups = batch.reviews
    host.warnings = ("changed",)
    host.user = "helper"
    row = groups.view(key)["rows"][0]
    certify = groups.certify
    checks = 0

    def withdraw(*args):
        nonlocal checks
        checks += 1
        if checks == round_number:
            host.hidden = ("helper", "instruction-2")
        return certify(*args)

    groups.certify = withdraw
    with pytest.raises(ValueError):
        groups.answer(key, ids[0], row["decision"], "approve")
    assert checks >= round_number
    host.hidden = None
    host.user = "actor"
    with pytest.raises(ValueError):
        batch.reopen().send(key, ids[0])
    assert batch.counts() == (0, 0, 0)


@pytest.mark.parametrize("change", [{"owner": "different"}, {"work": "other-chat"}])
def test_unrelated_read_cannot_cancel_a_selection(batch, change):
    key, ids = batch.choose()
    host = batch.host
    original = host.authority
    host.authority = replace(original, **change)
    with pytest.raises(ValueError):
        batch.reviews.view(key)
    host.authority = original
    groups = batch.reopen()
    assert groups.view(key)["stop"] is None
    assert groups.send(key, ids[0]) == "success"
    assert batch.counts() == (1, 0, 1)


def test_lost_access_before_the_next_send(batch):
    key, ids = batch.choose()
    assert batch.reviews.send(key, ids[0]) == "success"
    batch.host.allowed = False
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[1])
    batch.host.allowed = True
    assert batch.reopen().view(key)["stop"] == "withdrawn"
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[1])
    assert batch.counts() == (1, 0, 1)


@pytest.mark.parametrize("settled,reader", [(False, "helper"), (False, "winner"), (False, "removed"), (True, "actor")])
def test_winner_loses_a_row(batch, settled, reader):
    host = batch.host
    host.respondents.update(("winner", "helper"))
    key, view, ids = batch.prepare()
    groups = batch.reviews
    host.user = "winner"
    groups.select(key, view["version"], ids[:1])
    host.user = "actor"
    if settled:
        assert groups.send(key, ids[0]) == "success"
    host.hidden = ("winner", "instruction-2")
    host.user = reader
    if reader == "removed":
        host.user = "winner"
        host.hidden = None
        host.respondents.remove("winner")
    if settled:
        done = groups.view(key)
        assert done["stop"] is None
        assert states(done) == ["success", "excluded", "excluded"]
    else:
        with pytest.raises(ValueError):
            groups.view(key)
    host.user = "actor"
    host.hidden = None
    host.respondents.add("winner")
    again = batch.reopen().view(key)
    assert again["stop"] == (None if settled else "withdrawn")
    with pytest.raises(ValueError):
        batch.reviews.send(key, ids[0])
    assert batch.counts() == (int(settled), 0, int(settled))


@pytest.mark.parametrize("stage", ["proposed", "sent", "reserved"])
def test_changed_alias_proof_refreshes_consent(batch, stage):
    items = batch.items()
    key, view, ids = batch.prepare(items)
    deadlines = [row["deadline"] for row in view["rows"]]
    groups = batch.reviews
    if stage != "proposed":
        groups.select(key, view["version"], ids)
        assert groups.send(key, ids[0]) == "success"
    alias = {items[1]["args"]["to"]: items[0]["args"]["to"]}
    if stage == "reserved":
        submit = batch.adapter.submit

        def update(exchange, *, before_send):
            batch.host.aliases.update(alias)
            return submit(exchange, before_send=before_send)

        batch.adapter.submit = update
    else:
        batch.host.aliases.update(alias)
    if stage == "proposed":
        with pytest.raises(ValueError):
            groups.select(key, view["version"], ids)
        revised = batch.reopen().view(key)
        assert revised["version"] and revised["version"] != view["version"]
        assert [r["overlap"] for r in revised["rows"]] == [True, True, False]
        assert revised["stop"] is None and batch.counts() == (0, 0, 0)
        groups = batch.reviews
        groups.select(key, revised["version"], ids)
        assert groups.send(key, ids[0]) == "success"
    with pytest.raises(ValueError):
        groups.send(key, ids[1])
    later = batch.reopen().view(key)
    assert states(later) == ["success", "review", "ready"] and later["stop"] is None
    assert [row["deadline"] for row in later["rows"]] == deadlines
    assert later["rows"][1]["risk"] == "repeat" and batch.counts() == (1, 0, 1)
    batch.reviews.answer(key, ids[1], later["rows"][1]["decision"], "approve")
    for member in ids[1:]:
        assert batch.reviews.send(key, member) == "success"
    expected(batch, items)


def test_recipient_name_is_part_of_the_review(batch):
    items = batch.items()
    items[1]["args"]["bcc"] = ["audit@example.test"]
    key, view, ids = batch.prepare(items)
    batch.host.people["audit@example.test"] = "New display"
    groups = batch.reviews
    with pytest.raises(ValueError):
        groups.select(key, view["version"], ids[:1])
    again = groups.view(key)
    assert batch.counts() == (0, 0, 0) and again["version"] != view["version"]
    assert again["rows"][1]["recipients"][-1]["name"] == "New display"
    groups.select(key, again["version"], ids[:1])
    assert groups.send(key, ids[0]) == "success"
    expected(batch, items[:1])


def test_dimension_limits(batch):
    host = batch.host
    host.respondents.update("person-" + str(i) for i in range(99))
    items = batch.items(1)
    items[0]["args"]["cc"] = [f"copy{i}@example.test" for i in range(255)]
    key, view, ids = batch.prepare(items)
    row = view["rows"][0]
    assert len(row["required"]) == 100 and len(row["recipients"]) == 256
    host.respondents.add("overflow")
    with pytest.raises(ValueError):
        batch.reviews.select(key, view["version"], ids)
    host.respondents.remove("overflow")
    items[0]["args"]["bcc"] = ["extra@example.test"]
    with pytest.raises(ValueError):
        batch.prepare(items)
    items[0]["args"]["bcc"] = []
    assert batch.counts() == (0, 0, 0)
    batch.reviews.select(key, view["version"], ids)
    assert batch.reviews.send(key, ids[0]) == "success"
    expected(batch, items)


def test_comparison_limit(batch, monkeypatch):
    batch.host.respondents.update("person-" + str(i) for i in range(99))
    items = batch.items(100)
    for item in items:
        item["args"]["cc"] = [f"copy{i}@example.test" for i in range(255)]
    key, _, ids = batch.prepare(items)
    with batch.store.write() as db:
        for i in range(1024):
            db["serial"] += 1
            db["attempts"][f"prior-{i}"] = dict(owner="other", state="unknown", seq=db["serial"], evidence=Evidence(None, None, None).record())
    calls = 0
    compare = Evidence.separate

    def count(proof, old):
        nonlocal calls
        calls += 1
        return compare(proof, old)

    monkeypatch.setattr(Evidence, "separate", count)
    batch.engine.dispose()
    start = time.perf_counter()
    view = batch.reopen().view(key)
    elapsed = time.perf_counter() - start
    assert calls == 100 * 1024 + 4950
    assert len(view["rows"]) == 100 and all(r["overlap"] and r["risk"] == "possible" and len(r["required"]) == 100 and len(r["recipients"]) == 256 for r in view["rows"])
    print("full review", batch.engine.dialect.name, _bytes(batch.engine), calls, elapsed)
    with pytest.raises(ValueError):
        batch.reviews.select(key, view["version"], ids)
    assert batch.counts() == (0, 0, 0)


def test_legacy_reopen_after_reclaim(batch, monkeypatch):
    single = batch.single()
    pending = single.create(single.issue(), batch.items()[0]["args"], time.time() + 600)
    before = single.view(pending)
    key, ids = batch.choose()
    batch.reviews.cancel(key)
    single.cleanup()
    legacy_reader(monkeypatch)
    batch.engine.dispose()
    old = Reviews(ActionStore(batch.engine, "local", SECRET), batch.host, batch.adapter)
    assert old.view(pending) == before
    with pytest.raises(ValueError):
        old.send(ids[0])
    old.answer(pending, before["decision"], "approve")
    assert old.send(pending) == "success"
    assert batch.counts() == (1, 0, 1)

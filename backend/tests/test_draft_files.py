"""An offline receiver must get the reviewed bytes even after replacement."""

import json
import time
from contextlib import contextmanager
from dataclasses import replace
from threading import RLock
from types import SimpleNamespace

import pytest
from _attachment_fields import arguments, inline, pack, revision

from deerflow.mcp.draft_files import Authority, Drafts, Revision, Route
from deerflow.mcp.draft_vault import Vault
from deerflow.mcp.tool_descriptions import parse_descriptions
from deerflow.runtime.result_history import Contribution, Read
from deerflow.sandbox.file_material import GAP, Location, capture


@pytest.fixture(autouse=True)
def signed_in():
    from deerflow.mcp.service_questions import catalogue_account

    token = catalogue_account.set(("connection", "signed-in"))
    try:
        yield
    finally:
        catalogue_account.reset(token)


class Request:
    name = "send"


class Host:
    route = Route("post", "https://post.test/api", "connection", "account", "send")
    authority = Authority("owner", "actor", "chat", "signed-in", route)
    allowed = True
    current = "a"
    contract = "pinned-v1"
    schema = {"type": "object", "properties": {"to": {"type": "string", "x-mcp-header": "Recipient"}}}

    def __init__(self, root):
        self.revoked = set()
        self.lock = RLock()
        self.data = root / "data"
        self.data.mkdir()
        control = root / "control"
        control.mkdir(mode=0o700)
        self.location = Location(self.data, "note", "owner", (self.data.stat().st_dev, self.data.stat().st_ino), control.stat().st_ino)
        self.raw = pack()
        self.item = Revision(self.route, self.contract, "one", "a", b"remote", Contribution(frozenset({Read("r", "d", "c", "inspect")}), False))
        self.save(b"old\0", Contribution(frozenset(), False))
        self.directory = root / "private"
        self.directory.mkdir(mode=0o700)

    def save(self, value, origin=GAP):
        path = self.data / "note"
        path.unlink(missing_ok=True)
        path.write_bytes(value)
        capture(self.location, value, origin, None)

    def open(self):
        return Drafts(Vault(self.directory), self)

    def authorize(self):
        if not self.allowed:
            raise ValueError
        return self.authority

    def local(self, key):
        if not self.allowed or key != "note":
            raise ValueError
        return self.location

    @contextmanager
    def admission(self, authority, files):
        with self.lock:
            if self.authorize() != authority or any((file.key, file.version) in self.revoked for file in files):
                raise ValueError
            yield

    def revision(self, route, contract, item, version):
        if not self.allowed or contract != self.contract:
            raise ValueError
        return self.item

    def latest(self, route, item):
        return self.current

    def qualified(self, route, contract, coverage, schema, outgoing):
        return route == self.route and contract == "pinned-v1" and coverage == parse_descriptions(pack(), "post").coverage and schema == Host.schema

    def checkpoint(self):
        catalog = SimpleNamespace(entry=lambda service: object(), descriptions={"post": parse_descriptions(self.raw, "post")})
        definition = SimpleNamespace(enabled=True, url=self.authority.route.destination, service_connection=dict(service_id="post", connection_id="connection"), store_for_use=lambda: SimpleNamespace(catalog=catalog))
        return definition, Request(), self.schema


@pytest.mark.parametrize("work", ["chat", "schedule"])
def test_review_after_restart(tmp_path, work):
    host = Host(tmp_path)
    host.authority = replace(host.authority, work=work)
    flow = host.open()
    files = [flow.local("note"), flow.remote("pinned-v1", "one", "a")]
    args = arguments(inline(b"old\0"), revision())
    draft = flow.prepare("first", args, files, time.time() + 300)
    before = flow.review(draft)
    host.save(b"old\0")
    host.current = "b"
    flow = host.open()
    view = flow.review(draft)
    assert view.changes == ("changed", "changed")
    assert [file.content for file in view.files] == [b"old\0", b"remote"]
    assert not view.files[0].source.unknown and view.files[1].source.reads
    assert flow.local("note").source.unknown
    for old in (None, before):
        with pytest.raises(ValueError):
            flow.take(draft, args, original=old)
    ready = flow.take(draft, args, original=view)
    host.save(b"new")
    host.current = "c"
    assert json.loads(ready) == args
    with pytest.raises(ValueError):
        flow.take(draft, args, original=view)


def test_no_stale_choice(tmp_path):
    host = Host(tmp_path)
    flow = host.open()
    first = flow.local("note")
    host.save(b"next")
    args = arguments(inline(b"old\0"))
    draft = flow.prepare("v1", args, [first], time.time() + 300)
    warning = flow.review(draft)
    host.save(b"last")
    with pytest.raises(ValueError):
        flow.take(draft, args, original=warning)
    host.allowed = False
    with pytest.raises(ValueError):
        flow.review(draft)
    host.allowed = True
    deadline = flow.retire(draft)
    with pytest.raises(ValueError):
        flow.prepare("v2", args, [flow.local("note")], deadline)
    with pytest.raises(ValueError):
        flow.review(draft)


@pytest.mark.parametrize("change", ["recipient", "message", "name", "metadata", "unknown", "schema", "missing", "wrong-version", "mapping", "other-owner", "actor", "work", "account", "destination", "sign-in", "retired", "question"])
def test_recheck_waiting_call(tmp_path, change):
    host = Host(tmp_path)
    flow = host.open()
    args = arguments(inline(b"old\0"), revision())
    draft = flow.prepare("v1", args, [flow.local("note"), flow.remote("pinned-v1", "one", "a")], time.time() + 300)
    view = flow.review(draft)
    if change == "recipient":
        args["to"] = "writer"
    elif change == "message":
        args["text"] = "another"
    elif change in {"name", "metadata"}:
        args["files"][0]["mime" if change == "metadata" else "name"] = "different"
    elif change == "unknown":
        args["another"] = []
    elif change == "schema":
        host.schema = {"type": "object"}
    elif change == "missing":
        (host.data / "note").unlink()
        assert flow.review(draft).changes[0] == "unavailable"
    elif change == "wrong-version":
        host.item = replace(host.item, version="b")
    elif change == "mapping":
        del host.raw["tools"]["send"]["fields"]["files"]["items"]["delivery"]
    elif change in {"actor", "work", "other-owner", "sign-in"}:
        field = {"other-owner": "owner", "sign-in": "sign_in"}.get(change, change)
        host.authority = replace(host.authority, **{field: "other"})
        with pytest.raises(ValueError):
            flow.review(draft)
    elif change in {"account", "destination"}:
        host.authority = replace(host.authority, route=replace(host.route, **{change: "other"}))
    elif change == "retired":
        flow.retire(draft)
    elif change == "question":
        from deerflow.mcp.service_questions import catalogue_account

        catalogue_account.set(("connection", "fresh-login"))
    with pytest.raises(ValueError):
        host.open().take(draft, args, original=view)


def test_mixed_mutable_and_wrong_proof(tmp_path):
    host = Host(tmp_path)
    flow = host.open()
    first = flow.local("note")
    pinned = flow.remote("pinned-v1", "one", "a")
    for part in (revision(revision=None), revision(revision="b"), revision(item="two")):
        with pytest.raises(ValueError):
            flow.prepare("first", arguments(inline(first.content), part), [first, pinned], time.time() + 300)
    host.item = replace(host.item, version="b")
    with pytest.raises(ValueError):
        flow.remote("pinned-v1", "one", "a")


def test_reissue_after_edit(tmp_path):
    host = Host(tmp_path)
    flow = host.open()
    first = flow.local("note")
    deadline = time.time() + 300
    draft = flow.prepare("first", arguments(inline(first.content)), [first], deadline)
    host.save(b"replacement")
    deadline2 = flow.retire(draft)
    assert deadline2 == deadline
    second = flow.local("note")
    args = arguments(inline(second.content), inline(second.content))
    edited = flow.prepare("second", args, [second, second], deadline2)
    result = flow.review(edited)
    assert result.names == ("doc", "doc") and all(file.source.unknown for file in result.files)
    assert json.loads(flow.take(edited, args)) == args


def test_contract_does_not_transfer_to_another_mapping(tmp_path):
    host = Host(tmp_path)
    flow = host.open()
    file = flow.remote("pinned-v1", "one", "a")
    fields = host.raw["tools"]["send"]["fields"]["files"]["items"]
    fields["fields"]["other"] = fields["fields"].pop("revision")
    fields["delivery"]["revision"] = "other"
    call = revision()
    call["other"] = call.pop("revision")
    with pytest.raises(ValueError):
        flow.prepare("v", arguments(call), [file], time.time() + 60)


def test_wrong_endpoint(tmp_path):
    host = Host(tmp_path)
    flow = host.open()
    checkpoint = host.checkpoint()
    checkpoint[0].url = "https://elsewhere.test"
    host.checkpoint = lambda: checkpoint
    with pytest.raises(ValueError):
        flow.prepare("v", arguments(inline(b"old\0")), [flow.local("note")], time.time() + 60)


@pytest.mark.parametrize("race", ["latest", "grant", "retire", "withdraw"])
def test_admission_after_wait(tmp_path, race):
    host = Host(tmp_path)
    flow = host.open()
    files = [flow.local("note"), flow.remote("pinned-v1", "one", "a")]
    args = arguments(inline(files[0].content), revision())
    draft = flow.prepare("v", args, files, time.time() + 60)
    if race == "latest":

        def latest(*_):
            host.save(b"later")
            return "a"

        host.latest = latest
    elif race == "withdraw":
        host.save(b"replacement")
        host.revoked.add(("note", files[0].version))
        assert flow.local("note").content == b"replacement"
    else:

        def qualify(*_):
            if race == "grant":
                host.allowed = False
            else:
                flow.retire(draft)
            return True

        host.qualified = qualify
    with pytest.raises(ValueError):
        if race in {"retire", "withdraw"}:
            flow.review(draft)
        else:
            flow.take(draft, args)


def test_contract_cannot_substitute_bytes(tmp_path):
    host = Host(tmp_path)
    flow = host.open()
    files = [flow.local("note"), flow.remote("pinned-v1", "one", "a")]
    args = arguments(inline(files[0].content), revision())

    def substitute(route, contract, digest, schema, outgoing):
        outgoing["files"][0] = inline(b"unreviewed")
        return True

    host.qualified = substitute
    with pytest.raises(ValueError):
        flow.prepare("one", args, files, time.time() + 60)


def test_mapping_removed_while_waiting(tmp_path):
    host = Host(tmp_path)
    flow = host.open()
    args = arguments(revision())
    handle = flow.prepare("one", args, [flow.remote("pinned-v1", "one", "a")], time.time() + 60)

    def latest(*_):
        del host.raw["tools"]["send"]["fields"]["files"]["items"]["delivery"]
        return "a"

    host.latest = latest
    with pytest.raises(ValueError):
        flow.take(handle, args)

"""Compare separately admitted calls against one installation's outstanding work."""

import time
from base64 import b64decode
from copy import deepcopy
from dataclasses import replace

import pytest
from _attachment_fields import inline
from _recovery_fields import arguments
from test_draft_files import signed_in as signed_in
from test_protected_calls import Service, plan

from deerflow.mcp.attempt_store import Store
from deerflow.mcp.protected_calls import Calls, Records
from deerflow.mcp.service_questions import catalogue_account
from deerflow.mcp.tool_descriptions import _digest

# The issuing system's register. A correction still settles the same balance.
REGISTER = {"R17": ("balance-7", b"line 17"), "R23": ("balance-7", b"corrected line 17"), "R41": ("balance-9", b"line 41")}


class Desk(Service):
    def __init__(self, root, person):
        root.mkdir()
        super().__init__(root)
        self.authority = replace(self.authority, owner=person, actor=person, work=f"desk-{person}")
        self.location = replace(self.location, owner=person)
        self.directory_entries = {"staff": ("u1", "u2"), "direct": ("u1",), "forward": ("u2",), "external": ("u3",)}
        self.attested = {}
        tools = self.raw["tools"]
        tools["forward"] = deepcopy(tools["send"])
        tools["debit"] = {
            "effect": "add",
            "fields": {"work": tools["send"]["fields"]["work"], "receipt": {"type": "string", "role": "data"}, "key": tools["send"]["fields"]["key"]},
            "recovery": {"effect": "debit", "work": ["work"], "retry": {"field": "key", "seconds": 300}},
        }

    def checkpoint(self):
        definition, request, schema = super().checkpoint()
        request.name = self.authority.route.tool
        return definition, request, schema

    def local(self, key):
        if key == "enclosure" and self.allowed:
            return replace(self.location, name=key)
        return super().local(key)

    def certify(self, args, draft=None):
        """Issue records from the register and directory, independently of configured input paths."""
        route = self.authority.route
        work = tuple(args["work"])
        targets = ()
        people = ()
        covered = all(key in REGISTER for key in work)
        comparison = None
        if route.tool != "debit":
            targets = (args["to"], *args["cc"], *args["bcc"])
            if all(address in self.directory_entries for address in targets):
                people = tuple(user for address in targets for user in self.directory_entries[address])
            view = self.open().review(draft)
            comparison = view.comparison
            actual = [b64decode(part["data"], validate=True) for part in args["files"]]
            assert actual == [item.content for item in view.files]
            covered = covered and actual == [REGISTER[key][1] for key in work] and args["text"] == "Statement enclosed"
        obligations = tuple(REGISTER[key][0] for key in work) if covered else ()
        definition, _, schema = self.checkpoint()
        rules = definition.store_for_use().catalog.descriptions["post"]
        action = _digest([[rules.coverage, rules.trust, schema], args, args])
        call = _digest([action, comparison, "v1"])
        self.attested[route, call] = Records(route, call, obligations, people, work, targets)

    def evidence(self, route, digest, work, targets):
        return self.attested.get((route, digest))


@pytest.fixture
def desks(tmp_path):
    shared = tmp_path / "attempts"
    first, second = Desk(tmp_path / "left", "finch"), Desk(tmp_path / "right", "lark")
    return Calls(Store.create(shared), first), Calls(Store(shared), second)


def statement(calls, ref, *, content=None, extra=None, **changes):
    host = calls.host
    data = REGISTER[ref][1] if content is None else content
    host.save(data)
    flow = host.open()
    args = arguments(inline(data, name=f"{ref}.dat")) | {"work": [ref], "to": "staff", "text": "Statement enclosed"} | changes
    files = [flow.local("note")]
    if extra:
        payload = REGISTER[extra][1]
        (host.data / "enclosure").write_bytes(payload)
        files.append(flow.local("enclosure"))
        args["files"].append(inline(payload, name=f"{extra}.dat"))
        args["work"].append(extra)
    deadline = time.time() + 300
    draft = flow.prepare(ref, args, files, deadline)
    host.certify(args, draft)
    return calls.propose(args, deadline, draft=draft), args, draft


def pending(calls):
    handle, args, draft = statement(calls, "R17")
    assert calls.submit(handle, args, draft=draft) == "lost"
    assert len(calls.host.sent) == len(calls.host.effects) == 1
    assert calls.host.sent[0]["files"] == [inline(b"line 17", name="R17.dat")]
    return handle, args, draft


@pytest.mark.parametrize(
    "reference,changes,risk",
    [
        ("R41", {}, "clear"),
        ("R23", {}, "possible"),
        ("R41", {"content": b"line 17"}, "possible"),
        ("R41", {"text": "Also collect balance 7"}, "possible"),
        ("R41", {"work": ["R41", "R17"]}, "possible"),
        ("R41", {"extra": "R17"}, "possible"),
        ("R41", {"work": ["missing"]}, "possible"),
        ("R17", {"to": "external"}, "clear"),
        ("R17", {"to": "external", "cc": ["direct"]}, "possible"),
        ("R17", {"to": "external", "bcc": ["forward"]}, "possible"),
        ("R17", {"to": "external", "cc": ["unknown"]}, "possible"),
    ],
)
def test_different_tool_same_mailbox(desks, reference, changes, risk):
    first, second = desks
    pending(first)
    host = second.host
    host.authority = replace(host.authority, route=replace(host.route, tool="forward"))
    host.directory_entries["staff"] = ("u2", "u4")
    key, args, draft = statement(second, reference, **changes)
    assert second.assess(key, args, draft=draft).risk == risk
    if risk == "possible":
        with pytest.raises(ValueError):
            second.submit(key, args, draft=draft)
        assert not host.sent and not host.effects
    else:
        assert second.submit(key, args, draft=draft) == "lost"
        assert len(host.sent) == len(host.effects) == 1
    assert not host.checks and not first.host.checks


def test_account_grant_does_not_grant_access_to_another_desk(desks):
    first, second = desks
    key, args, draft = pending(first)
    own, same, private = statement(second, "R17")
    assert same == args and second.assess(own, same, draft=private).risk == "possible"
    for caller, other, foreign, local in ((first, own, private, draft), (second, key, draft, private)):
        with pytest.raises(ValueError):
            caller.host.open().review(foreign)
        with pytest.raises(ValueError):
            caller.assess(other, args, draft=local)
        with pytest.raises(ValueError):
            caller.status(other, args, draft=local)
        with pytest.raises(ValueError):
            caller.cancel(other)
        assert not caller.host.checks
    assert not second.host.sent
    first.status(key, args, draft=draft)
    assert first.host.checks == [{"attempt": key}]
    assert second.assess(own, same, draft=private).risk == "clear"


def test_payment_compares_the_balance_not_its_receipt_address(desks):
    first, second = desks
    pending(first)
    host = second.host
    host.authority = replace(host.authority, route=replace(host.route, tool="debit"))
    debit = {"work": ["R17"], "receipt": "staff"}
    host.certify(debit)
    key = plan(second, debit)
    assert second.assess(key, debit).risk == "clear"
    assert second.submit(key, debit) == "lost"
    changed = {**debit, "receipt": "external"}
    host.certify(changed)
    assert second.assess(plan(second, changed), changed).risk == "possible"
    assert len(host.sent) == len(host.effects) == 1


@pytest.mark.parametrize("verified", [False, True])
def test_reconnected_account_cannot_borrow_old_assurance(desks, verified):
    first, second = desks
    pending(first)
    host = second.host
    if verified:
        host.authority = replace(host.authority, route=replace(host.route, account="other-account"))
    else:
        host.qualify = lambda *_: None
    host.authority = replace(host.authority, sign_in="reconnected")
    token = catalogue_account.set((host.route.connection, "reconnected"))
    try:
        key, args, draft = statement(second, "R41", to="external")
        assert second.assess(key, args, draft=draft).risk == "possible"
    finally:
        catalogue_account.reset(token)
    assert not host.sent and not host.checks


def test_one_pending_delivery_is_enough_even_when_another_is_disjoint(desks):
    first, second = desks
    pending(first)
    key, args, draft = statement(second, "R41")
    assert second.submit(key, args, draft=draft) == "lost"
    for ref in ("R23", "R41"):
        key, args, draft = statement(second, ref)
        assert second.assess(key, args, draft=draft).risk == "possible"
    assert len(first.host.effects) == len(second.host.effects) == 1


def test_same_documents_lose_distinction_without_work_mapping(desks):
    first, second = desks
    pending(first)
    for expected in ("clear", "possible"):
        key, args, draft = statement(second, "R41")
        assert second.assess(key, args, draft=draft).risk == expected
        if expected == "clear":
            del second.host.raw["tools"]["send"]["recovery"]["work"]

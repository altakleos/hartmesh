"""Offline service questions for checked actions."""

import json
from dataclasses import replace

import pytest

from deerflow.mcp.action_questions import Adapter, Exchange, Reply, Scope
from deerflow.mcp.draft_files import Route
from deerflow.mcp.service_questions import MAX_CHOICES, MAX_REQUEST_STATE, MAX_ROUNDS

ROUTE = Route("library", "https://index.test", "branch", "librarian", "publish")
CALL = Exchange(ROUTE, "attempt-a", b'{"collection":"rare"}')
ALLOW = Scope("once", "consent")
DENY = Scope("once", "refusal")
STAFF = dict(company=True, admin=False, now=30)
ADMIN = STAFF | dict(admin=True)


def _reply(*values):
    options = [{"const": value, "title": f"Choose {value}"} for value in values]
    schema = {"properties": {"selection": {"title": "Review", "oneOf": options}}}
    request = {"method": "elicitation/create", "params": {"message": "Release the catalogue?", "requestedSchema": schema}}
    result = {"resultType": "input_required", "inputRequests": {"private-key": request}, "requestState": "opaque"}
    return Reply("question", result, before_effect=True)


def _open(adapter, reply, **overrides):
    return adapter.question(reply, **(dict(number=1, retry=False, now=25) | overrides))


def test_whole_words_and_attested_duration_are_independent_of_refusal():
    scopes = {"ALLOW": ALLOW, "DENY": DENY, "DeNy-ALWAYS": DENY, "always_allow": ALLOW, "permanent": Scope("lasting", "refusal"), "alwaysmore": ALLOW}
    adapter = Adapter(ROUTE, lambda _: None, lambda route, value: scopes[value])
    question = _open(adapter, _reply(*scopes))
    ordinary = adapter.view(question, **STAFF)
    assert [c["value"] for c in ordinary["choices"]] == ["ALLOW", "DENY", "alwaysmore"]
    assert (ordinary["title"], ordinary["message"]) == ("Review", "Release the catalogue?")
    assert all(secret not in json.dumps(ordinary) for secret in ("private-key", "opaque", "ALWAYS", "permanent", "always_allow"))
    full = adapter.view(question, **ADMIN)
    assert full == adapter.view(question, **(STAFF | dict(company=False)))
    assert [c["value"] for c in full["choices"]] == list(scopes)
    assert full["choices"][2] == dict(value="DeNy-ALWAYS", label="Choose DeNy-ALWAYS", kind="decline", duration="lasting", decision="refusal")
    for value in ("permanent", "always_allow", "DeNy-ALWAYS"):
        assert adapter.answer(question, value, **ADMIN)["refusal"] == (value != "always_allow")
        with pytest.raises(ValueError):
            adapter.answer(question, value, **STAFF)


def test_json_round_freezes_each_declaration_and_requires_a_current_match():
    original = Adapter(ROUTE, lambda _: None, lambda route, value: ALLOW if value != "missing" else None)
    question = json.loads(json.dumps(_open(original, _reply("RELEASE", "DENY", "missing", "ALLOW"))))
    for replacement in (None, DENY, Scope("lasting", "consent"), Scope("invalid", "consent"), Scope("once", "invalid"), True):
        restored = Adapter(ROUTE, lambda _: None, lambda route, value, current=replacement: current if value == "RELEASE" else ALLOW)
        assert [c["value"] for c in restored.view(question, **ADMIN)["choices"]] == ["ALLOW"]
        for value in ("RELEASE", "DENY", "missing", "invented", True):
            with pytest.raises(ValueError):
                restored.answer(question, value, **ADMIN)
    other = Adapter(replace(ROUTE, account="visitor"), lambda _: None, lambda *_: ALLOW)
    with pytest.raises(ValueError):
        other.view(question, **ADMIN)


def test_question_requires_proof_of_no_effect_and_both_attempts_on_retry():
    adapter = Adapter(ROUTE, lambda _: None, lambda *_: ALLOW)
    reply = _reply("ALLOW")
    for unverified in (replace(reply, before_effect=False), replace(reply, before_effect=1), replace(reply, outcome="success")):
        with pytest.raises(ValueError):
            _open(adapter, unverified)
    with pytest.raises(ValueError):
        _open(adapter, reply, retry=True)
    assert _open(adapter, replace(reply, covers_both=True), retry=True)["number"] == 1


def test_service_deadline_and_round_cap():
    adapter = Adapter(ROUTE, lambda _: None, lambda *_: ALLOW)
    reply = _reply("ALLOW")
    question = _open(adapter, replace(reply, expires=30), number=MAX_ROUNDS)
    assert question["number"] == MAX_ROUNDS
    assert adapter.view(question, **(STAFF | dict(now=29)))["choices"]
    with pytest.raises(ValueError):
        adapter.view(question, **STAFF)
    with pytest.raises(ValueError):
        adapter.answer(question, "ALLOW", **STAFF)
    for expires in (25, "100", float("nan"), float("inf"), False):
        with pytest.raises(ValueError):
            _open(adapter, replace(reply, expires=expires))
    for number in (False, 0, MAX_ROUNDS + 1):
        with pytest.raises(ValueError):
            _open(adapter, reply, number=number)


def test_rejects_unsupported_forms_and_oversized_state():
    adapter = Adapter(ROUTE, lambda _: None, lambda *_: ALLOW)
    reply = _reply("ALLOW")
    for change in (dict(requestState=""), dict(requestState="x" * (MAX_REQUEST_STATE + 1)), dict(resultType="complete"), dict(inputRequests={}), dict(content="bad"), dict(isError=True)):
        with pytest.raises(ValueError):
            _open(adapter, replace(reply, result=reply.result | change))
    for bad in (_reply(), _reply("A", "A"), _reply(*map(str, range(MAX_CHOICES + 1)))):
        with pytest.raises(ValueError):
            _open(adapter, bad)


def test_scope_failures_and_untrusted_expiry_stay_private():
    def declare(route, value):
        if value == "MAYBE":
            raise RuntimeError("opaque")
        return ALLOW

    adapter = Adapter(ROUTE, lambda _: "success", declare)
    reply = _reply("ALLOW", "MAYBE")
    reply.result.update(expires=25, covers_both=True, before_effect=True)
    question = _open(adapter, reply)
    assert question["expires"] is None
    assert [choice["value"] for choice in adapter.view(question, **ADMIN)["choices"]] == ["ALLOW"]
    with pytest.raises(ValueError):
        _open(adapter, reply, retry=True)
    with pytest.raises(ValueError):
        _open(adapter, replace(reply, before_effect=False))
    assert adapter.submit(CALL, before_send=lambda: None).outcome == "unknown"


def test_explicit_refusal_forwards_exact_answer_once_without_inferring_effect():
    events = []

    def send(exchange):
        events.append(exchange)
        if exchange.continuation is None:
            return _reply("DENY")
        raise TimeoutError("opaque")

    def stop():
        raise PermissionError

    adapter = Adapter(ROUTE, send, lambda *_: DENY)
    reply = adapter.submit(CALL, before_send=lambda: events.append("release"))
    continuation = adapter.answer(_open(adapter, reply), "DENY", **STAFF)
    assert continuation == {"requestState": "opaque", "inputResponses": {"private-key": {"action": "accept", "content": {"selection": "DENY"}}}, "refusal": True}
    exchange = replace(CALL, continuation=continuation, attempt="attempt-b", round_number=1)
    assert adapter.submit(exchange, before_send=lambda: events.append("release")).outcome == "unknown"
    assert events == ["release", CALL, "release", exchange]
    assert "opaque" not in repr(exchange) + repr(reply)
    assert len({candidate.digest for candidate in (CALL, replace(CALL, retry=True), replace(CALL, attempt="attempt-b"), exchange)}) == 4
    assert exchange.digest != replace(exchange, round_number=2).digest
    for invalid in (replace(exchange, retry=True), replace(exchange, route=replace(ROUTE, destination="https://other.test"))):
        with pytest.raises(ValueError):
            adapter.submit(invalid, before_send=lambda: events.append("unexpected"))
    with pytest.raises(PermissionError):
        adapter.submit(exchange, before_send=stop)
    assert len(events) == 4
    for proof, outcome in ((True, "unsent"), (False, "unknown")):
        another = Adapter(ROUTE, lambda _, evidence=proof: replace(_reply("ALLOW"), before_effect=evidence), lambda *_: ALLOW)
        assert another.submit(exchange, before_send=lambda: None).outcome == outcome


def test_incomplete_exchange_cannot_reach_handoff_or_receiver():
    events = []
    adapter = Adapter(ROUTE, events.append, lambda *_: DENY)
    refusal = adapter.answer(_open(adapter, _reply("DENY")), "DENY", **STAFF)
    for changes in (dict(requestState=""), dict(inputResponses={}), dict(refusal=False)):
        with pytest.raises(ValueError):
            adapter.submit(replace(CALL, continuation=refusal | changes, round_number=1), before_send=lambda: events.append("released"))
    for changes in (dict(payload=b""), dict(attempt=""), dict(retry=1), dict(round_number=1), dict(continuation=refusal)):
        with pytest.raises(ValueError):
            adapter.submit(replace(CALL, **changes), before_send=lambda: events.append("released"))
    assert events == []


def test_a_conflicting_declaration_never_turns_allow_into_refusal():
    adapter = Adapter(ROUTE, lambda _: None, lambda *_: DENY)
    question = _open(adapter, _reply("ALLOW", "ALWAYS_ALLOW", "DENY_ALLOW"))
    assert [choice["value"] for choice in adapter.view(question, **ADMIN)["choices"]] == ["DENY_ALLOW"]

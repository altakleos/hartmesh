"""Provider rules applied to the arguments and complete results of synthetic tools."""

import json

import pytest

from deerflow.mcp.tool_descriptions import DescriptionError, classify, parse_descriptions, trusts_result

READ = {"effect": "lookup", "fields": {}, "trust": "internal"}
TEXT = {"type": "string", "role": "text"}
KEY = {"type": "integer", "role": "reference"}
ACK = {"content": [{"type": "text", "text": "Stored"}]}
FIXED = {"trust": "fixed", "receipts": [ACK]}
PEOPLE = {"role": "data", "type": "array", "required": False, "default": [], "items": {"role": "data", "type": "object", "fields": {"address": {"role": "recipient", "type": "string"}}}}
CREATE = {"effect": "add", "fields": {"people": PEOPLE}, **FIXED}
FIND = {"effect": "lookup", "fields": {"number": KEY}}
EDIT = {"effect": "change", "fields": {"key": KEY, "people": PEOPLE}, **FIXED, "lookup": {"tool": "find", "from": "key", "to": "number", "recipients": ["row", "members"]}}


def parse(**tools):
    return parse_descriptions({"version": 1, "service_id": "studio", "tools": tools}, "studio")


@pytest.mark.parametrize("patch", [{"version": True}, {"version": 2}, {"service_id": "other"}, {"tools": []}, {"extra": "hidden"}])
def test_invalid_envelope(patch):
    with pytest.raises(DescriptionError) as exc:
        parse_descriptions({"version": 1, "service_id": "studio", "tools": {}, **patch}, "studio")
    assert "hidden" not in str(exc.value)


def test_tool_boundary_and_fault_privacy():
    data = parse(**{"bad\nname": READ, "read": READ, "write": {"selector": "kind", "variants": [{"value": "new", **CREATE}, {"value": "old", **EDIT, "trust": "hidden"}]}})
    assert list(data.tools) == ["read"]
    assert "hidden" not in repr(data.faults) and "bad" not in repr(data.faults)
    assert data.faults[1].field == "variants[1].trust"
    assert classify(data, "write", {"kind": "new"}).status == "faulty"
    assert classify(None, "x", {}, faulty=True).status == "faulty"
    assert classify(None, "x", {}).status == classify(data, "x", {}).status == "undescribed"
    assert trusts_result(classify(data, "read", {}), ACK)
    assert not trusts_result(classify(data, "write", {"kind": "new"}), ACK)


def test_exact_selector_and_units():
    variants = [{"value": False, **READ}, {"value": 0, "effect": "send", "fields": {"fee": {"role": "amount", "type": "integer", "unit": "cent"}}}]

    def load():
        return parse(ledger={"selector": "mode", "variants": variants})

    rules = load()
    assert classify(rules, "ledger", {"mode": False}).effect == "lookup"
    charge = classify(rules, "ledger", {"mode": 0, "fee": 12})
    assert charge.effect == "send" and charge.operation.fields["fee"].unit == "cent"
    assert classify(rules, "ledger", {"mode": 2}).status == "undescribed"
    for args, reason in [({}, "missing-selector"), ({"mode": "0"}, "selector-type"), ({"mode": 0.0}, "selector-type"), ({"mode": 0}, "missing-field"), ({"mode": 0, "fee": False}, "wrong-type")]:
        result = classify(rules, "ledger", args)
        assert (result.status, result.reason) == ("malformed", reason)
    variants[1]["fields"]["fee"]["unit"] = "credit"
    assert classify(load(), "ledger", {"mode": 0, "fee": 12}).operation.fields["fee"].unit == "credit"
    assert charge.operation.fields["fee"].unit == "cent"
    variants[1]["value"] = False
    assert load().faults


def test_no_trusted_fallback_or_implicit_defaults():
    args = {"people": [{"address": "member"}]}
    data = parse(create=CREATE)
    for inputs in [{}, {"people": []}]:
        result = classify(data, "create", inputs)
        assert result.effect == "add" and trusts_result(result, ACK)
    assert classify(data, "create", args).effect == "send"
    data_only = {**PEOPLE, "items": {**PEOPLE["items"], "fields": {"address": TEXT}}}
    other = parse(create={**CREATE, "fields": {"people": data_only}})
    assert classify(other, "create", args).effect == "add"
    unspecified = parse(create={**CREATE, "fields": {"people": {k: v for k, v in PEOPLE.items() if k != "default"}}})
    assert classify(unspecified, "create", {}).reason == "unknown-recipients"
    for inputs in [{"people": None}, {"people": [{}]}, {"people": [{"address": "member", "note": "private"}]}]:
        result = classify(data, "create", inputs)
        assert result.status == "malformed" and not trusts_result(result, ACK)
    assert result.field == "people[0]" and result.reason == "unknown-field"
    direct = parse(post={"effect": "send", "fields": {"body": TEXT, "to": TEXT}, "trust": "internal"})
    result = classify(direct, "post", {"body": "sample", "to": "group", "draft": 14})
    assert result.status == "malformed" and not trusts_result(result, ACK)


def test_existing_recipients_and_missing_dependencies():
    for tools in [{"find": FIND}, {}, {"find": {**FIND, "extra": 1}}, {"find": EDIT}]:
        for args in [{"key": 7}, {"key": 7, "people": []}, {"key": 7, "people": [{"address": "someone"}]}]:
            result = classify(parse(edit=EDIT, **tools), "edit", args)
            assert result.status == "lookup" and not trusts_result(result, ACK)
            assert result.effect == ("send" if args.get("people") else EDIT["effect"])
            assert result.lookup.tool == "find" and result.lookup.arguments == {"number": 7}
            assert result.lookup.recipients == ("row", "members")
    alternate = {**EDIT, "lookup": {**EDIT["lookup"], "tool": "show", "value": "single", "to": "ref"}}
    search = {"selector": "mode", "variants": [{"value": "single", **FIND, "fields": {"ref": KEY}}]}
    result = classify(parse(edit=alternate, show=search), "edit", {"key": 7})
    assert result.lookup.tool == "show" and result.lookup.arguments == {"mode": "single", "ref": 7}
    assert result.reason == "lookup-required" and "single" not in repr(result)
    assert classify(parse(edit=EDIT), "edit", {"key": None}).status == "malformed"


@pytest.mark.parametrize(
    "invalid",
    [
        {**CREATE, "receipts": []},
        {**CREATE, "receipts": [{}]},
        {**CREATE, "trust": "internal"},
        {**CREATE, "receipts": [{"content": [{"type": "text"}]}]},
        {**CREATE, "fields": {"a": {"role": "amount", "type": "integer"}}},
        {**CREATE, "fields": {"a": {**TEXT, "unknown": "value"}}},
        {**CREATE, "fields": {"a": {**TEXT, "default": "unspecified"}}},
        {**CREATE, "fields": {"a": {**PEOPLE, "default": False}}},
        {**EDIT, "lookup": {**EDIT["lookup"], "service": "other"}},
        {"selector": "a", "variants": [{"value": False, **READ, "fields": {"a": TEXT}}]},
    ],
)
def test_unsupported_rules_discard_tool(invalid):
    assert parse(write=invalid).faults


def test_trust_is_per_operation_and_exact():
    base = {"content": [*ACK["content"], {"type": "text", "text": "Receipt"}], "structuredContent": {"ok": True, "items": [1, 2]}}
    first = parse(post={**CREATE, "receipts": [ACK, base]})
    match = classify(first, "post", {})
    assert trusts_result(match, {**base, "structuredContent": {"items": [1, 2], "ok": True}})
    for changed in [
        {"content": [{"type": "text", "text": "Stored."}]},
        {**ACK, "structuredContent": {}},
        {"content": [*ACK["content"], {"type": "image", "data": "AA==", "mimeType": "image/png"}]},
        {**base, "content": base["content"][::-1]},
        {**base, "structuredContent": {"items": [1, 2], "ok": 1}},
        {**base, "structuredContent": {"items": [1.0, 2], "ok": True}},
        {**base, "other": "note"},
    ]:
        assert not trusts_result(match, changed)
    assert not trusts_result(match, ACK, error=True)
    assert not trusts_result(classify(parse(read=READ), "read", {}), ACK, error=True)
    assert not trusts_result(classify(parse(read={"effect": "lookup", "fields": {}}), "read", {}), ACK)
    assert first.trust != parse(post=CREATE).trust
    assert first.coverage == parse(post=CREATE).coverage != parse().coverage
    base["structuredContent"].clear()
    assert not trusts_result(match, base)


def test_nullable_lists_do_not_imply_empty_or_replace_an_existing_reference():
    lists = {**PEOPLE, "nullable": True}
    data = parse(
        create={**CREATE, "fields": {"people": lists}},
        edit={**EDIT, "fields": {"people": lists, "key": KEY}},
        find={**FIND, "lookup": {"tool": "find", "from": "number", "to": "number", "recipients": ["members"]}},
    )
    assert classify(data, "create", {"people": None}).reason == "unknown-recipients"
    edit = classify(data, "edit", {"people": None, "key": 0})
    assert edit.status == "lookup" and edit.reason == "dependent-lookup"
    assert not trusts_result(edit, ACK)


def test_notification_default_is_applied_only_to_omitted_field():
    spec = {"type": "boolean", "role": "notify", "required": False, "default": False}
    data = parse(add={"effect": "add", "fields": {"notify": spec}})
    args = {}
    assert classify(data, "add", args).effect == "add" and args == {}
    assert classify(data, "add", {"notify": True}).effect == "send"
    assert classify(data, "add", {"notify": 0}).status == "malformed"


@pytest.mark.parametrize("role", ["recipient", "reference"])
def test_invalid_default_disables_sibling_operations(role):
    bad = {"type": "string", "role": role, "required": False, "default": ""}
    rules = parse(actions={"selector": "mode", "variants": [{"value": 1, **READ}, {"value": 2, **CREATE, "fields": {"id": bad}}]}, independent=READ)
    assert list(rules.tools) == ["independent"]
    assert rules.faults[0].field == "variants[1].fields[0].default"
    assert classify(rules, "actions", {"mode": 1}).status == "faulty"


def test_digests_include_accepted_arguments_and_lookup_rules():
    amount = {"role": "amount", "type": "integer", "required": False, "unit": "cent"}
    before = parse(totals=READ)
    after = parse(totals={**READ, "fields": {"amount": amount}})
    assert not trusts_result(classify(before, "totals", {"amount": 4}), ACK)
    assert trusts_result(classify(after, "totals", {"amount": 4}), ACK)
    for old, new in [
        (before, after),
        (after, parse(totals={**READ, "fields": {"amount": {**amount, "default": 0}}})),
        (parse(add=CREATE), parse(add={**CREATE, "fields": {"people": {**PEOPLE, "nullable": True}}})),
        (parse(edit=EDIT), parse(edit={**EDIT, "lookup": {**EDIT["lookup"], "to": "alternate"}})),
    ]:
        assert old.coverage != new.coverage
        assert old.trust != new.trust
    explicit = parse(totals={**READ, "fields": {"amount": {**amount, "nullable": False}}})
    assert (after.coverage, after.trust) == (explicit.coverage, explicit.trust)


def test_large_catalogue():
    tools = {f"command_{i}": [READ, FIND, CREATE, EDIT][i % 4] for i in range(400)}
    value = {"version": 1, "service_id": "studio", "tools": tools}
    encoded = json.dumps(value, indent=2).encode()
    assert 65536 < len(json.dumps(value, separators=(",", ":")).encode()) < len(encoded) < 262144
    data = parse_descriptions(json.loads(encoded), "studio")
    assert not data.faults and len(data.tools) == 400

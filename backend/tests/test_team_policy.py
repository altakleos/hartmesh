"""Permissions are independent cells. Review role changes without reading a roster."""

import hashlib
import json
from dataclasses import FrozenInstanceError

import pytest

from deerflow.access.team_policy import PolicyError, default_policy, parse, preview

ACTIONS = ("create", "rename", "add", "remove", "promote", "demote", "move", "receive")
CELLS = [(action, role) for action in ACTIONS for role in ("member", "manager")] + [("promote_self", "member")]


def table(**overrides):
    actions = {action: {"manager": True, "member": False} for action in ACTIONS}
    actions["promote_self"] = {"member": False}
    for action, roles in overrides.items():
        actions[action].update(roles)
    return {"version": 1, "actions": actions}


def rules(**overrides):
    return parse(json.dumps(table(**overrides)))


def with_responses(**overrides):
    data = table()
    data["version"] = 2
    for decision in ("answer", "accept_work"):
        data["actions"][decision] = {"member": True, "manager": True}
    for action, roles in overrides.items():
        data["actions"][action].update(roles)
    return data


def with_notes(**overrides):
    data = with_responses()
    data["version"] = 3
    for action in ("change_note", "remove_note"):
        data["actions"][action] = {"member": False, "manager": True}
    for action, roles in overrides.items():
        data["actions"][action].update(roles)
    return data


def test_fresh_policy_and_older_formats_have_distinct_note_permissions():
    initial = default_policy()
    assert json.loads(initial.text) == with_notes()
    assert initial == parse(json.dumps(with_notes(), indent=4))
    assert initial.text == json.dumps(with_notes(), sort_keys=True, separators=(",", ":"))
    assert initial.digest == hashlib.sha256(initial.text.encode()).hexdigest()
    for data in [table(remove={"member": True}), with_responses(answer={"manager": False})]:
        prior = parse(json.dumps(data))
        for action in ("change_note", "remove_note"):
            assert initial.allows(action, "manager") and not initial.allows(action, "member")
            assert not prior.allows(action, "manager") and not prior.allows(action, "member")


@pytest.mark.parametrize("action", ["change_note", "remove_note"])
@pytest.mark.parametrize("role", ["member", "manager"])
def test_required_note_grants(action, role):
    data = with_notes()
    for invalid in (0, "true", None, [], {}):
        data["actions"][action][role] = invalid
        with pytest.raises(PolicyError):
            parse(json.dumps(data))
    del data["actions"][action][role]
    with pytest.raises(PolicyError):
        parse(json.dumps(data))
    del data["actions"][action]
    with pytest.raises(PolicyError):
        parse(json.dumps(data))


def test_format_three_is_exact():
    for data in (dict(with_notes(), version=2), dict(with_notes(), version=4), with_notes(remove_note={"owner": True})):
        with pytest.raises(PolicyError):
            parse(json.dumps(data))
    raw = json.dumps(with_notes())
    with pytest.raises(PolicyError, match="Duplicate"):
        parse(raw.replace('"change_note":', '"change_note": {}, "change_note":'))


def test_response_permissions_are_opt_in_for_an_existing_installation():
    initial = default_policy(version=2)
    assert json.loads(initial.text) == with_responses()
    prior = rules()
    grants = tuple((action, role) for action in ("accept_work", "answer") for role in ("manager", "member"))
    assert preview(initial, 2, prior).lost == preview(prior, 1, initial).gained == grants
    for act, role in grants:
        assert not prior.allows(act, role) and initial.allows(act, role)
        changed = parse(json.dumps(with_responses(**{act: {role: False}})))
        assert preview(initial, 1, changed).lost == ((act, role),)
    for invalid in (dict(with_responses(), version=1), dict(with_responses(), version=3), with_responses(answer={"manager": 1}), with_responses(accept_work={"member": None})):
        with pytest.raises(PolicyError):
            parse(json.dumps(invalid))
    for action in ("answer", "accept_work"):
        data = with_responses()
        del data["actions"][action]["member"]
        with pytest.raises(PolicyError):
            parse(json.dumps(data))


def test_initial_rules_and_normalization():
    policy = default_policy(legacy=True)
    assert json.loads(policy.text) == table()
    assert policy.version == 1 and policy == rules()
    assert policy.digest == hashlib.sha256(policy.text.encode()).hexdigest()
    assert not policy.allows("promote_self", "manager")
    assert not policy.allows("rename", "admin")
    assert not policy.allows("rename", None)
    assert not policy.allows("leave", "manager")
    with pytest.raises(FrozenInstanceError):
        policy.text = ""


@pytest.mark.parametrize(("action", "role"), CELLS)
def test_each_permission_changes_independently_in_both_directions(action, role):
    initial = default_policy(legacy=True)
    other = rules(**{action: {role: role == "member"}})
    for act, held in CELLS:
        expected = held == "manager"
        assert initial.allows(act, held) is expected
        assert other.allows(act, held) is (not expected if (act, held) == (action, role) else expected)
    disabled, enabled = (other, initial) if role == "manager" else (initial, other)
    grant = preview(disabled, 1, enabled)
    revoke = preview(enabled, 2, disabled)
    assert grant.gained == revoke.lost == ((action, role),)
    assert grant.lost == revoke.gained == ()


@pytest.mark.parametrize("raw", [None, b"{}", "", "[]", "null", "{}", "{", "[" * 4000, '{"version":1,"version":1}', '{"actions":{"a":1,"a":2}}', "NaN"])
def test_bad_document(raw):
    with pytest.raises(PolicyError):
        parse(raw)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(version=True),
        lambda d: d.update(version=1.0),
        lambda d: d.update(version=2),
        lambda d: d.pop("version"),
        lambda d: d.update(extra=False),
        lambda d: d.update(actions=[]),
        lambda d: d["actions"].update(leave={}),
        lambda d: d["actions"].pop("rename"),
        lambda d: d["actions"]["promote_self"].update(manager=False),
        lambda d: d["actions"]["rename"].pop("manager"),
        lambda d: d["actions"]["rename"].update(owner=False),
        lambda d: d["actions"]["rename"].update(member=1),
        lambda d: d["actions"]["rename"].update(member=None),
        lambda d: d["actions"]["rename"].update(member="false"),
        lambda d: d["actions"].update(rename=False),
    ],
)
def test_no_implicit_grants_or_ignored_rules(change):
    data = table()
    change(data)
    with pytest.raises(PolicyError):
        parse(json.dumps(data))


@pytest.mark.parametrize("key", ["version", "create", "member"])
def test_duplicate_at_every_level_even_with_same_value(key):
    raw = json.dumps(table())
    marker = json.dumps(key) + ":"
    duplicate = {"version": "1", "create": json.dumps(table()["actions"]["create"]), "member": "false"}[key]
    with pytest.raises(PolicyError):
        parse(raw.replace(marker, marker + duplicate + "," + marker, 1))


def test_review_binds_both_rulesets_and_revision():
    initial = default_policy(legacy=True)
    candidate = rules(add={"member": True})
    changed = rules(remove={"member": True})
    review = preview(initial, 4, candidate)
    assert review.active == initial and review.candidate == candidate and review.revision == 4
    assert review == preview(rules(), 4, parse(candidate.text))
    assert review != preview(initial, 5, candidate)
    assert review != preview(changed, 4, candidate)
    assert review != preview(initial, 4, changed)
    for bad in (True, 1.0, 0, -1):
        with pytest.raises(PolicyError):
            preview(initial, bad, candidate)


def test_exchange_needs_both_grants_and_handover_needs_neither():
    both = rules(promote={"member": True})
    member = rules(promote={"member": True, "manager": False})
    review = preview(both, 1, member)
    assert review.before.mutual_promotion and not review.after.mutual_promotion
    assert not review.after.self_promotion and review.after.promote == ("member",)
    assert "each other" in " ".join(review.before.warnings)
    assert "each other" not in " ".join(review.after.warnings)
    review = preview(rules(promote_self={"member": True}), 2, rules(promote={"manager": False}))
    assert review.before.self_promotion and not review.after.self_promotion and not review.after.promote
    assert "successor" in " ".join(review.warnings)
    assert "identity" in " ".join(review.warnings)


def test_ordinary_rights_after_demotion_or_return():
    ordinary = {"manager": False, "member": True}
    first = rules(rename=ordinary)
    second = rules(rename=ordinary, demote={"manager": False}, add=ordinary)
    review = preview(first, 1, second)
    assert review.before.demote == ("manager",) and review.before.member_only == ("rename",)
    assert review.before.readmission_after_removal == (("manager", "manager"),)
    assert review.after.readmission_after_removal == (("manager", "member"),)
    assert review.after.member_only == ("rename", "add")
    assert not review.after.demote
    third = rules(rename=ordinary, demote={"manager": False}, remove={"manager": False})
    after = preview(second, 2, third).after
    assert not after.readmission_after_removal
    assert after.readmission_after_departure == ("manager",)
    assert any("voluntary" in w and "rename" in w for w in after.warnings)
    fourth = rules(add={"manager": False})
    after = preview(third, 3, fourth).after
    assert not after.readmission_after_departure and not after.readmission_after_removal


def test_creation_and_each_end_of_a_move():
    candidate = rules(create={"member": True, "manager": False}, receive={"manager": False, "member": True}, move={"member": True})
    review = preview(default_policy(), 3, candidate)
    assert review.before.moves == (("manager", "manager"),)
    assert review.after.moves == (("member", "member"), ("manager", "member"))
    assert review.after.create == ("member",)
    assert review.after.manager_only == ("rename", "add", "remove", "promote", "demote")
    assert "new team" in " ".join(review.after.warnings)
    assert not preview(candidate, 4, rules(move={"manager": False})).after.moves


def test_all_combinations_of_distinct_and_shared_roles_for_readmission_and_moves():
    for first in ((), ("manager",), ("member",), ("member", "manager")):
        for second in ((), ("manager",), ("member",), ("member", "manager")):
            outgoing = {role: role in first for role in ("member", "manager")}
            incoming = {role: role in second for role in ("member", "manager")}
            candidate = rules(move=outgoing, receive=incoming, remove=outgoing, add=incoming)
            report = preview(default_policy(), 1, candidate).after
            pairs = tuple((a, b) for a in first for b in second)
            assert report.moves == pairs
            assert report.readmission_after_removal == pairs
            assert report.readmission_after_departure == second

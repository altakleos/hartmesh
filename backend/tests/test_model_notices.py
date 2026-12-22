"""Model administration as seen through live routing snapshots."""

from dataclasses import replace
from datetime import timedelta

import pytest
from test_model_key_states import NOW, _no_states, seed, state  # noqa: F401 -- fixture
from test_model_line import key, lists, row  # noqa: F401 -- fixture

from deerflow.config import company_keys, key_states
from deerflow.config.app_config import AppConfig
from deerflow.config.company_keys import KeyRef

SLOT = "SYNTHETIC_ROUTING_SLOT"
MAIN = KeyRef("provider", SLOT)
OWN = KeyRef("company", "first-key")


def snapshot(config):
    from app.gateway.provider_keys.model_notices import Overview

    return Overview(config, company_keys.held(), key_states.held_states(), key_states.noted())


def notices(config):
    return snapshot(config).summary()["notices"]


def seven(data):
    return data.configure(*(row(f"option-{i}", SLOT) for i in range(7)))


def silence(n, subject=MAIN):
    return state(subject, "not_answering", model=f"model-option-{n}")


@pytest.mark.parametrize("subject", [MAIN, OWN])
@pytest.mark.parametrize("kind", key_states.KINDS)
@pytest.mark.parametrize("model", [None, "model-option-1"])
def test_classification(lists, subject, kind, model):  # noqa: F811
    seven(lists)
    lists.hold(key(OWN.ref, 1, "model-option-1"))
    issue = state(subject, kind, model=model)
    result = notices(seed(issue))
    if kind == "at_limit":
        expected = subject.kind + "_key_limit"
    elif kind == "refused":
        expected = "provider_key_unanswered" if subject == MAIN else "company_key_refused"
    elif kind == "gone" and model:
        expected = "model_gone"
    elif subject == MAIN and not model:
        expected = "provider_key_unanswered"
    else:
        expected = None
    assert [n["kind"] for n in result] == ([expected] if expected else [])
    if result:
        item = result[0]
        assert item["since"] == NOW and item["asks"]
        assert item["models"] == (["option-1"] if model or subject == OWN else [f"option-{i}" for i in range(7)])
        assert item["key"] == {"kind": subject.kind, "model_provider": "openai", **({"id": OWN.ref} if subject == OWN else {})}
        assert SLOT not in str(result)
    assert notices(seed()) == []


def test_shared_key_collapse_and_default_fallback(lists):  # noqa: F811
    seven(lists)
    (issue,) = notices(seed(state(MAIN)))
    assert issue["kind"] == "provider_key_limit" and len(issue["models"]) == 7 and issue["nobody_can_reply"]
    all_down = seed(*(silence(i) for i in range(7)))
    (issue,) = notices(all_down)
    assert issue["kind"] == "provider_key_unanswered" and len(issue["models"]) == 7
    assert issue["nobody_can_reply"] and all(not item["answered_by"] for item in issue["meanwhile"])
    some = seed(silence(1), silence(2))
    assert not some.answers("option-1") and not some.answers("option-2") and notices(some) == []
    default_down = seed(silence(0), silence(1))
    result = snapshot(default_down).summary()
    assert not result["asks_for_administrator"]
    (single,) = result["notices"]
    assert single["kind"] == "default_unanswered" and not single["nobody_can_reply"]
    assert single["meanwhile"] == [{"model": "option-0", "answered_by": "option-2", "through": {"kind": "provider", "model_provider": "openai"}}]
    assert not single["asks"]
    assert notices(seed()) == []


@pytest.mark.parametrize("shared", [False, True])
def test_partial_recovery_starts_a_new_incident_when_silence_returns(lists, shared):  # noqa: F811
    lists.configure(row("option-0", SLOT), row("option-1", SLOT))
    if shared:
        lists.hold(key(OWN.ref, 1, "model-option-0"))
    first = silence(0)
    second = replace(silence(0, OWN) if shared else silence(1), began_at=NOW + timedelta(minutes=5))
    (original,) = notices(seed(first, second))
    assert original["kind"] == ("default_unanswered" if shared else "provider_key_unanswered")
    assert original["kind"] not in {item["kind"] for item in notices(seed(first))}
    (renewed,) = notices(seed(first, replace(second, began_at=NOW + timedelta(minutes=30))))
    assert original["since"] == renewed["since"] == NOW
    assert original["id"] != renewed["id"]


@pytest.mark.parametrize("offset", [5, -5])
def test_default_notice_recurs_with_a_separately_reported_limit(lists, offset):  # noqa: F811
    lists.configure(row("option-0", SLOT), row("option-1", SLOT))
    lists.hold(key(OWN.ref, 1, "model-option-0"))
    silent = silence(0, OWN)

    def blocked(minutes):
        limit = replace(state(MAIN), began_at=NOW + timedelta(minutes=minutes))
        view = snapshot(seed(silent, limit))
        alerts = {item["kind"]: item for item in view.summary()["notices"]}
        assert alerts.keys() == {"default_unanswered", "provider_key_limit"}
        default = alerts["default_unanswered"]
        assert default["asks"] and default["since"] == NOW
        incident = next(item for item in view.incidents() if item.kind == "default_unanswered")
        assert [target.key for target in view.targets(incident)] == [OWN]
        return default["id"]

    original = blocked(offset)
    assert notices(seed(silent)) == []
    assert blocked(30) != original


def test_offline_key_uses_the_name_of_the_matching_public_row(lists):  # noqa: F811
    lists.configure(row("option-1", SLOT))
    own = key(OWN.ref, 1, "model-option-1", "unmatched")
    lists.hold(own)
    (issue,) = notices(lists.hold(replace(own, key=None)))
    assert issue["kind"] == "company_key_unreadable"
    assert issue["models"] == ["option-1", "unmatched"]


def test_offline_key_resolves_other_ids_for_the_same_model(lists, monkeypatch):  # noqa: F811
    lists.configure(row("option-1", SLOT))
    monkeypatch.setitem(company_keys.held().providers["openai"].same_as, "alias", "openai:model-option-1")
    own = key(OWN.ref, 1, "alias")
    (issue,) = notices(lists.hold(replace(own, key=None)))
    assert issue["models"] == ["option-1"]


def test_inflight_checks_split_when_only_the_binding_changes(lists):  # noqa: F811
    lists.configure(row("option-1", SLOT))
    own = key(OWN.ref, 1, "model-option-1")

    def target(item):
        return key_states.target_of_key(lists.hold(item), OWN)

    old = target(own)
    assert key_states._joins(target(own), old)
    assert not key_states._joins(target(replace(own, key="another-value")), old)
    assert not key_states._joins(target(replace(own, address="https://another.example/v1")), old)


def test_limits_group_per_key_and_recovery_renews_id(lists):  # noqa: F811
    seven(lists)
    first = state(MAIN, model="model-option-1")
    second = replace(first, model="model-option-2", began_at=NOW + timedelta(minutes=1))
    (original,) = notices(seed(first, second))
    (again,) = notices(seed(second, first))
    assert original == again and original["models"] == ["option-1", "option-2"] and original["since"] == NOW
    assert not notices(seed())
    (renewed,) = notices(seed(replace(first, began_at=second.began_at)))
    assert renewed["id"] != original["id"]
    assert notices(seed(state(MAIN), first))[0]["id"] == notices(seed(state(MAIN)))[0]["id"]


def test_key_detail_tracks_priority_and_no_alert_for_idle_or_local_silence(lists):  # noqa: F811
    seven(lists)
    lists.hold(key(OWN.ref, 1, "model-option-1", "model-option-2"))
    assert snapshot(seed()).key_state(OWN) == "working"
    down = snapshot(seed(silence(1, OWN), silence(2, OWN)))
    assert down.key_state(OWN) == "not_answering" and not down.summary()["notices"]
    key_states.hold_notes([OWN])
    assert snapshot(seed(silence(1, OWN), silence(2, OWN))).key_state(OWN) == "turns_away"
    for problem in ("refused", "at_limit"):
        assert snapshot(seed(state(OWN, problem))).key_state(OWN) == problem
    unreadable = replace(key(OWN.ref, 1, "model-option-1"), key=None)
    assert snapshot(lists.hold(unreadable)).key_state(OWN) == "needs_replacing"
    key_states.hold_notes([])
    idle = lists.hold(key(OWN.ref, 1))
    assert snapshot(seed()).key_state(OWN) == "unused"
    assert not notices(idle)


def test_single_primary_no_standin_still_requires_attention(lists):  # noqa: F811
    lists.configure(row("option-0", SLOT))
    overview = snapshot(seed(silence(0))).summary()
    (item,) = overview["notices"]
    assert item["kind"] == "default_unanswered" and item["nobody_can_reply"]
    assert item["asks"] and overview["asks_for_administrator"]


def test_a_configuration_without_a_model_policy_is_read(lists):  # noqa: F811
    lists.configure()
    config = AppConfig.model_validate({"sandbox": {"use": "test"}, "models": []})

    assert not hasattr(config, "model_policy")
    assert snapshot(config).managed is False


def test_key_with_silent_default_and_no_other_choice(lists):  # noqa: F811
    lists.configure()
    lists.hold(key(OWN.ref, 1, "model-option-0"))
    (item,) = notices(seed(silence(0, OWN)))
    assert item["kind"] == "default_unanswered" and item["nobody_can_reply"]
    assert snapshot(lists.hold()).summary() == {"asks_for_administrator": True, "switched_on": 0, "notices": []}

"""The rehearsal's synthetic web-search key, against the real stores and the real move."""

import _compose_search_key_fixture as fixture
import pytest
from _compose_upgrade_rehearsal import CHECKS, SCENARIOS, SUPPORTED_PAIRS, WAY_BACK_CHOICES, applicable
from test_move_search_keys import run as move_search_keys
from test_move_search_keys import store as store

pytestmark = pytest.mark.asyncio
ACTOR = ("account", "admin@example.com")


def only(monkeypatch, *names):
    """The stores a release has."""
    monkeypatch.setattr(fixture, "has", lambda module: module in {fixture.STORES[name] for name in names})


async def test_a_key_saved_by_an_older_release_is_followed_through_the_move(store, monkeypatch):
    with monkeypatch.context() as older:
        only(older, "setting")
        await fixture.seed(store.sessions, *ACTOR)
        saved = await fixture.read(store.sessions)
    [key] = saved["keys"]
    assert key["store"] == "setting" and key["opens"] and (key["added_by_id"], key["added_by"]) == ACTOR
    assert fixture.compare_return(saved, saved) == key
    with pytest.raises(AssertionError):
        fixture.compare_upgrade(saved, await fixture.read(store.sessions))  # not moved yet
    assert await move_search_keys(store)
    candidate = await fixture.read(store.sessions)
    assert fixture.compare_upgrade(saved, candidate) == {**key, "store": "company"}
    for damage in ({"keys": []}, {"keys": [{**candidate["keys"][0], "added_by": "someone-else"}]}, {"keys": [{**candidate["keys"][0], "opens": False}]}):
        with pytest.raises(AssertionError):
            fixture.compare_upgrade(saved, {**candidate, **damage})
    with pytest.raises(AssertionError):
        fixture.compare_return(saved, {**saved, "keys": []})


async def test_a_release_with_company_search_keys_saves_one_of_its_own(store):
    await fixture.seed(store.sessions, *ACTOR)
    saved = await fixture.read(store.sessions)
    [key] = saved["keys"]
    assert key["store"] == "company" and key["opens"] and (key["added_by_id"], key["added_by"]) == ACTOR
    assert fixture.compare_upgrade(saved, await fixture.read(store.sessions)) == key


async def test_a_release_without_saved_search_keys_is_said_and_not_failed(store, monkeypatch):
    only(monkeypatch)
    await fixture.seed(store.sessions, *ACTOR)
    saved = await fixture.read(store.sessions)
    assert saved == {"stores": [], "keys": []}
    for compare in (fixture.compare_upgrade, fixture.compare_return):
        assert "saves no web-search keys" in compare(saved, saved)


async def test_both_checks_apply_to_every_rehearsal():
    for name in ("search-key-through-upgrade", "search-key-after-the-way-back"):
        assert name in CHECKS
        assert all(applicable(name, pair, scenario, way_back) for pair in SUPPORTED_PAIRS for scenario in SCENARIOS for way_back in WAY_BACK_CHOICES)

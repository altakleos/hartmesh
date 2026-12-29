"""One list across a person's own memories, with a separate address for each item."""

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from test_memory_item_rows import statements
from test_people_memory_in_rows import ANN, BEN
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_people_memory_items import base as base
from test_people_memory_items import browser as browser
from test_people_memory_items import page as page
from test_person_reads_all_memories import BAKER, GARDENER, HEDGE, RYE, TRAM, put

from deerflow.client import DeerFlowClient
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow
from deerflow.persistence.memory_items import MemoryItemRow, of_person, of_person_with


@pytest.fixture
def many(db):
    db.admit("one")
    for agent, text in [(None, TRAM), (BAKER, RYE), (GARDENER, HEDGE)]:
        put(db, of_person(ANN, agent), text, item_id="shared")
    put(db, of_person(BEN), "Ben wants new boots")
    put(db, of_person_with(ANN, "one"), "Ann wants a car")
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).values(made_at=datetime(2025, 1, 1, tzinfo=UTC)))


@pytest.mark.parametrize("search", ["", "WÁNTS"])
def test_all_items_page_together_even_with_the_same_id_and_time(many, browser, search):
    before = None
    for agent, text in [(GARDENER, HEDGE), (BAKER, RYE), (None, TRAM)]:
        result = browser.get("/api/memory/items", params={"search": search, "limit": 1, "before": before or ""}).json()
        assert result["total"] == result["found"] == 3
        [item] = result["items"]
        assert (item["id"], item["agent_name"], item["content"]) == ("shared", agent, text)
        before = result["next"]
        assert bool(before) == bool(agent)
    result = browser.get("/api/memory/items?search=bread").json()
    assert (result["total"], result["found"], result["items"][0]["agent_name"]) == (3, 1, BAKER)


def test_each_agent_has_its_own_capacity(browser, base, page):
    base._config.max_facts = 10
    for i in range(10):
        page.add_item(f"Tray {i}", agent_name=BAKER, user_id=ANN)
    page.add_item("A ticket", user_id=ANN)
    for query in ("", "?search=ticket"):
        result = browser.get(f"/api/memory/items{query}").json()
        assert result["total"] == 11
        assert result["full"] == [{"agent_name": BAKER, "only_by_hand": True}]


def test_changing_one_memory_keeps_the_other_item_of_the_same_id(many, browser):
    one = f"/api/memory/items/shared?agent_name={BAKER}"
    assert browser.get(one).json()["item"]["content"] == RYE
    path = f"/api/memory/facts/shared?answer=item&agent_name={BAKER}"
    result = browser.patch(path, json={"content": "Rolls want heat"}).json()
    assert result["total"] == 3 and result["item"]["agent_name"] == BAKER
    assert browser.get(one).json()["item"]["earlier"][0]["content"] == RYE
    assert browser.delete(path).json()["total"] == 2 and browser.get(one).status_code == 404
    assert browser.get("/api/memory/items/shared").json()["item"]["content"] == TRAM
    result = browser.post("/api/memory/facts?answer=item", json={"content": "Travel on Fridays"}).json()
    assert result["total"] == 3 and result["item"]["agent_name"] is None
    assert len(browser.get("/api/memory/export").json()["facts"]) == 2
    assert browser.get(f"/api/memory/items?agent_name={GARDENER}").json()["total"] == 1


def test_items_of_a_departing_agent_leave_the_page_at_once(db, many, browser):
    with db.sf.begin() as session:
        session.add(MemoryClearingPendingRow(token="t", user_id=ANN, agent_name=BAKER, started_at=datetime.now(UTC), renews=True))
    for query in ("", "?search=wants"):
        result = browser.get(f"/api/memory/items{query}").json()
        assert result["total"] == 2
        assert {item["agent_name"] for item in result["items"]} == {None, GARDENER}


@pytest.mark.parametrize(("search", "maximum"), [(None, 3), ("wants", 4)])
def test_the_page_needs_no_extra_read_for_each_agent(many, page, search, maximum):
    with statements(page._storage._people.pool.engine) as asked:
        assert page.page(user_id=ANN, search=search, limit=1).found == 3
    assert len(asked) <= maximum


def test_terminal_counts_all_items_but_the_document_still_has_just_one_memory(many, base, monkeypatch):
    client = DeerFlowClient.__new__(DeerFlowClient)
    client._agent_name = None
    monkeypatch.setattr("deerflow.client.get_effective_user_id", lambda: ANN)
    assert client.memory_for_display() == 3
    assert len(client.get_memory()["facts"]) == 1

"""A person's items in the rows of the database: where each comes from, what it said before, one item, a page, and who sees what of it."""

import json
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from _router_auth_helpers import make_authed_test_app
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage
from test_learning_step_sees_numbers import LATER_THAN_ANY, Step, fact, minute, reply, said
from test_memory_item_rows import statements
from test_people_memory_in_rows import ANN, BEN, WAIT, clearing, release, until
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template

from app.gateway.routers import memory as memory_routes
from deerflow.agents.memory import tools
from deerflow.agents.memory.backends.deermem.deermem.core.learn import OTHER_IDS
from deerflow.agents.memory.backends.deermem.deermem.core.paths import DEFAULT_AGENT_BUCKET
from deerflow.agents.memory.backends.deermem.deermem.core.storage import MemoryOwnerGone
from deerflow.agents.memory.manager import MemoryConflictError, MemoryReader
from deerflow.client import DeerFlowClient
from deerflow.persistence import memory_items
from deerflow.persistence.memory_clearings import MemoryClearingRow
from deerflow.persistence.memory_item_fields import IMPORT, Origin
from deerflow.persistence.memory_items import MemoryItemRow, of_person
from deerflow.persistence.projects.model import ProjectRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.projects.memory import ProjectMemoryRepository, prepare_project_extraction, with_project_memory
from deerflow.runtime.context_keys import PROJECT_CONTEXT_KEY
from deerflow.utils.messages import SENDER_KIND_STRANGER

OPEN, SHUT, LATE = "The kiln is lit on Mondays", "The kiln is lit on Fridays", "Clay comes late"
FOR_A_RUN = {"id", "content", "category", "confidence", "createdAt"}
TOLD_TO_A_MODEL = {"id", "text", "date", "from"}


@pytest.fixture
def base(process, monkeypatch):
    """The installation's backend; whoever uses it gets it from ``reach``."""
    backend = process()
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: backend)
    return backend


@pytest.fixture
def page(base):
    return base.read_by(MemoryReader(person=True))


@pytest.fixture
def browser(base, monkeypatch):
    """The page of the person, through the routes."""
    monkeypatch.setattr(memory_routes, "_resolve_memory_user_id", lambda _request: ANN)
    app = make_authed_test_app()
    app.include_router(memory_routes.router)
    with TestClient(app) as client:
        yield client


def whole(db, agent=None):
    with db.sf() as session:
        return memory_items.read_items(session, of_person(ANN, agent), whole=True)


def raw(db):
    """All that the rows of items hold, as text. A row itself shows long values shortened."""
    with db.engine.connect() as connection:
        return repr([tuple(row) for row in connection.execute(sa.text("SELECT * FROM memory_items"))])


def in_a_reply(thread="desk", user_id=ANN):
    reply = AIMessage(content="", id="reply-1", tool_calls=[{"id": "call-1", "name": "memory", "args": {}}])
    return SimpleNamespace(context={"thread_id": thread, "user_id": user_id}, state={"messages": [reply]}, tool_call_id="call-1")


def use(tool, *args, **given):
    return json.loads(tool.func(in_a_reply(), *args, **given))


# --- where it comes from ---------------------------------------------------------------------------


def test_what_a_person_adds_and_corrects_is_theirs_and_they_see_all_that_is_known(page, db):
    added = page.add_item(OPEN, user_id=ANN).item
    changed = page.change_item(added["id"], SHUT, user_id=ANN).item
    [item] = whole(db)
    hand = {"kind": "hand", "at": item["heldSince"], "by": {"id": ANN, "name": f"{ANN}@example.com"}}
    assert item["origin"] == hand and item["byHand"] is True and added["origin"]["by"] == hand["by"]
    assert changed["origin"] == hand and [(old["content"], old["changed"]) for old in changed["earlier"]] == [(OPEN, hand)]
    assert changed == page.read_item(added["id"], user_id=ANN) == page.get_memory(user_id=ANN)["facts"][0] == page.reload_memory(user_id=ANN)["facts"][0]
    assert "heldSince" not in changed and page.read_item("nothing", user_id=ANN) is page.read_item("no\0thing", user_id=ANN) is None


def test_a_run_says_in_which_reply_it_wrote_and_is_told_nothing_of_where_items_come_from(base, page, db):
    fact_id = use(tools.memory_add_tool, OPEN)["fact_id"]
    [item] = whole(db)
    assert item["origin"] == {"kind": "reply", "at": item["heldSince"], "thread": "desk", "message": "reply-1"} and "byHand" not in item
    assert use(tools.memory_add_tool, OPEN + " ") == {"error": "Duplicate fact"}
    assert use(tools.memory_update_tool, fact_id, SHUT) == {"fact_id": fact_id, "status": "updated"}
    assert [old["text"] for old in whole(db)[0]["earlier"]] == [OPEN]
    assert use(tools.memory_get_tool, fact_id)["fact"].keys() == TOLD_TO_A_MODEL
    [found] = use(tools.memory_search_tool, "kiln")["results"]
    assert found.keys() == TOLD_TO_A_MODEL and use(tools.memory_search_tool, "Mondays")["count"] == 0
    # The same item on the page.
    assert page.read_item(fact_id, user_id=ANN)["origin"]["thread"] == "desk"
    assert page.search("kiln", user_id=ANN)[0]["content"] == SHUT

    other = use(tools.memory_add_tool, LATE)["fact_id"]
    assert use(tools.memory_update_tool, other, SHUT) == {"fact_id": fact_id, "status": "updated"}
    assert use(tools.memory_delete_tool, fact_id) == {"fact_id": fact_id, "status": "deleted"} and whole(db) == []
    for tool, *args in ((tools.memory_get_tool,), (tools.memory_update_tool, OPEN), (tools.memory_delete_tool,)):
        assert use(tool, fact_id, *args) == {"error": f"Fact not found: {fact_id}"}


def test_whoever_is_not_bound_sees_no_more_than_a_run(base, page):
    item_id = page.add_item(OPEN, user_id=ANN).item["id"]
    page.change_item(item_id, SHUT, user_id=ANN)
    shown = [base.read_item(item_id, user_id=ANN), *base.get_memory(user_id=ANN)["facts"], *base.page(user_id=ANN).items, *base.search("kiln", user_id=ANN)]
    assert [item.keys() for item in shown] == [FOR_A_RUN] * 4


def test_the_bound_ones_share_the_queue_and_leave_the_backend_as_it_is(base, page):
    run = base.read_by(MemoryReader(thread="desk"))
    assert run._queue is page._queue is base._queue and run._updater is base._updater and run._storage._people is base._storage._people
    assert (base._storage._reader, run._storage._reader.thread, page._storage._reader.person) == (MemoryReader(), "desk", True)


def test_the_embedded_client_is_the_persons_page(base, db, monkeypatch):
    monkeypatch.setattr("deerflow.client.get_effective_user_id", lambda: ANN)
    client = object.__new__(DeerFlowClient)
    client._agent_name = None
    fact_id = client.create_memory_fact(OPEN)["facts"][0]["id"]
    client.update_memory_fact(fact_id, content=SHUT)
    assert whole(db)[0]["origin"]["kind"] == "hand"
    for document in (client.get_memory(), client.export_memory(), client.reload_memory()):
        assert document["facts"][0]["earlier"][0]["content"] == OPEN
    assert client.import_memory(client.export_memory())["facts"][0]["origin"]["kind"] == "import"
    assert client.delete_memory_fact(fact_id)["facts"] == []


# --- one item --------------------------------------------------------------------------------------


def test_a_deletion_keeps_when_and_nothing_else(page, db):
    item_id = page.add_item(OPEN, user_id=ANN).item["id"]
    assert clearing(db).deleted_at is None
    gone = page.remove_item(item_id, user_id=ANN)
    row = clearing(db)
    assert (gone.item, gone.total) == (None, 0) and row.deleted_at == row.deleted_said_at and row.deleted_at is not None
    assert whole(db) == [] and row.main_cleared_at is None and row.cleared_at is None


def test_only_an_item_as_it_was_seen_is_changed(page):
    item = page.add_item(OPEN, user_id=ANN).item
    page.change_item(item["id"], SHUT, revision=item["revision"], user_id=ANN)
    for change in (lambda: page.change_item(item["id"], LATE, revision=item["revision"], user_id=ANN), lambda: page.remove_item(item["id"], revision=item["revision"], user_id=ANN)):
        with pytest.raises(MemoryConflictError):
            change()
    assert page.read_item(item["id"], user_id=ANN)["content"] == SHUT


def test_one_item_is_changed_without_reading_the_others(page, db):
    ids = [page.add_item(f"Jar {number}", user_id=ANN).item["id"] for number in range(5)]
    with statements(page._storage._people.pool.engine) as said:
        page.change_item(ids[2], "Jug", user_id=ANN)
    texts = [text for text, _parameters in said if "memory_items.text" in text and "SELECT" in text]
    assert texts and all("memory_items.id" in text.split("WHERE")[1] or "memory_items.same" in text.split("WHERE")[1] for text in texts)


def test_a_full_memory_of_typed_items_says_that_nothing_was_added(process, db):
    small = process(max_facts=10).read_by(MemoryReader(person=True))
    for number in range(10):
        assert small.add_item(f"Jar {number}", user_id=ANN).item
    full = small.add_item(LATE, user_id=ANN)
    assert (full.item, full.total) == (None, 10) and len(whole(db)) == 10
    shown = small.page(limit=2, user_id=ANN)
    assert (shown.full, shown.only_by_hand, shown.limit, shown.total) == (True, True, 10, 10)


def test_nothing_is_added_for_a_deleted_person_nor_seen_by_another(page, db):
    item_id = page.add_item(OPEN, user_id=ANN).item["id"]
    assert page.read_item(item_id, user_id=BEN) is None and page.page(user_id=BEN).total == 0
    release(db)
    for change in (lambda: page.add_item(LATE, user_id=ANN), lambda: page.change_item(item_id, SHUT, user_id=ANN), lambda: page.remove_item(item_id, user_id=ANN)):
        with pytest.raises(MemoryOwnerGone):
            change()
    assert [item["content"] for item in whole(db)] == [OPEN]


def test_a_change_waits_for_the_one_before_it_and_has_the_later_time(process, db):
    pages = [process().read_by(MemoryReader(person=True)) for _ in range(2)]
    item_id = pages[0].add_item("Jar", user_id=ANN).item["id"]
    threads = [threading.Thread(target=own.change_item, args=(item_id, text), kwargs={"user_id": ANN}) for own, text in zip(pages, ("Jug", "Cup"), strict=True)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(WAIT)
    [item] = whole(db)
    first, second = item["earlier"]
    assert first["text"] == "Jar" and {second["text"], item["content"]} == {"Jug", "Cup"}
    assert first["changed"]["at"] == second["origin"]["at"] < second["changed"]["at"] == item["origin"]["at"]


# --- a file ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("before", ["corrected", "cleared", "learned", "merged"])
@pytest.mark.parametrize("text", [SHUT, LATE], ids=["same-text", "other-text"])
def test_an_import_over_an_item_leaves_nothing_of_what_it_said_before(base, page, db, before, text):
    secret = "The spare key is under the blue pot"
    item_id = page.add_item(secret, category=secret[:15], user_id=ANN).item["id"]
    if before == "learned":
        # As the step that learns stores it: a changed item, with a title and what was wrong.
        [item] = base._storage.load(agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)["facts"]
        base._storage.apply_changes({"upserts": [{**item, "sourceError": secret, "topics": [secret]}]}, agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)
    page.change_item(item_id, SHUT, user_id=ANN)
    if before == "merged":
        page.change_item(page.add_item(f"{secret}!", user_id=ANN).item["id"], SHUT, user_id=ANN)
    assert secret in raw(db)
    if before == "cleared":
        page.clear_memory(user_id=ANN, agent_name=DEFAULT_AGENT_BUCKET)
        assert secret not in raw(db)
    answer = page.import_memory({"facts": [{"id": item_id, "content": text, "category": "context", "confidence": 0.5}]}, user_id=ANN)
    [item] = whole(db)
    assert (item["id"], item["content"], item["origin"]["kind"], item["origin"]["by"]["id"]) == (item_id, text, "import", ANN)
    assert item["heldSince"] == item["origin"]["at"] and "earlier" not in item and "origins" not in item and "byHand" not in item
    assert "spare key" not in raw(db) + repr(answer)


@pytest.mark.parametrize("action", ["edit", "clear"])
def test_import_refuses_a_change_between_reading_the_revision_and_the_items(page, monkeypatch, action):
    key = page.add_item(OPEN, user_id=ANN).item["id"]
    original = memory_items.read_rows

    def during(*args, **kwargs):
        rows = original(*args, **kwargs)
        monkeypatch.setattr(memory_items, "read_rows", original)
        if action == "edit":
            page.change_item(key, SHUT, user_id=ANN)
        else:
            page.clear_memory(user_id=ANN)
        return rows

    monkeypatch.setattr(memory_items, "read_rows", during)
    with pytest.raises(MemoryConflictError):
        page.import_memory({"facts": [{"content": LATE}]}, user_id=ANN)
    assert [fact["content"] for fact in page.get_memory(user_id=ANN)["facts"]] == ([SHUT] if action == "edit" else [])


@pytest.mark.parametrize("changed", [{"user_id": BEN}, {"agent_name": "helper"}, {"id": "other"}])
def test_an_import_never_updates_or_deletes_a_different_item_at_the_same_row_number(page, db, changed):
    key = page.add_item(OPEN, user_id=ANN).item["id"]
    page.add_item(SHUT, user_id=ANN)
    memory = of_person(ANN)
    with db.sf.begin() as session:
        rows = memory_items.read_rows(session, memory, whole=True, also=(MemoryItemRow.n,))
        origin = Origin(IMPORT, datetime.now(UTC).isoformat(), by_id=ANN)
        plan, _ = memory_items.plan_import(memory, rows, [{"id": key, "content": LATE}], scope={"userId": ANN}, imported=origin)
        assert len(plan.going) == len(plan.other) == 1
        # Keep the row numbers, but give each row another identity.
        for row in rows:
            values = {"id": f"other_{row.n}"} if "id" in changed else changed
            session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.n == row.n).values(**values))
        memory_items.write_planned(session, plan)
        assert set(session.scalars(sa.select(MemoryItemRow.text))) == {OPEN, SHUT}


def test_import_checks_pairs_without_growing_the_postgres_query(page, db):
    page.add_item(OPEN, user_id=ANN)
    page.add_item(SHUT, user_id=ANN)
    memory = of_person(ANN)
    with db.sf.begin() as session:
        rows = memory_items.read_rows(session, memory, whole=True, also=(MemoryItemRow.n,))
        origin = Origin(IMPORT, datetime.now(UTC).isoformat(), by_id=ANN)
        plan, _ = memory_items.plan_import(memory, rows, [], scope={"userId": ANN}, imported=origin)
        (a, first), (b, second) = plan.going
        # Neither crossed pair should match, even with both numbers and both ids present.
        crossed = [(a, second), (b, first)]
        engine = session.get_bind()
        with statements(engine) as queries:
            for count in (1, 100):
                memory_items.write_planned(session, plan._replace(going=crossed * count))
        assert set(session.scalars(sa.select(MemoryItemRow.text))) == {OPEN, SHUT}
        memory_items.write_planned(session, plan._replace(expiring=plan.going))
        assert not session.scalars(sa.select(MemoryItemRow.n)).all()
        if engine.dialect.name == "postgresql":
            assert len(queries) == 2
            assert queries[0][0] == queries[1][0]
            # A small batch can use the primary key before comparing pairs.
            assert "memory_items.n = ANY" in queries[0][0]


def test_a_file_brings_old_texts_and_what_was_typed_and_no_origin(page, db):
    typed = page.add_item(OPEN, user_id=ANN).item["id"]
    page.change_item(typed, SHUT, user_id=ANN)
    use(tools.memory_add_tool, LATE)
    download = page.get_memory(user_id=ANN)
    download["facts"][1]["origin"] = {"kind": "person", "at": "2020-01-01", "by": {"id": BEN, "name": "Ben"}}
    page.clear_memory(user_id=ANN)
    answer = page.import_memory(download, user_id=ANN)
    first, second = whole(db)
    assert (first["content"], first.get("byHand"), [old["text"] for old in first["earlier"]]) == (SHUT, True, [OPEN]) and "origin" not in first["earlier"][0]
    assert (second["content"], second.get("byHand")) == (LATE, None) and BEN not in raw(db) and "desk" not in raw(db)
    assert {item["origin"]["kind"] for item in (first, second)} == {"import"} and answer == page.get_memory(user_id=ANN)
    # The same file once more changes nothing.
    revision = answer["revision"]
    assert page.import_memory(download, user_id=ANN)["revision"] == revision


def test_nobody_else_sends_an_origin_or_old_texts(base, page, db):
    lies = {"origin": {"kind": "hand", "at": "2020-01-01", "by": {"id": BEN, "name": "Ben"}}, "heldSince": "2020-01-01", "earlier": [{"content": LATE}], "byHand": True}
    base._storage.apply_changes({"upserts": [{"id": "f1", "content": OPEN, "category": "context", "confidence": 0.5, "source": "chat-9", **lies}]}, agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)
    [item] = whole(db)
    assert item["origin"]["kind"] == "unknown" and item["origin"]["thread"] == "chat-9" and not {"heldSince", "earlier", "byHand"} & item.keys()


# --- a page ------------------------------------------------------------------------------------------


def test_the_routes_give_a_page_at_a_time_and_search_it(browser, page, db):
    ids = [page.add_item(text, user_id=ANN).item["id"] for text in ("Tea at four", "Café on Friday", "窑炉周一点火")]
    with db.sf.begin() as session:
        session.execute(sa.update(MemoryItemRow).values(made_at=datetime(2026, 1, 1, tzinfo=UTC)))
    shown = browser.get("/api/memory/items?limit=2").json()
    assert ([item["content"] for item in shown["items"]], shown["found"], shown["total"], shown["limit"], shown["full"]) == (["窑炉周一点火", "Café on Friday"], 3, 3, 5000, [])
    rest = browser.get(f"/api/memory/items?limit=2&before={shown['next']}").json()
    assert ([item["content"] for item in rest["items"]], rest["next"]) == (["Tea at four"], None)
    for search, text in (("cafe", "Café on Friday"), ("周一", "窑炉周一点火")):
        found = browser.get("/api/memory/items", params={"search": search}).json()
        assert ([item["content"] for item in found["items"]], found["found"], found["total"]) == ([text], 1, 3)
    assert browser.get("/api/memory/items?search=nothing").json()["items"] == []
    one = browser.get(f"/api/memory/items/{ids[0]}").json()["item"]
    assert (one["content"], one["agent_name"], one["origin"]["by"]["id"]) == ("Tea at four", None, ANN)
    assert browser.get("/api/memory/items/nothing").status_code == 404


def test_the_routes_change_one_item_and_the_whole_memory_still_answers(browser, db):
    made = browser.post("/api/memory/facts?answer=item", json={"content": OPEN}).json()
    item_id = made["item"]["id"]
    assert (made["item"]["origin"]["kind"], made["total"], made["item"]["byHand"]) == ("hand", 1, True)
    changed = browser.patch(f"/api/memory/facts/{item_id}?answer=item", json={"content": SHUT}).json()
    assert changed["item"]["earlier"][0]["content"] == OPEN
    [fact] = browser.get("/api/memory").json()["facts"]
    assert (fact["content"], fact["source"]) == (SHUT, "manual")
    assert browser.delete(f"/api/memory/facts/{item_id}").json()["facts"] == [] and clearing(db).deleted_at is not None
    assert browser.delete(f"/api/memory/facts/{item_id}?answer=item").status_code == 404


def test_a_page_reads_no_more_items_than_it_shows(page):
    for number in range(8):
        page.add_item(f"Jar {number}", user_id=ANN)
    with statements(page._storage._people.pool.engine) as said:
        assert len(page.page(limit=3, user_id=ANN).items) == 3
    assert len([text for text, _parameters in said if "memory_items" in text]) == 2 and any("LIMIT" in text for text, _parameters in said)


# --- what is learned from a conversation --------------------------------------------------------------------


def test_a_persons_memory_learns_by_numbers_and_knows_who_said_it(base, page, db):
    model = base._updater._llm = Step()
    base._config.staleness_review_enabled, base._config.staleness_min_candidates = True, 1
    old = memory_items.Origin("reply", "2020-01-01T00:00:00+00:00")
    with db.sf.begin() as session:
        for text in (OPEN, "The shelf is full"):
            memory_items.add_item(session, memory_items.lock(session, of_person(ANN)), text, category="context", confidence=0.9, origin=old, scope={}, limit=100, notes=10, learned=True, more={"createdAt": old.at})
    page.add_item("Glaze is green", user_id=ANN)

    def answer(shown):
        assert set(shown.facts) == {OPEN, "The shelf is full", "[MANUAL] Glaze is green"} and shown.review
        new = [fact(SHUT, **{"from": [shown.messages["Fridays it is"]]}), fact(LATE, **{"from": [shown.messages["Clay comes late"]]}), fact("It rains", **{"from": [77]})]
        return {"newFacts": new, "factsToRemove": [{"id": shown.facts[OPEN], "scope": "user", "reason": "corrected", "replacementFactIndex": 0}]}

    model.answer = answer
    before = datetime.now(UTC)
    assert base._updater.update_memory([said("Fridays it is", ANN, at=1, id="m1"), reply(LATE, "r1")], thread_id="desk", agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)
    items = {item["content"]: item for item in whole(db)}
    assert set(items) == {SHUT, LATE, "It rains", "The shelf is full", "Glaze is green"}
    assert items[SHUT]["origin"] == {"kind": "person", "at": minute(1), "by": {"id": ANN, "name": f"{ANN}@example.com"}, "thread": "desk", "message": "m1"}
    assert items[LATE]["origin"] == {"kind": "reply", "at": minute(1), "thread": "desk", "message": "r1"}
    assert items["It rains"]["origin"]["kind"] == "unknown" and datetime.fromisoformat(items["It rains"]["origin"]["at"]) >= before
    with db.sf() as session:
        assert session.scalar(sa.select(MemoryItemRow.review_at).where(MemoryItemRow.text == "The shelf is full")) > before


def test_a_persons_memory_keeps_what_they_said_as_a_synths_does(base, page, db):
    """The rules are one piece of code (``test_learning_keeps_what_was_said.py``); here, that a person's memory asks it and knows when a conversation began."""
    model, long_ago = Step(), datetime(2020, 1, 1, tzinfo=UTC)
    base._updater._llm = model
    with db.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="before", user_id=ANN, created_at=long_ago))
        session.add(ThreadMetaRow(thread_id="after", user_id=ANN, created_at=datetime(2090, 1, 1, tzinfo=UTC)))
    item_id = page.add_item(OPEN, user_id=ANN).item["id"]
    page.change_item(item_id, SHUT, user_id=ANN)
    page.remove_item(page.add_item(LATE, user_id=ANN).item["id"], user_id=ANN)

    def talk(thread, *messages, new):
        model.answer = lambda _shown: {"newFacts": new}
        assert base._updater.update_memory(list(messages), thread_id=thread, agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)
        return [item["content"] for item in whole(db)]

    # What was typed since stays beside an older message and a reply.
    corrected = [fact(OPEN, **{"from": [1]}), fact(OPEN, **{"from": [2]})]
    assert talk("after", said("It is Mondays", ANN, at=1), reply("Mondays"), new=corrected) == [SHUT]
    # In a conversation from before the deletion a reply brings nothing back, in a later one it does.
    late = [fact(LATE, **{"from": [2]})]
    assert talk("before", said("When does it come?", ANN, at=2), reply("Late"), new=late) == [SHUT]
    assert talk("after", said("When does it come?", ANN, at=3), reply("Late"), new=late) == [SHUT, LATE]


def test_a_comment_of_somebody_without_an_account_corrects_nothing_a_person_holds(base, page, db):
    """Custom agents answer on GitHub too. Such a comment counts no more than a reply does."""
    model = base._updater._llm = Step()
    page.change_item(page.add_item(OPEN, user_id=ANN).item["id"], SHUT, user_id=ANN)
    held = whole(db)
    for text in (OPEN, LATE):
        # Later than what the person typed: only who says it counts here.
        comment = said(text, "octo", at=LATER_THAN_ANY, id="c1", kind=SENDER_KIND_STRANGER)
        model.answer = lambda shown, text=text: {
            "newFacts": [fact(text, **{"from": [1]})],
            "factsToRemove": [{"id": shown.facts[f"[MANUAL] {SHUT}"], "scope": "user", "reason": "corrected", "from": [1], "replacementFactIndex": 0}],
        }
        assert base._updater.update_memory([comment, reply("Noted")], thread_id="desk", agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)
        assert whole(db) == held


def test_one_answer_teaches_a_person_and_their_project(base, db):
    """The project reads the same answer, which has no summaries, and names its own facts by their ids."""
    before, known = "Bowls are fired twice", "Cups are fired once"
    kept = {"id": "project-1", "content": known, "source": "extracted"}
    with db.sf.begin() as session:
        session.add(ProjectRow(id="kiln", user_id=ANN, name="Kiln", memory={"enabled": True, "revision": 0, "facts": [kept]}))
        session.add(ThreadMetaRow(thread_id="desk", user_id=ANN, project_id="kiln"))
    repo, seen = ProjectMemoryRepository(db.sf), []
    model = base._updater._llm = Step()
    base._config.project_memory = lambda messages, thread_id, user_id: prepare_project_extraction(messages, thread_id, user_id, repo=repo)
    base._config.extraction_callback = seen.append
    model.answer = lambda _shown: {
        "newFacts": [fact(OPEN, **{"from": [1]}), fact(before, **{"from": [1], "scope": "project"}), {"content": 5}],
        "factsToRemove": [{"id": "77", "scope": "user", "reason": "gone", "from": [1]}],
    }
    said_here = [HumanMessage(content="Bowls are fired twice, on Mondays", id="m1"), AIMessage(content="Fine", id="r1")]
    messages = with_project_memory(said_here, {PROJECT_CONTEXT_KEY: {"project_id": "kiln", "memory": repo.get("kiln", ANN)}})
    assert base._updater.update_memory(messages, thread_id="desk", agent_name=DEFAULT_AGENT_BUCKET, user_id=ANN)
    [item] = whole(db)
    assert item["content"] == OPEN and [found["content"] for found in repo.get("kiln", ANN)["facts"]] == [known, before]
    assert seen[0]["project_memory_apply_success"] is True
    assert model.shown[0].system.rstrip().endswith(OTHER_IDS)
    # Nobody else speaks in a person's own chat, so a message without a sender is theirs.
    assert item["origin"]["by"] == {"id": ANN, "name": f"{ANN}@example.com"} and item["origin"]["kind"] == "person"


def test_nobodys_memory_in_the_files_learns_as_it_did(base, db):
    asked = []

    def invoke(prompt, config=None):
        asked.append(str(prompt[-1].content))
        return AIMessage(content=json.dumps({"user": {}, "history": {}, "newFacts": [fact(OPEN)], "factsToRemove": []}))

    base._updater._llm = SimpleNamespace(invoke=invoke)
    assert base._updater.update_memory([said("Mondays it is", ANN), reply("Fine")], thread_id="desk", agent_name=DEFAULT_AGENT_BUCKET, user_id=None)
    assert "tag of this conversation" not in asked[0] and [item["content"] for item in base.get_memory()["facts"]] == [OPEN] and db.rows() == {}


# --- who is nobody, and uses ---------------------------------------------------------------------------


def test_every_call_without_a_person_goes_to_the_files(page, db):
    item = page.add_item(OPEN).item
    assert page.change_item(item["id"], SHUT).item["content"] == SHUT == page.read_item(item["id"])["content"]
    assert [found["content"] for found in page.page(search="kiln").items] == [SHUT] == [found["content"] for found in page.search("kiln")]
    assert page.create_fact(LATE)[1] and page.reload_memory()["facts"] and page.import_memory({"facts": [{"id": "f1", "content": LATE}]})["facts"][0]["source"] == "unknown"
    assert page.update_fact("f1", content=OPEN)["facts"][0]["content"] == OPEN and page.delete_fact("f1")["facts"] == []
    assert page.remove_item(page.add_item(OPEN).item["id"]).total == 0
    kept = page.add_item(OPEN).item["id"]
    page._storage.record_fact_accesses([kept], agent_name=DEFAULT_AGENT_BUCKET, user_id=None)
    assert page._storage.get_fact_usage(agent_name=DEFAULT_AGENT_BUCKET, user_id=None)[kept]["accessCount"] == 1
    assert db.rows() == {} and db.rows(MemoryClearingRow) == {}


def test_a_page_that_adds_a_text_which_is_there_gets_its_item(base, page, db):
    """A run is refused instead, so that its model hears of it."""
    learned = use(tools.memory_add_tool, OPEN)["fact_id"]
    added = page.add_item(OPEN + " ", user_id=ANN)
    assert (added.item["id"], added.total) == (learned, 1) and whole(db)[0]["origin"]["kind"] == "hand"
    assert page.add_item(OPEN, user_id=ANN).item["id"] == learned and len(whole(db)) == 1


def test_what_was_dropped_is_noted_and_every_item_says_when_it_was_used(base, page, db):
    item_id = page.add_item(OPEN, user_id=ANN).item["id"]
    names = {"agent_name": DEFAULT_AGENT_BUCKET, "user_id": ANN}
    at = datetime(2030, 1, 1, tzinfo=UTC)
    base._storage.record_fact_accesses([item_id], accessed_at=at, **names)
    until(lambda: base._storage.get_fact_usage(**names) == {item_id: {"accessCount": 1, "accessHeat": 1.0, "lastAccessedAt": at.isoformat()}})
    dropped = SimpleNamespace(evicted=[SimpleNamespace(fact_id="old-1")])
    base._storage.record_capacity_eviction(dropped, max_facts=7, **names)
    [note] = clearing(db).dropped
    assert (note["ids"], note["limit"]) == (["old-1"], 7)

"""The routes of the memory pages: a memory's items a page at a time, one item, and what each reader gets of one."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4

import pytest
from _router_auth_helpers import make_authed_test_app
from _storage_spaces_test_support import ALICE, BOB
from fastapi.testclient import TestClient
from sqlalchemy import delete, insert, update
from test_agent_instances import instances as instances
from test_person_memory_names import DEFAULT, MEM0
from test_synth_memory_names import pottery as pottery
from test_synth_memory_origin import LONG_AGO, OPEN, SHUT, add, fill, learn, statements, whole

from app.gateway.auth.pat import is_pat_allowed_route
from app.gateway.auth_middleware import _is_public
from app.gateway.routers import agent_instances, memory
from deerflow.agents.memory import pages
from deerflow.agents.memory.backends.deermem.deer_mem import DeerMem
from deerflow.persistence import memory_items
from deerflow.persistence.memory_items import MemoryItemRow
from deerflow.persistence.user.model import UserRow

# What the owner of a synth may read of an item, and what a person may read of one of their own.
OWNER = {
    "id",
    "agent_name",
    "content",
    "category",
    "categoryExtension",
    "confidence",
    "revision",
    "schemaVersion",
    "status",
    "title",
    "topics",
    "createdAt",
    "updatedAt",
    "source",
    "sourceError",
    "expected_valid_days",
    "lastConfirmedAt",
    "confirmationCount",
    "consolidatedFrom",
    "consolidatedAt",
    "byHand",
    "earlier",
}
PERSON_TOO = OWNER | {"origin", "origins"}
EVERY_FIELD = {
    "categoryExtension": "kiln",
    "schemaVersion": 2,
    "status": "active",
    "title": "Kiln days",
    "topics": ["kiln"],
    "sourceError": "Said Fridays before",
    "expected_valid_days": 30,
    "lastConfirmedAt": "2026-03-01T00:00:00Z",
    "confirmationCount": 2,
    "consolidatedFrom": ["f0"],
    "consolidatedAt": "2026-03-01T00:00:00Z",
}
# Fields of nobody: what a later change or a foreign writer might leave in a row or a file.
UNLISTED = {"keptForTheHost": "host-only-value", "scope": {"userId": "somebody-else"}}


async def listed(pottery, **params):
    response = await pottery.ask("GET", "/items", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def all_pages(pottery, **params):
    found, before = [], None
    # A page that does not move on fails here rather than being asked for again and again.
    for _ in range(20):
        page = await listed(pottery, **params, **({"before": before} if before else {}))
        found += [item["content"] for item in page["items"]]
        if (before := page["next"]) is None:
            return found, page
    pytest.fail(f"the pages do not end: {found}")


async def put(pottery, *texts, at=LONG_AGO, **columns):
    """Rows made a minute apart, the last one newest."""
    rows = [
        {
            "instance_id": pottery.synth.id,
            "user_id": "",
            "agent_name": "",
            "id": f"t{number}",
            "text": content,
            "same": memory_items.same_text(content),
            "category": "context",
            "confidence": 0.5,
            "revision": 1,
            "made_at": at + timedelta(minutes=number),
            "used_at": at,
            "data": {"createdAt": (at + timedelta(minutes=number)).isoformat(), "source": "manual"},
            **columns,
        }
        for number, content in enumerate(texts)
    ]
    async with pottery.sf() as session, session.begin():
        await session.execute(insert(MemoryItemRow), rows)


# --- the list ------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_page_at_a_time_the_newest_first(pottery):
    await pottery.use(DEFAULT)
    await put(pottery, "one", "two", "three", "four", "five")
    page = await listed(pottery, limit=2)
    assert ([item["content"] for item in page["items"]], page["found"], page["total"], page["limit"], page["full"]) == (["five", "four"], 5, 5, 5000, [])
    assert [item["agent_name"] for item in page["items"]] == [None, None]
    # One added and one removed meanwhile shift nothing.
    await add(pottery, "six")
    assert (await pottery.ask("DELETE", "/facts/t4")).status_code == 200
    second = await listed(pottery, limit=2, before=page["next"])
    assert [item["content"] for item in second["items"]] == ["three", "two"]
    last = await listed(pottery, limit=2, before=second["next"])
    assert ([item["content"] for item in last["items"]], last["next"]) == (["one"], None)
    assert (await all_pages(pottery))[0] == ["six", "four", "three", "two", "one"]


@pytest.mark.asyncio
async def test_items_made_at_one_time_are_listed_once_and_none_is_passed_over(pottery):
    await pottery.use(DEFAULT)
    await fill(pottery, 5)
    order = [f"Shelf {number} holds jar {number}" for number in (4, 3, 2, 1, 0)]
    assert (await all_pages(pottery, limit=2))[0] == order
    assert (await all_pages(pottery, limit=2, search="shelf"))[0] == order
    for search in ("", "shelf"):
        first = await listed(pottery, limit=2, search=search)
        # The item the page ended with is gone: its equals are listed again rather than lost.
        async with pottery.sf() as session, session.begin():
            await session.execute(delete(MemoryItemRow).where(MemoryItemRow.id == "f3"))
        second = await listed(pottery, limit=10, search=search, before=first["next"])
        assert [item["content"] for item in second["items"]] == [order[0], *order[2:]]
        async with pottery.sf() as session, session.begin():
            await session.execute(delete(MemoryItemRow))
        await fill(pottery, 5)


@pytest.mark.asyncio
async def test_a_search_is_for_a_piece_of_the_text_among_all_items(pottery, monkeypatch):
    await pottery.use(DEFAULT)
    # Several slices, so that what is found lies beyond the first.
    monkeypatch.setattr("deerflow.agent_instances.memory._SEARCHED_AT_ONCE", 3)
    texts = ["The café opens at 9", 'A sign says "no dogs"', "100% cotton_aprons", "1000 cottonXaprons", "窑炉每周一点火", "Red door, green window", "Zebra", "Yak", "Xerus"]
    await put(pottery, *texts)
    for search, found in (
        ("CAFE", ["The café opens at 9"]),
        ("  café ", ["The café opens at 9"]),
        ('"no dogs"', ['A sign says "no dogs"']),
        ("%", ["100% cotton_aprons"]),
        ("_", ["100% cotton_aprons"]),
        ("周一", ["窑炉每周一点火"]),
        ("red door", ["Red door, green window"]),
        ("door red", []),
        ("x" * 7000, []),
    ):
        page = await listed(pottery, search=search)
        assert ([item["content"] for item in page["items"]], page["found"], page["total"], page["next"]) == (found, len(found), len(texts), None), search
    found, last = await all_pages(pottery, search="a", limit=2)
    expected = [content for content in reversed(texts) if "a" in content.lower().replace("é", "e")]
    assert (found, last["found"], last["total"]) == (expected, len(expected), len(texts))


@pytest.mark.asyncio
async def test_the_list_says_when_the_memory_is_full_and_when_only_typed_items_are_left(pottery):
    await pottery.use(DEFAULT, max_facts=10)
    await fill(pottery, 9, by_hand=True)
    assert (await listed(pottery))["full"] == []
    await put(pottery, "tenth")
    for search in ("", "tenth"):
        assert (await listed(pottery, search=search))["full"] == [{"agent_name": None, "only_by_hand": False}]
    async with pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "t0").values(by_hand=True))
    for search in ("", "tenth"):
        assert (await listed(pottery, search=search))["full"] == [{"agent_name": None, "only_by_hand": True}]
    # Short-lived items have a limit of their own.
    async with pottery.sf() as session, session.begin():
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == "f0").values(expires_at=datetime.now(UTC) + timedelta(days=1)))
    assert (await listed(pottery))["full"] == []


@pytest.mark.asyncio
async def test_a_bad_cursor_or_size_of_page_is_refused(pottery):
    await pottery.use(DEFAULT)
    await fill(pottery, 1)
    for params in ({"limit": 0}, {"limit": 101}, {"before": "nonsense"}, {"before": pages.mark_of(LONG_AGO, "a\0b")}):
        assert (await pottery.ask("GET", "/items", params=params)).status_code == 422, params
    assert len((await listed(pottery, before=""))["items"]) == 1


@pytest.mark.asyncio
async def test_a_page_reads_no_more_items_than_it_shows(pottery):
    await pottery.use(DEFAULT)
    await fill(pottery, 30)
    await listed(pottery)
    async with statements(pottery) as said:
        await listed(pottery, limit=5)
    of_items = [statement for statement in said if "memory_items" in statement]
    assert len(of_items) == 2 and sum("LIMIT" in statement for statement in of_items) == 1, of_items


@pytest.mark.asyncio
async def test_one_item(pottery):
    await pottery.use(DEFAULT)
    await put(pottery, "one")
    response = await pottery.ask("GET", "/items/t0")
    assert response.status_code == 200 and (response.json()["item"]["content"], response.json()["item"]["agent_name"]) == ("one", None)
    assert (await pottery.ask("GET", "/items/t9")).status_code == 404


@pytest.mark.asyncio
async def test_a_memory_kept_under_names_has_its_pages_too(pottery):
    await pottery.use(MEM0)
    await pottery.tell("The glaze is blue", ALICE)
    await pottery.tell("The clay is red", ALICE)
    page = await listed(pottery, search="clay")
    assert (page["found"], page["total"], page["limit"], page["full"]) == (1, 4, None, []) and page["items"][0]["content"].endswith("The clay is red")
    item = page["items"][0]
    assert set(item) <= OWNER
    assert (await pottery.ask("GET", f"/items/{item['id']}")).json()["item"] == item


@pytest.mark.asyncio
async def test_a_memory_kept_under_names_tells_its_owner_no_more(pottery, monkeypatch):
    await pottery.use(MEM0)
    await pottery.tell("The glaze is blue", ALICE)
    backend = type(pottery.backend())
    real = backend.get_memory

    def told_more(self, **names):
        document = real(self, **names)
        return {**document, "facts": [{**fact, "keptForTheHost": "host-only-value", "scope": {"userId": "somebody-else"}, "origin": {"by": {"id": "bob"}}} for fact in document["facts"]]}

    monkeypatch.setattr(backend, "get_memory", told_more)
    page = await listed(pottery)
    told_nothing_more(page)
    one = await pottery.ask("GET", f"/items/{page['items'][0]['id']}")
    assert one.status_code == 200, one.text
    told_nothing_more(one.json())


# --- the answer with one item --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_change_can_be_answered_with_the_item_alone(pottery):
    await pottery.use(DEFAULT)
    response = await pottery.ask("POST", "/facts?answer=item", json={"content": OPEN})
    assert response.status_code == 201, response.text
    made = response.json()
    assert set(made) == {"item", "total", "revision"} and (made["item"]["content"], made["item"]["byHand"], made["total"], made["revision"]) == (OPEN, True, 1, 1)
    # A text that is there is the same item, and no error.
    assert (await pottery.ask("POST", "/facts?answer=item", json={"content": OPEN})).json()["item"]["id"] == made["item"]["id"]
    other = (await pottery.ask("POST", "/facts?answer=item", json={"content": SHUT})).json()["item"]["id"]
    changed = (await pottery.ask("PATCH", f"/facts/{other}?answer=item", json={"confidence": 0.2})).json()
    assert (changed["item"]["confidence"], changed["item"]["content"]) == (0.2, SHUT)
    merged = (await pottery.ask("PATCH", f"/facts/{other}?answer=item", json={"content": OPEN})).json()
    assert (merged["item"]["id"], merged["total"]) == (made["item"]["id"], 1)
    gone = await pottery.ask("DELETE", f"/facts/{made['item']['id']}?answer=item")
    assert gone.status_code == 200 and (gone.json()["item"], gone.json()["total"]) == (None, 0)
    for method, path, body in (("DELETE", f"/facts/{other}", None), ("PATCH", f"/facts/{other}", {"confidence": 0.1})):
        assert (await pottery.ask(method, path + "?answer=item", json=body)).status_code == 404
    assert (await pottery.ask("POST", "/facts?answer=all", json={"content": OPEN})).status_code == 422


@pytest.mark.asyncio
async def test_no_room_is_refused_when_one_item_is_asked_for(pottery):
    await pottery.use(DEFAULT, max_facts=10)
    await fill(pottery, 10, by_hand=True)
    response = await pottery.ask("POST", "/facts?answer=item", json={"content": OPEN})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "memory_full" and response.json()["detail"]["limit"] == 10
    assert len(await whole(pottery)) == 10


# --- who gets what -------------------------------------------------------------------------------


async def every_field(pottery):
    """An item with every field there is, and some that nobody reads."""
    async with pottery.sf() as session, session.begin():
        await session.execute(update(UserRow).where(UserRow.id == "bob").values(email="bob-private@example.com"))
    item_id = await learn(pottery, OPEN)
    assert (await pottery.ask("PATCH", f"/facts/{item_id}", json={"content": SHUT})).status_code == 200
    async with pottery.sf() as session, session.begin():
        row = (await session.execute(MemoryItemRow.__table__.select().where(MemoryItemRow.id == item_id))).one()
        other = {"kind": "person", "at": "2026-02-01T00:00:00Z", "by": {"id": "bob", "name": "bob-private@example.com"}, "thread": "chat-of-bob", "message": "message-2"}
        data = {**row.data, **EVERY_FIELD, **UNLISTED, "origin": other, "origins": [other]}
        earlier = [{**row.earlier[0], "origins": [other], "origin": other}]
        session.add(memory_items.MemoryItemVectorRow(n=row.n, model="host-only-model", vector=b"host-only-vector"))
        await session.execute(update(MemoryItemRow).where(MemoryItemRow.id == item_id).values(data=data, earlier=earlier))
    return item_id


def told_nothing_more(answer, *, allowed=OWNER):
    items = []

    def look(value):
        if isinstance(value, dict):
            if "content" in value and "id" in value:
                items.append(value)
            for part in value.values():
                look(part)
        elif isinstance(value, list):
            for part in value:
                look(part)

    look(answer)
    text = json.dumps(answer)
    for secret in ("bob", "private@", "chat-of-bob", "message-", "host-only", "somebody-else", "heldSince", '"origin', "keptForTheHost"):
        assert secret not in text, secret
    for item in items:
        assert set(item) <= allowed, set(item) - allowed
        for old in item.get("earlier", []):
            assert set(old) == {"content", "until", "source"}
    return items


@pytest.mark.asyncio
async def test_no_route_of_a_synths_memory_tells_more_than_its_owner_may_read(pottery, caplog):
    await pottery.use(DEFAULT)
    item_id = await every_field(pottery)
    calls = {
        ("GET", "/{instance_id}/memory"): lambda: pottery.ask("GET"),
        ("GET", "/{instance_id}/memory/export"): lambda: pottery.ask("GET", "/export"),
        ("GET", "/{instance_id}/memory/items"): lambda: pottery.ask("GET", "/items"),
        ("GET", "/{instance_id}/memory/items/{fact_id}"): lambda: pottery.ask("GET", f"/items/{item_id}"),
        ("POST", "/{instance_id}/memory/facts"): lambda: pottery.ask("POST", "/facts?answer=item", json={"content": SHUT}),
        ("PATCH", "/{instance_id}/memory/facts/{fact_id}"): lambda: pottery.ask("PATCH", f"/facts/{item_id}?answer=item", json={"confidence": 0.3}),
        ("DELETE", "/{instance_id}/memory/facts/{fact_id}"): lambda: pottery.ask("DELETE", f"/facts/{item_id}?answer=item"),
        ("POST", "/{instance_id}/memory/import"): None,
        ("DELETE", "/{instance_id}/memory"): None,
    }
    routes = {(method, route.path.removeprefix(agent_instances.router.prefix)) for route in agent_instances.router.routes for method in route.methods if "/memory" in route.path}
    assert routes == set(calls), "a new route of a synth's memory has to be walked here"
    seen = 0
    for key in [key for key in calls if calls[key] and key[0] != "DELETE"]:
        response = await calls[key]()
        assert response.status_code in (200, 201), (key, response.text)
        items = told_nothing_more(response.json())
        seen += bool(items)
        [full] = [item for item in items if item["id"] == item_id]
        assert full["title"] == "Kiln days" and full["earlier"][0]["content"] == OPEN, key
    assert seen == 6
    download = (await pottery.ask("GET", "/export")).json()
    told_nothing_more((await calls["DELETE", "/{instance_id}/memory/facts/{fact_id}"]()).json())
    told_nothing_more((await pottery.ask("POST", "/import", json={"document": download})).json())
    told_nothing_more(await pottery.clear())
    assert "host-only-vector" not in caplog.text


@pytest.mark.asyncio
async def test_only_the_owner_reads_a_synths_items(pottery):
    await pottery.use(DEFAULT)
    await put(pottery, "Shelf one")
    # Refused as the whole memory is.
    refused = (await pottery.ask("GET", actor=BOB)).status_code
    assert refused in (403, 404)
    for path in ("/items", "/items/t0", "/items?search=one"):
        response = await pottery.ask("GET", path, actor=BOB)
        assert response.status_code == refused and "Shelf" not in response.text, path
    for method, path, body in (("POST", "/facts", {"content": "x"}), ("PATCH", "/facts/t0", {"content": "x"}), ("DELETE", "/facts/t0", None)):
        response = await pottery.ask(method, path + "?answer=item", actor=BOB, json=body)
        assert response.status_code == refused and "Shelf" not in response.text, method
    assert [item["content"] for item in await whole(pottery)] == ["Shelf one"]
    assert (await pottery.ask("GET", "/items", actor=ALICE)).status_code == 200


def test_no_api_key_and_no_public_link_reaches_the_pages():
    synth = f"/api/agent-instances/{uuid4().hex}/memory"
    for method, path in (("GET", "/api/memory/items"), ("GET", "/api/memory/items/x"), ("GET", f"{synth}/items"), ("GET", f"{synth}/items/x"), ("POST", "/api/memory/facts"), ("POST", f"{synth}/facts")):
        assert not is_pat_allowed_route(method, path), path
        assert not _is_public(path), path


# --- a person's memory ---------------------------------------------------------------------------


@pytest.fixture
def person(tmp_path, monkeypatch):
    """A browser signed in as one account, with memories in files."""
    backend = DeerMem(backend_config={"storage_path": str(tmp_path), "token_counting": "char", "debounce_seconds": 300})
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: backend)
    who = {"id": uuid4()}
    app = make_authed_test_app(bind_current_user=True, user_factory=lambda: _user(who["id"]))
    app.include_router(memory.router)
    with TestClient(app) as client:
        client.who, client.backend = who, backend
        yield client


def _user(user_id):
    from app.gateway.auth.models import User

    return User(id=user_id, email=f"{user_id}@example.com", password_hash="x", system_role="user")


def facts(client, *texts, **more):
    stored = [{"id": f"p{number}", "content": content, "category": "context", "confidence": 0.5, "createdAt": f"2026-01-0{number + 1}T00:00:00Z", "source": "manual", **more} for number, content in enumerate(texts)]
    assert client.post("/api/memory/import", json={"facts": stored}).status_code == 200


def test_a_person_reads_their_memory_a_page_at_a_time_and_searches_it(person):
    facts(person, "Tea at four", "Café on Friday", "窑炉周一点火")
    page = person.get("/api/memory/items?limit=2").json()
    assert ([item["content"] for item in page["items"]], page["found"], page["total"], page["limit"], page["full"]) == (["窑炉周一点火", "Café on Friday"], 3, 3, 100, [])
    rest = person.get(f"/api/memory/items?limit=2&before={page['next']}").json()
    assert ([item["content"] for item in rest["items"]], rest["next"]) == (["Tea at four"], None)
    for search, found in (("cafe", "Café on Friday"), ("周一", "窑炉周一点火")):
        page = person.get(f"/api/memory/items?search={quote(search)}").json()
        assert ([item["content"] for item in page["items"]], page["found"], page["total"]) == ([found], 1, 3)
    assert person.get("/api/memory/items?before=%21").status_code == 422
    one = person.get("/api/memory/items/p0").json()["item"]
    assert (one["content"], one["agent_name"], one["origin"]["kind"]) == ("Tea at four", None, "hand")
    assert person.get("/api/memory/items/nothing").status_code == 404
    # Another account reads nothing of it.
    person.who["id"] = uuid4()
    assert person.get("/api/memory/items").json()["total"] == 0 and person.get("/api/memory/items/p0").status_code == 404


def test_the_first_page_of_a_persons_own_memory_has_the_summaries(person):
    stored = {
        "user": {"topOfMind": {"summary": "The spring order"}, "workContext": {"summary": "Runs a pottery"}, "personalContext": {"summary": "  "}},
        "history": {"longTermBackground": {"summary": "Since 2019"}, "recentMonths": {"summary": "A new kiln"}},
    }
    assert "summary" not in person.get("/api/memory/items").json()
    assert person.post("/api/memory/import", json={**stored, "facts": [{"id": f"p{number}", "content": f"Jar {number}"} for number in range(2)]}).status_code == 200
    expected = ["Runs a pottery", "The spring order", "A new kiln", "Since 2019"]
    page = person.get("/api/memory/items?limit=1").json()
    assert page["summary"] == expected
    assert person.get("/api/memory/items?search=nothing").json()["summary"] == expected
    assert "summary" not in person.get(f"/api/memory/items?limit=1&before={page['next']}").json()
    assert "summary" not in person.get("/api/memory/items?agent_name=helper").json()
    assert "summary" not in person.get("/api/memory/items/p0").json()["item"]


def test_a_persons_items_name_the_conversation_and_no_field_that_is_nobodys(person):
    facts(person, "Tea at four")
    backend, user_id = person.backend, str(person.who["id"])
    backend.create_fact("Lemons on Tuesday", user_id=user_id)
    document = backend.get_memory(user_id=user_id)
    for fact in document["facts"]:
        fact.update({"source": {"type": "conversation", "threadId": "chat-9"}, **EVERY_FIELD, "keptForTheHost": "host-only-value", "heldSince": "2026-01-01", "origin": {"by": {"id": "bob"}}})
    with patch.object(type(backend), "get_memory", lambda *_args, **_kwargs: document):
        answers = [person.get("/api/memory/items").json(), person.get("/api/memory/items/p0").json()]
    for answer in answers:
        items = answer.get("items") or [answer["item"]]
        for item in items:
            assert set(item) <= PERSON_TOO and (item["source"], item["origin"]["kind"], item["origin"]["thread"]) == ("chat-9", "unknown", "chat-9")
            assert "by" not in item["origin"] and item["title"] == "Kiln days"
        assert "host-only" not in json.dumps(answer) and "heldSince" not in json.dumps(answer)


def test_a_custom_agents_items_are_named_by_its_name(person):
    assert person.post("/api/memory/facts?agent_name=helper", json={"content": "Only the helper's"}).status_code == 200
    page = person.get("/api/memory/items?agent_name=helper").json()
    assert [(item["content"], item["agent_name"]) for item in page["items"]] == [("Only the helper's", "helper")]
    assert person.get("/api/memory/items").json()["items"] == []


def test_a_persons_change_can_be_answered_with_the_item_alone(person):
    made = person.post("/api/memory/facts?answer=item", json={"content": "Tea at four"}).json()
    assert set(made) == {"item", "total", "revision"} and (made["item"]["content"], made["item"]["origin"]["kind"], made["total"]) == ("Tea at four", "hand", 1)
    assert set(made["item"]) <= PERSON_TOO
    item_id = made["item"]["id"]
    assert person.post("/api/memory/facts?answer=item", json={"content": "Tea at four"}).status_code == 409
    changed = person.patch(f"/api/memory/facts/{item_id}?answer=item", json={"content": "Tea at five"}).json()
    assert (changed["item"]["content"], changed["total"]) == ("Tea at five", 1)
    gone = person.delete(f"/api/memory/facts/{item_id}?answer=item").json()
    assert (gone["item"], gone["total"]) == (None, 0)
    assert person.delete(f"/api/memory/facts/{item_id}?answer=item").status_code == 404
    assert person.patch(f"/api/memory/facts/{item_id}?answer=item", json={"confidence": 0.1}).status_code == 404


def test_a_full_memory_in_files_is_said_and_refuses(person, tmp_path, monkeypatch):
    backend = DeerMem(backend_config={"storage_path": str(tmp_path / "small"), "token_counting": "char", "max_facts": 10})
    monkeypatch.setattr("deerflow.agents.memory.get_memory_manager", lambda: backend)
    user_id = str(person.who["id"])
    for number in range(10):
        backend.create_fact(f"Jar {number}", confidence=0.9, user_id=user_id)
    assert person.get("/api/memory/items").json()["full"] == [{"agent_name": None, "only_by_hand": False}]
    response = person.post("/api/memory/facts?answer=item", json={"content": "One more", "confidence": 0.0})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "memory_full" and response.json()["detail"]["limit"] == 10


def test_whole_answers_are_checked_and_written_off_the_loop(person):
    facts(person, "Tea at four")
    on_the_loop = []

    def on_loop():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return False
        return True

    def noting(real):
        def noted(*args, **kwargs):
            on_the_loop.append((real.__name__, on_loop(), threading.get_ident()))
            return real(*args, **kwargs)

        return noted

    with patch.object(memory, "memory_response", noting(memory.memory_response)), patch.object(memory, "_written", noting(memory._written)):
        answers = [person.get(path) for path in ("/api/memory", "/api/memory/export", "/api/memory/status")]
        answers.append(person.post("/api/memory/reload"))
    assert [response.status_code for response in answers] == [200] * 4 and len(on_the_loop) == 8 and not any(loop for _name, loop, _thread in on_the_loop)
    assert all(response.headers["content-type"] == "application/json" for response in answers)
    assert answers[0].json() == answers[1].json() == answers[2].json()["data"]
    assert answers[0].json()["facts"][0]["content"] == "Tea at four" and "sourceError" not in answers[0].json()["facts"][0]

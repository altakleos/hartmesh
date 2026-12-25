"""The routes for a person's own model in a chat and in new chats, and what a deletion and a branch do with it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import pytest_asyncio
from _conversation_people_test_support import people_case
from _storage_spaces_test_support import ALICE, BOB, operation
from _synth_files_test_support import CAROL, DAVE
from sqlalchemy import select
from support.page_answers import pages_read
from test_agent_instances import instances as instances
from test_synth_branch import branch, conversation_with_files
from test_synth_branch import surface as surface

from app.gateway.routers import chat_model_choice
from deerflow.config import where_text_goes
from deerflow.persistence.base import Base
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.thread_model_choices import Choice, Holding, ThreadModelChoiceRow, ThreadModelChoices
from deerflow.persistence.user.model import UserPreferenceRow

NEW = "/api/model-choices/new-chats"
BROWSER = "/api/model-choices/from-browser"
LARGE = {"model_name": "large", "mode": "ultra"}
NEVER = {"model_name": None, "mode": None, "kept": False}
BEGINS = {**NEVER, "begins": True}


def of(chat):
    return f"/api/threads/{chat}/model-choice"


@pytest.fixture
def opened(monkeypatch):
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", True)


async def with_choices(case):
    async with case.sf.kw["bind"].begin() as connection:
        await connection.run_sync(Base.metadata.create_all, tables=[ThreadModelChoiceRow.__table__, UserPreferenceRow.__table__])
    case.app.state.thread_model_choices = ThreadModelChoices(case.sf)
    return case


@pytest_asyncio.fixture
async def made(instances, monkeypatch):  # noqa: F811
    made = await with_choices(await people_case(instances, monkeypatch))
    made.app.include_router(chat_model_choice.router)
    return made


async def rows(case):
    async with case.sf() as session:
        return {(row.thread_id, row.user_id): Choice(row.model_name, row.mode) for row in (await session.scalars(select(ThreadModelChoiceRow))).all()}


@pytest.mark.parametrize(
    "ready,store,source,told",
    [(True, True, "session", True), (True, True, "auth_disabled", True), (True, False, "session", None), (True, True, "internal", None), (False, True, "session", None)],
)
def test_the_page_is_told_when_to_ask_here(monkeypatch, ready, store, source, told):
    from fastapi import Request
    from fastapi.testclient import TestClient
    from test_features_router import _app_with_config

    from app.gateway.auth.models import User

    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", ready)
    app = _app_with_config(agents_api_enabled=True)
    app.state.thread_model_choices = object() if store else None

    @app.middleware("http")
    async def by(request: Request, call_next):
        request.state.auth_source = source
        request.state.user = User.model_construct(email="ann@example.test", system_role="user", password_hash="x")
        return await call_next(request)

    with TestClient(app) as client:
        features = client.get("/api/features").json()
    assert features.get("chat_model_choice") is told and ("chat_model_choice" in features) is bool(told)
    # Whom the pages can ask about the companies depends on nobody.
    assert (features.get("where_text_goes") is True, "where_text_goes" in features) == (ready, ready)


@pytest.mark.asyncio
async def test_while_closed_none_of_the_paths_is_there(instances, monkeypatch):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", False)
    closed = await with_choices(await people_case(instances, monkeypatch))
    closed.app.include_router(chat_model_choice.router)
    chat = await closed.conversation(BOB)
    async with closed.client(BOB) as client:
        absent = (await client.get("/api/there-is-no-such-path")).json()
        for method, path, body in (("GET", of(chat), None), ("PUT", of(chat), LARGE), ("GET", NEW, None), ("PUT", NEW, LARGE), ("POST", BROWSER, {"chats": {}, "general": LARGE})):
            answer = await client.request(method, path, json=body)
            assert (answer.status_code, answer.json()) == (404, absent), path
    assert await rows(closed) == {}


@pytest.mark.asyncio
async def test_two_people_in_one_conversation_each_have_their_own(made, opened):
    chat = await made.conversation(BOB)
    await made.add(BOB, chat, CAROL)

    async def listed():
        async with made.sf() as session:
            row = await session.get(ThreadMetaRow, chat)
            return row.updated_at, row.metadata_json

    before = await listed()
    async with made.client(BOB) as bob, made.client(CAROL) as carol:
        answer = await bob.get(of(chat))
        assert (answer.status_code, answer.json(), answer.headers["cache-control"]) == (200, BEGINS, "no-store")
        assert (await bob.put(of(chat), json=LARGE)).json() == {**LARGE, "kept": True}
        assert (await carol.get(of(chat))).json() == BEGINS
        await carol.put(of(chat), json={"model_name": "small", "mode": None})
        kept = await bob.get(of(chat))
        assert kept.json() == {**LARGE, "kept": True}
        pages_read("chat_begins", BEGINS)
        pages_read("chat_kept", kept.json())
        # The usual thinking time is no choice; with the default model nothing is left of one.
        assert (await bob.put(of(chat), json={"model_name": None, "mode": "pro"})).json() == {"model_name": None, "mode": None, "kept": True}
    assert await rows(made) == {(chat, "bob"): Choice(), (chat, "carol"): Choice("small", None)}
    # Nothing moved in anybody's list, and nothing stands where others read it.
    assert await listed() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("person", [ALICE, DAVE], ids=["the synth's owner", "a stranger"])
async def test_who_cannot_open_the_chat_can_neither_read_nor_choose(made, opened, person):
    chat = await made.conversation(BOB)
    ordinary = (await made.threads.create(operation(), user_id="bob"))["thread_id"]
    async with made.client(person) as client:
        for name in (chat, ordinary, "there-is-none"):
            assert (await client.get(of(name))).status_code == (await client.put(of(name), json=LARGE)).status_code == 404
    assert await rows(made) == {}


@pytest.mark.asyncio
async def test_what_a_choice_can_be(made, opened):
    chat = await made.conversation(BOB)
    wrong = [{}, {"model_name": "large"}, {"mode": "ultra"}, {**LARGE, "mode": "marker"}, {**LARGE, "user_id": "carol"}]
    wrong += [{"model_name": name, "mode": None} for name in ("", "  ", "a\x00b", "a\nb", "x" * 256, 7)]
    async with made.client(BOB) as client:
        for body in wrong:
            for path in (of(chat), NEW):
                assert (await client.put(path, json=body)).status_code == 422, body
        # Disabled or removed models are accepted, as they may return.
        assert (await client.put(of(chat), json={"model_name": "gone", "mode": None})).status_code == 200


@pytest.mark.asyncio
async def test_a_key_of_a_program_reads_and_changes_none(made, monkeypatch, opened):
    from app.gateway.auth import pat

    chat = await made.conversation(BOB)

    async def authenticate(_app, _header):
        return SimpleNamespace(id="bob", system_role="user"), {"threads:read", "threads:write", "runs:read"}

    monkeypatch.setattr(pat, "authenticate_pat", authenticate)
    async with made.client(BOB) as client:
        client.headers["Authorization"] = "Bearer fixture"
        assert (await client.get(NEW)).status_code == (await client.put(of(chat), json=LARGE)).status_code == 403


@pytest.mark.asyncio
async def test_what_new_chats_start_with_moves_no_chat_that_exists(made, opened):
    chat = await made.conversation(BOB)
    async with made.client(BOB) as bob, made.client(CAROL) as carol:
        assert (await bob.get(NEW)).json() == NEVER
        assert (await bob.put(NEW, json=LARGE)).json() == (await bob.get(NEW)).json() == {**LARGE, "kept": True}
        # Nobody has written in this one yet. Once somebody has, it goes on without the setting.
        assert ((await bob.get(of(chat))).json(), (await carol.get(NEW)).json()) == (BEGINS, NEVER)
        async with made.sf.begin() as session:
            session.add(RunRow(run_id="r-1", thread_id=chat, user_id="bob", status="success"))
        assert (await bob.get(of(chat))).json() == NEVER
        await bob.put(NEW, json={"model_name": None, "mode": None})
        assert (await bob.get(NEW)).json() == {"model_name": None, "mode": None, "kept": True}


@pytest.mark.asyncio
async def test_a_browser_hands_over_only_for_chats_its_person_can_open(made, opened):
    mine, others = await made.conversation(BOB), await made.conversation(CAROL)
    ordinary = (await made.threads.create(operation(), user_id="bob"))["thread_id"]
    body = {"chats": {mine: "own", others: "own", "there-is-none": "own", "x" * 3000: "own", "a\x00b": "own", ordinary: "a\x00b"}, "general": {"model_name": "large", "mode": "pro"}, "new_chats": {"model_name": None, "mode": "flash"}}
    async with made.client(BOB) as client:
        for _ in range(2):
            answer = await client.post(BROWSER, json=body)
            assert (answer.status_code, answer.content) == (204, b""), answer.text
        assert (await client.get(NEW)).json() == {"model_name": None, "mode": "flash", "kept": True}
    assert await rows(made) == {(mine, "bob"): Choice("own", None), (ordinary, "bob"): Choice("large", None)}


@pytest.mark.asyncio
async def test_a_browser_hands_over_for_a_chat_without_an_owner_that_its_person_wrote(made, opened, monkeypatch):
    theirs, unproved = [(await made.threads.create(operation(), user_id=None))["thread_id"] for _ in range(2)]

    async def wrote(_app, person, chat):
        return (person, chat) == ("bob", theirs)

    monkeypatch.setattr("app.gateway.unowned_chats._wrote_it", wrote)
    nothing = {"model_name": None, "mode": None}
    async with made.client(BOB) as client:
        answer = await client.post(BROWSER, json={"chats": {theirs: "own", unproved: "own"}, "general": nothing, "new_chats": nothing})
    assert answer.status_code == 204, answer.text
    assert await rows(made) == {(theirs, "bob"): Choice("own", None)}


@pytest.mark.asyncio
async def test_without_a_database_it_is_said(instances, monkeypatch, opened):  # noqa: F811
    made = await people_case(instances, monkeypatch)
    made.app.include_router(chat_model_choice.router)
    async with made.client(BOB) as client:
        assert (await client.get(NEW)).status_code == (await client.put(NEW, json=LARGE)).status_code == 503


@pytest.mark.asyncio
@pytest.mark.parametrize("ready", [True, False], ids=["open", "closed"])
async def test_a_branch_takes_over_what_whoever_makes_it_chose(surface, monkeypatch, ready):  # noqa: F811
    monkeypatch.setattr(where_text_goes, "WHERE_TEXT_GOES_READY", ready)
    await with_choices(surface)
    chat = await conversation_with_files(surface, BOB, CAROL)
    await surface.app.state.thread_model_choices.keep(chat, "bob", Choice("small", None))
    await surface.app.state.thread_model_choices.keep(chat, "carol", Choice("large", "ultra"))
    answer = await branch(surface, CAROL, chat)
    assert answer.status_code == 200, answer.text
    new = {who: choice for (thread, who), choice in (await rows(surface)).items() if thread == answer.json()["thread_id"]}
    assert new == ({"carol": Choice("large", "ultra")} if ready else {})


@pytest.mark.asyncio
async def test_a_branch_goes_on_as_its_chat_did_whatever_new_chats_start_with(surface, opened):  # noqa: F811
    """The chat had no choice of its own, so its branch has none either: nothing it is made with counts as a new chat."""
    await with_choices(surface)
    chat = await conversation_with_files(surface, BOB, CAROL)
    choices = surface.app.state.thread_model_choices
    async with surface.sf() as session, session.begin():
        session.add(UserPreferenceRow(user_id="bob", key="model_name", value="large"))
        session.add(RunRow(run_id="bob-wrote", thread_id=chat, user_id="bob", status="success"))
    assert await choices.holding(chat, "bob") == Holding(None, False)
    answer = await branch(surface, BOB, chat)
    assert answer.status_code == 200, answer.text
    new = answer.json()["thread_id"]
    assert await choices.holding(new, "bob") == Holding(None, False)
    async with surface.sf() as session:
        assert (await session.scalars(select(RunRow).where(RunRow.thread_id == new))).all() == []
    # For somebody added to it later it is new.
    assert await choices.holding(new, "carol") == Holding(None, True)


@pytest.mark.asyncio
async def test_a_branch_is_made_also_when_the_choice_cannot_be_copied(surface, opened, monkeypatch, caplog):  # noqa: F811
    await with_choices(surface)
    chat = await conversation_with_files(surface, BOB)

    async def fails(*_):
        raise RuntimeError("stand-in")

    monkeypatch.setattr(surface.app.state.thread_model_choices, "copy", fails)
    assert (await branch(surface, BOB, chat)).status_code == 200
    assert "starts with the default model" in caplog.text


@pytest.mark.asyncio
async def test_the_choices_go_with_the_conversation(surface):  # noqa: F811
    """Also while closed: a row that is there never outlives its chat."""
    await with_choices(surface)
    chat, other = await conversation_with_files(surface, BOB), await conversation_with_files(surface, BOB)
    for thread in (chat, other):
        await surface.app.state.thread_model_choices.keep(thread, "bob", Choice("large", None))
    answer = await surface.call(BOB, "DELETE", f"/api/threads/{chat}")
    assert answer.status_code == 200, answer.text
    assert set(await rows(surface)) == {(other, "bob")}

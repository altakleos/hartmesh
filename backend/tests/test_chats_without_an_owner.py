"""A conversation that no row gives an owner: only the person proved to have written it may use it.

The Gateway is started whole, once for each kind of database. A start takes seconds, so
each test asks everything it can of the same one. What proves the writer has its own
file, ``test_who_wrote_an_ownerless_chat.py``, and so has the operator's command,
``test_ownerless_chats_command.py``.
"""

import asyncio
import io
import time
import uuid
import zipfile

import pytest
from support.real_gateway import ANSWER, AnsweringModel
from support.two_people import NO_OWNER, NO_ROW, WORDS, requests_for, run_with
from support.two_people import house as house
from support.two_people import real_gateway as real_gateway

from app.gateway import services, unowned_chats
from app.gateway.internal_auth import create_internal_auth_headers
from deerflow.persistence.thread_meta import ThreadMetaRepository

pytestmark = pytest.mark.no_auto_user


def test_it_is_its_authors_with_the_first_request_and_a_foreign_one_to_anybody_else(house):
    foreign = house.chat()
    theirs = {lost: house.chat(lost=lost) for lost in (NO_OWNER, NO_ROW)}
    for chat in theirs.values():
        before = house.holds(chat)
        for name in requests_for(chat):
            answered, other = house.ask("casey", chat, name), house.ask("casey", foreign, name)
            assert (answered.status_code, answered.text.replace(chat, "it")) == (404, other.text.replace(foreign, "it")), name
        assert house.holds(chat) == before
        assert WORDS in house.ask("toni", chat, "messages").text
        assert house.owner(chat) == house.ids["toni"]

    for lost in theirs:
        for name in ("chat", "rename", "run", "run named in the body", "claim", "goal set", "delete"):
            chat = house.chat(lost=lost)
            answered = house.ask("toni", chat, name)
            assert answered.status_code == 200, (name, answered.text)
            if name == "delete":
                assert house.holds(chat) == {"runs": 0, "run_events": 0, "checkpoints": 0, "owner": "no row"}
                continue
            assert house.owner(chat) == house.ids["toni"], name
            assert house.ask("casey", chat, "messages").status_code == 404
            with house.as_("toni") as asks:
                assert chat in asks.post("/api/threads/search", json={}).text

    # A chat app speaks for one person, and gets no further than that person.
    chat = house.chat(lost=NO_OWNER)
    for person, status, owner in (("casey", 404, None), ("toni", 200, house.ids["toni"])):
        headers = create_internal_auth_headers(owner_user_id=house.ids[person]) | {"X-CSRF-Token": "made-up", "Cookie": "csrf_token=made-up"}
        for name in ("claim", "goal set", "run"):
            method, path, body = requests_for(chat)[name]
            answered = house.browser.request(method, path, json=body, headers=headers)
            assert (answered.status_code, house.owner(chat)) == (status, owner), (person, name, answered.text)


def test_what_is_asked_of_an_ordinary_and_of_a_new_chat(house, monkeypatch):
    chat, begun = house.chat(), []
    asked = []
    for name in ("anything_saved", "whose"):
        real = getattr(unowned_chats, name)
        monkeypatch.setattr(unowned_chats, name, lambda *args, _name=name, _real=real, **more: asked.append(_name) or _real(*args, **more))
    for name in ("chat", "messages", "run", "run named in the body", "claim", "goal set", "rename"):
        assert house.ask("toni", chat, name).status_code == 200, name
        assert house.ask("casey", chat, name).status_code == 404
    with house.as_("toni") as asks:
        assert asks.post("/api/threads", json={"metadata": {}}).status_code == 200
    with monkeypatch.context() as broken:
        # Nor does a chat with an owner depend on what is asked about the others.
        broken.setattr(house.browser.app.state, "run_store", None)
        assert [house.ask(person, chat, "chat").status_code for person in ("toni", "casey")] == [200, 404]
    assert asked == []

    for name in ("run named in the body", "stream named in the body", "goal set", "claim"):
        begun.append(str(uuid.uuid4()))
        assert house.ask("toni", begun[-1], "messages").status_code == 200  # Its page asks before it exists.
        answered = house.ask("toni", begun[-1], name)
        assert (answered.status_code, house.owner(begun[-1])) == (200, house.ids["toni"]), (name, answered.text)
        assert ANSWER in house.ask("toni", begun[-1], "run").text
    assert set(asked) == {"anything_saved"}
    chat = house.chat(lost=NO_OWNER)
    asked.clear()
    for _ in range(2):
        assert house.ask("toni", chat, "messages").status_code == 200
        assert asked == ["whose"]

    # What cannot be found out is an error, and never a chat that is still to begin.
    async def fails(*_args, **_more):
        raise OSError("the disk is away")

    for lost, questions in ((NO_ROW, ("anything_saved", "whose")), (NO_OWNER, ("whose",))):
        chat = house.chat(lost=lost)
        before = house.holds(chat)
        for question in questions:
            with monkeypatch.context() as broken:
                broken.setattr(unowned_chats, question, fails)
                for name in ("messages", "run", "run named in the body", "claim", "delete"):
                    answered = house.ask("toni", chat, name)
                    assert answered.status_code == 503 and "disk" not in answered.text, (question, name, answered.text)
        assert house.holds(chat) == before


def test_a_run_whose_chat_cannot_be_written_down_never_asks_the_model(house, monkeypatch):
    asked, chats = [], []
    real = AnsweringModel._generate
    for wait in (0, 30):

        async def cannot(self, *_args, _wait=wait, **_options):
            await asyncio.sleep(_wait)
            raise OSError("the disk is full")

        with monkeypatch.context() as broken:
            broken.setattr(AnsweringModel, "_generate", lambda self, *args, **options: asked.append(1) or real(self, *args, **options))
            broken.setattr(services, "_THREAD_METADATA_SETUP_TIMEOUT_SECONDS", 1)
            broken.setattr(ThreadMetaRepository, "create", cannot)
            chats.append(str(uuid.uuid4()))
            for name in ("run named in the body", "stream named in the body"):
                answered = house.ask("toni", chats[-1], name)
                assert ANSWER not in answered.text and "disk" not in answered.text
                if name.startswith("stream"):
                    # The page learns it from the stream itself.
                    assert answered.text.count("event: error") == 1 and answered.text.index("event: error") < answered.text.index("event: end"), answered.text
    assert asked == []
    for chat in chats:
        assert house.sql("SELECT DISTINCT status FROM runs WHERE thread_id = :chat", chat=chat) == [("error",)]
        assert (house.holds(chat)["checkpoints"], house.owner(chat)) == (0, "no row")
        # Nothing was said there, so the same person goes on in it, and nobody else.
        assert house.ask("casey", chat, "run named in the body").status_code == 404
        assert ANSWER in house.ask("toni", chat, "run named in the body").text
        assert house.owner(chat) == house.ids["toni"]


def _soon(true, what):
    until = time.monotonic() + 60
    while not true():
        assert time.monotonic() < until, what
        time.sleep(0.1)


def test_chat_apps_schedules_exports_and_deletions_go_on(house):
    # A chat app begins a chat and gets the same message twice, also when the chat lost its row in between.
    toni = create_internal_auth_headers(owner_user_id=house.ids["toni"]) | {"X-CSRF-Token": "made-up", "Cookie": "csrf_token=made-up"}
    app = house.browser.post("/api/threads", json={}, headers=toni).json()["thread_id"]
    for number, lost in enumerate(("SELECT 1", "SELECT 1", NO_ROW, NO_OWNER)):
        house.sql(lost, chat=app)
        answered = house.browser.post(f"/api/threads/{app}/runs/wait", json=run_with(WORDS), headers=toni | {"Idempotency-Key": "message-1"})
        # A message that is delivered again learns how its run ended.
        assert answered.status_code == 200 and (answered.json() == {"status": "success", "error": None} if number else ANSWER in answered.text), (number, answered.text)
        assert (house.holds(app)["runs"], house.owner(app)) == (1, house.ids["toni"])

    # A schedule writes in a chat of its person's, or begins one each time, but never in one without an owner.
    chat, lost = house.chat(), house.chat(lost=NO_OWNER)
    timed = {"title": "Rounds", "prompt": "Go round.", "schedule_type": "cron", "schedule_spec": {"cron": "0 9 1 1 *"}, "timezone": "UTC"}
    with house.as_("casey") as asks:
        assert asks.post("/api/scheduled-tasks", json=timed | {"context_mode": "reuse_thread", "thread_id": lost}).status_code == 404
    with house.as_("toni") as asks:
        for mode in ({"context_mode": "reuse_thread", "thread_id": chat}, {}):
            made = asks.post("/api/scheduled-tasks", json=timed | mode)
            assert made.status_code in (200, 201), made.text
            begun = asks.post(f"/api/scheduled-tasks/{made.json()['id']}/trigger")
            assert begun.status_code == 200, begun.text
            wrote = begun.json()["thread_id"]
            _soon(lambda: ("running",) not in (states := house.sql("SELECT status FROM runs WHERE thread_id = :chat", chat=wrote)) and states and ("pending",) not in states, "the schedule wrote")
            assert (wrote == chat, house.owner(wrote)) == (bool(mode), house.ids["toni"])
            assert ANSWER in asks.get(f"/api/threads/{wrote}/messages").text

    # What a person takes along and what goes with them: also what is proved to be theirs, and nothing undecided.
    theirs, undecided = house.chat(person="casey", lost=NO_ROW), house.chat(person="casey", lost=NO_OWNER)
    house.sql("UPDATE runs SET user_id = NULL WHERE thread_id = :chat", chat=undecided)
    kept = house.holds(undecided)
    with house.as_("casey") as asks:
        assert asks.get(f"/api/threads/{theirs}").status_code == 200
        assert asks.post("/api/account/export").status_code == 202
        _soon(lambda: asks.get("/api/account/export").json()["state"] == "ready", "the export is there")
        with zipfile.ZipFile(io.BytesIO(asks.get("/api/account/export/parts/1").content)) as archive:
            words = b"".join(archive.read(name) for name in archive.namelist()).decode(errors="replace")
        assert theirs in words and undecided not in words
    house.sql(NO_ROW, chat=theirs)
    house.sql("UPDATE users SET system_role = 'admin' WHERE id = :toni", toni=house.ids["toni"])
    with house.as_("toni") as asks:
        for act in ("turn-off", "delete"):
            done = asks.post(f"/api/v1/people/{house.ids['casey']}/{act}", json={"act_id": str(uuid.uuid4())})
            assert done.status_code == 200, done.text
    _soon(lambda: house.holds(theirs) == {"runs": 0, "run_events": 0, "checkpoints": 0, "owner": "no row"}, "the person's chat is gone")
    assert house.holds(undecided) == kept
    assert house.holds(chat)["owner"] == house.ids["toni"]


def test_without_sign_in_every_chat_is_open_as_before(house, monkeypatch):
    chats = {lost: house.chat(lost=lost) for lost in (NO_OWNER, NO_ROW)}
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "1")
    for lost, chat in chats.items():
        before = house.holds(chat)
        assert house.browser.get(f"/api/threads/{chat}/state").status_code == 200
        assert house.holds(chat) == before
        answered = house.browser.post(f"/api/threads/{chat}/runs/wait", json=run_with("And then?"), headers={"X-CSRF-Token": "x", "Cookie": "csrf_token=x"})
        assert answered.status_code == (200 if lost == NO_OWNER else 404), answered.text
        assert (ANSWER in answered.text) is (lost == NO_OWNER), answered.text

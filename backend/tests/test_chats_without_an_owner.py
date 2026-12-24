"""A conversation that no row gives an owner: only the person proved to have written it may use it.

The Gateway is started whole, on SQLite and on PostgreSQL. Toni begins every chat,
Casey is somebody else with an account, and what makes a chat ownerless is done to
its row, as an earlier release or a failed write left it. A start takes seconds, so
each test asks everything it can of the same one.
"""

import asyncio
import io
import json
import subprocess
import sys
import time
import uuid
import zipfile
from contextlib import contextmanager

import pytest
import sqlalchemy as sa
from support.real_gateway import ANSWER, PASSWORD, AnsweringModel
from support.real_gateway import real_gateway as real_gateway

from app.gateway import services, unowned_chats
from app.gateway.internal_auth import create_internal_auth_headers
from deerflow.config.paths import get_paths
from deerflow.persistence.engine import get_session_factory
from deerflow.persistence.thread_meta import ThreadMetaRepository

pytestmark = pytest.mark.no_auto_user
WORDS = "What only Toni wrote."
NO_OWNER, NO_ROW = "UPDATE threads_meta SET user_id = NULL WHERE thread_id = :chat", "DELETE FROM threads_meta WHERE thread_id = :chat"


def _run(words, chat=None):
    """A message; with *chat* for the routes that take a conversation from the body and begin a new one."""
    named = {"config": {"configurable": {"thread_id": chat}}} if chat else {}
    return {"assistant_id": "lead_agent", "input": {"messages": [{"role": "user", "content": words}]}, **named}


class House:
    """The Gateway with two people in it, and its database beside it."""

    def __init__(self, browser):
        self.browser = browser
        self.people = {"toni": self._leaves()}
        joined = browser.post("/api/v1/auth/register", json={"email": "casey@example.com", "password": PASSWORD})
        assert joined.status_code == 201, joined.text
        browser.headers["X-CSRF-Token"] = browser.cookies["csrf_token"]
        self.people["casey"] = self._leaves()
        self.ids = {}
        for person in self.people:
            with self.as_(person) as asks:
                self.ids[person] = asks.get("/api/v1/auth/me").json()["id"]

    def _leaves(self):
        kept = dict(self.browser.cookies), self.browser.headers.pop("X-CSRF-Token")
        self.browser.cookies.clear()
        return kept

    @contextmanager
    def as_(self, person):
        cookies, token = self.people[person]
        self.browser.cookies.update(cookies)
        self.browser.headers["X-CSRF-Token"] = token
        try:
            yield self.browser
        finally:
            self._leaves()

    def ask(self, person, chat, name):
        method, path, body = _requests(chat)[name]
        with self.as_(person) as asks:
            return asks.request(method, path, json=body)

    def sql(self, statement, **values):
        async def ask():
            async with get_session_factory()() as session, session.begin():
                result = await session.execute(sa.text(statement), {key: value for key, value in values.items() if f":{key}" in statement})
                return [tuple(row) for row in result] if result.returns_rows else None

        return self.browser.portal.call(ask)

    def owner(self, chat):
        """The owner of the row, None where it names nobody, or that there is no row."""
        rows = self.sql("SELECT user_id FROM threads_meta WHERE thread_id = :chat", chat=chat)
        return rows[0][0] if rows else "no row"

    def holds(self, chat):
        """How much is saved of a chat, and for whom."""
        counted = {table: self.sql(f"SELECT count(*) FROM {table} WHERE thread_id = :chat", chat=chat)[0][0] for table in ("runs", "run_events", "checkpoints")}
        return counted | {"owner": self.owner(chat)}

    def chat(self, *, person="toni", words=WORDS, lost=None):
        chat = str(uuid.uuid4())
        with self.as_(person) as asks:
            answered = asks.post("/api/runs/wait", json=_run(words, chat))
        assert answered.status_code == 200 and ANSWER in answered.text, answered.text
        assert self.owner(chat) == self.ids[person]
        if lost:
            self.sql(lost, chat=chat)
        return chat


@pytest.fixture
def house(real_gateway):
    return House(real_gateway)


def _requests(chat):
    """Every way to read, change, claim or delete a chat by its address."""
    at = f"/api/threads/{chat}"
    return {
        "chat": ("GET", at, None),
        "state": ("GET", f"{at}/state", None),
        "history": ("POST", f"{at}/history", {"limit": 5}),
        "messages": ("GET", f"{at}/messages", None),
        "page": ("GET", f"{at}/messages/page", None),
        "runs": ("GET", f"{at}/runs", None),
        "usage": ("GET", f"{at}/token-usage", None),
        "goal": ("GET", f"{at}/goal", None),
        "write": ("POST", f"{at}/state", {"values": {"title": "Changed"}}),
        "rename": ("PATCH", at, {"metadata": {"title": "Changed"}}),
        "run": ("POST", f"{at}/runs/wait", _run("Let me in.")),
        "stream": ("POST", f"{at}/runs/stream", _run("Let me in.")),
        "run named in the body": ("POST", "/api/runs/wait", _run("Let me in.", chat)),
        "stream named in the body": ("POST", "/api/runs/stream", _run("Let me in.", chat)),
        "goal set": ("PUT", f"{at}/goal", {"objective": "Take it"}),
        "claim": ("POST", "/api/threads", {"thread_id": chat, "metadata": {}}),
        "delete": ("DELETE", at, None),
    }


def test_it_is_its_authors_with_the_first_request_and_a_foreign_one_to_anybody_else(house):
    foreign = house.chat()
    theirs = {lost: house.chat(lost=lost) for lost in (NO_OWNER, NO_ROW)}
    for chat in theirs.values():
        before = house.holds(chat)
        for name in _requests(chat):
            answered, other = house.ask("casey", chat, name), house.ask("casey", foreign, name)
            assert (answered.status_code, answered.text.replace(chat, "it")) == (404, other.text.replace(foreign, "it")), name
        assert house.holds(chat) == before
        assert WORDS in house.ask("toni", chat, "messages").text
        assert house.owner(chat) == house.ids["toni"]

    for lost, chat in theirs.items():
        for name in ("chat", "rename", "run", "run named in the body", "claim", "goal set", "delete"):
            house.sql(lost, chat=chat)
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
            method, path, body = _requests(chat)[name]
            answered = house.browser.request(method, path, json=body, headers=headers)
            assert (answered.status_code, house.owner(chat)) == (status, owner), (person, name, answered.text)


UNPROVED = {
    "nobody is named": ["UPDATE runs SET user_id = NULL WHERE thread_id = :chat", "UPDATE run_events SET user_id = NULL WHERE thread_id = :chat"],
    "nothing is recorded": ["DELETE FROM runs WHERE thread_id = :chat", "DELETE FROM run_events WHERE thread_id = :chat"],
    "one reply names nobody": ["UPDATE runs SET user_id = NULL WHERE run_id = :first"],
    "two are named": ["UPDATE runs SET user_id = :casey WHERE run_id = :last"],
    "two wrote words": ["UPDATE run_events SET user_id = :casey WHERE run_id = :last"],
    # The words are older than the only replies on record.
    "Casey came later": [
        "DELETE FROM run_events WHERE run_id = :first",
        "DELETE FROM runs WHERE run_id = :first",
        "UPDATE runs SET user_id = :casey WHERE thread_id = :chat",
        "UPDATE run_events SET user_id = :casey WHERE thread_id = :chat",
    ],
    "Casey's file is in it": [],
}


def test_where_no_single_author_is_proved_the_operator_decides(house):
    chats = {}
    for name, changes in UNPROVED.items():
        chat = chats[name] = house.chat()
        assert house.ask("toni", chat, "run").status_code == 200
        first, last = (run for (run,) in house.sql("SELECT run_id FROM runs WHERE thread_id = :chat ORDER BY created_at", chat=chat))
        for change in changes:
            house.sql(change, chat=chat, first=first, last=last, casey=house.ids["casey"])
        if not changes:
            folder = get_paths().thread_dir(chat, user_id=house.ids["casey"])
            folder.mkdir(parents=True)
            (folder / "note.txt").write_text("Casey's own file")
        # Without an owner first, and then without the row, but for the one the operator gets with it.
        for lost in (NO_OWNER, NO_ROW)[: 1 if name == "nobody is named" else 2]:
            house.sql(lost, chat=chat)
            before = house.holds(chat)
            for person in ("casey", "toni"):
                for request in ("messages", "run named in the body", "claim", "delete"):
                    assert house.ask(person, chat, request).status_code == 404, (name, person, request)
            assert house.holds(chat) == before, name
    proved, taken = house.chat(lost=NO_ROW), house.chat()
    house.chat()
    house.sql("UPDATE threads_meta SET user_id = :casey WHERE thread_id = :chat", casey=house.ids["casey"], chat=taken)
    code, said, text = _command("list")
    assert (code, said["note"]) == (0, "nothing was changed"), said
    listed = {entry["chat"]: entry for entry in said["without_owner"]}
    assert set(listed) == {*chats.values(), proved}
    assert listed[proved]["author"] == house.ids["toni"] and not any("author" in listed[chat] for chat in chats.values())
    assert [entry["chat"] for entry in said["changed_hands"]] == [taken]
    assert not any(word in text for word in (WORDS, ANSWER, "Let me in", "example.com"))

    chat = chats["Casey's file is in it"]
    code, said, _text = _command("assign", chat, "Person@example.com")
    assert (code, said.get("owner"), said.get("files_elsewhere"), said.get("replies_of_others")) == (0, house.ids["toni"], 1, 0), said
    assert WORDS in house.ask("toni", chat, "messages").text
    chat = chats["nobody is named"]
    code, said, _text = _command("assign", chat, house.ids["casey"])
    assert (code, said.get("owner"), said.get("replies_of_others")) == (0, house.ids["casey"], 2), said
    assert WORDS in house.ask("casey", chat, "state").text and house.ask("toni", chat, "state").status_code == 404

    working, none = chats["two are named"], str(uuid.uuid4())
    house.sql("UPDATE runs SET status = 'running' WHERE run_id = (SELECT max(run_id) FROM runs WHERE thread_id = :chat)", chat=working)
    refusals = {
        "this conversation has an owner": (taken, house.ids["toni"]),
        "there is no such conversation": (none, house.ids["toni"]),
        "something is still working in this conversation; try again when it is over": (working, house.ids["toni"]),
        "there is no such account": (working, "nobody@example.com"),
    }
    for error, (chat, account) in refusals.items():
        code, said, _text = _command("assign", chat, account)
        assert (code, said["error"]) == (1, error)
    assert (house.owner(taken), house.owner(working), house.owner(none)) == (house.ids["casey"], "no row", "no row")


def _command(*arguments):
    """The operator's command as it is given, beside the running Gateway."""
    done = subprocess.run([sys.executable, "-m", "app.gateway.ownerless_chats", *arguments], capture_output=True, text=True, timeout=300)
    assert done.stdout.count("\n") == 1, done.stderr
    said = json.loads(done.stdout)
    assert said["returncode"] == done.returncode
    return done.returncode, said, done.stdout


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
    assert asked == []

    for name in ("run named in the body", "stream named in the body", "goal set", "claim"):
        begun.append(str(uuid.uuid4()))
        assert house.ask("toni", begun[-1], "messages").status_code == 200  # Its page asks before it exists.
        answered = house.ask("toni", begun[-1], name)
        assert (answered.status_code, house.owner(begun[-1])) == (200, house.ids["toni"]), (name, answered.text)
        assert ANSWER in house.ask("toni", begun[-1], "run").text
    assert set(asked) == {"anything_saved"}
    house.sql(NO_OWNER, chat=chat)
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
        answered = house.browser.post(f"/api/threads/{app}/runs/wait", json=_run(WORDS), headers=toni | {"Idempotency-Key": "message-1"})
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
        answered = house.browser.post(f"/api/threads/{chat}/runs/wait", json=_run("And then?"), headers={"X-CSRF-Token": "x", "Cookie": "csrf_token=x"})
        assert answered.status_code == (200 if lost == NO_OWNER else 404), answered.text
        assert (ANSWER in answered.text) is (lost == NO_OWNER), answered.text

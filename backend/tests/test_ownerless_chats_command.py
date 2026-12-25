"""The operator's command for chats without an owner, at a database a Gateway works on.

The command is a process of its own, which takes seconds to start. So it is given as an
operator gives it once for each thing it does, and every refusal is asked of the
functions behind it.
"""

import json
import subprocess
import sys
import uuid

import pytest
from support.real_gateway import ANSWER
from support.two_people import NO_OWNER, NO_ROW, WORDS, run_with
from support.two_people import house as house
from support.two_people import real_gateway as real_gateway

from app.gateway import ownerless_chats
from deerflow.config.paths import get_paths
from deerflow.persistence.engine import get_session_factory
from deerflow.runtime.checkpointer.thread_spans import ThreadSpan, saved_states
from deerflow.runtime.user_context import DEFAULT_USER_ID

pytestmark = pytest.mark.no_auto_user


def _command(*arguments):
    """The operator's command as it is given, beside the running Gateway."""
    done = subprocess.run([sys.executable, "-m", "app.gateway.ownerless_chats", *arguments], capture_output=True, text=True, timeout=300)
    assert done.stdout.count("\n") == 1, done.stderr
    said = json.loads(done.stdout)
    assert said["returncode"] == done.returncode
    return done.returncode, said, done.stdout


def _listed(house):
    async def reads():
        app, sf, spans = house.browser.app, get_session_factory(), []
        for (chat,) in chats:
            if ids := [own for ns, own, _parent, _sent in await saved_states(app.state.checkpointer, chat) if not ns]:
                spans.append(ThreadSpan(chat, min(ids), max(ids)))
        return await ownerless_chats.read_all(app, sf, spans)

    chats = house.sql("SELECT DISTINCT thread_id FROM checkpoints")
    said = house.browser.portal.call(reads)
    return {entry["chat"]: entry for entry in said["without_owner"]}, {entry["chat"] for entry in said["changed_hands"]}


def _assigned(house, chat, account):
    async def asks():
        try:
            return await ownerless_chats.assign(house.browser.app, get_session_factory(), chat, account)
        except ownerless_chats.Refusal as refusal:
            return str(refusal)

    return house.browser.portal.call(asks)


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


def _unproved(house, *names):
    chats = {}
    for name in names:
        changes = UNPROVED[name]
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
    return chats


def test_where_no_single_author_is_proved_nobody_gets_it(house):
    chats = _unproved(house, *UNPROVED)
    for what, request in {"renamed between replies": "write", "with a goal": "goal set"}.items():
        chat = chats[what] = house.chat()
        assert house.ask("toni", chat, request).status_code == 200
        house.sql(NO_OWNER, chat=chat)
    # Toni began it, and of her part only the words in Casey's are left.
    for what, lost in {"the beginning is lost": " AND checkpoint_id <= :last", "all states are lost": ""}.items():
        chat = chats[what] = house.chat()
        [(last,)] = house.sql("SELECT max(checkpoint_id) FROM checkpoints WHERE thread_id = :chat", chat=chat)
        house.sql("UPDATE threads_meta SET user_id = :casey WHERE thread_id = :chat", casey=house.ids["casey"], chat=chat)
        assert house.ask("casey", chat, "run").status_code == 200
        assert WORDS in house.ask("casey", chat, "state").text
        house.sql(f"DELETE FROM checkpoints WHERE thread_id = :chat{lost}", chat=chat, last=last)
        for table in ("runs", "run_events"):
            house.sql(f"DELETE FROM {table} WHERE thread_id = :chat AND user_id = :toni", chat=chat, toni=house.ids["toni"])
        assert lost == "" or WORDS in house.ask("casey", chat, "state").text
        house.sql(NO_OWNER, chat=chat)
    listed, _changed = _listed(house)
    assert set(listed) == set(chats.values())
    assert all(entry["why"] and "author" not in entry for entry in listed.values())
    assert {what for what, chat in chats.items() if "before_assign" not in listed[chat]} == {"nobody is named", "nothing is recorded"}

    # One person is named in each of these, and where it is Casey it is the wrong one.
    begun, older = "nothing in it is older than the first reply of the person named", "something in it is older than the first reply of the person named"
    missing = "something of it is missing"
    reasons = {
        "renamed between replies": ("toni", begun),
        "with a goal": ("toni", begun),
        "Casey came later": ("casey", older),
        "the beginning is lost": ("casey", missing),
        "all states are lost": ("casey", missing),
    }
    for what, (person, why) in reasons.items():
        entry = listed[chats[what]]
        assert (entry["named"], entry["why"].startswith(why)) == ([house.ids[person]], True), (what, entry)
    assert _assigned(house, chats["with a goal"], house.ids["toni"])["owner"] == house.ids["toni"]
    assert [house.ask(person, chats["with a goal"], "messages").status_code for person in ("casey", "toni")] == [404, 200]


def test_the_operator_lists_them_and_decides(house):
    chats = _unproved(house, "nobody is named", "Casey's file is in it")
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
    said = _assigned(house, chat, house.ids["casey"])
    assert (said["owner"], said["replies_of_others"]) == (house.ids["casey"], 2), said
    assert WORDS in house.ask("casey", chat, "state").text and house.ask("toni", chat, "state").status_code == 404


def test_what_cannot_be_assigned(house):
    taken, working, none = house.chat(person="casey"), house.chat(lost=NO_ROW), str(uuid.uuid4())
    house.sql("UPDATE runs SET status = 'running' WHERE thread_id = :chat", chat=working)
    refusals = {
        "this conversation has an owner": (taken, house.ids["toni"]),
        "there is no such conversation": (none, house.ids["toni"]),
        "something is still working in this conversation; try again when it is over": (working, house.ids["toni"]),
        "there is no such account": (working, "nobody@example.com"),
    }
    code, said, _text = _command("assign", taken, house.ids["toni"])
    assert (code, said["error"]) == (1, "this conversation has an owner")
    for error, (chat, account) in refusals.items():
        assert _assigned(house, chat, account) == error
    assert (house.owner(taken), house.owner(working), house.owner(none)) == (house.ids["casey"], "no row", "no row")


def test_what_was_written_while_sign_in_was_off_is_the_operators_to_give(house, monkeypatch):
    before, chats = house.chat(), {}
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "1")
    without_a_name = {"X-CSRF-Token": "x", "Cookie": "csrf_token=x"}
    for lost in ("SELECT 1", NO_OWNER, NO_ROW):
        chat = chats[lost] = str(uuid.uuid4())
        answered = house.browser.post("/api/runs/wait", json=run_with(WORDS, chat), headers=without_a_name)
        assert answered.status_code == 200 and ANSWER in answered.text, answered.text
        assert house.owner(chat) == DEFAULT_USER_ID
        house.sql(lost, chat=chat)

    # With sign-in on again the people have their own, and nobody gets the others by asking for them.
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "")
    assert WORDS in house.ask("toni", before, "messages").text
    for chat in chats.values():
        kept = house.holds(chat)
        for person in ("toni", "casey"):
            for name in ("messages", "run named in the body", "claim", "delete"):
                assert house.ask(person, chat, name).status_code == 404, (person, name)
        assert house.holds(chat) == kept
    listed, changed = _listed(house)
    assert {chat: (entry["why"], entry.get("author")) for chat, entry in listed.items()} == {chat: ("written while sign-in was off, or by a program without an account", None) for chat in chats.values()}
    assert changed == set()

    for chat in chats.values():
        said = _assigned(house, chat, "person@example.com")
        assert (said["owner"], said["replies_of_others"]) == (house.ids["toni"], 1), said
        assert WORDS in house.ask("toni", chat, "state").text and house.ask("casey", chat, "state").status_code == 404
        assert _assigned(house, chat, house.ids["casey"]) == "this conversation has an owner"
    # They were begun by somebody else, which the list goes on saying.
    assert _listed(house) == ({}, set(chats.values()))

    # And off once more: whoever is there uses the chats that have no owner, as before.
    house.sql(NO_OWNER, chat=before)
    monkeypatch.setenv("DEER_FLOW_AUTH_DISABLED", "1")
    assert WORDS in house.browser.get(f"/api/threads/{before}/state").text


def test_the_chats_of_a_deleted_person_do_not_come_back(house):
    theirs, lost, shared = house.chat(person="casey"), house.chat(person="casey"), house.chat()
    assert house.ask("toni", shared, "run").status_code == 200
    house.sql("UPDATE runs SET user_id = :casey WHERE run_id = (SELECT max(run_id) FROM runs WHERE thread_id = :chat)", casey=house.ids["casey"], chat=shared)
    house.sql(NO_OWNER, chat=shared)
    # As one looks that a deletion has not reached yet: its owner is an account no longer.
    house.sql("UPDATE users SET released_at = :now WHERE id = :casey".replace(":now", "CURRENT_TIMESTAMP"), casey=house.ids["casey"])
    house.sql(NO_ROW, chat=lost)
    listed, _changed = _listed(house)
    assert theirs not in listed and "author" not in listed[lost]
    assert listed[lost]["why"] == "it is of a person whose account was deleted, and stays as the deletion left it"
    kept = [house.holds(chat) for chat in (theirs, lost)]
    assert _assigned(house, theirs, house.ids["toni"]) == "this conversation has an owner"
    assert _assigned(house, lost, house.ids["toni"]) == "this conversation is of a person whose account was deleted"
    assert _assigned(house, lost, house.ids["casey"]) == "there is no such account"
    assert [house.holds(chat) for chat in (theirs, lost)] == kept
    # What somebody who is still here wrote in too waits for the decision, and only that ends the wait.
    assert _assigned(house, shared, house.ids["toni"])["owner"] == house.ids["toni"]

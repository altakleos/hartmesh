"""Only this fixture binds collections and exercises a reviewed write."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import product
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from support.account_installation import account_databases as account_databases
from support.account_installation import database_options as database_options
from support.account_installation import installation as installation
from test_team_policy import table, with_notes, with_responses
from test_team_questions import activity
from test_team_questions import case as case

from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from app.gateway.teams import Denied, Deployment
from deerflow.persistence import memory_items as items
from deerflow.persistence.memory_item_fields import HAND

pytestmark = pytest.mark.asyncio
OLD = "Use bay seven for the next soil delivery."
NEW = "Use bay three for the next soil delivery."
NEXT = "Send the proof as a PDF."
RULE = "Leave the ventilation on."


@pytest_asyncio.fixture
async def notes(case):
    from support.team_notes import IsolatedNotes

    c = case
    await c.teams.add(str(c.lead.id), c.team, str(c.first.id))
    c.notes = await IsolatedNotes.open(c)
    c.main = await c.notes.collection(c.team, "main")
    c.item = await c.notes.add(c.main, OLD)
    return c


async def test_manager_changes_and_removes_one_item(notes, caplog):
    c = notes
    host = c.notes
    twin = await host.collection(c.twin, "main")
    copy = await host.add(twin, OLD)
    other = await host.add(c.main, NEXT)
    rule = await host.add(c.main, RULE, kind="pinned")
    before = await host.rows()
    original = before[c.item]
    assert original.data["origin"]["by"]["id"] == str(c.first.id)
    for action, words in (("change_note", NEW), ("remove_note", None)):
        with pytest.raises(Denied):
            await host.review(c.first, c.main, c.item, action, words)
    review = await host.review(c.lead, c.main, c.item, "change_note", "  " + NEW + "\n")
    assert (review.team, review.collection, review.item, review.action, review.text, review.replacement) == (c.team, c.main, c.item, "change_note", OLD, NEW)
    assert set(review.visible) == {str(p.id) for p in (c.first, c.lead, c.other, c.boss)}
    assert review.readers == 4 and OLD not in repr(review)
    start = datetime.now(UTC)
    await host.save(c.lead, review)
    end = datetime.now(UTC)
    after = (await host.rows())[c.item]
    editor = after.data["origin"]
    assert after.by_hand and after.held_since and after.text == NEW and after.revision == original.revision + 1
    assert editor["kind"] == HAND and editor["by"] == {"id": str(c.lead.id), "name": c.lead.email}
    assert start <= datetime.fromisoformat(editor["at"]) <= end
    assert after.earlier[0]["text"] == OLD and after.earlier[0]["origin"] == original.data["origin"] and after.earlier[0]["changed"] == editor
    removal = await host.review(c.lead, c.main, c.item, "remove_note")
    assert removal.text == NEW and removal.replacement is None
    await host.save(c.lead, removal)
    remaining = await host.rows()
    assert c.item not in remaining
    for key in (copy, other, rule):
        assert remaining[key] == before[key]
    memory = await host.memory(c.main)
    assert memory.deleted_at == memory.deleted_said_at and memory.deleted_at >= end and memory.dropped is None
    assert await host.message(c.item) == OLD
    assert OLD not in caplog.text and NEW not in caplog.text and str(c.other.id) not in caplog.text


def proposal(**changes):
    return json.dumps(with_notes(**changes))


async def adopt(c, raw):
    deploy = Deployment(c.db.sf)
    await deploy.apply(await deploy.preview(raw), raw)


async def test_missing_invalid_and_earlier_policies(notes):
    c = notes
    host = c.notes
    before = await host.rows()
    for data in (table(), with_responses()):
        await adopt(c, json.dumps(data))
        for actor in (c.lead, c.first):
            for action, words in (("change_note", NEW), ("remove_note", None)):
                with pytest.raises(Denied):
                    await host.review(actor, c.main, c.item, action, words)
    await adopt(c, proposal())
    drafts = [await host.review(c.lead, c.main, c.item, "remove_note") for _ in range(2)]
    for sql, draft in zip(("UPDATE team_policy SET digest='invalid'", "DELETE FROM team_policy"), drafts, strict=True):
        await c.db.write(sql)
        with pytest.raises(c.unavailable):
            await host.save(c.lead, draft)
        with pytest.raises(c.unavailable):
            await host.review(c.lead, c.main, c.item, "change_note", NEW)
    assert await host.rows() == before


async def test_specialist_and_distinct_membership(notes):
    c = notes
    host = c.notes
    key = await host.collection(c.team, "specialist")
    item = await host.add(key, NEXT)
    peer = await host.collection(c.twin, "specialist")
    copy = await host.add(peer, NEXT)
    await adopt(c, proposal(change_note={"member": True}))
    final = "Send the proof in grayscale."
    with pytest.raises(Denied):
        await host.review(c.first, key, item, "remove_note")
    review = await host.review(c.first, key, item, "change_note", final)
    assert review.kind == "specialist"
    await host.save(c.first, review)
    with pytest.raises(Denied):
        await host.review(c.first, peer, copy, "change_note", final)
    await c.teams.add(str(c.lead.id), c.twin, str(c.first.id))
    await host.save(c.first, await host.review(c.first, peer, copy, "change_note", final))
    pending = await host.review(c.first, key, item, "change_note", NEXT)
    await adopt(c, proposal(remove_note={"member": True}))
    with pytest.raises(Denied):
        await host.save(c.first, pending)
    with pytest.raises(Denied):
        await host.review(c.first, key, item, "change_note", NEXT)
    assert (await host.rows())[item].text == final
    await host.save(c.first, await host.review(c.first, key, item, "remove_note"))
    remaining = await host.rows()
    assert item not in remaining and remaining[copy].text == final


async def test_independent_note_grants(notes):
    c = notes
    host = c.notes
    key = await host.collection(c.team, "specialist")
    for n, (edit, remove, edit_manager, remove_manager) in enumerate(product((True, False), repeat=4)):
        await adopt(c, proposal(change_note={"manager": edit_manager, "member": edit}, remove_note={"manager": remove_manager, "member": remove}))
        for actor, change, delete in ((c.lead, edit_manager, remove_manager), (c.first, edit, remove)):
            for action, allowed in (("change_note", change), ("remove_note", delete)):
                source = f"Page {n}, {actor.email}, {action}"
                item = await host.add(key, source)
                before = await host.rows()
                words = f"Use a wider margin. {source}" if action == "change_note" else None
                if allowed:
                    await host.save(actor, await host.review(actor, key, item, action, words))
                    stored = await host.rows()
                    original = before.pop(item)
                    if words:
                        current = stored.pop(item)
                        assert current.text == words and current.revision == original.revision + 1
                        assert current.data["origin"]["by"]["id"] == str(actor.id)
                    assert stored == before
                else:
                    with pytest.raises(Denied):
                        await host.review(actor, key, item, action, words)
                    assert await host.rows() == before


async def test_scope_and_input_refusals(notes):
    c = notes
    host = c.notes
    twin = await host.collection(c.twin, "main")
    outside = await host.add(twin, OLD)
    await c.teams.add(str(c.lead.id), c.twin, str(c.other.id))
    await c.teams.promote(str(c.lead.id), c.twin, str(c.other.id))
    pinned = await host.add(c.main, RULE, kind="pinned")
    other = await host.add(c.main, NEXT)
    before = await host.rows()
    assert before[other].held_since and before[pinned].held_since
    # The shared instance owner manages a different team. The company administrator also reads here.
    for person in (c.other, c.boss):
        for action, words in (("change_note", NEW), ("remove_note", None)):
            with pytest.raises(Denied):
                await host.review(person, c.main, c.item, action, words)
    for item in (outside, pinned, "missing"):
        for action, words in (("change_note", NEW), ("remove_note", None)):
            with pytest.raises(Denied):
                await host.review(c.lead, c.main, item, action, words)
    for action in ("pin", "unpin", "remove", "answer", "remove_note"):
        with pytest.raises(Denied):
            await host.review(c.lead, c.main, c.item, action, NEW)
    pending = await host.review(c.lead, c.main, c.item, "change_note", NEW)
    object.__setattr__(pending, "replacement", "A modified draft")
    with pytest.raises(Denied):
        await host.save(c.lead, pending)
    for words in (None, False, "", " \n ", "\x00", "\ud800", "Δ" * 32769, OLD, NEXT, RULE.lower()):
        with pytest.raises(Denied) as error:
            await host.review(c.lead, c.main, c.item, "change_note", words)
        assert NEXT not in str(error.value) and RULE not in str(error.value)
    await c.teams.promote(str(c.lead.id), c.team, str(c.first.id))
    for change in (dict(action="remove_note", replacement=None), dict(replacement="Other"), dict(item=other), dict(collection=twin, item=outside), dict(text=NEW), dict(readers=1)):
        review = await host.review(c.lead, c.main, c.item, "change_note", NEW)
        with pytest.raises(Denied):
            await host.save(c.lead, replace(review, **change))
        with pytest.raises(Denied):
            await host.save(c.first, review)
    assert await host.rows() == before


async def test_read_right_and_private_audience(notes, caplog):
    from support.team_notes import reader

    c = notes
    host = c.notes
    visible = reader(c.lead)
    old = [visible, reader(c.other, visible=False)]
    new = [visible, reader(c.next, visible=False)]
    await host.alter(c.main, readers=old)
    review = await host.review(c.lead, c.main, c.item, "change_note", NEW)
    assert review.readers == 2 and review.visible == (str(c.lead.id),)
    assert str(c.other.id) not in str(vars(review))
    await host.alter(c.main, readers=new)
    with pytest.raises(Denied):
        await host.save(c.lead, review)
    draft = await host.review(c.lead, c.main, c.item, "change_note", NEW)
    assert draft.readers == review.readers and draft.visible == review.visible
    await host.alter(c.main, readers=[new[1]])
    with pytest.raises(Denied):
        await host.save(c.lead, draft)
    with pytest.raises(Denied):
        await host.recover(c.lead, c.main, c.item)
    with pytest.raises(Denied):
        await host.review(c.lead, c.main, c.item, "remove_note")
    assert (await host.rows())[c.item].text == OLD
    assert all(word not in caplog.text for word in (OLD, NEW, str(c.other.id), str(c.next.id)))


async def test_changed_evidence_or_period_requires_review(notes):
    c = notes
    host = c.notes
    before = await host.rows()
    for target, changed, restored in (
        (c.item, dict(kind="pinned"), dict(kind="ordinary")),
        (None, dict(team=c.twin), dict(team=c.team)),
        (None, dict(kind="specialist"), dict(kind="main")),
    ):
        drafts = [await host.review(c.lead, c.main, c.item, "remove_note") for _ in range(2)]
        for draft, data in zip(drafts, (changed, restored), strict=True):
            await host.alter(c.main, item=target, **data)
            with pytest.raises(Denied):
                await host.save(c.lead, draft)
    operations = (("change_note", NEW), ("remove_note", None))
    pending = [await host.review(c.lead, c.main, c.item, *op) for op in operations]
    revived = [await host.review(c.lead, c.main, c.item, *op) for op in operations]
    await activity(c, c.team, False)
    assert await host.recover(c.lead, c.main, c.item) == OLD
    for draft, op in zip(pending, operations, strict=True):
        with pytest.raises(Denied):
            await host.save(c.lead, draft)
        with pytest.raises(Denied):
            await host.review(c.lead, c.main, c.item, *op)
    await activity(c, c.team, True)
    for draft in revived:
        with pytest.raises(Denied):
            await host.save(c.lead, draft)
    fresh = await host.review(c.lead, c.main, c.item, "remove_note")
    c.now += timedelta(minutes=15)
    with pytest.raises(Denied):
        await host.save(c.lead, fresh)
    assert await host.rows() == before


async def test_current_account_role_stay_and_policy_are_bound(notes):
    from support.team_notes import reader

    from deerflow.persistence.user.model import UserRow

    c = notes
    host = c.notes
    await adopt(c, proposal(remove_note={"member": True}))
    actor = c.first
    leader = str(c.lead.id)
    user = str(actor.id)

    async def review():
        return await host.review(actor, c.main, c.item, "remove_note")

    before = await host.rows()
    pending = await review()
    await c.teams.promote(leader, c.team, user)
    with pytest.raises(Denied):
        await host.save(actor, pending)
    await c.teams.demote(leader, c.team, user)
    pending = await review()
    await c.teams.leave(user, c.team)
    with pytest.raises(Denied):
        await review()
    await c.teams.add(leader, c.team, user)
    with pytest.raises(Denied):
        await host.save(actor, pending)
    pending = await review()
    await adopt(c, proposal())
    await adopt(c, proposal(remove_note={"member": True}))
    with pytest.raises(Denied):
        await host.save(actor, pending)
    pending = await review()
    await c.db.write("UPDATE users SET needs_setup=true WHERE id=:id", id=user)
    with pytest.raises(Denied):
        await host.save(actor, pending)
    with pytest.raises(Denied):
        await host.recover(actor, c.main, c.item)
    await c.db.write("UPDATE users SET needs_setup=false WHERE id=:id", id=user)
    draft = await review()
    async with host._transaction() as session:
        (await session.get(UserRow, user)).created_at = c.now
    recreated = await c.db.users.get_user_by_id(user)
    for who in (actor, recreated):
        with pytest.raises(Denied):
            await host.recover(who, c.main, c.item)
    await host.alter(c.main, readers=[reader(recreated)])
    assert await host.recover(recreated, c.main, c.item) == OLD
    with pytest.raises(Denied):
        await host.save(recreated, draft)
    assert await host.rows() == before


async def test_lost_reply_rollback_restart_and_reuse(notes, caplog):
    c = notes
    host = c.notes
    before = await host.rows()
    edit = await host.review(c.lead, c.main, c.item, "change_note", NEW)
    with c.db.failing("UPDATE fixture_collections") as failed, pytest.raises(c.unavailable) as error:
        await host.save(c.lead, edit)
    assert failed and NEW not in str(error.value) and await host.rows() == before
    with pytest.raises(Denied):
        await host.save(c.lead, edit)
    old = await host.review(c.lead, c.main, c.item, "remove_note")
    first = await host.review(c.lead, c.main, c.item, "change_note", NEW)
    await host.save(c.lead, first)
    restarted = host.restart()
    assert await restarted.recover(c.lead, c.main, c.item) == NEW
    with pytest.raises(Denied):
        await host.save(c.lead, first)
    delete = await host.review(c.lead, c.main, c.item, "remove_note")
    with pytest.raises(Denied):
        await restarted.save(c.lead, delete)
    await host.save(c.lead, delete)
    assert await restarted.recover(c.lead, c.main, c.item) is None
    await host.add(c.main, OLD, reuse=c.item)
    original = (await host.rows())[c.item]
    assert original.revision == before[c.item].revision
    for draft in (delete, old):
        with pytest.raises(Denied):
            await host.save(c.lead, draft)
    assert (await host.rows())[c.item] == original
    assert NEW not in caplog.text


async def test_private_scopes_and_removed_editor(notes):
    from app.gateway.account_data.delete import delete_account
    from app.gateway.account_data.removal import Removal
    from app.gateway.auth import account_acts
    from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
    from deerflow.persistence.memory_item_fields import Origin

    c = notes
    host = c.notes
    editor = str(c.lead.id)
    bot = host.instances[c.main]
    for memory in (items.of_person(editor), items.of_person_with(editor, bot)):
        async with host._transaction() as session:
            held = await session.run_sync(items.lock, memory)
            result = await session.run_sync(items.add_item, held, NEXT, origin=Origin(HAND, c.now.isoformat()), scope={"userId": editor}, category="context", confidence=1)
        with pytest.raises(Denied):
            await host.review(c.lead, c.main, result.id, "remove_note")
        assert (await host.rows())[result.id].text == NEXT

    await host.save(c.lead, await host.review(c.lead, c.main, c.item, "change_note", NEW))
    pending = await host.review(c.lead, c.main, c.item, "remove_note")
    await c.db.users.disable_identity(LOCAL_ACCOUNT_ISSUER, editor, actor=account_acts.OPERATOR)
    await delete_account(c.db.users, editor, actor=account_acts.OPERATOR)
    with pytest.raises(Denied):
        await host.save(c.lead, pending)
    with pytest.raises(Denied):
        await host.recover(c.lead, c.main, c.item)
    removal = Removal(c.db.app, c.db.sf)
    assert await removal._out_of_synths(editor) == 1
    row = (await host.rows())[c.item]
    assert row.text == NEW and row.earlier[0]["text"] == OLD
    assert all(value not in str((row.earlier, row.data)) for value in (editor, c.lead.email))


@pytest.mark.parametrize(("first", "second"), [("edit", "other"), ("edit", "remove"), ("remove", "edit"), ("edit", "withdraw"), ("withdraw", "edit"), ("rights", "edit"), ("edit", "rights")])
async def test_ordered_competing_changes(notes, first, second, monkeypatch):
    from support.team_notes import reader

    c = notes
    host = c.notes
    deploy = Deployment(c.db.sf)
    raw = proposal(change_note={"manager": False})
    preview = await deploy.preview(raw)
    edit = await host.review(c.lead, c.main, c.item, "change_note", NEW)
    other = await host.review(c.lead, c.main, c.item, "change_note", NEXT)
    remove = await host.review(c.lead, c.main, c.item, "remove_note")
    choices = {
        "edit": lambda: host.save(c.lead, edit),
        "other": lambda: host.save(c.lead, other),
        "remove": lambda: host.save(c.lead, remove),
        "withdraw": lambda: deploy.apply(preview, raw),
        "rights": lambda: host.alter(c.main, readers=[reader(c.first)]),
    }
    entered, waiting, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    lock = SQLiteUserRepository.serialize_accounts

    async def ordered(session):
        if entered.is_set():
            waiting.set()
            await lock(session)
        else:
            await lock(session)
            entered.set()
            await release.wait()

    monkeypatch.setattr(SQLiteUserRepository, "serialize_accounts", staticmethod(ordered))
    one = asyncio.create_task(choices[first]())
    try:
        await asyncio.wait_for(entered.wait(), 10)
        two = asyncio.create_task(choices[second]())
        await asyncio.wait_for(waiting.wait(), 10)
    finally:
        release.set()
    await one
    if second in ("withdraw", "rights"):
        await two
        with pytest.raises(Denied):
            await host.review(c.lead, c.main, c.item, "change_note", NEXT)
    else:
        with pytest.raises(Denied):
            await two
    rows = await host.rows()
    if first == "remove":
        assert c.item not in rows and (await host.memory(c.main)).deleted_at is not None
    else:
        assert rows[c.item].text == (NEW if first == "edit" else OLD)
        assert rows[c.item].revision == edit.revision + int(first == "edit")


async def test_session_revocation_and_account_row_lock(notes, monkeypatch):
    c = notes
    host = c.notes
    person = str(c.lead.id)
    edit = await host.review(c.lead, c.main, c.item, "change_note", NEW)
    stale = await host.review(c.lead, c.main, c.item, "remove_note")
    other = await host.review(c.lead, c.main, c.item, "remove_note")
    evidence = host._evidence
    dispatched = asyncio.Event()
    ending = None

    def dispatch(_conn, _cursor, sql, *_):
        if sql.startswith("UPDATE users SET token_version"):
            dispatched.set()

    async def hold(session, *args):
        nonlocal ending
        ending = asyncio.create_task(c.db.users.end_sessions(person))
        async with asyncio.timeout(10):
            await dispatched.wait()
            if session.get_bind().dialect.name == "postgresql":
                blocked = text("SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))")
                while not ending.done() and not await session.scalar(blocked):
                    await asyncio.sleep(0.01)
            assert not ending.done()
        return await evidence(session, *args)

    with monkeypatch.context() as patch:
        patch.setattr(host, "_evidence", hold)
        event.listen(c.db.engine.sync_engine, "before_cursor_execute", dispatch)
        try:
            await host.save(c.lead, edit)
        finally:
            event.remove(c.db.engine.sync_engine, "before_cursor_execute", dispatch)
            if ending:
                assert await ending
    fresh = await c.db.users.get_user_by_id(person)
    assert fresh.token_version > c.lead.token_version
    assert await host.recover(fresh, c.main, c.item) == NEW
    with pytest.raises(Denied):
        await host.review(c.lead, c.main, c.item, "remove_note")
    with pytest.raises(Denied):
        await host.recover(c.lead, c.main, c.item)
    with pytest.raises(Denied):
        await host.save(c.lead, stale)
    with pytest.raises(Denied):
        await host.save(fresh, other)
    fresh_review = await host.review(fresh, c.main, c.item, "remove_note")
    new_review = await host.review(fresh, c.main, c.item, "remove_note")
    assert await c.db.users.end_sessions(person)
    with pytest.raises(Denied):
        await host.save(fresh, fresh_review)
    current = await c.db.users.get_user_by_id(person)
    with pytest.raises(Denied):
        await host.save(current, new_review)
    assert await host.recover(current, c.main, c.item) == NEW


async def test_bad_evidence_never_resolves_to_company(notes):
    from support.team_notes import reader

    c = notes
    host = c.notes
    before = await host.rows()
    for team in (None, "", str(uuid4())):
        await host.alter(c.main, team=team)
        with pytest.raises(Denied):
            await host.review(c.boss, c.main, c.item, "remove_note")
    await host.alter(c.main, team=c.team)
    for kind in ("private", "with_person", "file", None):
        await host.alter(c.main, kind=kind)
        with pytest.raises(Denied):
            await host.review(c.lead, c.main, c.item, "remove_note")
    await host.alter(c.main, kind="main")
    for readers in ([], [reader(c.lead)] * 2, [reader(c.lead, visible=1)], [reader(c.lead), dict(reader(c.other), created="")], [reader(c.lead)] * 257):
        await host.alter(c.main, readers=readers)
        with pytest.raises(Denied):
            await host.review(c.lead, c.main, c.item, "remove_note")
    await host.alter(c.main, readers=[reader(c.lead)], version="x" * 32)
    with pytest.raises(Denied):
        await host.review(c.lead, c.main, c.item, "remove_note")
    for bad in (dict(version=""), dict(revision=True), dict(revision=2), dict(number=False), dict(collection=uuid4().hex), dict(kind=None), dict(identity=None)):
        row = before[c.item]
        evidence = dict(collection=c.main, identity=uuid4().hex, revision=row.revision, number=row.n, kind="ordinary")
        await host.alter(c.main, readers=[reader(c.lead)])
        await host.alter(c.main, item=c.item, **(evidence | bad))
        with pytest.raises(Denied):
            await host.review(c.lead, c.main, c.item, "remove_note")
    assert await host.rows() == before

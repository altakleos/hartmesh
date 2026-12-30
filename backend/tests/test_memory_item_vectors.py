"""Only the current text of an item can have a vector."""

import pytest
import sqlalchemy as sa
from test_memory_item_origin import SCOPE, on
from test_memory_item_rows import AGENT, BOT, KINDS, PERSON, WITH, fact, statements, store
from test_memory_item_rows import db as db
from test_memory_item_rows import with_synths as with_synths

from deerflow.persistence import memory_items as items
from deerflow.persistence.memory_item_fields import HAND, IMPORT
from deerflow.persistence.memory_items import MemoryItemRow, MemoryItemVectorRow

MODEL = "text-map-3"


@pytest.fixture
def session(db):
    with db.sf.begin() as transaction:
        if db.dialect == "sqlite":
            # This fixture uses a bare connection. Match the memory pool.
            transaction.execute(sa.text("PRAGMA foreign_keys=ON"))
        yield transaction


def fill(session, memory):
    store(session, memory, fact(1), fact(2), fact(3))
    held = items.lock(session, memory)
    assert (held.row.vectors_of, held.row.vectors_at) == ("", 0)
    held.row.vectors_of, held.row.vectors_at = MODEL, held.row.revision
    keys = list(session.scalars(sa.select(MemoryItemRow.n).where(items.where(memory)).order_by(MemoryItemRow.n)))
    for key, value in zip(keys, (b"first", b"", b"third"), strict=True):
        session.add(MemoryItemVectorRow(n=key, model=MODEL, vector=value))
    session.flush()
    return keys


def saved(session):
    return dict(session.execute(sa.select(MemoryItemVectorRow.n, MemoryItemVectorRow.vector)).all())


@KINDS
@pytest.mark.parametrize("direct", [False, True])
def test_a_different_text_alone_removes_the_vector(session, memory, direct):
    a, b, c = fill(session, memory)
    with statements(session.get_bind()) as calls:
        if direct:
            items.change_item(session, items.lock(session, memory), "fact_1", origin=on(1, HAND), scope=SCOPE, category="goal")
        else:
            store(session, memory, fact(1, category="goal"))
    assert not any("memory_item_vectors" in sql for sql, _ in calls)
    assert saved(session) == {a: b"first", b: b"", c: b"third"}
    with session.begin_nested() as editing:
        if direct:
            items.change_item(session, items.lock(session, memory), "fact_1", origin=on(2, HAND), scope=SCOPE, content=fact(1)["content"].upper())
        else:
            store(session, memory, fact(1, content=fact(1)["content"].upper()), fact(2, content="Stairs"), fact(3, category="goal"))
        assert saved(session) == ({b: b"", c: b"third"} if direct else {c: b"third"})
        editing.rollback()
    assert saved(session) == {a: b"first", b: b"", c: b"third"}
    store(session, memory, delete=["fact_2"])
    assert saved(session) == {a: b"first", c: b"third"}
    held = items.lock(session, memory)
    assert held.row.vectors_of == MODEL and held.row.vectors_at < held.row.revision
    items.clear(session, held)
    held = items.lock(session, memory)
    assert saved(session) == {} and (held.row.vectors_of, held.row.vectors_at) == ("", 0)


def test_a_replacement_through_the_storage_contract_starts_a_new_pass(session):
    fill(session, BOT)
    held = items.lock(session, BOT)
    changes = {"upserts": [fact(1, content="Skylight")], "upsertRevisions": {"fact_1": 1}}
    items.apply_changes(session, held, changes, scope=SCOPE, expected_revision=held.row.revision, imported=on(2, IMPORT))
    assert (held.row.vectors_of, held.row.vectors_at) == ("", 0)


def test_a_removed_agent_loses_its_vectors_and_progress(session):
    fill(session, AGENT)
    assert items.forget_before(session, AGENT.user_id, AGENT.agent_name, None)
    row = items.lock(session, AGENT).row
    assert saved(session) == {} and (row.vectors_of, row.vectors_at) == ("", 0)


def test_clearing_every_personal_memory_does_not_clear_the_synth(session):
    for memory in (PERSON, AGENT, WITH):
        fill(session, memory)
    a, b, c = fill(session, BOT)
    items.clear_person(session, PERSON.user_id)
    assert saved(session) == {a: b"first", b: b"", c: b"third"}
    for memory in (PERSON, AGENT, WITH):
        row = items.lock(session, memory).row
        assert (row.vectors_of, row.vectors_at) == ("", 0)
    assert items.lock(session, BOT).row.vectors_of == MODEL


@pytest.mark.parametrize("memory", [BOT, PERSON])
def test_import_requires_a_fresh_pass_and_keeps_only_vectors_of_unchanged_texts(session, memory):
    a, b, c = fill(session, memory)
    rows = items.read_rows(session, memory, whole=True, also=(MemoryItemRow.n,))
    imported = on(3, IMPORT)
    planned, _ = items.plan_import(memory, rows, [fact(1, category="goal"), fact(2, content="Chalk"), fact(4)], scope=SCOPE, imported=imported)
    held = items.lock(session, memory)
    items.begin_import(held, planned, imported, held.row.revision)
    for part in planned.parts(1):
        items.write_planned(session, part)
    items.note_change(session, held, planned.at)
    row = items.lock(session, memory).row
    assert saved(session) == {a: b"first"}
    assert (row.vectors_of, row.vectors_at) == ("", 0)


@pytest.mark.parametrize("change", [{"user_id": "ben"}, {"agent_name": "guide"}, {"id": "another"}])
def test_a_row_number_alone_cannot_remove_a_vector(session, change):
    a, b, c = fill(session, PERSON)
    rows = items.read_rows(session, PERSON, whole=True, also=(MemoryItemRow.n,))
    planned, _ = items.plan_import(PERSON, rows, [fact(1, content="Salt"), fact(2), fact(3)], scope=SCOPE, imported=on(2, IMPORT))
    session.execute(sa.update(MemoryItemRow).where(MemoryItemRow.n == a).values(**change))
    items.write_planned(session, planned)
    assert saved(session) == {a: b"first", b: b"", c: b"third"}

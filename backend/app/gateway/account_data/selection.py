"""Which rows the register means, and in which order they go.

It only builds statements; it runs none of them.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator
from graphlib import TopologicalSorter

import sqlalchemy as sa

import deerflow.persistence.models  # noqa: F401 -- fills Base.metadata
from app.gateway.account_data.register import ALL_OTHERS, TABLES, Decision, Gone, Table, Whose
from app.gateway.auth.account_acts import DELETED
from deerflow.agent_instances.conversation_people import here
from deerflow.agent_instances.ownership import person_key
from deerflow.persistence.agent_instances.model import AgentConversationParticipantRow, AgentConversationRow, AgentDefinitionRevisionRow, AgentInstanceGrantRow, AgentInstanceRow, AgentLifecycleRow, AgentMemoryRow
from deerflow.persistence.agent_instances.proposals import AgentProposalRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.base import Base
from deerflow.persistence.channel_connections.model import ChannelOAuthStateRow
from deerflow.persistence.memory_clearings import MemoryClearingPendingRow, MemoryClearingRow
from deerflow.persistence.memory_items import MemoryItemRow, in_order
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.service_connections.model import ServiceSignInRow
from deerflow.persistence.service_connections.sql import released_sign_ins
from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.persistence.spaces.model import SpaceGrantRow, SpaceRow
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.persistence.user.access import AccountActRow, AccountWorkRow
from deerflow.persistence.user.model import UserRow
from deerflow.runtime import ThreadOperationKind

# Rows of ``runs`` that only kept others out for a moment.
_RESERVATIONS = [kind.value for kind in ThreadOperationKind if kind is not ThreadOperationKind.run]
_ENTRIES = {table.name: table for table in TABLES}


def _ids(column, *where) -> sa.Select:
    return sa.select(column).where(*where).correlate(None)


def _absent(value, among: sa.Select) -> sa.ColumnElement[bool]:
    """That *value* is not one of *among*.

    Never ``NOT IN`` with a query: PostgreSQL reads the whole list again for each row
    once it is too long for ``work_mem``, and one NULL in it makes the answer unknown
    for all. A NULL *value* is not said to be absent, so in doubt its row stays. The
    list's column has a name of its own, because *value* may come without its table.
    """
    listed = among.subquery().c
    one = sa.select(listed[0].label("among_id")).correlate(None).subquery()
    return sa.and_(value.is_not(None), ~sa.select(sa.literal(1)).select_from(one).where(one.c.among_id == value).exists())


def _in_it(*who) -> sa.Select:
    """The conversations somebody is in now, by the product's own rule."""
    row = AgentConversationParticipantRow
    return _ids(row.thread_id, *here(row.thread_id)[1:], *who)


def still_shared(*who) -> sa.Select:
    """Conversations whose own row may be missing, but that somebody is in and that still hold a reply.

    Before ``conversation_people.ends``, whoever deleted one was left in it. Such a
    one holds none any more, and nobody keeps it.
    """
    return _in_it(AgentConversationParticipantRow.thread_id.in_(_ids(RunRow.thread_id, RunRow.operation_kind.not_in(_RESERVATIONS))), *who)


def _ended(thread, *others) -> tuple[sa.ColumnElement[bool], ...]:
    """That a conversation is gone and nobody among *others* still has it."""
    return _absent(thread, _ids(ThreadMetaRow.thread_id)), _absent(thread, still_shared(*others))


def deleted_accounts() -> sa.Select:
    """Only accounts whose deletion is recorded: one that an earlier release let go keeps what it has until it is asked for."""
    return _ids(AccountActRow.account_id, AccountActRow.act == DELETED, AccountActRow.changed, AccountActRow.account_id.in_(_ids(UserRow.id, UserRow.released_at.is_not(None))))


def left_behind() -> Iterator[tuple[str, sa.Select]]:
    """Deleted accounts that still have rows of a conversation that ended later, by table.

    The rows stayed because somebody else was in it.
    """
    deleted = deleted_accounts()
    for table in TABLES:
        for column in (column for column, whose in table.found.items() if whose is Whose.LEFTOVER):
            here = sa.column(column)
            yield table.name, sa.select(here).select_from(sa.table(table.name)).where(here.in_(deleted), *_ended(sa.column("thread_id"))).distinct()


def allowed(whose: Whose, gone: Gone) -> sa.Select:
    """Those of the given ids that nobody but the person uses. An id somebody else uses is left out, whoever passed it.

    Every condition of ``rows`` asks this again, so it is also asked by the statement
    that deletes. The answer holds until the end of that transaction because
    ``statements`` begins with locks: whoever adds a person to a conversation, shares a
    synth or grants a Space locks the same row before, so it is either seen here or
    refused afterwards. Files go only for the ids this returns under those locks.
    """
    if whose is Whose.CHAT:
        # An assignment belongs to its synth, whoever began it.
        assignments = _ids(AgentConversationRow.thread_id, AgentConversationRow.kind == "assignment", _absent(AgentConversationRow.instance_id, allowed(Whose.SYNTH, gone)))
        person = AgentConversationParticipantRow
        # Also once the account is released, when the product's rule no longer counts the person.
        theirs = _ids(person.thread_id, person.user_id == gone.account_id, person.left_at.is_(None))

        def nobody_else(thread_id):
            return thread_id.in_(list(gone.thread_ids)), _absent(thread_id, _in_it(person.user_id != gone.account_id)), _absent(thread_id, assignments)

        # A synth's conversation whose own row went first: only its id and who began it are left, and what a deletion has still to remove.
        bound = AgentConversationRow
        ended = _ids(bound.thread_id, *nobody_else(bound.thread_id), sa.or_(bound.requester_id == gone.account_id, bound.thread_id.in_(theirs)), _absent(bound.thread_id, _ids(ThreadMetaRow.thread_id)))
        there = _ids(ThreadMetaRow.thread_id, *nobody_else(ThreadMetaRow.thread_id), sa.or_(ThreadMetaRow.user_id == gone.account_id, ThreadMetaRow.thread_id.in_(theirs)))
        rowless = [sa.select(sa.cast(sa.literal(thread_id), sa.String).label("thread_id")).where(*_only_theirs(thread_id, gone)) for thread_id in gone.rowless]
        return sa.select(sa.union_all(there, ended, *rowless).subquery().c.thread_id)
    if whose is Whose.SYNTH:
        return _ids(
            AgentInstanceRow.id,
            AgentInstanceRow.id.in_(list(gone.synth_ids)),
            AgentInstanceRow.sharing == "private",
            sa.func.coalesce(AgentInstanceRow.owner_id, AgentInstanceRow.previous_owner_id) == gone.account_id,
            _absent(AgentInstanceRow.id, _ids(AgentInstanceGrantRow.instance_id, AgentInstanceGrantRow.user_id != gone.account_id)),
        )
    if whose in (Whose.SPACE, Whose.RECLAIMED):
        # The files of a synth lie in a Space that belongs to the company, so that one is found by the synth.
        own = sa.and_(SpaceRow.custody_kind == "personal", SpaceRow.custodian_kind == "human", SpaceRow.custodian_id == gone.account_id)
        homes = _ids(AgentInstanceRow.home_id, AgentInstanceRow.id.in_(allowed(Whose.SYNTH, gone)), AgentInstanceRow.home_id.is_not(None))
        of_others = _ids(AgentInstanceRow.home_id, _absent(AgentInstanceRow.id, allowed(Whose.SYNTH, gone)), AgentInstanceRow.home_id.is_not(None))
        synths = _ids("agent:" + AgentInstanceRow.id, _absent(AgentInstanceRow.id, allowed(Whose.SYNTH, gone)))
        granted = _ids(
            SpaceGrantRow.space_id,
            sa.or_(sa.and_(SpaceGrantRow.principal_kind == "human", SpaceGrantRow.subject_id != gone.account_id), SpaceGrantRow.subject_id.in_(synths)),
        )
        # The reclaiming takes the row that leads to the volume away, as its last step.
        reclaimed = (SpaceRow.status == "deleted", SpaceRow.mode == "native", _absent(SpaceRow.id, _ids(SpaceBackingRow.space_id)))
        return _ids(
            SpaceRow.id,
            SpaceRow.id.in_(list(gone.space_ids)),
            sa.or_(own, SpaceRow.id.in_(homes)),
            _absent(SpaceRow.id, of_others),
            _absent(SpaceRow.id, granted),
            *(reclaimed if whose is Whose.RECLAIMED else ()),
        )
    raise ValueError(f"{whose} is not found by ids")


def _only_theirs(thread_id: str, gone: Gone) -> Iterator[sa.ColumnElement[bool]]:
    """That a conversation without a row of its own has no trace of anybody else, nor a row that names nobody. ``chats.whose`` decided it before with more than the database."""
    for row in (ThreadMetaRow, AgentConversationRow):
        yield ~_ids(row.thread_id, row.thread_id == thread_id).exists()
    yield ~_in_it(AgentConversationParticipantRow.user_id != gone.account_id, AgentConversationParticipantRow.thread_id == thread_id).exists()
    for table, columns in _that_name_chats():
        for person in (column for column, whose in table.found.items() if whose in (Whose.PERSON, Whose.LEFTOVER)):
            yield ~sa.select(sa.literal(1)).select_from(sa.table(table.name)).where(*_of_chat(table, columns, thread_id), sa.column(person).is_distinct_from(gone.account_id)).exists()


def _of_chat(table: Table, columns: list[str], thread_id: str) -> tuple[sa.ColumnElement[bool], ...]:
    """The rows of *table* that name this conversation. A reservation is none: it only kept others out."""
    named = sa.or_(*(sa.column(column) == thread_id for column in columns))
    return (named, sa.column("operation_kind").not_in(_RESERVATIONS)) if table.name == "runs" else (named,)


def who_is_named(thread_id: str) -> Iterator[tuple[str, Whose, sa.Select]]:
    """Everybody the rows of a conversation name, NULL among them: the table, how it names people, and the question."""
    for table, columns in _that_name_chats():
        for person, whose in table.found.items():
            if whose in (Whose.PERSON, Whose.LEFTOVER):
                yield table.name, whose, sa.select(sa.column(person)).select_from(sa.table(table.name)).where(*_of_chat(table, columns, thread_id)).distinct()


def without_a_name() -> set[str]:
    """The tables with contents of conversations that say of nobody whose they are."""
    return {table.name for table in TABLES if Whose.CHAT in table.found.values() and not {Whose.PERSON, Whose.LEFTOVER} & set(table.found.values()) and set(table.people.split()) - {"thread_id"}}


def in_chats_of_nobody(account_id: str) -> Iterator[tuple[str, sa.Select]]:
    """Conversations whose own row gives no owner and that hold a row of this person's."""
    nobodys = _ids(ThreadMetaRow.thread_id, ThreadMetaRow.user_id.is_(None), _absent(ThreadMetaRow.thread_id, _ids(AgentConversationRow.thread_id)))
    for table in TABLES:
        for person in (column for column, whose in table.found.items() if whose is Whose.LEFTOVER):
            yield table.name, sa.select(sa.column("thread_id")).select_from(sa.table(table.name)).where(sa.column(person) == account_id, sa.column("thread_id").in_(nobodys)).distinct()


def _that_name_chats() -> list[tuple[Table, list[str]]]:
    """The tables with rows of a person's that also name a conversation, and the columns that do."""
    named = ((table, [column for column in _CHAT_COLUMNS if column in Base.metadata.tables[table.name].columns]) for table in TABLES if table.decision is Decision.GOES and table.name in Base.metadata.tables and table.name != _NO_TRACE)
    # That somebody was in a conversation is asked for by its own rule.
    return [(table, columns) for table, columns in named if columns and table.name not in (ThreadMetaRow.__tablename__, AgentConversationParticipantRow.__tablename__)]


def names_of_chats(gone: Gone) -> Iterator[tuple[str, sa.Select]]:
    """The conversations every row of the person's names, with the table: the only trace of one whose own row is missing."""
    for table, columns in _that_name_chats():
        for column in columns:
            yield table.name, sa.select(sa.column(column)).select_from(sa.table(table.name)).where(rows(table, gone), sa.column(column).is_not(None)).distinct()


def leads_to_rowless_chats() -> set[str]:
    """The tables that have to stay while a conversation without a row of its own is not finished: only they still name it."""
    return with_what_hangs_on([AgentConversationParticipantRow.__tablename__, *(table.name for table, _columns in _that_name_chats())])


def _unused_definition(_gone: Gone) -> sa.ColumnElement[bool]:
    asked = AgentLifecycleRow.request["definition_revision"].as_string()
    used = [_ids(row.definition_revision) for row in (AgentInstanceRow, AgentWorkRow, AgentWorkAttemptRow)]
    used += [_ids(AgentProposalRow.base_revision), _ids(asked, AgentLifecycleRow.phase == "pending", asked.is_not(None))]
    return sa.and_(*(_absent(sa.column("revision"), one) for one in used))


# A synth's mark names nobody and holds no words: it is no trace of a conversation.
_NO_TRACE = "agent_instance_memory_marks"

_CHAT_COLUMNS = ("thread_id", "origin_thread_id", "last_thread_id", "source_thread_id")
# What ``found`` alone cannot say. The reason in the register says why.
_ONLY: dict[str, Callable[[Gone], sa.ColumnElement[bool]]] = {
    "agent_definition_revisions": _unused_definition,
    "service_sign_ins": lambda gone: sa.column("state_hash").in_(_ids(ServiceSignInRow.state_hash, released_sign_ins(gone.account_id))),
    "extension_execution_leases": lambda gone: sa.column("expires_at") <= gone.now,
    "storage_space_events": lambda _gone: sa.column("action") == "rename",
    "storage_space_file_operations": lambda _gone: sa.func.coalesce(sa.column("request", sa.JSON)["action"].as_string(), "").not_in(("release", "host-release")),
}


def marks_of_no_conversation() -> tuple[str, sa.Select, sa.Delete]:
    """The marks left by conversations that are gone, with their table: one row of them, and what deletes all.

    No account's id finds them, and they are looked for in the whole table, so a
    removal asks only once nothing else is left. Gone as for a person's other rows:
    no row of its own, and nobody is in it who still has its replies.
    """
    marks = sa.table(_NO_TRACE)
    left = sa.and_(*_ended(sa.column("thread_id")))
    return _NO_TRACE, sa.select(sa.literal(1)).select_from(marks).where(left).limit(1), sa.delete(marks).where(left)


def _in_chats(table: Table) -> bool:
    """Whether *table* holds parts of conversations."""
    return any(whose in (Whose.CHAT, Whose.LEFTOVER) if isinstance(whose, Whose) else _in_chats(_ENTRIES[whose.partition(".")[0]]) for whose in table.found.values())


def rows(table: Table, gone: Gone, *, of_chats: bool = False) -> sa.ColumnElement[bool]:
    """The rows of *table* that go or lose their name, as a condition on that one table.

    ``of_chats`` means only those that are part of the given conversations, and
    nothing else of the person's.
    """
    matches = []
    for column, whose in table.found.items():
        here = sa.column(column)
        if of_chats and isinstance(whose, Whose) and whose not in (Whose.CHAT, Whose.LEFTOVER):
            continue
        if whose is Whose.PERSON:
            matches.append(here == gone.account_id)
        elif whose is Whose.LEFTOVER:
            thread = sa.column("thread_id")
            matches.append(sa.and_(here == gone.account_id, *_ended(thread, AgentConversationParticipantRow.user_id != gone.account_id), thread.in_(list(gone.thread_ids)) if of_chats else sa.true()))
        elif isinstance(whose, Whose):
            matches.append(here.in_(allowed(whose, gone)))
        else:
            parent, parent_column = whose.split(".")
            matches.append(here.in_(sa.select(sa.column(parent_column)).select_from(sa.table(parent)).where(rows(_ENTRIES[parent], gone, of_chats=of_chats))))
    if table.key and len(matches) > 1:
        key = sa.column(table.key)
        matches = [key.in_(sa.union_all(*(sa.select(key).select_from(sa.table(table.name)).where(match) for match in matches)))]
    only = _ONLY.get(table.name)
    return sa.and_(sa.or_(sa.false(), *matches), only(gone) if only else sa.true())


def order() -> list[Table]:
    """The tables that change, each after all that is found by it or points at it."""
    acting = {name: table for name, table in _ENTRIES.items() if table.found}
    first: dict[str, set[str]] = {name: set(acting) - {name} if table.after == ALL_OTHERS else set(table.after) for name, table in acting.items()}
    for name, table in acting.items():
        leads = {whose.partition(".")[0] for whose in table.found.values() if not isinstance(whose, Whose)}
        if Whose.CHAT in table.found.values():
            leads.add("threads_meta")
        if name in Base.metadata.tables:
            leads |= {parent for key in Base.metadata.tables[name].foreign_keys if (parent := key.column.table.name) in acting and acting[parent].decision is Decision.GOES}
        for parent in leads - {name}:
            first[parent].add(name)
    return [acting[name] for name in TopologicalSorter(first).static_order()]


def _locks(gone: Gone, dialect: str) -> Iterator[tuple[str, sa.Select]]:
    code = ChannelOAuthStateRow
    yield code.__tablename__, sa.select(code.state_hash).where(code.owner_user_id == gone.account_id).order_by(code.state_hash).with_for_update()
    if dialect == "postgresql":
        yield UserRow.__tablename__, person_key(gone.account_id)
    for column, ids in ((SpaceRow.id, gone.space_ids), (ThreadMetaRow.thread_id, gone.thread_ids), (UserRow.id, (gone.account_id,)), (AgentInstanceRow.id, gone.synth_ids)):
        yield column.table.name, sa.select(column).where(column.in_(list(ids))).order_by(column).with_for_update()
    if dialect == "postgresql":
        # As whoever reads or clears a memory takes them: a delete takes rows in whatever order they are stored.
        pending, done = MemoryClearingPendingRow, MemoryClearingRow
        yield pending.__tablename__, sa.select(pending.token).where(rows(_ENTRIES[pending.__tablename__], gone)).order_by(pending.token).with_for_update()
        yield done.__tablename__, sa.select(done.user_id).where(rows(_ENTRIES[done.__tablename__], gone)).order_by(done.agent_name).with_for_update()
        synth, items = AgentMemoryRow, _ENTRIES[MemoryItemRow.__tablename__]
        yield synth.__tablename__, sa.select(synth.instance_id).where(rows(_ENTRIES[synth.__tablename__], gone)).order_by(synth.instance_id).with_for_update()
        yield items.name, in_order(rows(items, gone))


def statements(gone: Gone, dialect: str) -> Iterator[tuple[str, sa.Executable]]:
    """What deletes the account's rows, in order and for one transaction, each with the table it is about.

    The first ones only lock, in the one order of ``persistence/user/AGENTS.md``: the
    person's connect codes and key, the Spaces, the conversations, the account, the
    synths; and last the changes under way of the person's memory, the rows of their
    memories, the main chat's first, those of the synths' and the items. Whoever
    else holds one of those waits only for the next of them. In another
    order this and a turn of a synth, or turning an account off, could wait for each
    other. Each later statement then sees who came before the lock;
    that needs READ COMMITTED, the default. SQLite has no such lock, so there the
    transaction begins with ``BEGIN IMMEDIATE``, as the product's own do.

    Large jobs, runs and Telegram links are locked before the account elsewhere. So end
    the person's work and delete the conversations (``chats.delete_chat``) first; then
    this finds nothing of them that somebody else still holds.

    What waits for a Space to be reclaimed matches nothing until then, so a deletion
    that began before runs these again afterwards; running them twice changes nothing more.
    """
    blank, definition = gone.blank_definition(), AgentDefinitionRevisionRow.__table__
    yield from _locks(gone, dialect)
    values = {"revision": blank.revision, "owner_id": blank.owner_id, "config": blank.config, "soul": blank.soul}
    row = sa.select(*(sa.literal(value, definition.c[name].type) for name, value in values.items()))
    yield definition.name, definition.insert().from_select(list(values), row.where(allowed(Whose.SYNTH, gone).exists(), ~_ids(definition.c.revision, definition.c.revision == blank.revision).exists()))
    for table in order():
        if table.only_on not in (None, dialect):
            continue
        if table.decision is Decision.GOES:
            yield table.name, sa.delete(sa.table(table.name)).where(rows(table, gone))
        else:
            yield table.name, emptied(table.name, gone)


def emptied(name: str, gone: Gone) -> sa.Update:
    """What takes the person's name and words out of the rows of this table that stay."""
    table, target = _ENTRIES[name], Base.metadata.tables[name]
    return sa.update(target).where(rows(table, gone)).values({column: _emptied(target.c[column], value, gone) for column, value in table.removed.items()})


def left(gone: Gone, dialect: str) -> Iterator[tuple[str, sa.Select]]:
    """For each table a question that finds a row when ``statements`` would still change something there.

    ``account_work`` is not asked about: it is the note that something is left.
    """
    for table in order():
        if table.only_on not in (None, dialect) or table.name == AccountWorkRow.__tablename__:
            continue
        meant, target = rows(table, gone), sa.table(table.name)
        if table.decision is not Decision.GOES:
            target = Base.metadata.tables[table.name]
            meant = sa.and_(meant, sa.or_(*(sa.cast(target.c[column], sa.Text).is_distinct_from(sa.cast(_emptied(target.c[column], value, gone), sa.Text)) for column, value in table.removed.items())))
        yield table.name, sa.select(sa.literal(1)).select_from(target).where(meant).limit(1)


def with_what_hangs_on(names: Collection[str]) -> set[str]:
    """These tables, those whose rows are found by theirs, and those that theirs point at: none of them may go before these."""
    acting, held = {name: table for name, table in _ENTRIES.items() if table.found}, set(names)
    while True:
        more = {name for name, table in acting.items() if any(not isinstance(whose, Whose) and whose.partition(".")[0] in held for whose in table.found.values())}
        more |= {key.column.table.name for name in held & set(Base.metadata.tables) for key in Base.metadata.tables[name].foreign_keys} & set(acting)
        if more <= held:
            return held
        held |= more


def leads_to_chats() -> set[str]:
    """The tables whose rows alone still say that the person had some conversation."""
    return with_what_hangs_on([name for name, table in _ENTRIES.items() if Whose.LEFTOVER in table.found.values()])


def chat_statements(gone: Gone) -> list[tuple[str, set[str], sa.Delete]]:
    """What deletes the rows of the given conversations and of nothing else, in order.

    Each asks for itself whether somebody else is in the conversation, so each may have
    a transaction of its own. With each come the tables its rows are found by: while
    one fails, those have to stay. The last two say that the conversation is not
    finished: its own row, and that the person was in it.
    """
    chosen = [table for table in order() if table.decision is Decision.GOES and _in_chats(table)]
    found_by = {table.name: {whose.partition(".")[0] for whose in table.found.values() if not isinstance(whose, Whose)} for table in chosen}
    return [(table.name, found_by[table.name], sa.delete(sa.table(table.name)).where(rows(table, gone, of_chats=True))) for table in chosen]


def left_in(table: Table, thread_id: str) -> sa.Select | None:
    """One row of *table* that is still part of this conversation, whoever's it is. ``None`` for a table found by another one."""
    columns = {column if whose is Whose.CHAT else "thread_id" for column, whose in table.found.items() if whose in (Whose.CHAT, Whose.LEFTOVER)}
    return sa.select(sa.literal(1)).select_from(sa.table(table.name)).where(sa.or_(*(sa.column(column) == thread_id for column in columns))).limit(1) if columns else None


def _emptied(column: sa.Column, value, gone: Gone):
    if callable(value):
        return value(gone)
    return sa.null() if value is None else sa.case((column.is_not(None), sa.literal(value, column.type)), else_=sa.null())

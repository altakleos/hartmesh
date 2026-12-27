"""A check writes the statement it always wrote, without copying the tables' columns again."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier

import pytest
from _telegram_repository_test_support import db as db
from sqlalchemy import Column, event, inspect, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import util as orm_util
from test_telegram_check_statement import RELATIONS, relate
from test_telegram_work_list_reads import reader
from test_work_attention_pages import work_pages as work_pages

from app.telegram_bots import statement_aliases
from app.telegram_bots.attention_authority import prepare_attention
from app.telegram_bots.statement_aliases import PLACES, aliased, one_statement
from app.telegram_bots.task_relations import with_relations
from app.telegram_bots.work_details import WorkDetailProjection
from deerflow.agent_instances import task_access
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow

DIALECTS = (postgresql.dialect(), sqlite.dialect())


def written(query, dialects=DIALECTS):
    """The SQL and the parameters. SQLAlchemy numbers the aliases in the order in which it meets them."""
    return [(str(sql), sql.params) for sql in (query.compile(dialect=dialect) for dialect in dialects)]


class Attempts:
    """A source that reads a task and looks for a later attempt in an inner query, as many do."""

    def __init__(self, work_id):
        self.work_id = work_id

    def extend(self, query):
        work, attempt, later = aliased(AgentWorkRow), aliased(AgentWorkAttemptRow), aliased(AgentWorkAttemptRow)
        newer = select(later.id).where(later.work_id == work.id, later.created_at > attempt.created_at).exists()
        return query.add_columns(work, attempt).join(work, work.id == self.work_id).outerjoin(attempt, (attempt.work_id == work.id) & ~newer)


def twice(work_id="a" * 32, *, within=one_statement):
    source, query = Attempts(work_id), select(TelegramBotLinkRow).select_from(TelegramBotLinkRow)
    with within():
        query = source.extend(query)
        with within():
            return source.extend(query)


@contextmanager
def no_statement():
    yield


def test_a_source_that_is_in_a_statement_twice_has_aliases_of_its_own_each_time():
    query = twice()
    assert written(query) == written(twice(within=no_statement))
    entities = [inspect(column["entity"]) for column in query.column_descriptions]
    assert len(set(entities)) == len(entities) == 5
    for sql, _params in written(query):
        # Two that are read and two within, each a row of its own.
        assert all(f"agent_work_attempts AS agent_work_attempts_{number}" in sql for number in (1, 2, 3, 4))


def test_the_next_statement_gets_the_same_aliases_and_nobodys_values():
    one, other = twice("a" * 32), twice("b" * 32)
    assert [column["entity"] for column in one.column_descriptions] == [column["entity"] for column in other.column_descriptions]
    assert "a" * 32 in written(one)[0][1].values() and "a" * 32 not in written(other)[0][1].values()
    # Outside a statement every alias is a new one, as ever.
    assert aliased(AgentWorkRow) is not aliased(AgentWorkRow)


def test_a_statement_takes_no_alias_twice_however_many_it_needs():
    with one_statement():
        taken = [aliased(AgentWorkRow) for _ in range(PLACES + 5)]
        named = aliased(AgentWorkRow, name="beside")
    assert len({id(one) for one in [*taken, named]}) == PLACES + 6
    assert inspect(named).name == "beside"
    before = set(statement_aliases._kept)
    with one_statement():
        assert [aliased(AgentWorkRow) for _ in range(PLACES)] == taken[:PLACES]
        assert aliased(AgentWorkRow) not in taken
    assert set(statement_aliases._kept) == before and all(place < PLACES for _row, _name, place in before)


def test_an_error_while_a_statement_is_written_ends_it():
    with pytest.raises(ValueError), one_statement():
        first = aliased(AgentWorkRow)
        raise ValueError
    with one_statement():
        assert aliased(AgentWorkRow) is first


def test_statements_written_at_the_same_time_are_the_same(monkeypatch):
    monkeypatch.setattr(statement_aliases, "_kept", {})
    expected, threads = written(twice(within=no_statement)), 8
    together = Barrier(threads)

    def write(_number):
        together.wait()
        return [written(twice()) for _ in range(5)]

    with ThreadPoolExecutor(threads) as pool:
        assert all(found == expected for many in pool.map(write, range(threads)) for found in many)

    async def tasks():
        async def one():
            await asyncio.sleep(0)
            return written(twice())

        return await asyncio.gather(*(one() for _ in range(20)))

    assert all(found == expected for found in asyncio.run(tasks()))
    assert len(statement_aliases._kept) == 6


def parts(alias):
    """The alias's own objects and what each of them holds."""
    found = inspect(alias)
    columns = [getattr(alias, column.key) for column in found.mapper.column_attrs]
    objects = [found.selectable, *found.selectable.c, *columns, *(column.__clause_element__() for column in columns)]
    return [(id(one), {name: id(value) for name, value in vars(one).items()}) for one in objects]


def test_an_alias_is_complete_when_it_is_handed_out(monkeypatch):
    monkeypatch.setattr(statement_aliases, "_kept", {})
    with one_statement():
        aliased(AgentWorkRow), aliased(AgentWorkAttemptRow), aliased(AgentWorkAttemptRow)
    made = {key: parts(alias) for key, alias in statement_aliases._kept.items()}
    for number in range(3):
        written(twice(f"{number}" * 32))
    added = set()
    for key, before in made.items():
        after = parts(statement_aliases._kept[key])
        assert [one for one, _held in after] == [one for one, _held in before]
        for (_one, held), (_same, holds) in zip(before, after, strict=True):
            # Where SQLAlchemy keeps the names of what it derived from an object, and nothing else, may be another list.
            assert {name for name in held if held[name] != holds[name]} <= {"_memoized_keys"}
            added |= holds.keys() - held.keys()
    # What it derives later follows from the object alone, the same whoever asks first.
    assert added <= {"_anon_name_label", "_from_objects", "comparator", "type"}, added


def test_the_parts_of_the_task_rule_are_known_again_after_the_first_compile():
    def query():
        return select(task_access.relation("toni", "a" * 32), task_access.who_else("toni"), task_access.reads_of("b" * 32, "toni"))

    first = query()._generate_cache_key().key
    query().compile()
    assert query()._generate_cache_key().key == first


@pytest.mark.asyncio
@pytest.mark.parametrize("held,whose,opened,became,_says", RELATIONS)
async def test_the_statement_of_a_detail_reads_the_same_rows_in_every_relation(work_pages, held, whose, opened, became, _says):
    e = work_pages
    record = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=e.work["id"])
    await relate(e, held, whose, opened, became)
    source = WorkDetailProjection(reader(e), e.link, record, None)
    base = select(TelegramBotLinkRow, AgentInstanceRow).join(AgentInstanceRow, AgentInstanceRow.id == TelegramBotLinkRow.agent_ref).where(TelegramBotLinkRow.id == e.link.id)

    def query(within):
        with within():
            return with_relations(source.extend(base), e.link.owner_user_id)

    old, new = query(no_statement), query(one_statement)
    assert written(new) == written(old)
    async with e.db.sessions() as session:
        rows = [tuple(row) for row in (await session.execute(old)).all()]
        assert rows and [tuple(row) for row in (await session.execute(new)).all()] == rows


@pytest.mark.asyncio
async def test_a_second_check_copies_no_column_and_compiles_nothing(work_pages, monkeypatch):
    """Copying the columns for every check cost more than the rest of it."""
    e = work_pages
    record = await e.human.work.get(actor=e.actor, instance_id=e.instance.id, work_id=e.work["id"])
    request = await e.human.get(actor=e.actor, request_id=record["human_input_request_id"])
    host, aliases, copies, compiled = reader(e), [], [], []
    check, again = await prepare_attention(host, e.link), await prepare_attention(host, e.link)
    await check(projection=WorkDetailProjection(host, e.link, record, request))
    alias, copy = orm_util.AliasedClass.__init__, Column._make_proxy
    monkeypatch.setattr(orm_util.AliasedClass, "__init__", lambda self, *args, **kwargs: aliases.append(args[0]) or alias(self, *args, **kwargs))
    monkeypatch.setattr(Column, "_make_proxy", lambda self, *args, **kwargs: copies.append(self) or copy(self, *args, **kwargs))

    def executed(_connection, _cursor, sql, _parameters, context, _many):
        compiled.append(context.cache_hit.name)

    engine = e.db.engine.sync_engine
    event.listen(engine, "before_cursor_execute", executed)
    try:
        await again(projection=WorkDetailProjection(host, e.link, record, request))
    finally:
        event.remove(engine, "before_cursor_execute", executed)
    assert (len(aliases), len(copies), compiled) == (0, 0, ["CACHE_HIT"] * 2)

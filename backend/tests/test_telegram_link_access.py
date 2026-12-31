"""The access of a link's owner is looked up for this one person and synth, and decides as the join alone does.

``access_of`` adds the captured link's two ids to the join. These tests put the join without them beside it, over every
combination of who holds what, and look at the plan of the real statement.
"""

from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from _telegram_repository_test_support import db as db
from sqlalchemy import and_, delete, event, insert, select, text, update
from test_telegram_instance_publication import publication as publication
from test_telegram_work_source_delivery import work_delivery as work_delivery

from app.channels.execution import ChannelExecutionProtocolError
from app.telegram_bots import link_access
from deerflow.agent_instances import agent_access
from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow
from deerflow.persistence.user.model import UserRow

# Who owns the synth, and whether the person has a grant beside that. NULL is a synth without an owner.
HELD = {
    "owner": ("me", False),
    "owner with a grant left over": ("me", True),
    "shared": ("other", True),
    "shared, no owner": (None, True),
    "somebody else's": ("other", False),
    "nobody's": (None, False),
}
LINK = ("as captured", "another person's", "another synth's")
STATUS = ("active", "suspended", "deleted")
NAME = ("sound", "damaged")


def join_alone(grant, instance, bot, _link):
    return and_(grant.c.instance_id == instance.id, grant.c.user_id == bot.owner_user_id)


def test_grant_join_uses_the_same_person_and_synth():
    grant = agent_access.people()
    expected = join_alone(grant, AgentInstanceRow, TelegramBotLinkRow, None)
    assert agent_access.for_person(grant, AgentInstanceRow, TelegramBotLinkRow.owner_user_id).compare(expected)


async def rows_of(session, table, where):
    return dict((await session.execute(select(table.__table__).where(where))).mappings().one())


@pytest_asyncio.fixture
async def crowd(publication):
    """Another person, and two more synths: the first one's twin, and one that only the other person has."""
    e = publication
    e.other, e.twin, stranger = str(uuid4()), uuid4().hex, uuid4().hex
    async with e.db.sessions.begin() as writer:
        person = await rows_of(writer, UserRow, UserRow.id == e.link.owner_user_id)
        await writer.execute(insert(UserRow).values(**{**person, "id": e.other, "email": "other@example.com", "oauth_id": None}))
        synth = await rows_of(writer, AgentInstanceRow, AgentInstanceRow.id == e.link.agent_ref)
        for identity, owner in ((e.twin, e.link.owner_user_id), (stranger, e.other)):
            await writer.execute(insert(AgentInstanceRow).values(**{**synth, **new_synth(identity), "owner_id": owner, "sharing": "shared"}))
        await writer.execute(insert(AgentInstanceGrantRow).values([{"instance_id": identity, "user_id": e.other} for identity in (e.link.agent_ref, e.twin)]))
    return e


def new_synth(identity):
    """A synth without a Home yet."""
    return {"id": identity, "principal_id": "agent:" + identity, "creation_id": uuid4().hex, "home_id": None, "status": "provisioning"}


async def arrange(e, held, link, status, name):
    owner, granted = HELD[held]
    owner = {"me": e.link.owner_user_id, "other": e.other, None: None}[owner]
    gone = {"previous_owner_id": e.other, "ownerless_since": datetime.now(UTC), "ownerless_reason": "account-off"} if owner is None else {"previous_owner_id": None, "ownerless_since": None, "ownerless_reason": None}
    mine = and_(AgentInstanceGrantRow.instance_id == e.link.agent_ref, AgentInstanceGrantRow.user_id == e.link.owner_user_id)
    place = {"as captured": {}, "another person's": {"owner_user_id": e.other}, "another synth's": {"agent_ref": e.twin}}[link]
    async with e.db.sessions.begin() as writer:
        await writer.execute(update(AgentInstanceRow).where(AgentInstanceRow.id == e.link.agent_ref).values(owner_id=owner, sharing="shared", status=status, name="Sound" if name == "sound" else "", **gone))
        await writer.execute(delete(AgentInstanceGrantRow).where(mine))
        if granted:
            await writer.execute(insert(AgentInstanceGrantRow).values(instance_id=e.link.agent_ref, user_id=e.link.owner_user_id))
        await writer.execute(update(TelegramBotLinkRow).where(TelegramBotLinkRow.id == e.link.id).values(**{"owner_user_id": e.link.owner_user_id, "agent_ref": e.link.agent_ref} | place))


@pytest.mark.asyncio
async def test_the_decision_is_the_one_of_the_join_alone_for_every_combination(crowd, monkeypatch):
    e, grant = crowd, agent_access.people()
    attempt = await e.host.capture(e.link, thread_id=e.thread_id, endpoint_id=e.http_client.endpoint_id)
    bot, instance, both = TelegramBotLinkRow, AgentInstanceRow, (join_alone, link_access.access_of)
    allowed = 0

    async def found(session, on, outer):
        query = select(bot.owner_user_id, bot.agent_ref, instance.status, grant.c.access).join(instance, instance.id == bot.agent_ref).join(grant, on(grant, instance, bot, e.link), isouter=outer).where(bot.id == e.link.id)
        return (await session.execute(query)).all()

    async def passes(session, on, operation):
        monkeypatch.setattr(link_access, "access_of", on)
        try:
            await attempt.admission.instance_rows(operation, session)
        except ChannelExecutionProtocolError:
            return False
        return True

    for case in product(HELD, LINK, STATUS, NAME):
        await arrange(e, *case)
        held, link, status, _name = case
        async with e.db.sessions() as session:
            for outer in (False, True):
                before, now = [await found(session, on, outer) for on in both]
                if link == "as captured":
                    assert now == before, case
                    assert agent_access.meets(now[0][3] if now else None) == (held not in ("somebody else's", "nobody's")), case
                else:
                    # Every caller refuses this row for its owner or its synth. It must not gain anything here.
                    assert [row[:3] for row in now] == ([row[:3] for row in before] if outer else []), case
                    assert not any(agent_access.meets(row[3]) for row in now), case
            for operation in ("run_create", "thread_read"):
                before, now = [await passes(session, on, operation) for on in both]
                assert now == before == (link == "as captured" and status == "active" and held not in ("somebody else's", "nobody's")), case
                allowed += now
    assert allowed == 4 * 2 * 2


def test_every_query_that_joins_the_people_to_a_link_names_its_two_ids():
    """A caller that has no link at hand compares with an id already, or joins another link's row."""
    folder = Path(link_access.__file__).parent
    join = "agent_access.for_person(grant, instance, bot.owner_user_id)"
    sources = {path.name: path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.py"))}
    assert not any(".c.user_id == bot.owner_user_id" in source for source in sources.values())
    alone = [name for name, source in sources.items() if join in source]
    assert alone == ["agent_list_authority.py", "link_access.py"]  # The list asks about many synths of one person.
    assert f"{join}, grant.c.user_id == link.owner_user_id" in sources["agent_list_authority.py"]
    assert f"{join}, grant.c.instance_id == link.agent_ref, grant.c.user_id == link.owner_user_id" in sources["link_access.py"]


@pytest.mark.asyncio
async def test_the_check_of_a_run_reads_neither_every_synth_nor_every_grant(crowd):
    e, seen = crowd, []
    people, synths = [str(uuid4()) for _ in range(200)], [uuid4().hex for _ in range(1000)]
    async with e.db.sessions.begin() as writer:
        person = await rows_of(writer, UserRow, UserRow.id == e.other)
        synth = await rows_of(writer, AgentInstanceRow, AgentInstanceRow.id == e.twin)
        await writer.execute(insert(UserRow), [{**person, "id": one, "email": f"{one}@example.com"} for one in people])
        await writer.execute(insert(AgentInstanceRow), [{**synth, **new_synth(one), "owner_id": people[n % 200]} for n, one in enumerate(synths)])
        await writer.execute(insert(AgentInstanceGrantRow), [{"instance_id": one, "user_id": people[(n + k) % 200]} for n, one in enumerate(synths) for k in range(1, 11)])
    async with e.db.sessions.begin() as writer:
        await writer.execute(text("ANALYZE"))
    attempt = await e.host.capture(e.link, thread_id=e.thread_id, endpoint_id=e.http_client.endpoint_id)

    def statement(_connection, _cursor, words, parameters, *_):
        seen.append((words, parameters))

    async with e.db.sessions() as session:
        event.listen(e.db.engine.sync_engine, "before_cursor_execute", statement)
        try:
            await attempt.admission.instance_rows("thread_read", session)
        finally:
            event.remove(e.db.engine.sync_engine, "before_cursor_execute", statement)
    [(words, parameters)] = seen
    postgres = e.db.engine.dialect.name == "postgresql"
    async with e.db.engine.connect() as reader:
        plan = [str(row[-1]).strip() for row in await reader.exec_driver_sql(("EXPLAIN " if postgres else "EXPLAIN QUERY PLAN ") + words, parameters)]
    whole = [line for line in plan if ("Seq Scan on agent_instance" in line if postgres else line.startswith("SCAN agent_instance"))]
    assert len(plan) > 5 and whole == [], plan

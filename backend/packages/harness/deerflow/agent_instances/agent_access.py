"""Who has access to a synth, who owns it, and how a person reaches its Home.

A person has access when they own the synth or it is shared with them, which is
one row in ``agent_instance_grants``. The owner holds no row. Every read of that
table for a person goes through this module, so that no reader locks an owner out
of their own synth. Reading one conversation is decided by ``AgentConversations``
(``clause``, ``allowed`` and ``locked_permission``), which builds on it. Callers
keep their own refusals, locks and transactions, and check that the person's
account is on: these functions only answer, in the caller's session.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, case, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased

from deerflow.persistence.agent_instances.model import AgentInstanceGrantRow, AgentInstanceRow
from deerflow.spaces.contract import HostActor, Permission

OWNER, SHARED = "owner", "shared"


def library_writer(writer, requester):
    return writer.c.user_id == requester.subject_id, writer.c.access == OWNER


def owner_matches(owner_id, user_id):
    """Match the current owner, including a scalar query under the caller's lock."""
    return owner_id == user_id


def owned_by(instance, user_id):
    """Owner-only actions on a row already fetched, or their SQL filter."""
    return owner_matches(instance.owner_id, user_id)


def granted_to(grant, user_id):
    """Select the person's own grant, including when acknowledging notices."""
    return grant.user_id == user_id


def meets(held) -> bool:
    """Whether a relation read by these functions is access. One to a task of the synth, ``in-hand/shared`` say, includes it."""
    return held in (OWNER, SHARED) or _to_a_task(held)


def manages(held) -> bool:
    """Whether a relation read by these functions is the owner's."""
    if _to_a_task(held):
        raise TypeError("A relation to a task does not say whose the synth is")
    return held == OWNER


def _to_a_task(held) -> bool:
    return isinstance(held, str) and held.endswith(("/" + OWNER, "/" + SHARED))


def may_answer(held, purpose) -> bool:
    """Whether this relation may answer a question of this purpose, or be asked it."""
    return meets(held) if purpose == "information" else manages(held)


def for_person(grant, instance, user_id):
    """Match an owner or grant from people() to this synth and person."""
    return and_(grant.c.instance_id == instance.id, grant.c.user_id == user_id)


def people():
    """The people who have access, as a relation to join: ``c.instance_id``, ``c.user_id`` and ``c.access``.

    One row per synth and person. It cannot be locked: lock the synth's row, which
    every change of owner or of sharing locks too.
    """
    grant = AgentInstanceGrantRow
    owners = select(AgentInstanceRow.id.label("instance_id"), AgentInstanceRow.owner_id.label("user_id"), literal(OWNER).label("access")).where(AgentInstanceRow.owner_id.is_not(None))
    shared = select(grant.instance_id, grant.user_id, literal(SHARED)).join(AgentInstanceRow, and_(AgentInstanceRow.id == grant.instance_id, AgentInstanceRow.owner_id.is_distinct_from(grant.user_id)))
    return union_all(owners, shared).subquery()


def shared_with(user_id):
    """What somebody else's synths say was shared with this person, to join: ``c.instance_id`` and ``c.shared_at``.

    It does not look at the synth's status or at whether the synth is still shared.
    """
    grant = AgentInstanceGrantRow
    others = and_(AgentInstanceRow.id == grant.instance_id, AgentInstanceRow.owner_id.is_distinct_from(grant.user_id))
    return select(grant.instance_id, grant.shared_at).join(AgentInstanceRow, others).where(granted_to(grant, user_id)).subquery()


def has_access(user_id):
    """``access`` in SQL, for a query that reads ``AgentInstanceRow``. A deleted synth gives nobody access.

    ``user_id`` may be a column of that query, too.
    """
    grant = AgentInstanceGrantRow
    row = select(grant.user_id).where(grant.instance_id == AgentInstanceRow.id, granted_to(grant, user_id)).correlate_except(grant).exists()
    return and_(AgentInstanceRow.status != "deleted", or_(owned_by(AgentInstanceRow, user_id), row))


async def access(session, instance_id, user_id, *, deleted=False, lock=False):
    """``owner`` or ``shared``: this person's relation to this synth now, or None without access.

    A deleted synth gives nobody access; ``deleted`` is for the host steps that
    finish or repeat the owner's own delete. ``lock`` keeps the answer until the
    caller's transaction ends.
    """
    if lock:
        await session.execute(select(AgentInstanceRow.id).where(AgentInstanceRow.id == instance_id).with_for_update())
    row = people()
    query = select(row.c.access).join(AgentInstanceRow, AgentInstanceRow.id == row.c.instance_id).where(row.c.instance_id == instance_id, row.c.user_id == user_id)
    if not deleted:
        query = query.where(AgentInstanceRow.status != "deleted")
    return await session.scalar(query)


async def owner(session, instance_id, user_id, *, deleted=False, lock=False) -> bool:
    """Whether this person owns this synth now."""
    return manages(await access(session, instance_id, user_id, deleted=deleted, lock=lock))


async def everyone(session, instance_id):
    """Each person with access to this synth and their relation to it, in user order."""
    row = people()
    return [tuple(found) for found in (await session.execute(select(row.c.user_id, row.c.access).where(row.c.instance_id == instance_id).order_by(row.c.user_id))).all()]


@dataclass(frozen=True)
class Sharing:
    """What a synth's rows say to one person: how many people there are, and their own row."""

    count: int = 0
    by: str | None = None
    at: datetime | None = None
    unseen: bool = False


async def sharing(session, instance_ids, user_id) -> dict[str, Sharing]:
    """``Sharing`` of each of these synths for one person, read together.

    It counts people and tells the person about their own row. It never tells a
    private synth from a shared one, which the synth's own row does.
    """
    grant = AgentInstanceGrantRow
    rows = select(grant).join(AgentInstanceRow, and_(AgentInstanceRow.id == grant.instance_id, AgentInstanceRow.owner_id.is_distinct_from(grant.user_id))).where(grant.instance_id.in_(list(instance_ids))).subquery()
    counts = dict((await session.execute(select(rows.c.instance_id, func.count()).group_by(rows.c.instance_id))).tuples().all())
    own = {row.instance_id: row for row in (await session.execute(select(rows).where(rows.c.user_id == user_id))).all()}
    return {key: Sharing(counts.get(key, 0), *((row.shared_by, row.shared_at, row.seen_at is None) if (row := own.get(key)) is not None else ())) for key in instance_ids}


def home_rights(held) -> Permission:
    """What a relation to the synth lets a person do with the synth's files."""
    if not meets(held):
        return Permission(0)
    return Permission.READ | Permission.EXPORT | (Permission.WRITE | Permission.ADMIN if manages(held) else Permission(0))


def file_rights(space_id, user_id, granted):
    """What one person may do with one Space's files, in SQL: ``home_rights`` of their
    access for a synth's Home, and the ``granted`` column for any other Space."""
    synth, held = aliased(AgentInstanceRow), people()
    owned = select(synth.id).where(synth.home_id == space_id).correlate_except(synth).exists()
    rights = case((held.c.access == OWNER, int(home_rights(OWNER))), else_=int(home_rights(SHARED)))
    through = select(rights).select_from(synth).join(held, held.c.instance_id == synth.id).where(synth.home_id == space_id, synth.status != "deleted", held.c.user_id == user_id).correlate_except(synth, held).scalar_subquery()
    return case((owned, through), else_=granted)


def area(instance, actor, *, admitted=None) -> HostActor:
    """The host acting on this synth's Home for one person, who holds no right on it.

    Each storage admission asks ``access`` again, in its own transaction.
    ``admitted`` is for the later steps of an action: the rights the person was
    admitted with, while the caller checks their access itself in each
    transaction. What is written keeps the person's name.
    """

    async def rights(session):
        return admitted if admitted is not None else home_rights(await access(session, instance.id, actor.subject_id))

    return HostActor(actor.kind, actor.subject_id, instance.home_id, rights)

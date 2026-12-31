"""Who reads a task of a synth, and in whose hands it is.

Access to the synth (``agent_access``) is not enough to read a task that
somebody else gave it. Whoever gave it reads it, and everybody who can use the
synth does while the task is open to them. The synth's owner stands in for a
person whose account is off or deleted, but not for one who only lost the access.

An assignment made at a set time has no value and no giver of its own: its task
has the switch, and belongs to whoever owns the synth. Nothing written on a
shared synth's task reads as closed. A private synth has only its owner.

Every reader of a task goes through this module: a list with ``reads`` or
``reads_task`` in its query, before it counts or cuts pages, and everything
else with ``may_read`` or ``may_read_task``. Each includes the access to the
synth. As in ``agent_access`` the callers check that the reader's own account
is on, and keep their refusals, locks and transactions. Whether synths have
scheduled tasks yet is not asked here: a closed task stays closed.
"""

from dataclasses import dataclass
from functools import cache

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import aliased

from deerflow.access import synths as agent_access
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.agent_instances.work import AgentWorkAttemptRow, AgentWorkRow
from deerflow.persistence.scheduled_task_details.model import ScheduledTaskDetailsRow, ScheduledTaskPieceRow
from deerflow.persistence.user.access import DisabledIdentityRow
from deerflow.persistence.user.model import UserRow

# Why a task is in somebody's hands.
GIVER, ACCOUNT_OFF, ACCOUNT_DELETED = "giver", "account-off", "account-deleted"
IN_HAND, READS = "in-hand", "reads"


# The parts of the rule that name no person are the same in every query. Each is
# written once: they are SQL and hold no answer, and writing them is slow beside
# the query itself. Telegram asks them many times for one press.


def _once(write):
    """``cache``, complete at once: SQLAlchemy marks a sub-query when it first compiles it, and then no longer knows the queries it is in."""

    @cache
    def written(*args):
        part = write(*args)
        part.compile()
        return part

    return written


@_once
def _of_task(column):
    """A column of the scheduled task this assignment was made for, if it was."""
    piece, details = aliased(ScheduledTaskPieceRow), aliased(ScheduledTaskDetailsRow)
    value = select(getattr(details, column)).select_from(piece).join(details, details.task_id == piece.task_id).where(piece.work_id == AgentWorkRow.id)
    return value.correlate_except(piece, details)


@_once
def _made_for_a_time():
    piece = aliased(ScheduledTaskPieceRow)
    return select(piece.occurrence_id).where(piece.work_id == AgentWorkRow.id).correlate_except(piece).exists()


@_once
def _the_owners():
    return or_(AgentInstanceRow.sharing == "private", _made_for_a_time())


_given_by = func.coalesce(AgentWorkRow.giver_id, AgentWorkRow.creator_id)


def _deleted(person):
    account = aliased(UserRow)
    return select(account.id).where(account.id == person, account.released_at.is_not(None)).correlate_except(account).exists()


def _turned_off(person):
    """``user.access.disabled_at`` in SQL: a local account by its id, any other by its subject, and by its issuer if that is known."""
    account, fact = aliased(UserRow), DisabledIdentityRow
    subject, issuer = func.coalesce(account.oauth_id, ""), func.coalesce(account.oauth_issuer, "")
    local = or_(func.coalesce(account.oauth_provider, "") == "", subject == "")
    at_provider = and_(~local, fact.issuer != LOCAL_ACCOUNT_ISSUER, fact.subject == subject, or_(issuer == "", fact.issuer == func.rtrim(func.trim(issuer), "/")))
    here = and_(local, fact.issuer == LOCAL_ACCOUNT_ISSUER, fact.subject == account.id)
    return select(account.id).join(fact, or_(here, at_provider)).where(account.id == person).correlate_except(account, fact).exists()


def has_left(person):
    """Without an account of their own only somebody where nobody signs in is still there; a synth is nobody."""
    return or_(person.startswith("agent:"), _deleted(person), _turned_off(person))


@_once
def _giver_left():
    return has_left(_given_by)


@_once
def _opened():
    return or_(AgentWorkRow.open_to_everyone.is_(True), _of_task("open_to_everyone").scalar_subquery().is_(True))


def reads(user_id):
    """Who reads an assignment and everything of it, for a query on ``AgentWorkRow`` and ``AgentInstanceRow``."""
    return and_(agent_access.has_access(user_id), or_(_opened(), _in_hand(user_id)))


def _in_hand(user_id):
    """``Standing.holder_id`` of one who has access to the synth, in SQL."""
    owner = AgentInstanceRow.owner_id == user_id
    return or_(and_(~_the_owners(), _given_by == user_id), and_(owner, or_(_the_owners(), _giver_left())))


def who_else(user_id, column=UserRow.id, *, account=None):
    """The id, or something else the account has, of whoever has an assignment in hand instead of this person; empty if they cannot use the synth now.

    None for one this person has in hand. For a query on ``AgentWorkRow`` and ``AgentInstanceRow``.
    ``account`` is an alias of ``UserRow`` that the query has nowhere else, from a caller that keeps its aliases.
    """
    account = account or aliased(UserRow)
    holder = case((or_(_the_owners(), _giver_left()), AgentInstanceRow.owner_id), else_=_given_by)
    found = select(getattr(account, column.key)).where(account.id == holder, agent_access.has_access(account.id)).correlate_except(account)
    return case((_in_hand(user_id), None), else_=func.coalesce(found.scalar_subquery(), ""))


async def held_by(session, work_ids, user_id) -> set[str]:
    """Those of these assignments that this person has in hand, in one query for all."""
    query = select(AgentWorkRow.id).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
    return set(await session.scalars(query.where(AgentWorkRow.id.in_(work_ids), agent_access.has_access(user_id), _in_hand(user_id))))


def reads_task(user_id):
    """Who reads a scheduled task and what was made for it, for a query on ``ScheduledTaskDetailsRow`` and ``AgentInstanceRow``."""
    return and_(agent_access.has_access(user_id), or_(ScheduledTaskDetailsRow.open_to_everyone.is_(True), holds_task(user_id)))


def holds_task(user_id):
    """In whose hands a scheduled task is, for a query on ``AgentInstanceRow``."""
    return agent_access.owned_by(AgentInstanceRow, user_id)


def requested_by(requester_id, user_id):
    """Attempt identity, independent of the current holder of the task."""
    return requester_id == user_id


def just_started(attempt, started, user_id):
    """An attempt just started by this request is acknowledged even if the task closed meanwhile."""
    return started is not None and attempt is not None and (attempt.id, attempt.requester_id) == (started, user_id)


def may_stop_without_holding(access, attempt, user_id, *, legacy):
    """Otherwise the caller must require the holder under the same lock."""
    return agent_access.manages(access) or (legacy and requested_by(attempt.requester_id, user_id))


def may_answer_first(user_id, holds, first):
    """After the first answer only a holder adding to their own answer qualifies."""
    return first is None or (holds and first == user_id)


def question_actions(row, user_id, *, current, holds, first, legacy):
    """Answer and decision buttons for a reader, after checking the state of the work."""
    if holds:
        allowed = current and may_answer_first(user_id, holds, first)
        return allowed, allowed
    asked = current and not legacy and row.state == "pending"
    return asked and row.purpose == "information", asked and row.purpose == "decision"


def may_respond(holds, purpose, disposition):
    return holds or (purpose == "information" and disposition == "supplied")


def may_answer_legacy(holds, parent, user_id):
    return holds or agent_access.owned_by(parent, user_id)


def giver_answered(event, user_id):
    """Exclude one's own answer as giver from Attention's reminders to resume."""
    return and_(event.actor_id == user_id, _given_by == user_id)


def reads_of(work_id, user_id):
    """Whether the assignment a row names by ``work_id`` is read, for a query on ``AgentInstanceRow`` that does not read ``AgentWorkRow``."""
    return select(AgentWorkRow.id).where(AgentWorkRow.id == work_id, AgentWorkRow.instance_id == AgentInstanceRow.id, reads(user_id)).correlate_except(AgentWorkRow).exists()


def may_read_now(work_id, user_id):
    """``may_read`` as a column of any query, whatever that query reads itself."""
    query = select(AgentWorkRow.id).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
    return query.where(AgentWorkRow.id == work_id, reads(user_id)).correlate(None).exists()


def relation(user_id, work_id=None):
    """``IN_HAND``, ``READS`` or None: this person's relation to an assignment, as a column.

    Without ``work_id`` that of a query on ``AgentWorkRow`` and ``AgentInstanceRow``. With it, of the
    assignment that another row of any query names.
    """
    held = case((and_(agent_access.has_access(user_id), _in_hand(user_id)), IN_HAND), (reads(user_id), READS), else_=None)
    if work_id is None:
        return held
    query = select(held).select_from(AgentWorkRow).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
    return query.where(AgentWorkRow.id == work_id).correlate_except(AgentWorkRow, AgentInstanceRow).scalar_subquery()


async def may_read(session, work_id, user_id) -> bool:
    query = select(AgentWorkRow.id).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
    return await session.scalar(query.where(AgentWorkRow.id == work_id, reads(user_id))) is not None


async def read_of(session, work_ids, user_id) -> set[str]:
    """Those of these assignments that this person may read, in one query for all."""
    if not work_ids:
        return set()
    query = select(AgentWorkRow.id).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
    return set(await session.scalars(query.where(AgentWorkRow.id.in_(work_ids), reads(user_id))))


async def may_read_task(session, task_id, user_id) -> bool:
    query = select(ScheduledTaskDetailsRow.task_id).join(AgentInstanceRow, AgentInstanceRow.id == ScheduledTaskDetailsRow.instance_id)
    return await session.scalar(query.where(ScheduledTaskDetailsRow.task_id == task_id, reads_task(user_id))) is not None


async def may_be_told(session, user_id, *, work_id=None, run_id=None, group=False) -> bool:
    """Whether somebody hears outside the app of what a run did. A run that worked on no assignment is not this module's.

    A chat group is never told of a closed task: whoever is in it reads along.
    """
    if work_id is None:
        work_id = await session.scalar(select(AgentWorkAttemptRow.work_id).where(AgentWorkAttemptRow.run_id == run_id)) if run_id else None
        if work_id is None:
            return True
    if not await may_read(session, work_id, user_id):
        return False
    return not group or (await standing(session, work_id)).open is not False


@dataclass(frozen=True)
class Standing:
    """Whose a task is, who has it in hand and why, and whether it is open. ``open`` is None where there is no switch."""

    open: bool | None
    giver_id: str | None
    holder_id: str | None
    why: str | None
    # The scheduled task it was made for, which has the switch.
    task_id: str | None = None

    def held_by(self, user_id):
        return self.holder_id == user_id

    def seen_by(self, user_id) -> dict:
        """What an answer says of it to somebody who reads it. Without a holder it waits for nobody."""
        return {"open_to_everyone": self.open, "giver_id": self.giver_id, "holder_id": self.holder_id, "mine": self.why if self.held_by(user_id) else None}


async def standing(session, work_id) -> Standing | None:
    return (await standings(session, [work_id])).get(work_id)


async def may_resume_after_answer(session, work_id, *, actor_id, holder_id):
    """The host may start work only for the same holder who received another person's answer."""
    return holder_id not in {None, actor_id} and (await standing(session, work_id)).held_by(holder_id)


async def standings(session, work_ids) -> dict[str, Standing]:
    """``Standing`` of each of these assignments, in one query for all."""
    owners = _the_owners()
    query = (
        select(
            AgentWorkRow.id,
            AgentInstanceRow.sharing,
            AgentInstanceRow.owner_id,
            case((owners, True), else_=False),
            _given_by,
            AgentWorkRow.open_to_everyone,
            _of_task("open_to_everyone").scalar_subquery(),
            _of_task("task_id").scalar_subquery(),
            case((_deleted(_given_by), ACCOUNT_DELETED), (has_left(_given_by), ACCOUNT_OFF), else_=None),
            case((agent_access.has_access(_given_by), True), else_=False),
        )
        .join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id)
        .where(AgentWorkRow.id.in_(work_ids))
    )
    return {work_id: _standing(*facts) for work_id, *facts in await session.execute(query)}


def _standing(sharing, owner_id, of_owner, giver_id, own, of_task, task_id, left, here) -> Standing:
    opened = None if sharing == "private" else bool(own or of_task)
    if of_owner:
        return Standing(opened, owner_id, owner_id, GIVER if owner_id else None, task_id)
    if giver_id.startswith("agent:"):
        # What a synth made for nobody we know of is the owner's as if they had given it.
        return Standing(opened, None, owner_id, GIVER if owner_id else None)
    if left is not None:
        return Standing(opened, giver_id, owner_id, left if owner_id else None)
    return Standing(opened, giver_id, giver_id if here else None, GIVER if here else None)


async def whose(session, work_ids, user_id) -> dict[str, dict]:
    """Who gave each of these assignments and why this person has it in hand, as ``Standing.seen_by`` has them, in one query for all."""
    nobody = _given_by.startswith("agent:")
    giver = case((_the_owners(), AgentInstanceRow.owner_id), (nobody, None), else_=_given_by)
    held = and_(agent_access.has_access(user_id), _in_hand(user_id))
    # Asked for with ``held`` itself: without an owner it is unknown, and so is ``~held``.
    why = case((held, case((or_(_the_owners(), nobody), GIVER), (_deleted(_given_by), ACCOUNT_DELETED), (has_left(_given_by), ACCOUNT_OFF), else_=GIVER)), else_=None)
    query = select(AgentWorkRow.id, giver, why).join(AgentInstanceRow, AgentInstanceRow.id == AgentWorkRow.instance_id).where(AgentWorkRow.id.in_(work_ids))
    return {work_id: {"giver_id": giver_id, "mine": mine} for work_id, giver_id, mine in await session.execute(query)}


def standing_of_task(details, synth) -> Standing:
    """``standing`` of a scheduled task, from its rows."""
    opened = None if synth.sharing == "private" else bool(details.open_to_everyone)
    return Standing(opened, synth.owner_id, synth.owner_id, GIVER if synth.owner_id else None, details.task_id)


# A message sent before scheduled tasks were ready keeps the relation to the synth it was made with.
# Its text and buttons are checked against that one; what a button does is decided by the relation of now.


def _to_the_task(held) -> str | None:
    return held.partition("/")[0] if isinstance(held, str) and "/" in held else None


def has_in_hand(held) -> bool:
    """Whether the reader is whoever starts, changes and reviews the task, and hears how it went."""
    task = _to_the_task(held)
    return agent_access.manages(held) if task is None else task == IN_HAND


def waits_for_reader(held, purpose) -> bool:
    """Whether a question of the task waits for this reader: whoever has it in hand, and everybody else who reads it unless it is a review."""
    return has_in_hand(held) or purpose != "review" and _to_the_task(held) == READS


def waits_in_query(person, purpose):
    """``waits_for_reader`` in SQL, for a query on ``AgentWorkRow`` and ``AgentInstanceRow`` once scheduled tasks are ready."""
    held = relation(person)
    return or_(held == IN_HAND, and_(held == READS, purpose != "review"))


def own_event(event, user_id):
    return event.actor_kind == "human" and acted_by(event, user_id)


def acted_by(event, user_id):
    """A reminder or an edit about the reader's own answer."""
    return event.actor_id == user_id


def may_show_attempt_output(binding, thread, instance_id, user_id):
    """The chat link and excerpt in an attempt notice require both original requester stamps."""
    return (binding.instance_id, binding.requester_id, thread.user_id) == (instance_id, user_id, user_id)


def may_notify(event, user_id, recipient, *, include_actor):
    return recipient == user_id and (include_actor or not own_event(event, user_id))


def is_told(held, person, before, *, include_previous=False) -> bool:
    """The holder hears of a result, failure or change. Some older result messages also allow the original recipients."""
    if _to_the_task(held) is None:
        return person in before
    return has_in_hand(held) or include_previous and person in before


def may_start(held) -> bool:
    """Whether this reader starts work on the task, or resumes it."""
    return _to_the_task(held) is None or has_in_hand(held)


def may_stop(held, *, started: bool) -> bool:
    """Whether this reader ends work on the task. ``started``, that they began it, counts until scheduled tasks are ready."""
    return has_in_hand(held) or owns_the_synth(held) or started and _to_the_task(held) is None


def owns_the_synth(held) -> bool:
    """What stays with the synth's owner, whoever has the task: its files, its priority, its due date, and ending any work of it."""
    return agent_access.manages(held.rpartition("/")[2] if isinstance(held, str) else held)

"""Ending what somebody still has running once their account is off, and bringing back what could not come back at once.

``account_work`` has one row for each account that something is left to do for.
Turning off, turning on and deleting write it in their own transaction, so the
caller is answered without waiting. A loop (``AccountWork``) in every Gateway
process then does what is left, one process at a time for each account. The
commands do the same work under the same row, and wait for it.

Who works holds the row by a lease of the database's clock, a name made for
that one claim, and ``epoch``. Every step first lists what there is and only
then asks whether the row is still its own (``still_mine``): turning on
replaces or deletes the row, so a list that is followed by a yes is from while
the account was off, and nothing the person started since can be on it. What
the list names is asked to end by its id, never by its owner.

Nothing here locks an account's row together with a run, a large job or a
Telegram link: the loop asks for those after its own transaction.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sqlalchemy import delete, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.gateway.auth import account_acts, account_holds
from deerflow.config.auth_config import LOCAL_ACCOUNT_ISSUER
from deerflow.persistence.clock import db_now
from deerflow.persistence.user.access import AccountWorkRow, DisabledIdentityRow, disabled_at, issuer_key, local_account
from deerflow.persistence.user.model import UserRow
from deerflow.utils.task_end import wait_and_tell

if TYPE_CHECKING:
    from app.gateway.account_data.removal import Removal
    from app.gateway.account_ends import HereEnds
    from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
    from deerflow.persistence.channel_connections import ChannelConnectionRepository
    from deerflow.persistence.mcp_tasks import McpTaskRepository
    from deerflow.persistence.run import RunRepository
    from deerflow.persistence.scheduled_tasks import ScheduledTaskRepository
    from deerflow.persistence.subagent_batches import SubagentBatchRepository

logger = logging.getLogger(__name__)

STOPPING, RESTORING, DELETING = "stopping", "restoring", "deleting"
RUNNING, UNCONFIRMED = "running", "unconfirmed"
_ACT = {STOPPING: account_acts.TURNED_OFF, RESTORING: account_acts.TURNED_ON, DELETING: account_acts.DELETED}

#: What is ended, in this order. Sandboxes come last: a run that uses one lets it go first.
STEPS = ("held", "runs", "occurrences", "jobs", "long_tasks", "sandboxes")
#: While one of these is left, nothing of a deleted person is removed yet: it would be written again.
_WRITES_ON = frozenset({"runs", "occurrences", "jobs", "job_parts", "long_tasks"})

#: Between what is left of a deleted account and why, in a word of ``detail``.
BECAUSE = ": "
#: Where ``detail`` keeps which conversations wait, by the same reasons, and how many of them it names for each.
WHICH, NAMED = "conversations", 20

#: How long the work may take before it is said to be unconfirmed.
LIMIT_SECONDS = 120.0
#: How long a claim holds without being renewed, and so how long a process that ended holds others up.
LEASE_SECONDS = 30.0
#: How often each process looks for work, and for what it holds itself for somebody whose account is off.
LOOK_SECONDS = 2.0
#: The row stays this long at least, so that every process has looked before the work is said to be over.
EVERY_PROCESS_LOOKED_SECONDS = 5.0
#: When the same account is looked at again: while it stops, and once it is unconfirmed or could not be restored.
SOON_SECONDS, LATER_SECONDS = 1.0, 15.0
#: The longest it waits for something that has not ended for a long time.
LATEST_SECONDS = 600.0
#: How long one look waits for the sandbox provider, which works in a thread that can't be ended.
SANDBOX_SECONDS = 30.0
#: How soon to look again while only the files of a deleted person's Space are left.
SPACE_SECONDS = 5.0
#: How many accounts one process works on at a time.
AT_A_TIME = 4
# How often it is asked whether deleted accounts have something to remove again.
LEFT_BEHIND_SECONDS = 60.0

#: What an ended occurrence and an ended job say.
OCCURRENCE_ENDED = "the owner's account was turned off"
JOB_ENDED = "Cancelled because the account was turned off"


@dataclass(frozen=True)
class Claim:
    """The right to work on one account's row, until another claim or another act takes it."""

    account_id: str
    kind: str
    act_id: str
    holder: str
    epoch: int
    asked_at: float
    deadline_at: float


@dataclass(frozen=True)
class Open:
    """Something that is not confirmed to have ended: how many, whether asking again can help, and when it must be over."""

    word: str
    number: int
    can_retry: bool = True
    until: float | None = None
    #: The ids of the conversations that are meant, where it is about conversations.
    which: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Reach:
    """The stores the work reaches. ``sandboxes`` gives the provider; with ``False``, only one that is already started."""

    sf: async_sessionmaker[AsyncSession]
    users: SQLiteUserRepository
    runs: RunRepository
    schedules: ScheduledTaskRepository
    batches: SubagentBatchRepository
    tasks: McpTaskRepository | None
    connections: ChannelConnectionRepository
    sandboxes: Callable[[bool], Any] | None = None


# -- The row -------------------------------------------------------------------


async def _now(session: AsyncSession) -> float:
    return float(await session.scalar(select(db_now(session.get_bind().dialect.name))))


async def begin(session: AsyncSession, account_ids: Sequence[str], kind: str, *, holder: str | None = None) -> tuple[Claim, ...]:
    """Say in the caller's transaction what has to be done for these accounts now, instead of anything before.

    The caller holds the installation's lock and has recorded the act. The same
    act again is "try again": the same row with a new limit. With ``holder`` the
    caller works itself and gets the claims; without, the loop begins at once.

    A deleted account only ever has its deletion here: what is asked of its sign-in
    afterwards must not end the removal of what it had.
    """
    claims = []
    now = await _now(session) if account_ids else 0.0
    deleted = set(await session.scalars(select(UserRow.id).where(UserRow.id.in_(account_ids), UserRow.released_at.is_not(None)))) if kind != DELETING else set()
    for account_id in account_ids:
        if account_id in deleted:
            continue
        act = await account_acts.last(session, account_id, _ACT[kind])
        row = await session.get(AccountWorkRow, account_id, with_for_update=True, populate_existing=True)
        # Turned off before acts were recorded: the row itself tells whether it is the same.
        act_id = act.id if act is not None else row.act_id if row is not None and row.kind == kind else str(uuid4())
        again = row is not None and (row.kind, row.act_id) == (kind, act_id)
        if row is None:
            row = AccountWorkRow(account_id=account_id, epoch=0)
            session.add(row)
        row.kind, row.act_id = kind, act_id
        row.started_at = row.started_at if again else now
        row.tries = row.tries + 1 if again else 1
        row.asked_at, row.deadline_at = now, now + LIMIT_SECONDS
        row.state, row.can_retry, row.possible_until = RUNNING, True, None
        row.step, row.detail = None, {}
        row.holder, row.epoch, row.lease_expires_at = holder, row.epoch + 1, now + LEASE_SECONDS if holder is not None else 0.0
        if holder is not None:
            claims.append(Claim(account_id, kind, act_id, holder, row.epoch, row.asked_at, row.deadline_at))
    await session.flush()
    return tuple(claims)


async def nothing_left(session: AsyncSession, account_ids: Sequence[str]) -> None:
    """Whatever was being done for these accounts is over, in the caller's transaction."""
    await session.execute(delete(AccountWorkRow).where(AccountWorkRow.account_id.in_(account_ids)))


async def standing(session: AsyncSession, account_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """What can be said of the work of accounts that are off; nothing for one whose work is over.

    ``repeated``: this is what trying again led to, and it did not help either.
    A limit that passed counts as passed, also when nobody has looked since.
    """
    now, said = await _now(session), {}
    for row in await session.scalars(select(AccountWorkRow).where(AccountWorkRow.account_id.in_(account_ids), AccountWorkRow.kind == STOPPING).execution_options(populate_existing=True)):
        unconfirmed = row.state == UNCONFIRMED or now >= row.deadline_at
        if unconfirmed and row.possible_until is not None and now >= row.possible_until:
            continue
        said[row.account_id] = {"state": "unconfirmed" if unconfirmed else "stopping", "can_retry": unconfirmed and row.can_retry, "repeated": unconfirmed and row.tries > 1}
    return said


async def still_bringing_back(session: AsyncSession, account_id: str) -> bool:
    """Whether the first attempt to turn on what was held is not over; after the limit nobody waits for it."""
    row = AccountWorkRow
    begun = await session.scalar(select(row).where(row.account_id == account_id, row.kind == RESTORING).execution_options(populate_existing=True))
    # An attempt that left something says so in ``detail``; one that left nothing took the row away.
    return begun is not None and not begun.detail and await _now(session) < begun.started_at + LIMIT_SECONDS


async def removing(session: AsyncSession) -> dict[str, dict[str, Any]]:
    """For each deleted account of which something is left: since when, how many of what the last look found, why it waits, and which conversations do, by their ids alone."""
    said = {}
    for row in await session.scalars(select(AccountWorkRow).where(AccountWorkRow.kind == DELETING).execution_options(populate_existing=True)):
        detail = dict(row.detail or {})
        which = detail.pop(WHICH, {})
        said[row.account_id] = {
            "since": datetime.fromtimestamp(row.started_at, UTC).isoformat(),
            "left": {word: number for word, number in detail.items() if BECAUSE not in word},
            "because": {word.partition(BECAUSE)[2]: number for word, number in detail.items() if BECAUSE in word},
            "conversations": {word.partition(BECAUSE)[2]: {"ids": ids, "more": detail[word] - len(ids)} for word, ids in which.items()},
        }
    return said


def _mine(claim: Claim) -> tuple[Any, ...]:
    return AccountWorkRow.account_id == claim.account_id, AccountWorkRow.holder == claim.holder, AccountWorkRow.epoch == claim.epoch


async def claim(sf: async_sessionmaker[AsyncSession], account_id: str) -> Claim | None:
    """Take the row if nobody holds it; one statement decides, by the database's clock."""
    holder, row = uuid4().hex, AccountWorkRow
    async with sf() as session:
        now = db_now(session.get_bind().dialect.name)
        taken = await session.execute(
            update(row).where(row.account_id == account_id, row.lease_expires_at <= now).values(holder=holder, epoch=row.epoch + 1, lease_expires_at=now + LEASE_SECONDS).execution_options(synchronize_session=False)
        )
        if taken.rowcount != 1:
            await session.rollback()
            return None
        # Our own write, read inside the transaction that still holds it.
        mine = (await session.execute(select(row.kind, row.act_id, row.epoch, row.asked_at, row.deadline_at).where(row.account_id == account_id))).one()
        await session.commit()
    return Claim(account_id, mine.kind, mine.act_id, holder, int(mine.epoch), mine.asked_at, mine.deadline_at)


async def still_mine(sf: async_sessionmaker[AsyncSession], mine: Claim, step: str | None = None) -> bool:
    """Whether nobody took the row since, noting the step and renewing the lease; False: write nothing more."""
    async with sf() as session:
        values = {"lease_expires_at": db_now(session.get_bind().dialect.name) + LEASE_SECONDS, **({"step": step} if step is not None else {})}
        kept = await session.execute(update(AccountWorkRow).where(*_mine(mine)).values(**values).execution_options(synchronize_session=False))
        await session.commit()
    return kept.rowcount == 1


async def _everything_left(session: AsyncSession, account_id: str) -> list[Open]:
    """One statement over everything of the account that still goes on.

    Each step looked at its own part at another moment. Nothing new begins for an
    account that is off (``hold_account``), so nothing here means nothing later.
    """
    from deerflow.persistence.agent_instances.model import AgentInstanceRow
    from deerflow.persistence.mcp_tasks.model import McpTaskRow
    from deerflow.persistence.mcp_tasks.sql import _TERMINAL_STATUS_VALUES
    from deerflow.persistence.run.model import RunRow
    from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow
    from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow
    from deerflow.persistence.spaces.lifecycle import SpaceAttachmentRow, SpaceMountRow
    from deerflow.persistence.subagent_batches.model import SubagentBatchRow
    from deerflow.persistence.subagent_batches.sql import BATCH_ACTIVE_STATUSES

    run, occurrence, schedule, job, task = RunRow, ScheduledTaskRunRow, ScheduledTaskRow, SubagentBatchRow, McpTaskRow
    synth, container, mount = AgentInstanceRow, SpaceAttachmentRow, SpaceMountRow
    going_on = {
        "runs": select(func.count()).select_from(run).where(run.operation_kind == "run", run.user_id == account_id, run.status.in_(("pending", "running"))),
        "occurrences": select(func.count()).select_from(occurrence).join(schedule, schedule.id == occurrence.task_id).where(schedule.user_id == account_id, occurrence.status.in_(("queued", "launching"))),
        "jobs": select(func.count()).select_from(job).where(job.user_id == account_id, job.status.in_(BATCH_ACTIVE_STATUSES)),
        "long_tasks": select(func.count()).select_from(task).where(task.user_id == account_id, task.status.not_in(_TERMINAL_STATUS_VALUES)),
        # A private synth works for its owner alone, in a container of its own; ``account_ends`` stops it.
        "sandboxes": select(func.count())
        .select_from(mount)
        .join(container, container.id == mount.attachment_id)
        .join(synth, synth.home_id == mount.space_id)
        .where(container.phase != "fenced", synth.sharing == "private", func.coalesce(synth.owner_id, synth.previous_owner_id) == account_id),
    }
    numbers = (await session.execute(select(*(number.scalar_subquery().label(word) for word, number in going_on.items())))).one()._mapping
    return [Open(word, number) for word, number in numbers.items() if number]


async def report(sf: async_sessionmaker[AsyncSession], mine: Claim, left: Sequence[Open], *, pause: float | None = None) -> bool:
    """Write what one look found and give the row up until the next; the row goes when nothing is left. False: it was no longer ours."""
    async with sf() as session:
        now = await _now(session)
        left = [item for item in left if item.number and (item.until is None or item.until > now)]
        if not left and mine.kind != RESTORING:
            left = await _everything_left(session, mine.account_id)
        if not left and (mine.kind == RESTORING or now >= mine.asked_at + EVERY_PROCESS_LOOKED_SECONDS):
            written = await session.execute(delete(AccountWorkRow).where(*_mine(mine)).execution_options(synchronize_session=False))
        else:
            until = max(item.until for item in left) if left and all(item.until is not None for item in left) else None
            unconfirmed = bool(left) and now >= mine.deadline_at
            if pause is None:
                # What does not end for long is asked for less and less often.
                soon = SPACE_SECONDS if {item.word for item in left} == {"space"} else SOON_SECONDS
                pause = min(max(LATER_SECONDS, (now - mine.asked_at) / 10), LATEST_SECONDS) if unconfirmed or mine.kind == RESTORING else soon
                pause = min(pause, max(until - now, SOON_SECONDS)) if until is not None else pause
            detail: dict[str, Any] = {}
            for item in left:
                detail[item.word] = detail.get(item.word, 0) + item.number
            if which := {item.word: sorted(item.which)[:NAMED] for item in left if item.which}:
                detail[WHICH] = which
            values = {
                "state": UNCONFIRMED if unconfirmed else RUNNING,
                "can_retry": not left or any(item.can_retry for item in left),
                "possible_until": until,
                "detail": detail,
                "lease_expires_at": now + pause,
            }
            written = await session.execute(update(AccountWorkRow).where(*_mine(mine)).values(**values).execution_options(synchronize_session=False))
        await session.commit()
    return written.rowcount == 1


@asynccontextmanager
async def _renewed(sf: async_sessionmaker[AsyncSession], claims: Sequence[Claim]) -> AsyncIterator[None]:
    """Keep the claims while the work under them goes on."""
    over = asyncio.Event()

    async def renew() -> None:
        while True:
            try:
                await asyncio.wait_for(over.wait(), LEASE_SECONDS / 3)
                return
            except TimeoutError:
                pass
            for mine in claims:
                try:
                    await still_mine(sf, mine)
                except Exception:  # noqa: BLE001 - the next renewal tries again; a lost lease only lets another process go on
                    logger.warning("Failed to renew the work on account %s", mine.account_id, exc_info=True)

    renewing = asyncio.create_task(renew(), name="account-work-renew") if claims else None
    try:
        yield
    finally:
        over.set()
        if renewing is not None:
            await asyncio.gather(renewing, return_exceptions=True)


@asynccontextmanager
async def tended(sf: async_sessionmaker[AsyncSession], claims: Sequence[Claim]) -> AsyncIterator[None]:
    """A command works on these accounts itself; whatever it leaves, the server goes on with at once."""
    async with _renewed(sf, claims):
        try:
            yield
        finally:
            for mine in claims:
                try:
                    async with sf() as session:
                        await session.execute(update(AccountWorkRow).where(*_mine(mine)).values(lease_expires_at=0.0).execution_options(synchronize_session=False))
                        await session.commit()
                except Exception:  # noqa: BLE001 - it runs out by itself
                    logger.warning("Failed to give up the work on account %s", mine.account_id, exc_info=True)


# -- What a step asks for; the commands ask the same way -------------------------


async def still_off(sf: async_sessionmaker[AsyncSession], account_ids: Sequence[str]) -> bool:
    """What a command asks after it listed something, as the loop asks ``still_mine``: whether the list is from while they were off."""
    async with sf() as session:
        rows = (await session.scalars(select(UserRow).where(UserRow.id.in_(account_ids)))).all()
        return all([row.released_at is not None or await disabled_at(session, row) is not None for row in rows])


async def ask_run_to_stop(runs: Any, run_id: str) -> bool:
    """What the run's own Stop asks for; the worker that has it applies it. Whether it could be asked."""
    try:
        await runs.request_cancel(run_id, action="interrupt")
        return True
    except Exception as exc:  # noqa: BLE001 - one run that refuses the request must not hide the others
        logger.warning("Failed to request cancellation of run %s: %s", run_id, exc)
        return False


async def cancel_job(batches: Any, batch_id: str, user_id: str) -> Mapping[str, Any] | None:
    return await batches.cancel_batch(batch_id, user_id=user_id, reason=JOB_ENDED, teardown=True)


async def end_occurrences(schedules: Any, user_ids: Sequence[str], *, now: datetime, occurrences: list[tuple[str, str]] | None = None) -> int:
    return await schedules.end_queued_occurrences(list(user_ids), error=OCCURRENCE_ENDED, now=now, **({} if occurrences is None else {"occurrences": occurrences}))


async def parts_still_running(sf: async_sessionmaker[AsyncSession], user_id: str) -> tuple[int, float | None]:
    """How many parts of large jobs, asked to stop, may still be running, and until when at most."""
    from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow, SubagentBatchRow
    from deerflow.persistence.subagent_batches.stops import latest_stop, stop_times, stop_unconfirmed

    async with sf() as session:
        now = await _now(session)
        theirs = select(*stop_times()).join(SubagentBatchRow, SubagentBatchRow.id == SubagentBatchItemRow.batch_id).where(SubagentBatchRow.user_id == user_id)
        parts = (await session.execute(theirs.where(stop_unconfirmed(datetime.fromtimestamp(now, UTC))))).mappings().all()
    ends = [_epoch(end) for part in parts if (end := latest_stop(part)) is not None]
    return len(parts), max(ends, default=None)


async def restore(users: Any, schedules: Any, connections: Any, identity: tuple[str, str], record: Sequence[tuple[str, str, str]]) -> list[tuple[tuple[str, str, str], str]]:
    """Turn on again what is recorded as held, each in its own transaction; what became of each.

    ``restore_failed`` stays recorded and can be tried again; ``turned_off_again`` stays recorded for the new refusal.
    ``account_deleted`` stays off for good and leaves the record.
    """
    outcomes = []
    now = datetime.now(UTC)
    if schedules is not None:
        now = await schedules.authority_now(fallback=now)
    for target in record:
        kind, target_id, user_id = target
        try:
            async with users.while_on(*identity, user_id) as session:
                if session is None:
                    outcomes.append((target, "turned_off_again"))
                    continue
                account = await session.get(UserRow, user_id)
                if account is not None and account.released_at is not None:
                    outcome = "account_deleted"
                elif kind == account_holds.SCHEDULE:
                    outcome = await schedules.restore_held(target_id, user_id=user_id, now=now, session=session) if schedules is not None else "not_reached"
                else:
                    outcome = await connections.restore_held_connection(target_id, owner_user_id=user_id, session=session) if connections is not None else "not_reached"
                await account_holds.settle(session, *identity, target, restored=outcome == "restored")
        except account_holds.ChangedSince:
            outcome = "changed_since"
        except Exception as exc:  # noqa: BLE001 - one that cannot be restored must not hold back the others
            logger.warning("Failed to restore held %s %s: %s", kind, target_id, exc)
            outcome = "restore_failed"
        outcomes.append((target, outcome))
    return outcomes


def _epoch(value: datetime) -> float:
    return (value if value.tzinfo is not None else value.replace(tzinfo=UTC)).timestamp()


async def identity_of(session: AsyncSession, account_id: str) -> tuple[str, str] | None:
    """The identity that acts on this account are recorded under."""
    row = await session.get(UserRow, account_id)
    if row is None:
        return None
    if local_account(row):
        return LOCAL_ACCOUNT_ISSUER, row.id
    if row.oauth_issuer:
        return issuer_key(row.oauth_issuer), row.oauth_id
    # Linked before its issuer was recorded: off by its subject alone.
    refused = DisabledIdentityRow
    return (await session.execute(select(refused.issuer, refused.subject).where(refused.subject == row.oauth_id, refused.issuer != LOCAL_ACCOUNT_ISSUER).limit(1))).tuples().first()


# -- The loop --------------------------------------------------------------------


class AccountWork:
    """Goes on with the work of every account, in this process and beside the same loop of the others."""

    def __init__(self, reach: Reach, *, here: HereEnds | None = None, removal: Removal | None = None) -> None:
        self._reach, self._here, self._removal = reach, here, removal
        self._wake, self._stopping = asyncio.Event(), False
        self._loop: asyncio.Task | None = None
        self._working: dict[str, asyncio.Task] = {}
        # Questions to the sandbox provider that are not answered yet, by account and act.
        self._asking: dict[tuple[str, str], asyncio.Task] = {}

    async def start(self) -> None:
        if self._loop is None:
            self._loop = asyncio.create_task(self._run(), name="account-work")

    async def stop(self) -> None:
        """End with the process; what is not finished waits in its row for the next one."""
        self._stopping = True
        tasks = [task for task in (self._loop, *self._working.values(), *self._asking.values()) if task is not None]
        for task in tasks:
            task.cancel()
        await wait_and_tell(tasks)
        if self._here is not None:
            await self._here.stop()
        self._loop = None

    def wake(self) -> None:
        """Something was just written here: look now, not at the next tick."""
        self._wake.set()

    async def _run(self) -> None:
        try:
            await self.repair()
        except Exception:
            logger.warning("Failed to look for what an earlier release left without a record", exc_info=True)
        looked = None
        while not self._stopping:
            self._wake.clear()
            try:
                if looked is None or time.monotonic() - looked >= LEFT_BEHIND_SECONDS:
                    looked = time.monotonic()
                    await self.begin_again()
                await self._begin_due()
                if self._here is not None:
                    await self._here.look(set(self._working))
            except Exception:
                logger.warning("Failed to look for the work of accounts", exc_info=True)
            try:
                await asyncio.wait_for(self._wake.wait(), LOOK_SECONDS)
            except TimeoutError:
                pass

    async def repair(self) -> None:
        """Hold and record once what earlier releases left on, or stopped without a record, for accounts that are off."""
        for issuer, subject, _at in await self._reach.users.list_disabled_identities():
            if any(account.released_at is None for account in await self._reach.users.list_users_by_identity(issuer, subject)):
                await self._reach.users.hold_again(issuer, subject)

    async def begin_again(self) -> None:
        """Go on with deleted accounts that have something to remove again; see ``Removal.left_behind``."""
        if self._removal is None:
            return
        try:
            async with self._reach.sf() as session:
                if not await self._removal.left_behind(session):
                    return
            async with self._reach.sf() as session, session.begin():
                await self._reach.users.serialize_accounts(session)
                await begin(session, await self._removal.left_behind(session), DELETING)
        except Exception:
            logger.warning("Failed to look for what deleted accounts have to remove again", exc_info=True)
        else:
            self.wake()

    async def look(self) -> None:
        """One look at everything that is due, waited for."""
        await asyncio.gather(*await self._begin_due())

    async def _begin_due(self) -> list[asyncio.Task]:
        room = AT_A_TIME - len(self._working)
        if room <= 0:
            return []
        row, tasks = AccountWorkRow, []
        async with self._reach.sf() as session:
            due = select(row.account_id).where(row.lease_expires_at <= db_now(session.get_bind().dialect.name)).order_by(row.lease_expires_at, row.account_id).limit(AT_A_TIME * 2)
            accounts = [account_id for account_id in await session.scalars(due) if account_id not in self._working]
        for account_id in accounts[:room]:
            task = self._working[account_id] = asyncio.create_task(self._work(account_id), name="account-work-on-one")
            task.add_done_callback(lambda _task, account_id=account_id: self._working.pop(account_id, None))
            tasks.append(task)
        return tasks

    async def _work(self, account_id: str) -> None:
        try:
            mine = await claim(self._reach.sf, account_id)
            if mine is None:
                return
            async with _renewed(self._reach.sf, [mine]):
                left = await self._look_at(mine)
            if left is not None and mine.kind == DELETING and not any(item.number for item in left):
                # What stayed of people deleted before, only because this one was still there.
                await self.begin_again()
            if left is not None:
                await report(self._reach.sf, mine, left)
        except Exception:
            # The row keeps what it says; its lease runs out and any process goes on.
            logger.warning("The work on account %s is tried again", account_id, exc_info=True)

    async def _look_at(self, mine: Claim) -> list[Open] | None:
        """Take every step once; None when the row was taken away meanwhile."""
        if mine.kind == RESTORING:
            return await self._bring_back(mine)
        left: list[Open] = []
        for step in STEPS:
            found = await self._take_step(mine, step)
            if found is None:
                return None
            left += found
        if mine.kind != DELETING or any(item.number and item.word in _WRITES_ON for item in left):
            return left
        if self._removal is None:
            # Nobody has looked, and that is never "nothing left".
            return [*left, Open("rows", 1)]
        removed = await self._removal.look(mine, lambda step: self._still(mine, step))
        return None if removed is None else left + removed

    async def _take_step(self, mine: Claim, step: str) -> list[Open] | None:
        return await getattr(self, f"_{step}")(mine)

    async def _still(self, mine: Claim, step: str) -> bool:
        return await still_mine(self._reach.sf, mine, step)

    async def _held(self, mine: Claim) -> list[Open] | None:
        """What a request that was let in before made since: held and recorded like the rest."""
        if not await self._still(mine, "held"):
            return None
        if mine.kind == DELETING:
            return []
        async with self._reach.sf() as session:
            identity = await identity_of(session, mine.account_id)
        # It asks under the identity's lock whether the account is still off.
        if identity is None or await self._reach.users.hold_again(*identity) is None:
            return None
        return []

    async def _runs(self, mine: Claim) -> list[Open] | None:
        runs = [str(row["run_id"]) for row in await self._reach.runs.list_active_by_user(mine.account_id)]
        if not await self._still(mine, "runs"):
            return None
        for run_id in runs:
            await ask_run_to_stop(self._reach.runs, run_id)
        return [Open("runs", len(runs))]

    async def _occurrences(self, mine: Claim) -> list[Open] | None:
        schedules, person = self._reach.schedules, [mine.account_id]
        waiting = await schedules.list_queued_occurrences(person)
        if not await self._still(mine, "occurrences"):
            return None
        if waiting:
            await end_occurrences(schedules, person, now=await schedules.authority_now(fallback=datetime.now(UTC)), occurrences=waiting)
        # One being launched now is refused by its own launch.
        return [Open("occurrences", await schedules.count_launching_occurrences(person))]

    async def _jobs(self, mine: Claim) -> list[Open] | None:
        jobs = [str(row["id"]) for row in await self._reach.batches.list_active_by_user(mine.account_id)]
        if not await self._still(mine, "jobs"):
            return None
        failed = 0
        for job in jobs:
            try:
                await cancel_job(self._reach.batches, job, mine.account_id)
            except Exception as exc:  # noqa: BLE001 - one job that refuses must not hide the others
                logger.warning("Failed to cancel subagent batch %s: %s", job, exc)
                failed += 1
        parts, until = await parts_still_running(self._reach.sf, mine.account_id)
        return [Open("jobs", failed), Open("job_parts", parts, can_retry=False, until=until)]

    async def _long_tasks(self, mine: Claim) -> list[Open] | None:
        tasks = await self._reach.tasks.list_active_by_user(mine.account_id) if self._reach.tasks is not None else []
        if not await self._still(mine, "long_tasks"):
            return None
        if tasks:
            await self._reach.tasks.request_cancel_for_owner(mine.account_id, tasks, requested_at=datetime.now(UTC))
        return [Open("long_tasks", len(tasks))]

    async def _sandboxes(self, mine: Claim) -> list[Open] | None:
        if not await self._still(mine, "sandboxes"):
            return None
        if self._reach.sandboxes is None:
            return []
        if await self._reach.runs.list_active_by_user(mine.account_id):
            # It may take another one: nothing can be said of them until it has ended.
            return [Open("sandboxes", 1)]
        ran = await self._ever_ran(mine.account_id)
        key = (mine.account_id, mine.act_id)
        for old in [old for old, answer in self._asking.items() if old[0] == key[0] and old != key and answer.done()]:
            del self._asking[old]
        asking = self._asking.get(key)
        if asking is None:
            asking = self._asking[key] = asyncio.create_task(asyncio.to_thread(self._stop_sandboxes, mine.account_id, ran), name="account-work-ask-provider")
        if not (await asyncio.wait([asking], timeout=SANDBOX_SECONDS))[0]:
            # Its thread can't be ended, so the next look waits for the same answer.
            return [Open("sandboxes", 1)]
        del self._asking[key]
        try:
            left = asking.result()
        except Exception as exc:  # noqa: BLE001 - not known is not stopped; the next look asks again
            logger.warning("Failed to stop the sandboxes of account %s: %s", mine.account_id, exc)
            return [Open("sandboxes", 1)]
        # A provider that can't tell never says that they have ended, so this does not either.
        return [Open("sandboxes", left if left is not None else int(ran), can_retry=left is not None)]

    def _stop_sandboxes(self, account_id: str, ran: bool) -> int | None:
        # Somebody who never ran anything is no reason to start a provider.
        provider = self._reach.sandboxes(ran)
        return provider.stop_for_user(account_id) if provider is not None else 0 if not ran else None

    async def _ever_ran(self, account_id: str) -> bool:
        from deerflow.persistence.run.model import RunRow
        from deerflow.persistence.subagent_batches.model import SubagentBatchRow

        async with self._reach.sf() as session:
            return bool(await session.scalar(select(or_(exists().where(RunRow.user_id == account_id), exists().where(SubagentBatchRow.user_id == account_id)))))

    async def _bring_back(self, mine: Claim) -> list[Open] | None:
        async with self._reach.sf() as session:
            identity = await identity_of(session, mine.account_id)
        if identity is None:
            return []
        record = [target for target in await self._reach.users.list_holds(*identity) if target[2] == mine.account_id]
        if not await self._still(mine, "restores"):
            return None
        outcomes = await restore(self._reach.users, self._reach.schedules, self._reach.connections, identity, record)
        return [Open("restores", sum(outcome == "restore_failed" for _, outcome in outcomes))]

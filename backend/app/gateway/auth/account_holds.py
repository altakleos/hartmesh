"""What stops when an account is turned off, recorded so that all of it can come back.

Everything here works in the caller's transaction: the one that refuses the
identity, turns it on or releases the seat, under the installation's and the
identity's lock and with the accounts' rows locked. So nothing is off without a
record, and nothing is recorded that was not turned off.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.gateway.auth import account_acts
from deerflow.persistence.channel_connections.sql import forget_unused_codes, hold_connections
from deerflow.persistence.user.access import SCHEDULE_HOLD, AccountReturnedWorkRow, DisabledIdentityRow, HeldConnectionGrantRow, IdentityHoldRow

SCHEDULE, CHANNEL_BINDING = SCHEDULE_HOLD, "channel_binding"

#: What came back, by the words ``account_returned_work`` keeps their ids under.
SCHEDULES, CHAT_APPS, CONNECTIONS = "schedules", "chat_apps", "connections"
RETURNED_AS = {SCHEDULE: SCHEDULES, CHANNEL_BINDING: CHAT_APPS}


class ChangedSince(Exception):
    """What was held is no longer recorded: what the person did with it since stands."""


@dataclass(frozen=True)
class Held:
    """What one refusal, or one later look, turned off: ``(id, account)`` of each."""

    schedules: tuple[tuple[str, str], ...] = ()
    bindings: tuple[tuple[str, str], ...] = ()
    connect_codes: int = 0


async def record(session: AsyncSession, issuer: str, subject: str, targets: Sequence[tuple[str, str, str]], *, at: datetime) -> None:
    """Record ``(kind, target_id, user_id)`` as held for this identity; a target already recorded stays as it was."""
    if not targets:
        return
    existing = set((await session.execute(select(IdentityHoldRow.kind, IdentityHoldRow.target_id).where(IdentityHoldRow.issuer == issuer, IdentityHoldRow.subject == subject))).tuples())
    for kind, target_id, user_id in dict.fromkeys(targets):
        if (kind, target_id) not in existing:
            session.add(IdentityHoldRow(issuer=issuer, subject=subject, kind=kind, target_id=target_id, user_id=user_id, held_at=at))
            existing.add((kind, target_id))
    await session.flush()


async def hold(session: AsyncSession, issuer: str, subject: str, user_ids: Sequence[str], *, now: datetime, connect_codes: int = 0) -> Held:
    """Pause these accounts' schedules, stop their chat apps and bots, and record each.

    The codes of their bots end here too; ``connect_codes`` counts the others,
    which had to go before the accounts were locked.

    Schedules come first: what a schedule reports locks the bot it is sent
    through, and the bots' own work goes from there to the connection.
    """
    # Read here only: the offline account commands import this module.
    from deerflow.persistence.scheduled_tasks.sql import hold_active_tasks

    if not user_ids:
        return Held(connect_codes=connect_codes)
    connect_codes += await forget_unused_codes(session, list(user_ids), of_bots=True)
    tasks = [(task.id, task.user_id) for task in await hold_active_tasks(session, user_ids, now=now)]
    stopped, held_before = await hold_connections(session, list(user_ids))
    refusal = await session.get(DisabledIdentityRow, (issuer, subject))
    bindings = [(row.id, row.owner_user_id) for row in stopped] + await _stopped_by_the_supervisor(session, held_before, off_since=refusal.disabled_at if refusal is not None else now)
    await record(session, issuer, subject, [(SCHEDULE, *task) for task in tasks] + [(CHANNEL_BINDING, *binding) for binding in bindings], at=now)
    return Held(schedules=tuple(tasks), bindings=tuple(bindings), connect_codes=connect_codes)


async def _stopped_by_the_supervisor(session: AsyncSession, held_before, *, off_since: datetime) -> list[tuple[str, str]]:
    """Bots that their supervisor stopped by itself, just before or since this refusal, and that nothing records.

    Not those that a refusal had stopped: what stayed off when its account was
    turned on stays off after the next one too. The link is only read here,
    never locked: whoever holds a link waits for its connection.

    An earlier release did not note what the connection had been. There, a bot
    that was still working when the account was turned off can only have been
    stopped since; one stopped before that may have been left off on purpose.
    A person's own stop never leaves a connection held.
    """
    from deerflow.persistence.telegram_bots.model import TelegramBotLinkEventRow, TelegramBotLinkRow

    found = []
    for row in held_before:
        if row.provider != "telegram":
            continue
        link, event = TelegramBotLinkRow, TelegramBotLinkEventRow
        last = select(event).join(link, link.id == event.link_id).where(link.connection_id == row.id, link.state == "held", event.owner_user_id == row.owner_user_id, event.action == "hold")
        stop = await session.scalar(last.order_by(event.created_at.desc()).limit(1))
        # ``state`` is what the connection was when the supervisor held it.
        if stop is None:
            continue
        if "state" not in stop.detail:
            if _aware(stop.created_at) >= _aware(off_since):
                found.append((row.id, row.owner_user_id))
            continue
        if stop.detail["state"] != "connected":
            continue
        turned_on = await account_acts.last(session, row.owner_user_id, account_acts.TURNED_ON)
        if turned_on is None or _aware(turned_on.at) < _aware(stop.created_at):
            found.append((row.id, row.owner_user_id))
    return found


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


# -- Which synths may use the person's own connections ------------------------


async def synths_waited_for(session: AsyncSession, user_ids: Sequence[str]) -> list[str]:
    """The synths these accounts' connections wait for, to be locked before ``return_grants``."""
    return list(await session.scalars(select(HeldConnectionGrantRow.instance_id).where(HeldConnectionGrantRow.account_id.in_(user_ids)).distinct()))


async def return_grants(session: AsyncSession, user_ids: Sequence[str]) -> dict[str, list[str]]:
    """Switch on again what still may be, with its old date, and forget the rest; returns the connection of each grant by account.

    The accounts are on, and the synths' rows are locked. A connection made
    anew is another one, and access to the synth is asked as when switching on.
    """
    from deerflow.access import synths as agent_access
    from deerflow.persistence.service_connections.model import ServiceConnectionRow, SynthConnectionGrantRow

    waiting = HeldConnectionGrantRow
    held = (await session.scalars(select(waiting).where(waiting.account_id.in_(user_ids)).order_by(waiting.instance_id, waiting.connection_id))).all()
    returned: dict[str, list[str]] = {}
    own = select(ServiceConnectionRow.id, ServiceConnectionRow.owner_user_id).where(ServiceConnectionRow.id.in_({row.connection_id for row in held}), ServiceConnectionRow.scope == "personal")
    owners = dict((await session.execute(own.order_by(ServiceConnectionRow.id).with_for_update())).tuples().all()) if held else {}
    for row in held:
        if owners.get(row.connection_id) == row.account_id and await agent_access.access(session, row.instance_id, row.account_id):
            if await session.get(SynthConnectionGrantRow, (row.instance_id, row.connection_id)) is None:
                session.add(SynthConnectionGrantRow(agent_instance_id=row.instance_id, connection_id=row.connection_id, user_id=row.account_id, granted_at=row.granted_at, choice=row.choice))
                returned.setdefault(row.account_id, []).append(row.connection_id)
        await session.delete(row)
    await session.flush()
    return returned


async def discard(session: AsyncSession, issuer: str, subject: str, user_ids: Sequence[str]) -> None:
    """Forget what waits for this identity, and the connections waiting for its accounts that are on."""
    held = HeldConnectionGrantRow
    await session.execute(delete(IdentityHoldRow).where(IdentityHoldRow.issuer == issuer, IdentityHoldRow.subject == subject))
    await session.execute(delete(held).where(or_(and_(held.issuer == issuer, held.subject == subject), held.account_id.in_(user_ids))))


async def forget(session: AsyncSession, account_id: str) -> None:
    """A deleted account gets nothing back and is told nothing."""
    for row in (HeldConnectionGrantRow, AccountReturnedWorkRow):
        await session.execute(delete(row).where(row.account_id == account_id))


# -- What really came back ----------------------------------------------------


async def came_back(session: AsyncSession, account_id: str, kind: str, ids: Sequence[str]) -> None:
    """Add these to what the last turning on brought back to the account."""
    act = await account_acts.last(session, account_id, account_acts.TURNED_ON) if ids else None
    if act is None:
        return
    row = await session.get(AccountReturnedWorkRow, (account_id, act.id), with_for_update=True)
    if row is None:
        row = AccountReturnedWorkRow(account_id=account_id, act_id=act.id, items={})
        session.add(row)
    row.items = {**row.items, kind: sorted({*returned_ids(row, kind), *ids})}
    await session.flush()


def returned_ids(row: AccountReturnedWorkRow, kind: str) -> list[str]:
    """Nothing for a row of an earlier release, which kept numbers only: nobody can say what still works of those."""
    ids = row.items.get(kind)
    return ids if isinstance(ids, list) else []


async def nothing_came_back(session: AsyncSession, account_ids: Sequence[str]) -> None:
    """What the last turning on brought back has stopped again, so nobody is told of it any more."""
    await session.execute(delete(AccountReturnedWorkRow).where(AccountReturnedWorkRow.account_id.in_(account_ids)))


async def settle(session: AsyncSession, issuer: str, subject: str, target: tuple[str, str, str], *, restored: bool) -> None:
    """Take a target out of the record in the transaction that turned it on, or found that it stays off.

    Raises ``ChangedSince``, for the caller to take the restore back, when the
    record is gone: the person changed the target after they came back.
    """
    kind, target_id, user_id = target
    held = IdentityHoldRow
    taken = await session.execute(delete(held).where(held.issuer == issuer, held.subject == subject, held.kind == kind, held.target_id == target_id))
    if restored:
        if taken.rowcount != 1:
            # The target is locked, so whoever took it out of the record was here first.
            raise ChangedSince(target_id)
        await came_back(session, user_id, RETURNED_AS[kind], [target_id])

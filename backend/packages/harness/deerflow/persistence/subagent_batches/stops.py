"""When a batch item's execution has ended.

One rule: a cancelled item has ended once each execution ever begun for it has
confirmed or run out of time. They are kept in three parts: the latest claim
that recorded itself (``stop_owner``, ``stop_due_at``, ``stopped_at``), the
earlier ones that had not confirmed when they were superseded
(``stop_others_due_at``), and any execution begun without recording, which an
older release does and which shows as a start no record was made for.

A claim of a conversation job records the run that hosts it: that run's own end
confirms what it hosted.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import case, func, literal, or_, select
from sqlalchemy.sql.expression import ColumnElement

from deerflow.config.subagent_batches_config import MAX_LEASE_SECONDS
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.subagent_batches.model import SubagentBatchItemRow as Item

ACTIVE_RUN = ("pending", "running")
# Stop reasons of a run whose worker may not have seen the end itself.
LOST = ("orphan_recovered", "gateway_stopped")
# Past its lease, the time a worker that can no longer renew gets to stop.
STOP_GRACE = timedelta(seconds=60)
_RUN_OWNER = "run:"


def run_owner(run_id: str) -> str:
    """The ``stop_owner`` of a claim made by this run."""
    return _RUN_OWNER + run_id


def later(column: ColumnElement, value: ColumnElement) -> ColumnElement:
    """The later of two times, either of which may be absent."""
    return case((or_(value.is_(None), column > value), column), else_=value)


def grace_after(end: datetime) -> ColumnElement[datetime]:
    return literal(end + STOP_GRACE, Item.stop_due_at.type)


def _unrecorded_start() -> ColumnElement[bool]:
    return Item.started_at.is_not(None) & (Item.stop_started_at.is_(None) | (Item.stop_started_at != Item.started_at))


def superseded_due(now: datetime) -> ColumnElement:
    """What a new claim keeps of the executions before it: all that have not confirmed."""
    due = later(Item.stop_others_due_at, case((Item.stopped_at.is_(None), Item.stop_due_at), else_=None))
    # An item can be claimed only once an earlier lease is over, so an
    # unrecorded holder has at most the grace left.
    return case((_unrecorded_start(), later(due, grace_after(now))), else_=due)


def ended_before_cancel(now: datetime) -> dict[str, ColumnElement]:
    """Values for a cancel: an unrecorded execution whose lease is long over has run out of time.

    Without a lease, the last write to the row is at or after the end of the
    lease it had. Call this in the statement that clears the lease.
    """
    over = _unrecorded_start() & (func.coalesce(Item.lease_expires_at, Item.updated_at) < literal(now - STOP_GRACE, Item.updated_at.type))
    # ``stop_due_at`` stays: it may still be an earlier, recorded execution's.
    return {"stop_started_at": case((over, Item.started_at), else_=Item.stop_started_at)}


def _host_run_ended() -> ColumnElement[bool]:
    """The latest claim was a run's, and that run is over and was not lost."""
    lost = func.coalesce(RunRow.stop_reason, "").in_(LOST) | ((RunRow.status == "error") & RunRow.stop_reason.is_(None))
    hosted = select(RunRow.run_id).where(RunRow.run_id == func.substr(Item.stop_owner, len(_RUN_OWNER) + 1), RunRow.status.not_in(ACTIVE_RUN), ~lost)
    return Item.stop_owner.is_not(None) & Item.stop_owner.like(f"{_RUN_OWNER}%") & hosted.exists()


def stop_unconfirmed(now: datetime) -> ColumnElement[bool]:
    """Cancelled items for which some execution has neither confirmed its end nor run out of time."""
    return (
        (Item.status == "cancelled")
        & Item.cancel_requested_at.is_not(None)
        & or_(
            Item.stop_others_due_at > now,
            Item.stopped_at.is_(None) & (Item.stop_due_at > now) & ~_host_run_ended(),
            # Nothing says how long its lease was: the longest there can be.
            _unrecorded_start() & (Item.cancel_requested_at > now - timedelta(seconds=MAX_LEASE_SECONDS) - STOP_GRACE),
        )
    )


def stop_times() -> tuple[ColumnElement, ...]:
    """What ``latest_stop`` reads of an item."""
    return Item.stopped_at, Item.stop_due_at, Item.stop_others_due_at, Item.cancel_requested_at, _unrecorded_start().label("unrecorded")


def latest_stop(item: Mapping[str, Any]) -> datetime | None:
    """When the last execution of an item that ``stop_unconfirmed`` found runs out of time, if none confirms before."""
    ends = [item["stop_others_due_at"], item["stop_due_at"] if item["stopped_at"] is None else None]
    if item["unrecorded"]:
        ends.append(item["cancel_requested_at"] + timedelta(seconds=MAX_LEASE_SECONDS) + STOP_GRACE)
    return max((end for end in ends if end is not None), default=None)

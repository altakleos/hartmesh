"""Owning-loop workspace accounting; installation belongs to the Gateway."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
from uuid import uuid4

from deerflow.agent_instances.contract import ResidentBusy, ResidentRestarting, ResidentRunLimit, ResidentStartingElsewhere, ResidentWorkLimit
from deerflow.config.sandbox_config import DEFAULT_RUNS_PER_SYNTH_SANDBOX
from deerflow.sandbox.acquisition_stop import acquisition_stopped, wait_unless_stopped
from deerflow.sandbox.exceptions import SandboxCapacityExceededError
from deerflow.spaces.attachments import MAX_RETAINED_ATTACHMENTS, ResourceMount, RetainedAttachment
from deerflow.spaces.runtime_owner import StorageRuntimeUnavailable
from deerflow.utils.file_io import await_drained

if TYPE_CHECKING:
    from deerflow.agent_instances.contract import InstanceIdentity
    from deerflow.community.aio_sandbox.aio_sandbox_provider import AioSandboxProvider
    from deerflow.runtime.runs.manager import RunManager
    from deerflow.spaces.attachments import SpaceAttachments

logger = logging.getLogger(__name__)
RECYCLE_GRACE_SECONDS = {"outcome-uncertain": 300}


@dataclass(frozen=True, eq=False)
class PreparationClaim:
    """Exact in-process preparation identity, never evidence of containment."""

    incarnation: str
    home_id: str
    generation: int
    host_id: str


@dataclass
class ResidentEntry:
    instance_id: str
    home_id: str
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    users: set[str] = field(default_factory=set)
    waiters: set[asyncio.Future] = field(default_factory=set)
    attachment_id: str | None = None
    preparation: PreparationClaim | None = None
    last_release: float = 0.0
    recycle_due_since: float | None = None
    recycle_reason: str | None = None
    reconciling: bool = False
    start_watchers: dict[str, tuple[Callable[[], Callable[[], None]], str | None, dict[str, WorkReservation] | None]] = field(default_factory=dict, repr=False)
    start_endings: dict[str, Callable[[], None]] | None = field(default=None, repr=False)

    def _notify_start(self, run_id, limit):
        begin, _, reservations = self.start_watchers[run_id]
        watching = self.start_endings.keys() | {run_id}
        attempts = {self.start_watchers[key][1] for key in watching}
        promised = sum(promise.home_id == self.home_id and (promise.attempt_id is None or promise.attempt_id not in attempts) for promise in (reservations or {}).values())
        if len(self.users | watching) + promised <= limit:
            self.start_endings[run_id] = begin()

    @contextmanager
    def watch_start(self, run_id, begin, limit, *, reservations=None, attempt_id=None):
        """Observe a start even while waiting for its owner to drop the lock."""
        if begin is None:
            yield
            return
        self.start_watchers[run_id] = (begin, attempt_id, reservations)
        try:
            if self.start_endings is not None:
                self._notify_start(run_id, limit)
            yield
        finally:
            self.start_watchers.pop(run_id, None)
            if self.start_endings is not None and run_id in self.start_endings:
                self.start_endings.pop(run_id)()

    @contextmanager
    def announce_start(self, limit):
        endings = self.start_endings = {}
        try:
            for run_id in self.start_watchers:
                self._notify_start(run_id, limit)
            yield
        finally:
            if self.start_endings is endings:
                self.start_endings = None
            for finish in endings.values():
                finish()

    def wake_waiters(self) -> None:
        for waiter in self.waiters:
            if not waiter.done():
                waiter.set_result(None)


@dataclass
class WorkReservation:
    id: str
    instance_id: str
    home_id: str
    expires_at: float
    attempt_id: str | None = None
    owners: set[asyncio.Task] = field(default_factory=set, repr=False)


@dataclass(eq=False)
class _RestoreToken:
    updates: dict[str, RetainedAttachment | None] = field(default_factory=dict)
    overflowed: bool = False
    uncorrelated_creation: bool = False


class ResidentRegistry:
    """Share slots without a second run ledger or authority from Docker census.

    Every decision runs on the creating loop. Only ``slots`` is exposed to
    the provider, whose metadata lock guards all slot mutations and reads.
    Physical and SQL work never runs under that lock. This foundation does
    not install itself: startup must first restore durable resident claims.
    """

    eviction_timeout = 60.0

    def __init__(
        self,
        *,
        attachments: SpaceAttachments,
        provider: AioSandboxProvider,
        run_manager: RunManager,
        settle: Callable[..., Awaitable[list[str]]],
        owner_of: Callable[[str], Awaitable[InstanceIdentity | None]],
        replicas: int,
        idle_timeout: float,
        max_runs_per_synth_sandbox: int = DEFAULT_RUNS_PER_SYNTH_SANDBOX,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.attachments, self.provider, self.run_manager = attachments, provider, run_manager
        self.settle, self.owner_of = settle, owner_of
        self.replicas, self.idle_timeout, self.clock = replicas, idle_timeout, clock
        self.max_runs_per_synth_sandbox = max_runs_per_synth_sandbox
        self.homes: dict[str, ResidentEntry] = {}
        self.slots: set[str] = set()
        self.reservations: dict[str, WorkReservation] = {}
        self.ended: set[str] = set()
        self.loop = asyncio.get_running_loop()
        self._thread_id = threading.get_ident()
        self._evictions: set[asyncio.Task] = set()
        self._closing = False
        self.retained: dict[str, RetainedAttachment] = {}
        self._associated: dict[str, str] = {}
        self._contained_watches: dict[object, set[str]] = {}
        self._restore: _RestoreToken | None = None
        self._restoration_started = False
        self.restoration_complete = False

    def begin_restore(self):
        self._owning_loop()
        token = _RestoreToken()

        def begin():
            if self._restore is not None or self._closing:
                raise RuntimeError("Resident restoration is already owned or closing")
            self._restoration_started = True
            self.restoration_complete = False
            self._restore = token

        self.provider.external_changed(begin)
        return token

    def _touch_retained(self, identifier, claim):
        if self._restore is not None:
            updates = self._restore.updates
            if identifier in updates or len(updates) < MAX_RETAINED_ATTACHMENTS:
                updates[identifier] = claim
            else:
                self._restore.overflowed = True
                self.restoration_complete = False

    @staticmethod
    def _merge_retained(previous, incoming):
        if previous.identity != incoming.identity or (previous.container_id is not None and incoming.container_id is not None and previous.container_id != incoming.container_id):
            raise ValueError("Retained attachment changed immutable identity")
        phases = {"pending": 0, "active": 1, "fence_pending": 2}
        phase = max((previous.phase, incoming.phase), key=phases.__getitem__)
        return replace(incoming, phase=phase, container_id=incoming.container_id or previous.container_id)

    def finish_restore(self, token, claims):
        self._owning_loop()
        if not isinstance(claims, (list, tuple)) or len(claims) > MAX_RETAINED_ATTACHMENTS or any(not isinstance(claim, RetainedAttachment) for claim in claims):
            raise ValueError("Restoration requires a complete bounded typed snapshot")
        if len({claim.id for claim in claims}) != len(claims) or len({claim.incarnation for claim in claims}) != len(claims):
            raise ValueError("Restoration snapshot contains duplicate durable identities")

        def publish():
            if token is not self._restore or token.overflowed or token.uncorrelated_creation:
                raise RuntimeError("Restoration snapshot lost its bounded ownership")
            merged = dict(self.retained)
            for claim in claims:
                previous = merged.get(claim.id)
                merged[claim.id] = self._merge_retained(previous, claim) if previous is not None else claim
            for identifier, updated in token.updates.items():
                if updated is None:
                    merged.pop(identifier, None)
                else:
                    previous = merged.get(identifier)
                    merged[identifier] = self._merge_retained(previous, updated) if previous is not None else updated
            if len(merged) > MAX_RETAINED_ATTACHMENTS:
                raise ValueError("Retained attachment snapshot exceeds its global limit")
            if len({claim.incarnation for claim in merged.values()}) != len(merged):
                raise ValueError("Merged attachment accounting reuses an incarnation")
            self.retained.clear()
            self.retained.update(merged)
            self._restore = None
            self.restoration_complete = True

        self.provider.external_changed(publish)

    def abort_restore(self, token):
        self._owning_loop()

        def abort():
            if self._restore is token:
                self._restore = None
                self.restoration_complete = False

        self.provider.external_changed(abort)

    def _retain_locked(self, claim):
        try:
            previous = self.retained.get(claim.id)
            if previous is None and len(self.retained) >= MAX_RETAINED_ATTACHMENTS:
                raise ValueError("Retained attachment index exhausted its bound")
            if any(other.id != claim.id and other.incarnation == claim.incarnation for other in self.retained.values()):
                raise ValueError("Retained attachment reuses another incarnation")
            current = self._merge_retained(previous, claim) if previous is not None else claim
            self.retained[claim.id] = current
            self._touch_retained(claim.id, current)
        except ValueError:
            self._restoration_started = True
            self.restoration_complete = False
            if self._restore is not None:
                self._restore.overflowed = True
            raise
        return current

    def retain(self, claim):
        self._owning_loop()
        if not isinstance(claim, RetainedAttachment):
            raise ValueError("Retained accounting requires exact typed facts")
        self.provider.external_changed(lambda: self._retain_locked(claim))

    def preparation_retained(self, instance, preparation, claim, *, attempt_id=None):
        """Transfer the exact in-process preparation and one capacity charge."""
        entry = self.entry(instance)
        if not entry.lock.locked():
            raise RuntimeError("Preparation transfer requires its Home lock")
        if not isinstance(claim, RetainedAttachment) or (claim.incarnation, claim.host_id, claim.actor, claim.resources) != (
            preparation.incarnation,
            preparation.host_id,
            instance.principal,
            (ResourceMount(preparation.home_id, preparation.generation, "home", True),),
        ):
            raise ValueError("Durable claim does not match its exact preparation")
        transferred = False

        def publish():
            nonlocal transferred
            if entry.preparation is not preparation:
                return
            if entry.attachment_id not in (None, claim.id):
                raise RuntimeError("Previous resident attachment is not contained")
            self._retain_locked(claim)
            entry.attachment_id, entry.last_release = claim.id, self.clock()
            entry.preparation = None
            self._associated[entry.home_id] = claim.id
            self.slots.add(entry.home_id)
            self._forget_attempt(instance.id, attempt_id)
            transferred = True

        self.provider.external_changed(publish)
        return transferred

    def _require_restored(self, instance):
        entry = self.homes.get(instance.home_id)
        if entry is not None and entry.reconciling:
            raise ResidentRestarting(instance.name)
        if self._restoration_started and not self.restoration_complete:
            raise ResidentRestarting(instance.name)
        touching = [claim.id for claim in self.retained.values() if any(resource.space_id == instance.home_id for resource in claim.resources)]
        if touching and (len(touching) != 1 or self._associated.get(instance.home_id) != touching[0] or self.retained[touching[0]].phase != "active"):
            raise ResidentStartingElsewhere(instance.name)

    def associate(self, instance, claim, *, generation, attempt_id=None, preserve_idle=False):
        self._owning_loop()
        entry = self.entry(instance)
        if not entry.lock.locked():
            raise RuntimeError("Resident association requires its Home lock")
        expected = (ResourceMount(instance.home_id, generation, "home", True),)
        if (
            not self.restoration_complete
            or self.retained.get(claim.id) is not claim
            or claim.actor != instance.principal
            or claim.host_id != self.attachments.provider.host_id
            or claim.resources != expected
            or claim.phase != "active"
            or claim.container_id is None
            or entry.preparation is not None
            or entry.attachment_id not in (None, claim.id)
        ):
            raise ValueError("Retained claim cannot become this resident's usable identity")
        if sum(any(resource.space_id == instance.home_id for resource in retained.resources) for retained in self.retained.values()) != 1:
            raise ValueError("Resident Home has ambiguous retained attachments")

        def associate():
            if not preserve_idle or entry.attachment_id != claim.id:
                entry.last_release = self.clock()
            entry.attachment_id = claim.id
            self._associated[instance.home_id] = claim.id
            self.slots.add(instance.home_id)
            self._touch_retained(claim.id, claim)
            self._forget_attempt(instance.id, attempt_id)

        self.provider.external_changed(associate)

    def _owning_loop(self) -> None:
        if asyncio.get_running_loop() is not self.loop:
            raise RuntimeError("Resident decisions require their owning loop")

    def entry(self, instance: InstanceIdentity) -> ResidentEntry:
        self._owning_loop()
        if instance.home_id is None:
            raise ValueError("Resident has no Home")
        entry = self.homes.get(instance.home_id)
        if entry is None:
            entry = self.homes[instance.home_id] = ResidentEntry(instance.id, instance.home_id, last_release=self.clock())
        elif entry.instance_id != instance.id:
            raise RuntimeError("Resident Home changed owner")
        return entry

    def in_flight(self, instance_id: str) -> tuple[str, ...]:
        self._owning_loop()
        return tuple(run_id for run_id, record in self.run_manager.task_runs("agent_instance_id").items() if record["value"] == instance_id and run_id not in self.ended)

    def attempts_in_flight(self) -> list[dict]:
        self._owning_loop()
        expired = [reservation for reservation in self.reservations.values() if reservation.attempt_id is None and not self.launch_owned(reservation) and reservation.expires_at <= self.clock()]
        for reservation in expired:
            self.cancel(reservation)
        result = []
        for run_id, record in self.run_manager.task_runs("agent_work_attempt_id").items():
            if run_id in self.ended:
                continue
            metadata = record["metadata"]
            result.append(
                {"attempt_id": record["value"], "run_id": run_id, "instance_id": metadata.get("agent_instance_id"), "work_id": metadata.get("agent_work_id"), "requester_id": metadata.get("requester_id"), "started_at": record["created_at"]}
            )
        attempts = {item["attempt_id"] for item in result}
        result.extend(
            {"attempt_id": reservation.attempt_id, "run_id": None, "instance_id": reservation.instance_id, "work_id": None, "requester_id": None, "started_at": None}
            for reservation in self.reservations.values()
            if reservation.attempt_id is None or reservation.attempt_id not in attempts
        )
        return result

    def work_max(self) -> int:
        return max(1, self.replicas - 1)

    def require_eligible(self, instance: InstanceIdentity) -> None:
        """Lifecycle checks shared by every reply, independent of capacity."""
        self._require_restored(instance)
        entry = self.entry(instance)
        if self._closing or (entry.recycle_due_since is not None and self.clock() - entry.recycle_due_since >= RECYCLE_GRACE_SECONDS.get(entry.recycle_reason, 0)):
            raise ResidentRestarting(instance.name)

    def require_room(self, instance: InstanceIdentity, *, work: bool, run_id: str | None = None) -> None:
        """Check demand including launch promises. A preliminary check reserves nothing."""
        self.require_eligible(instance)
        entry = self.entry(instance)
        attempts = self.attempts_in_flight()
        promised = sum(reservation.home_id == entry.home_id for reservation in self.reservations.values())
        if run_id not in entry.users and len(entry.users) + promised >= self.max_runs_per_synth_sandbox:
            raise ResidentRunLimit(instance.name)
        if work and len(attempts) >= self.work_max():
            raise ResidentWorkLimit(instance.name)

    def claim_use(self, instance: InstanceIdentity, run_id: str, *, attempt_id: str | None = None) -> None:
        """Check and charge on the owning loop without yielding during handover."""
        entry = self.entry(instance)
        promise = self.reservation_for(instance, attempt_id) if attempt_id is not None else None
        if promise is None:
            self.require_room(instance, work=False, run_id=run_id)
        else:
            self.require_eligible(instance)
            del self.reservations[promise.id]
        entry.users.add(run_id)
        if entry.start_endings is not None and run_id in entry.start_watchers and run_id not in entry.start_endings:
            entry._notify_start(run_id, self.max_runs_per_synth_sandbox)

    @asynccontextmanager
    async def _retry_lock(self, entry, instance, deadline):
        """After a wake-up the Home can be busy again. Only wait out the remaining budget."""
        pending = self.loop.create_task(entry.lock.acquire())
        try:
            await wait_unless_stopped(pending, max(0, deadline - time.monotonic()))
            if acquisition_stopped():
                raise asyncio.CancelledError
            if not pending.done():
                raise ResidentRunLimit(instance.name)
            pending.result()
            yield
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            elif not pending.cancelled() and pending.exception() is None:
                entry.lock.release()

    async def wait_for_use(self, instance, run_id, *, attempt_id, deadline, validate):
        """Register the waiter before dropping the Home lock to avoid a lost wakeup."""
        entry = self.entry(instance)
        retry = False

        def check_wait():
            if acquisition_stopped():
                raise asyncio.CancelledError
            if retry and time.monotonic() >= deadline:
                raise ResidentRunLimit(instance.name)

        while True:
            async with self._retry_lock(entry, instance, deadline) if retry else entry.lock:
                check_wait()
                await validate()
                check_wait()
                try:
                    self.claim_use(instance, run_id, attempt_id=attempt_id)
                    return
                except ResidentRunLimit:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise
                    waiter = self.loop.create_future()
                    entry.waiters.add(waiter)
            try:
                await wait_unless_stopped(waiter, remaining)
            finally:
                entry.waiters.discard(waiter)
            retry = True
            check_wait()

    def release_use(self, home_id: str, run_id: str) -> None:
        self._owning_loop()
        entry = self.homes.get(home_id)
        if entry is not None and run_id in entry.users:
            entry.users.remove(run_id)
            self._drop_slot(home_id)

    async def admit(self, instance: InstanceIdentity, *, work: bool, run_id: str | None = None) -> WorkReservation | None:
        self.require_room(instance, work=work, run_id=run_id)
        if not work:
            return None
        entry = self.entry(instance)
        reservation = WorkReservation(uuid4().hex, instance.id, entry.home_id, self.clock() + self.provider.sandbox_ready_timeout())
        self.reservations[reservation.id] = reservation
        try:
            await self.take_slot(instance, wait=False, reservation=reservation)
            if self.reservations.get(reservation.id) is not reservation or reservation.expires_at <= self.clock():
                raise ResidentBusy(instance.name)
        except BaseException:
            self.cancel(reservation)
            self._drop_slot(entry.home_id)
            raise
        return reservation

    def bind(self, reservation: WorkReservation, attempt_id: str, *, owner=None) -> None:
        self._owning_loop()
        if self.reservations.get(reservation.id) is not reservation:
            raise RuntimeError("Work reservation is no longer current")
        if reservation.attempt_id is None and not self.launch_owned(reservation) and reservation.expires_at <= self.clock():
            self.cancel(reservation)
            raise RuntimeError("Work reservation expired")
        if reservation.attempt_id is not None and reservation.attempt_id != attempt_id:
            raise RuntimeError("Work reservation already binds another attempt")
        reservation.attempt_id = attempt_id
        self.retain_launch(reservation, owner or asyncio.current_task())

    def retain_launch(self, reservation, owner):
        self._owning_loop()
        if self.reservations.get(reservation.id) is not reservation or not isinstance(owner, asyncio.Task) or owner.done():
            raise StorageRuntimeUnavailable("Work launch lost its exact live promise")
        reservation.owners.add(owner)

    def release_launch(self, reservation, owner):
        self._owning_loop()
        reservation.owners.discard(owner)

    def launch_owned(self, reservation):
        self._owning_loop()
        return any(not task.done() for task in reservation.owners)

    def reservation_for(self, instance: InstanceIdentity, attempt_id: str) -> WorkReservation | None:
        """Recover only this exact attempt's retained launch promise."""
        self._owning_loop()
        matches = [reservation for reservation in self.reservations.values() if (reservation.instance_id, reservation.home_id, reservation.attempt_id) == (instance.id, instance.home_id, attempt_id)]
        if len(matches) > 1:
            raise StorageRuntimeUnavailable("Ambiguous retained Work admission")
        return matches[0] if matches else None

    def cancel(self, reservation: WorkReservation | None) -> None:
        self._owning_loop()
        if reservation is not None and self.reservations.get(reservation.id) is reservation:
            del self.reservations[reservation.id]
            self._drop_slot(reservation.home_id)

    async def take_slot(self, instance: InstanceIdentity, *, wait: bool, reservation: WorkReservation | None = None, deadline: float | None = None) -> None:
        entry = self.entry(instance)

        def check_current():
            self.require_eligible(instance)
            if reservation is not None and (self.reservations.get(reservation.id) is not reservation or reservation.expires_at <= self.clock()):
                raise ResidentBusy(instance.name)

        def reserved():
            check_current()
            return entry.home_id in self.slots

        def reserve():
            check_current()
            self.slots.add(entry.home_id)

        check_current()
        try:
            options = {} if deadline is None else {"deadline": deadline}
            await self.provider.admit_external_async(entry.home_id, reserve, wait=wait, is_reserved=reserved, **options)
            check_current()
        except (ResidentRestarting, ResidentBusy):
            self._drop_slot(entry.home_id)
            raise
        except SandboxCapacityExceededError as exc:
            raise ResidentBusy(instance.name) from exc

    def claimed(self, instance: InstanceIdentity, attachment_id: str, *, attempt_id: str | None = None) -> None:
        entry = self.entry(instance)
        if entry.attachment_id is not None and entry.attachment_id != attachment_id:
            raise RuntimeError("Previous resident attachment is not contained")
        entry.attachment_id, entry.last_release = attachment_id, self.clock()
        self._forget_attempt(instance.id, attempt_id)
        self.provider.external_changed(lambda: self.slots.add(entry.home_id))
        if self._restore is not None:
            # A legacy caller supplied no detached immutable facts. Its Home
            # charge remains, but the concurrent snapshot cannot claim readiness.
            self.provider.external_changed(lambda: setattr(self._restore, "uncorrelated_creation", True))

    def preparing(self, instance: InstanceIdentity, *, incarnation: str, generation: int, host_id: str) -> PreparationClaim:
        entry = self.entry(instance)
        if not entry.lock.locked() or entry.preparation is not None or entry.attachment_id is not None:
            raise RuntimeError("Preparation requires an empty Home under its lock")
        claim = entry.preparation = PreparationClaim(incarnation, entry.home_id, generation, host_id)
        return claim

    def preparation_claimed(self, instance: InstanceIdentity, claim: PreparationClaim, attachment_id: str, *, attempt_id: str | None = None) -> bool:
        entry = self.entry(instance)
        if not entry.lock.locked():
            raise RuntimeError("Preparation transition requires the Home lock")
        if entry.preparation is not claim:
            return False
        self.claimed(instance, attachment_id, attempt_id=attempt_id)
        entry.preparation = None
        return True

    def preparation_absent(self, home_id: str, claim: PreparationClaim) -> bool:
        """Host-only transition after pre-invocation failure or qualified absence.

        Caller retains the Home lock and proves any invoked worker drained.
        This method performs no inspection and cannot establish that proof.
        """
        self._owning_loop()
        entry = self.homes[home_id]
        if not entry.lock.locked():
            raise RuntimeError("Preparation transition requires the Home lock")
        if entry.preparation is not claim:
            return False
        entry.preparation = None
        self._drop_slot(home_id)
        return True

    def _forget_attempt(self, instance_id: str, attempt_id: str | None) -> None:
        if attempt_id is not None:
            for reservation in list(self.reservations.values()):
                if reservation.instance_id == instance_id and reservation.attempt_id == attempt_id:
                    del self.reservations[reservation.id]

    def _has_reservation(self, home_id: str) -> bool:
        return any(reservation.home_id == home_id for reservation in self.reservations.values())

    def _drop_slot(self, home_id: str) -> None:
        self._owning_loop()
        entry = self.homes.get(home_id)
        can_drop = entry is not None and entry.attachment_id is None and entry.preparation is None and not entry.users and not self._has_reservation(home_id)
        if entry is not None:
            entry.wake_waiters()
        # Becoming idle is also a capacity event: a waiter can now evict the
        # retained attachment even though its slot has not yet been released.
        self.provider.external_changed(lambda: self.slots.discard(home_id) if can_drop else None)

    async def request_recycle(self, instance_id: str, home_id: str, attachment_id: str, reason: str, *, exclude_run_id: str | None = None, defer=False) -> bool:
        self._owning_loop()
        entry = self.homes.get(home_id)
        if entry is None or entry.instance_id != instance_id or entry.attachment_id != attachment_id:
            return False
        async with entry.lock:
            if entry.attachment_id != attachment_id:
                return False
            others = entry.users - {exclude_run_id}
            if entry.recycle_due_since is None or RECYCLE_GRACE_SECONDS.get(reason, 0) < RECYCLE_GRACE_SECONDS.get(entry.recycle_reason, 0):
                entry.recycle_due_since, entry.recycle_reason = self.clock(), reason
                entry.wake_waiters()
            if not defer and not others and not self._has_reservation(home_id) and entry.preparation is None:
                return await self.attachments.contain_host(attachment_id, entry.recycle_reason)
            return False

    async def _recycle_if_idle(self, entry: ResidentEntry) -> None:
        if entry.recycle_due_since is not None and entry.attachment_id is not None:
            await self.request_recycle(entry.instance_id, entry.home_id, entry.attachment_id, entry.recycle_reason or "idle")

    async def _contain_if_gone(self, entry: ResidentEntry, attachment_id: str) -> bool:
        if entry.attachment_id != attachment_id or not await self.attachments.container_gone(attachment_id):
            return False
        async with entry.lock:
            if entry.attachment_id == attachment_id and await self.attachments.container_gone(attachment_id):
                return await self.attachments.contain_host(attachment_id, "container-absent")
        return False

    async def run_ended(self, instance_id: str, home_id: str, run_id: str, attachment_id: str | None, recycle: bool, *, attempt_id: str | None = None) -> None:
        self._owning_loop()
        try:
            await await_drained(self._run_ended(instance_id, home_id, run_id, attachment_id, recycle, attempt_id=attempt_id))
        except asyncio.CancelledError:
            logger.warning("Resident completion drained despite cancellation")
        except Exception:
            logger.exception("Resident completion bookkeeping failed")

    async def _run_ended(self, instance_id: str, home_id: str, run_id: str, attachment_id: str | None, recycle: bool, *, attempt_id: str | None) -> None:
        entry = None
        try:
            self.ended.add(run_id)
            self.ended.intersection_update(self.run_manager.task_runs("agent_instance_id"))
            self._forget_attempt(instance_id, attempt_id)
            entry = self.homes.get(home_id)
            if entry is not None and entry.instance_id == instance_id:
                entry.users.discard(run_id)
                if attachment_id is not None and entry.attachment_id == attachment_id:
                    entry.last_release = self.clock()
                if recycle and attachment_id is not None and not await self._contain_if_gone(entry, attachment_id):
                    await self.request_recycle(instance_id, home_id, attachment_id, "outcome-uncertain")
            if recycle:
                await self.settle(instance_id=instance_id, reason="start-failed", attachment_id=attachment_id, live_run_ids=frozenset(self.in_flight(instance_id)))
        finally:
            try:
                if entry is not None and entry.attachment_id == attachment_id:
                    await self._recycle_if_idle(entry)
            finally:
                self._drop_slot(home_id)

    @contextmanager
    def watch_contained(self):
        """Collect the attachments proved gone meanwhile; an older snapshot must not retain them again."""
        self._owning_loop()
        token, gone = object(), set()
        self._contained_watches[token] = gone
        try:
            yield gone
        finally:
            del self._contained_watches[token]

    async def contained(self, attachment_id: str, space_ids: Sequence[str], reason: str) -> None:
        self._owning_loop()

        def clear_exact():
            for gone in self._contained_watches.values():
                gone.add(attachment_id)
            self.retained.pop(attachment_id, None)
            self._touch_retained(attachment_id, None)
            for home_id, identifier in list(self._associated.items()):
                if identifier == attachment_id:
                    del self._associated[home_id]

        self.provider.external_changed(clear_exact)
        # Caller may already hold the Home lock. Never acquire it here.
        for home_id in space_ids:
            entry = self.homes.get(home_id)
            if entry is not None and entry.attachment_id == attachment_id:
                entry.attachment_id, entry.recycle_due_since, entry.recycle_reason = None, None, None
                self._drop_slot(home_id)
        for home_id in space_ids:
            owner = await self.owner_of(home_id)
            if owner is not None:
                logger.info("agents: attachment %s of %s contained (%s)", attachment_id, owner.id, reason)
                await self.settle(instance_id=owner.id, reason=reason, attachment_id=attachment_id, live_run_ids=frozenset(self.in_flight(owner.id)))

    def external_slots(self) -> int:
        """Memory-only read called by the provider under its metadata lock."""
        if self._restoration_started and not self.restoration_complete:
            raise StorageRuntimeUnavailable("Resident accounting restoration is incomplete")
        return len(self.retained) + sum(self._associated.get(home_id) not in self.retained for home_id in self.slots)

    def external_native_claims(self):
        """Pure exact SQL correlations; unknown-CID preparations cannot deduplicate."""
        if self._restoration_started and not self.restoration_complete:
            raise StorageRuntimeUnavailable("Resident accounting restoration is incomplete")
        return frozenset(
            (claim.id, claim.container_id, claim.host_id, claim.incarnation, tuple(sorted((resource.space_id, resource.generation, resource.alias, resource.writable) for resource in claim.resources)))
            for claim in self.retained.values()
            if claim.container_id is not None
        )

    def _evictable(self, entry: ResidentEntry) -> bool:
        return entry.attachment_id is not None and entry.preparation is None and entry.recycle_due_since is None and not entry.users and not self._has_reservation(entry.home_id)

    async def _evict_idle(self) -> bool:
        from deerflow.community.aio_sandbox.native_removal_wait import current_capacity_wait

        self._owning_loop()
        task = asyncio.current_task()
        self._evictions.add(task)
        try:
            if self._closing:
                return False
            entries = [entry for entry in self.homes.values() if self._evictable(entry)]
            if not entries:
                return False
            entry = min(entries, key=lambda candidate: candidate.last_release)
            attachment_id = entry.attachment_id
            budget = current_capacity_wait()
            if budget is None:
                await entry.lock.acquire()
            else:
                # Stop can originate on another loop. Bound only the lock wait,
                # never cancel containment once it has started.
                while not budget.stopped():
                    remaining = budget.until - time.monotonic()
                    if remaining <= 0 and not budget.immediate:
                        return False
                    try:
                        async with asyncio.timeout(max(0, min(remaining, 0.05))):
                            await entry.lock.acquire()
                        break
                    except TimeoutError:
                        if budget.immediate:
                            return False
                else:
                    return False
            try:
                if budget is not None and (budget.stopped() or (not budget.immediate and time.monotonic() >= budget.until)):
                    return False
                if self._closing or entry.attachment_id != attachment_id or not self._evictable(entry):
                    return False
                return await self.attachments.contain_host(attachment_id, "idle")
            finally:
                entry.lock.release()
        finally:
            self._evictions.discard(task)

    def evict_external(self) -> bool:
        """Schedule every decision on the owning loop; timeout grants no credit."""
        if threading.get_ident() == self._thread_id or self.loop.is_closed():
            return False
        coroutine = self._evict_idle()
        try:
            future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)
        except RuntimeError:
            coroutine.close()
            return False
        try:
            return future.result(timeout=self.eviction_timeout)
        except TimeoutError:
            # Keep the owning task alive and registered until physical drainage.
            return False
        except Exception:
            logger.exception("Resident eviction failed")
            return False

    async def reap(self) -> None:
        self._owning_loop()
        for entry in list(self.homes.values()):
            attachment_id = entry.attachment_id
            if attachment_id in self.attachments.closing:
                # A retirement under way holds the reservation: a second containment would only fail.
                continue
            if attachment_id is not None:
                reason = self.attachments.uncontained.get(attachment_id)
                if reason is not None:
                    async with entry.lock:
                        if entry.attachment_id == attachment_id:
                            await self.attachments.contain_host(attachment_id, reason)
                if entry.attachment_id == attachment_id:
                    await self._contain_if_gone(entry, attachment_id)
                if entry.attachment_id == attachment_id and await self.attachments.fence_reason(attachment_id) is not None:
                    async with entry.lock:
                        if entry.attachment_id == attachment_id:
                            await self.attachments.contain_host(attachment_id, "idle")
            await self._recycle_if_idle(entry)
            if self.idle_timeout > 0 and self.clock() - entry.last_release >= self.idle_timeout and self._evictable(entry):
                async with entry.lock:
                    if self.clock() - entry.last_release >= self.idle_timeout and self._evictable(entry):
                        await self.attachments.contain_host(entry.attachment_id, "idle")
        self.attempts_in_flight()

    async def close(self) -> None:
        """Close new eviction admission and drain all owned physical effects."""
        self._owning_loop()
        self._closing = True
        for entry in self.homes.values():
            entry.wake_waiters()
        if self._evictions:
            await await_drained(asyncio.gather(*self._evictions, return_exceptions=True))

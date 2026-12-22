"""Confirm search failures off the tool path on the Gateway loop."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.gateway.provider_keys import company
from deerflow.community.search_runtime import SearchResult
from deerflow.config.key_states import capped, first_wait, next_wait, try_again_in_force
from deerflow.persistence.company_models import SearchHealth

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Target:
    source: str
    generation: str = field(repr=False)
    check: Callable[[], Awaitable[SearchResult]] = field(repr=False, compare=False)
    previous: str | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class State:
    kind: str
    since: datetime
    checked: datetime
    wait: int

    @property
    def due(self):
        return self.checked + timedelta(minutes=self.wait)


def _kind(target: Target, result: SearchResult):
    if result.kind in ("ok", "busy"):
        return None
    if target.source == "builtin":
        return "not_answering"
    if result.sign:
        return {"limit_reached": "at_limit", "key_refused": "refused"}.get(result.sign)
    # An unsigned HTTP error cannot establish an account restriction.
    if result.kind in ("limit", "refused") or isinstance(result.status, int) and result.status < 500:
        return None
    return "not_answering"


class Health:
    def __init__(self, sessions, config, *, clock=lambda: datetime.now(UTC)):
        self.sessions = sessions
        self.waits = try_again_in_force(config)
        self.clock = clock
        self._lock = asyncio.Lock()
        self._active: set[Target] = set()
        self._states: dict[Target, State] = {}
        self._running: dict[Target, asyncio.Task] = {}

    async def load(self, targets: Iterable[Target]):
        """Reconcile the full inventory, including unselected keys."""
        inventory = {target.source: target for target in targets}
        async with self._lock:
            current = {}
            async with self.sessions.begin() as db:
                await company._lock(db)
                for row in await db.scalars(select(SearchHealth)):
                    target = inventory.get(row.source)
                    if target is None or row.generation not in (target.generation, target.previous):
                        await db.delete(row)
                        continue
                    row.generation = target.generation
                    current[target] = State(row.kind, row.since.replace(tzinfo=UTC), row.checked.replace(tzinfo=UTC), capped(row.kind, row.wait, self.waits))
            self._active = set(inventory.values())
            self._states = current

    def get(self, target):
        return self._states.get(target)

    async def observe(self, target, result):
        if target not in self._active or self.get(target):
            return
        kind = _kind(target, result)
        if kind:
            self._start(target, kind, manual=False)

    def due(self, target):
        state = self.get(target)
        if state and self.clock() >= state.due:
            self._start(target, state.kind, manual=False)

    def _start(self, target, kind, *, manual):
        task = self._running.get(target)
        if task is None:
            task = asyncio.create_task(self._probe(target, kind, manual))
            self._running[target] = task
            task.add_done_callback(lambda _: self._running.pop(target, None))
        return task

    async def manual(self, target):
        if target not in self._active:
            raise company.Conflict("changed")
        await company.reserve_check(self.sessions, self.clock().timestamp())
        if target not in self._active:
            raise company.Conflict("changed")
        return await asyncio.shield(self._start(target, None, manual=True))

    async def drain(self):
        if self._running:
            await asyncio.gather(*list(self._running.values()))

    async def _probe(self, target, expected, manual):
        try:
            # The adapter owns the deadline and distinguishes capacity from failure.
            result = await target.check()
        except Exception:
            logger.warning("Search check could not run")
            return None
        if result.kind == "busy":
            return None
        kind = _kind(target, result)
        async with self._lock:
            if target not in self._active:
                return None
            before = self.get(target)
            if result.kind == "ok":
                after = None
            elif not before:
                if manual or not kind or kind != expected:
                    return result
                now = self.clock()
                after = State(kind, now, now, first_wait(kind, self.waits))
            elif manual:
                return result
            else:
                now = self.clock()
                if kind and kind != before.kind:
                    after = State(kind, now, now, first_wait(kind, self.waits))
                else:
                    after = State(before.kind, before.since, now, next_wait(before.kind, before.wait, self.waits))
            try:
                await self._save(target, after)
            except Exception:
                logger.warning("Search check result could not be saved")
                return None
            if after:
                self._states[target] = after
            else:
                self._states.pop(target, None)
        return result

    async def _save(self, target, state):
        async with self.sessions.begin() as db:
            await company._lock(db)
            row = await db.get(SearchHealth, target.source)
            if state is None:
                if row is not None:
                    await db.delete(row)
                return
            if row is None:
                row = SearchHealth(source=target.source)
                db.add(row)
            row.generation = target.generation
            row.kind = state.kind
            row.since = state.since
            row.checked = state.checked
            row.wait = state.wait

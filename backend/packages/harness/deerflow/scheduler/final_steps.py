"""Opt-in scheduled launches linked to the existing controlled action store.

Scheduler writers lock the task and read the committed action without taking
a history lock. The caller takes the history writer first, then the task.
Neither lock spans an external operation.
"""

import json
import time
from base64 import urlsafe_b64encode
from contextlib import contextmanager
from dataclasses import dataclass, replace
from uuid import uuid4

import sqlalchemy as sa
from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import Session

from deerflow.mcp.action_review import _DONE, _UNCERTAIN, Reviews, _age, _close, _compact, _hide, _release, _require, _settle
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.scheduled_task_runs.finalization import finalize_occurrence, stopped_run_error, utc
from deerflow.persistence.scheduled_task_runs.model import ScheduledTaskRunRow as Run
from deerflow.persistence.scheduled_task_runs.projection import pause_unschedulable
from deerflow.persistence.scheduled_tasks.model import ScheduledTaskRow as Task
from deerflow.scheduler.host_notes import RUN_ERROR_INTERRUPTED
from deerflow.scheduler.schedules import stored_next_run_at

_tables = sa.MetaData()
_tasks = sa.Table(
    "controlled_schedules",
    _tables,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("epoch", sa.String(32), nullable=False),
    sa.Column("generation", sa.String(32), nullable=False),
    sa.Column("last", sa.String(64)),
    sa.Column("prior", sa.Text),
    sa.Column("seal", sa.String(64), nullable=False),
)
_steps = sa.Table(
    "controlled_occurrences",
    _tables,
    sa.Column("id", sa.String(64), primary_key=True),
    sa.Column("task", sa.String(64), index=True, nullable=False),
    sa.Column("data", sa.JSON, nullable=False),
    sa.Column("seal", sa.String(64), nullable=False),
)
_skips = sa.Table("controlled_skips", _tables, sa.Column("task", sa.String(64), primary_key=True), sa.Column("due", sa.DateTime(timezone=True), primary_key=True), sa.Column("occurrence", sa.String(64), nullable=False))
_FIELDS = ("prompt", "standing_notes", "stop_condition", "goal_objective", "done_when_changed_at", "schedule_spec", "schedule_type", "timezone", "context_mode", "user_id", "thread_id", "assistant_id")


@dataclass(frozen=True, repr=False)
class Origin:
    task: str
    occurrence: str
    run: str
    actor: str
    work: str
    producer: str | None = None


def _live_worker(db, row):
    # Evaluate the database clock after acquiring the producer lock.
    _require(row.producer_state == "open" and row.producer_epoch and row.cancel_action is None)
    lease = sa.literal(row.lease_expires_at)
    live = lease > sa.func.clock_timestamp() if db.dialect.name == "postgresql" else sa.func.julianday(lease) > sa.func.julianday("now")
    return db.scalar(sa.select(live))


def _locked_producer(db, origin):
    fields = (RunRow.producer_state, RunRow.producer_epoch, RunRow.status, RunRow.stop_reason, RunRow.cancel_action, RunRow.lease_expires_at)
    return db.execute(sa.select(*fields).where(RunRow.run_id == origin.run).with_for_update()).one_or_none()


def _terminal_withdrawal(db, origin, row):
    """Only a settled outcome can permanently end a linked decision."""
    if row is None or row.status in ("pending", "running"):
        return None
    if row.cancel_action is not None:
        return "cancelled"
    if row.producer_state == "revoked":
        if row.status == "error" and row.stop_reason == "scheduled_task_orphan_recovered" and row.producer_epoch:
            return None
        return "withdrawn"
    if row.status == "success" and row.stop_reason:
        # The occurrence holds the launch's goal even if the task was edited.
        has_goal = db.execute(sa.select(Run.goal_objective.is_not(None)).where(Run.id == origin.occurrence)).scalar_one()
        if stopped_run_error(row.status, row.stop_reason, has_goal=has_goal) is not None:
            return "withdrawn"
    return None if row.status in ("interrupted", "success") else "withdrawn"


def _producer(db, origin, *, continuation=False):
    # Some controlled launchers have no durable producer. When there is one,
    # serialize the last check with its independent takeover transaction.
    row = _locked_producer(db, origin)
    if row is None:
        return None
    if row.status == "running":
        if not _live_worker(db, row):
            # Once the owner has confirmed drain, the linked decision can
            # still continue without the execution lease.
            _require(continuation and db.scalar(sa.select(Run.status).where(Run.id == origin.occurrence)) in ("interrupted", "success", "unmet"))
    else:
        _require(continuation and row.status != "pending" and _terminal_withdrawal(db, origin, row) is None)
    return row.producer_epoch


def _prior(store, task):
    return Fernet(urlsafe_b64encode(bytes.fromhex(store.seal(["launch-projection", task]))))


def _save(db, store, row, *, new=False):
    values = dict(row)
    values["seal"] = store.seal(["schedule", row])
    db.execute((_tasks.insert() if new else _tasks.update().where(_tasks.c.id == row["id"])).values(**values))


def _registered(db, store, task):
    row = dict(db.execute(sa.select(_tasks).where(_tasks.c.id == task)).mappings().one())
    _require(row.pop("seal") == store.seal(["schedule", row]))
    return row


def _step(db, store, task, occurrence):
    row = db.execute(sa.select(_steps).where(_steps.c.id == occurrence, _steps.c.task == task)).one_or_none()
    _require(row and row.seal == store.seal([task, occurrence, row.data]))
    return row.data


def _record(db, store, task, occurrence, data, *, new=False):
    query = (_steps.insert() if new else _steps.update().where(_steps.c.id == occurrence)).values(id=occurrence, task=task, data=data, seal=store.seal([task, occurrence, data]))
    _require(db.execute(query.returning(_steps.c.id)).scalar_one() == occurrence)


def _register(db, store, task):
    _save(db, store, dict(id=task, epoch=uuid4().hex, generation=uuid4().hex, last=None, prior=None), new=True)


def _changed(task):
    attrs = sa.inspect(task).attrs
    if any(attrs[k].history.has_changes() for k in _FIELDS):
        return True
    for k in ("max_runs", "end_at"):
        h = attrs[k].history
        if h.has_changes():
            if not h.deleted or not h.added or h.added[0] is None:
                return True
            old, new = h.deleted[0], h.added[0]
            if old is not None and (utc(new) > utc(old) if k == "end_at" else new > old):
                return True
    return False


class _Session(Session):
    """Used only by the controlled host."""


@sa.event.listens_for(_Session, "after_flush")
def _revisions(session, context):
    store = session.info["final_steps"].store
    for task in session.new:
        if isinstance(task, Task):
            # Retained occurrences would confer access through old threads
            # and collide with the new task's first sequence number.
            _require(not session.connection().scalar(sa.select(sa.exists().where(Run.task_id == task.id))))
            _register(session.connection(), store, task.id)
        elif isinstance(task, Run) and task.status == "queued":
            db = session.connection()
            parent = db.execute(sa.select(Task.last_run_id, Task.last_thread_id, Task.last_error).where(Task.id == task.task_id)).one_or_none()
            if parent:
                row = _registered(db, store, task.task_id)
                row["prior"] = _prior(store, task.task_id).encrypt(json.dumps([task.id, *parent]).encode()).decode()
                _save(db, store, row)
    for task in session.dirty:
        if isinstance(task, Task) and _changed(task):
            db = session.connection()
            row = _registered(db, store, task.id)
            row["generation"] = uuid4().hex
            if sa.inspect(task).attrs.user_id.history.has_changes():
                row.update(epoch=uuid4().hex, last=None, prior=None)
            _save(db, store, row)
    for task in session.deleted:
        if isinstance(task, Task):
            _remove(session.connection(), task.id)


def _remove(db, task):
    for table, field in ((_skips, _skips.c.task), (_steps, _steps.c.task), (_tasks, _tasks.c.id)):
        db.execute(table.delete().where(field == task))


class FinalSteps:
    def __init__(self, store):
        self.store = store

    @classmethod
    def provision(cls, store):
        with store.write():
            db = store.transaction()
            _tables.create_all(db, checkfirst=False)
            for task in db.scalars(sa.select(Task.id)):
                _register(db, store, task)

    def downgrade(self):
        """Offline only, after stopping all writers and draining launches."""
        from deerflow.persistence.scheduled_task_runs.retirement import holds_occurrence

        with self.store.write() as rows:
            db = self.store.transaction()
            _require(not any(a.get("scheduled") and (not a.get("schedule_closed") or a["state"] in _UNCERTAIN) for a in rows["actions"].values()))
            _require(not any((g.get("scheduled") or g.get("schedule_issue")) for g in rows.get("groups", {}).values()))
            _require(not db.scalar(sa.select(sa.exists().where(holds_occurrence(Run)))))
            for task, due in db.execute(sa.select(Task.id, Task.next_run_at)):
                state = _registered(db, self.store, task)
                if state["last"]:
                    data = _step(db, self.store, task, state["last"])
                    _require(data["end"] is not None and not (due and data["start"] <= utc(due).timestamp() < data["end"]))
            _tables.drop_all(db, checkfirst=False)

    def sessions(self, engine):
        return async_sessionmaker(engine, expire_on_commit=False, sync_session_class=_Session, info={"final_steps": self})

    def latest(self, task, host):
        """Rebuild the server-side origin before binding its controlled caller."""
        with self.store.write():
            db = self.store.transaction()
            parent = db.execute(sa.select(Task.__table__).where(Task.id == task).with_for_update()).one()
            row = _registered(db, self.store, task)
            actor = host.authorize().actor
            _require(row["last"] and actor == host.person() == parent.user_id)
            step = _step(db, self.store, task, row["last"])
            run = db.scalar(sa.select(Run.run_id).where(Run.id == row["last"], Run.task_id == task))
            origin = Origin(task, row["last"], run, actor, step["work"])
            self._check(db, parent, row, origin)
            return replace(origin, producer=_producer(db, origin, continuation=True))

    def origin(self, task, occurrence, run, actor):
        with self.store.write():
            db = self.store.transaction()
            parent = db.execute(sa.select(Task.__table__).where(Task.id == task).with_for_update()).one()
            row = _registered(db, self.store, task)
            work = self.store.seal(["scheduled", task, row["epoch"], occurrence, run, actor])
            origin = Origin(task, occurrence, run, actor, work)
            active = self._check(db, parent, row, origin)
            if row["last"] == occurrence or active.status != "running":
                _require(_step(db, self.store, task, occurrence)["work"] == work)
                return origin
            _require(row["prior"])
            _require(json.loads(_prior(self.store, task).decrypt(row["prior"].encode()))[0] == occurrence)
            return replace(origin, producer=_producer(db, origin))

    def _check(self, db, parent, row, origin):
        _require(parent.user_id == origin.actor and parent.status != "cancelled")
        _require(origin.work == self.store.seal(["scheduled", origin.task, row["epoch"], origin.occurrence, origin.run, origin.actor]))
        run = db.execute(sa.select(Run.__table__).where(Run.task_id == origin.task, Run.id == origin.occurrence).with_for_update()).one()
        _require(run.run_id == origin.run and run.launch_accounted and run.status in ("running", "interrupted", "success", "unmet"))
        return run

    def review(self, origin, host, adapter, **kwargs):
        return _Review(self, origin, host, adapter, **kwargs)

    def groups(self, origin, host, adapter, certify, **kwargs):
        from deerflow.scheduler.final_groups import ScheduledGroups

        return ScheduledGroups(self, origin, host, adapter, certify, **kwargs)

    def installed_groups(self, origin, host, adapter, certify):
        configured = Reviews.from_installation(self.store, host, adapter)
        return self.groups(origin, host, adapter, certify, wait_seconds=configured.wait)

    def installed_review(self, origin, host, adapter):
        configured = Reviews.from_installation(self.store, host, adapter)
        return self.review(origin, host, adapter, wait_seconds=configured.wait)

    def reasons(self, origin, host, reasons):
        _require(type(reasons) in (list, tuple))
        permission = getattr(host, "task_permission", None)
        if host.company or not permission or permission != self._permit(self.store.transaction(), origin.task, host, host.authorize()):
            if "approval" not in reasons:
                return [*reasons, "approval"]
        return reasons

    def _permit(self, db, task, host, auth):
        from deerflow.mcp.account_continuity import current
        from deerflow.persistence.service_connections.model import ServiceConnectionRow

        store, entry = host.account_context()
        row = db.execute(sa.select(ServiceConnectionRow.__table__).where(ServiceConnectionRow.id == auth.route.connection).with_for_update()).one()
        proof = current(store, entry, row)
        _require(proof and proof.sign_in == auth.credential_sign_in and proof.account == auth.route.account and row.owner_user_id == auth.actor and row.scope == "personal")
        schedule = _registered(db, self.store, task)
        return self.store.seal(["permission", task, schedule["epoch"], schedule["generation"], auth.actor, proof.connection, proof.period, auth.route.tool])

    def allowance(self, task, host):
        with self.store.write():
            db = self.store.transaction()
            parent = db.execute(sa.select(Task.__table__).where(Task.id == task).with_for_update()).one()
            auth = host.authorize()
            _require(host.person() == auth.actor == parent.user_id and not host.company and parent.context_mode != "agent_work" and host.may_grant(task, auth) is True)
            return self._permit(db, task, host, auth)

    def outcome(self, origin, host, *, detail=False):
        with self.store.write() as rows:
            db = self.store.transaction()
            parent = db.execute(sa.select(Task.__table__).where(Task.id == origin.task).with_for_update()).one()
            self._check(db, parent, _registered(db, self.store, origin.task), origin)
            auth = host.authorize()
            _require(host.person() == auth.actor == origin.actor and auth.work == origin.work)
            data = _step(db, self.store, origin.task, origin.occurrence)
            _require(data["work"] == origin.work)
            if "forget_after" in data:
                self._current(db, origin.task, time.time())
            elif "group" in data:
                if data["end"] is None:
                    from deerflow.scheduler.final_groups import reconcile

                    reconcile(db, self.store, rows, origin.task, origin.occurrence, data)
            elif data["end"] is None:
                self._expire(db, rows, rows["actions"][data["key"]])
            data = _step(db, self.store, origin.task, origin.occurrence)
            if detail:
                if "group" in data:
                    from deerflow.scheduler.final_groups import results

                    return data["outcome"], results(self.store, host, auth, data), data["end"]
                return data["outcome"], data.get("missing"), data["end"]
            return data["outcome"]

    def skips(self, origin, host, *, after=None, limit=100, detail=False):
        _require(type(limit) is int and 1 <= limit <= 100)
        with self.store.write():
            db = self.store.transaction()
            parent = db.execute(sa.select(Task.__table__).where(Task.id == origin.task).with_for_update()).one()
            self._check(db, parent, _registered(db, self.store, origin.task), origin)
            _require(_step(db, self.store, origin.task, origin.occurrence)["work"] == origin.work)
            auth = host.authorize()
            _require(host.person() == auth.actor == origin.actor and auth.work == origin.work)
            links = {origin.occurrence: "delivery"}
            for reason in ("waiting", "continuing"):
                links[self.store.seal(["skip", origin.occurrence, reason])] = reason
            query = sa.select(_skips.c.due, _skips.c.occurrence).where(_skips.c.task == origin.task, _skips.c.occurrence.in_(links))
            if after:
                query = query.where(_skips.c.due > utc(after))
            return [(utc(v), links[link]) if detail else utc(v) for v, link in db.execute(query.order_by(_skips.c.due).limit(limit))]

    async def drained(self, runs, origin, *, now):
        """Called by the launch owner only after physical execution has drained."""
        async with runs._sf() as session, session.begin():
            _require(session.info.get("final_steps") is self)
            if session.get_bind().dialect.name == "sqlite":
                await session.execute(sa.text("BEGIN IMMEDIATE"))
            task = await session.get(Task, origin.task, with_for_update=True)
            row = await session.get(Run, origin.occurrence, with_for_update=True)
            _require(row.status == "running" and row.run_id == origin.run and task.user_id == origin.actor)
            data = await session.run_sync(lambda s: _step(s.connection(), self.store, origin.task, origin.occurrence))
            _require(data["work"] == origin.work)
            durable = await session.get(RunRow, origin.run, with_for_update=True)
            if durable is not None:
                if durable.status not in ("pending", "running"):
                    # Use the same committed outcome as a subsequent poll.
                    await runs._finalize_recovered(session, task, row, durable, error=RUN_ERROR_INTERRUPTED, now=now)
                    return
                _require(durable.status == "running" and durable.producer_epoch == origin.producer and await session.run_sync(lambda s: _live_worker(s.connection(), durable)))
            else:
                _require(origin.producer is None)
            await finalize_occurrence(session, task, row, status="interrupted", error=None, finished_at=now, run_id=origin.run, observer=runs._finalization_observer, web_notice_observer=runs._web_notice_observer)

    async def before_delivery(self, session, task, occurrence, *, status="interrupted", stop_reason=None):
        """Take the pre-launch projection once, only for a linked launch."""

        if status == "failed" and stop_reason == "scheduled_task_orphan_recovered":
            # A crash after the takeover commit leaves the durable run in
            # error. Only confirmed producer revocation is neutral here.
            revoked = await session.scalar(sa.select(RunRow.producer_state).where(RunRow.run_id == occurrence.run_id, RunRow.status == "error", RunRow.stop_reason == stop_reason))
            if revoked != "revoked":
                return None
        elif status not in ("interrupted", "success") or stop_reason is not None:
            return None

        def take(s):
            db = s.connection()
            state = _registered(db, self.store, task.id)
            if state["last"] != occurrence.id:
                return None
            _step(db, self.store, task.id, occurrence.id)
            previous = json.loads(_prior(self.store, task.id).decrypt(state["prior"].encode()))
            _require(previous[0] == occurrence.id)
            state["prior"] = None
            _save(db, self.store, state)
            return previous[1:]

        return await session.run_sync(take)

    def retire(self, origin, host, adapter):
        """Reconcile a withdrawn server association under the handoff locks."""
        with self.store.write() as rows:
            db = self.store.transaction()
            task = db.execute(sa.select(Task.__table__).where(Task.id == origin.task).with_for_update()).one_or_none()
            for group in rows.get("groups", {}).values():
                if group.get("scheduled") == origin.work:
                    from deerflow.scheduler.final_groups import retire

                    _require(group["schedule_ref"] == [origin.task, origin.occurrence] and group["actor"] == origin.actor)
                    if task:
                        _require(host.person() == origin.actor)
                    return retire(self, db, rows, origin, host, adapter, task, _registered(db, self.store, origin.task) if task else None, group)
            candidates = [a for a in rows["actions"].values() if a.get("scheduled") == origin.work]
            if not candidates:
                return False
            [a] = candidates
            data = None
            reason = "withdrawn"
            state = _registered(db, self.store, origin.task) if task else None
            if state:
                _require(host.person() == origin.actor)
            if state and state["epoch"] == a["schedule_epoch"]:
                data = _step(db, self.store, origin.task, origin.occurrence)
                _require(data["work"] == origin.work and data["key"] == a["key"])
                if data["end"] is not None:
                    return False
                try:
                    self._check(db, task, state, origin)
                    self.review(origin, host, adapter)._access(a)
                except ValueError:
                    pass
                else:
                    reason = _terminal_withdrawal(db, origin, _locked_producer(db, origin))
                    if reason is None:
                        return False
            _age(rows, a)
            if a["state"] == "active":
                if a["lease"]["out"]:
                    a["state"] = "unknown"
                    _settle(rows, a, "unknown")
                else:
                    _release(rows, a)
            if a["state"] in _UNCERTAIN:
                _hide(a)
            elif a["state"] not in _DONE:
                _close(rows, a, "cancelled")
            a["schedule_closed"] = True
            if data:
                data.update(end=a.get("schedule_expired", time.time()), outcome=reason if a["state"] == "cancelled" else a["state"], missing=a.get("missing"))
                _record(db, self.store, origin.task, origin.occurrence, data)
            return True

    def _expire(self, db, rows, a):
        _age(rows, a)
        if a["state"] not in _DONE | _UNCERTAIN:
            return
        task, occurrence = a["schedule_ref"]
        if not db.scalar(sa.select(Task.id).where(Task.id == task).with_for_update()) or _registered(db, self.store, task)["epoch"] != a["schedule_epoch"]:
            a["schedule_closed"] = True
            return
        data = _step(db, self.store, task, occurrence)
        _require(data["work"] == a["scheduled"] and data["key"] == a["key"])
        if data["end"] is None:
            data.update(end=a["schedule_expired"], outcome=a["state"], missing=a.get("missing"))
            _record(db, self.store, task, occurrence, data)
        a["schedule_closed"] = True

    async def remove(self, session, tasks):
        for task in tasks:
            await session.run_sync(lambda s, task=task: _remove(s.connection(), task))

    def reap(self):
        """Retire expired payloads after their linked task has durable evidence."""
        from deerflow.scheduler.final_groups import reap

        with self.store.write() as rows:
            db = self.store.transaction()
            reap(db, self.store, rows)
            for a in rows["actions"].values():
                if not a.get("scheduled") or a.get("schedule_closed"):
                    continue
                self._expire(db, rows, a)
            _compact(rows)

    async def claimable(self, session, stmt, now, limit):
        # Keep a bounded rotating start point so an overdue held manual
        # trial cannot consume the last available slot on every pass.
        start = getattr(self, "_cursor", None)
        if start:
            stmt = stmt.where(sa.tuple_(Task.next_run_at, Task.id) > start)
        batch = list(await session.scalars(stmt.limit(limit + 32)))
        last = (batch[-1].next_run_at, batch[-1].id) if batch else None
        eligible = []
        self._cursor = None
        for task in batch:
            if not await self.held(session, task, now, due=True):
                eligible.append(task)
                if len(eligible) == limit:
                    return eligible
        if len(batch) == limit + 32:
            self._cursor = last
        return eligible

    def _current(self, db, task, now):
        row = _registered(db, self.store, task)
        if not row["last"]:
            return None
        data = _step(db, self.store, task, row["last"])
        if "forget_after" in data:
            if time.time() >= data["forget_after"] and data["end"] is None:
                data["end"] = data["forget_after"]
                _record(db, self.store, task, row["last"], data)
            return row["last"], data
        if data["end"] is None:
            rows = self.store.snapshot(db)
            if "group" in data:
                from deerflow.scheduler.final_groups import reconcile

                reconcile(db, self.store, rows, task, row["last"], data)
                return row["last"], data
            a = rows["actions"][data["key"]]
            _require(a["scheduled"] == data["work"])
            _age(rows, a)
            if a["state"] in _DONE | _UNCERTAIN:
                data.update(end=a["schedule_expired"], outcome=a["state"], missing=a.get("missing"))
                _record(db, self.store, task, row["last"], data)
        return row["last"], data

    async def held(self, session, task, now, *, due=False, trial=False, assignment=False):
        try:
            latest = await session.run_sync(lambda s: self._current(s.connection(), task.id, now))
        except (ValueError, KeyError, TypeError, InvalidTag, sa.exc.NoResultFound):
            return True
        if not latest or (due and task.end_at and utc(task.end_at) <= utc(now)):
            return False
        occurrence, data = latest
        date = utc(task.next_run_at) if task.next_run_at else None
        if due and task.schedule_type == "once" and task.context_mode == "agent_work":
            return False
        if assignment and task.schedule_type == "once" and date and data["end"] is not None:
            return data["start"] <= date.timestamp() < data["end"]
        inspect_date = due or (trial and data["end"] is not None and task.status in ("enabled", "running"))
        if inspect_date and date and date <= utc(now) and data["start"] <= date.timestamp() and (data["end"] is None or date.timestamp() < data["end"]):
            if task.schedule_type != "once":
                if not await session.scalar(sa.select(_skips.c.occurrence).where(_skips.c.task == task.id, _skips.c.due == date)):
                    link = occurrence
                    if "phase" in data:
                        retained = data.get("retained")
                        reason = retained[1] if retained and retained[0] == date.timestamp() else data["phase"]
                        link = self.store.seal(["skip", occurrence, reason])
                    await session.execute(_skips.insert().values(task=task.id, due=date, occurrence=link))
                task.next_run_at, error = stored_next_run_at(task.schedule_type, task.schedule_spec, task.timezone, now=date if task.schedule_type == "interval" else utc(now))
                if task.next_run_at and task.next_run_at <= utc(now):
                    period = task.next_run_at - date
                    task.next_run_at += period * ((utc(now) - task.next_run_at) // period + 1)
                pause_unschedulable(task, error)
                task.lease_owner = task.lease_expires_at = None
                return due or task.status == "paused"
        return data["end"] is None


class _Review(Reviews):
    def __init__(self, steps, origin, host, adapter, **kwargs):
        super().__init__(steps.store, host, adapter, **kwargs)
        self.steps, self.origin = steps, origin

    def _access(self, a, *, delegate=False):
        auth, person = super()._access(a)
        _require(auth.credential_sign_in and auth.actor == person == self.origin.actor and auth.work == self.origin.work)
        return auth, person

    def _get(self, db, key, *, delegate=False):
        action = super()._get(db, key, delegate=delegate)
        if delegate:
            # Viewing and answering require a usable decision. Recording
            # a receipt for an earlier departure must remain possible.
            _producer(self.store.transaction(), self.origin, continuation=True)
        return action

    def pending(self):
        with self._write() as rows:
            key = _step(self.store.transaction(), self.store, self.origin.task, self.origin.occurrence)["key"]
            self._get(rows, key)
            return key

    def _reasons(self):
        return self.steps.reasons(self.origin, self.host, super()._reasons())

    def _prepare(self, db, a, args, valid, draft, revised):
        _require(_producer(self.store.transaction(), self.origin) == self.origin.producer)
        a["scheduled"] = self.origin.work
        a["schedule_ref"] = [self.origin.task, self.origin.occurrence]
        return super()._prepare(db, a, args, valid, draft, revised)

    def _exchange(self, db, a, retry):
        # Both reservation and departure recheck this fence. A receipt for
        # an earlier departure can still be recorded after the owner is lost.
        exchange = super()._exchange(db, a, retry)
        _require(_producer(self.store.transaction(), self.origin, continuation=True) == self.origin.producer)
        return exchange

    def status_saved(self):
        """Recover the qualified status operation without exposing a handle."""
        from copy import copy

        reader = copy(self)
        reader._checking = True
        return reader.status(reader.pending())

    def status(self, key):
        from copy import copy

        reader = copy(self)
        reader._checking = True
        return Reviews.status(reader, key)

    @contextmanager
    def _write(self):
        with super()._write() as rows:
            db = self.store.transaction()
            o = self.origin
            task = db.execute(sa.select(Task.__table__).where(Task.id == o.task).with_for_update()).one_or_none()
            _require(task is not None)
            state = _registered(db, self.store, o.task)
            run = self.steps._check(db, task, state, o)
            _require(task.context_mode != "agent_work" or self.host.company)
            checking = getattr(self, "_checking", False)
            existing = checking or state["last"] == o.occurrence
            if existing:
                data = _step(db, self.store, o.task, o.occurrence)
                _require("group" not in data and data["work"] == o.work and (data["end"] is None or (checking and data["outcome"] in _UNCERTAIN)))
            else:
                _require(run.status == "running" and task.schedule_type != "once")
                if state["last"]:
                    _require(_step(db, self.store, o.task, state["last"])["end"] is not None)
            yield rows
            found = [a for a in rows["actions"].values() if a.get("scheduled") == o.work]
            if not found:
                _require(not existing)
                return
            _require(len(found) == 1)
            a = found[0]
            if not existing:
                a["schedule_epoch"] = state["epoch"]
                state["last"] = o.occurrence
                _save(db, self.store, state)
                data = dict(work=o.work, key=a["key"], start=time.time(), end=None, outcome=None)
            _require(a["key"] == data["key"])
            if a["state"] in _DONE | _UNCERTAIN:
                data.update(end=data["end"] if data["end"] is not None else a.get("schedule_expired", time.time()), outcome="refused" if a.get("refused") else a["state"], missing=a.get("missing"))
                a["schedule_closed"] = True
            _record(db, self.store, o.task, o.occurrence, data, new=not existing)

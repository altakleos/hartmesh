"""A protected selection is the last step of exactly one recurring launch."""

import json
import time
from contextlib import contextmanager

import sqlalchemy as sa

from deerflow.mcp.action_review import _DONE, _UNCERTAIN, _require
from deerflow.mcp.send_groups import Groups, _Member
from deerflow.mcp.send_history import advance, current, stop
from deerflow.scheduler.final_steps import Run, Task, _locked_producer, _prior, _producer, _record, _registered, _save, _step, _steps, _terminal_withdrawal, utc


def _task(db, task):
    return db.execute(sa.select(Task.__table__).where(Task.id == task).with_for_update()).one_or_none()


def _check_link(group, data, task, occurrence):
    _require(group and group["prepared"] and group["key"] == data.get("group") and group.get("scheduled") == data["work"])
    _require(group["schedule_ref"] == [task, occurrence] and group["order"] == data["order"])


def forget(store, rows, owner):
    db = store.transaction()
    if not sa.inspect(db).has_table(_steps.name):
        return
    binding = store.seal(["delivery", owner])
    links = db.execute(sa.select(_steps.c.task, _steps.c.id).where(_steps.c.data["binding"].as_string() == binding).limit(2)).all()
    # The binding includes one launch incarnation.
    _require(len(links) <= 1)
    for task, occurrence in links:
        if not _task(db, task):
            continue
        data = _step(db, store, task, occurrence)
        _require(data["binding"] == binding)
        group = rows.get("groups", {}).get(data["group"])
        if group:
            _check_link(group, data, task, occurrence)
            _require(group["owner"] == owner)
            advance(rows, group)
            group["schedule_closed"] = True
        if data["end"] is None:
            _require(group)
            outstanding = [a["lease"]["until"] for a in group["members"] if a["state"] == "active" and a["lease"]["out"]]
            if outstanding:
                data["forget_after"] = max(outstanding)
            else:
                data["end"] = group.get("ended", time.time())
        for name in ("binding", "group", "order", "outcomes"):
            data.pop(name, None)
        data["outcome"] = None
        _record(db, store, task, occurrence, data)


def _phase(group):
    if group["stop"]:
        return "continuing"
    row = current(group)
    if not group["selection"] or (row and row["state"] in {"service", "review"}):
        return "waiting"
    return "continuing"


def results(store, host, auth, data):
    """Recheck inspection rights even when the drafts have been reclaimed."""
    if not data["end"]:
        return None
    from deerflow.mcp.account_continuity import check_sender

    check_sender(store.transaction(), host, auth)
    owner, outcomes = json.loads(_prior(store, data["work"]).decrypt(data["outcomes"].encode()))
    _require(auth.binding == owner and auth.actor in host.reviewers() and host.can_answer(auth.actor) is True)
    _require(all(host.inspect_send(auth.actor, source) is True for source, _, _ in outcomes))
    return outcomes


def _project(db, store, task, occurrence, data, group, due):
    """Retain the phase at the outstanding date, never a second approval."""
    _check_link(group, data, task, occurrence)
    if due and data["start"] <= utc(due).timestamp() <= time.time():
        date = utc(due).timestamp()
        if data.get("retained", [None])[0] != date:
            data["retained"] = [date, data["phase"]]
    if "ended" in group:
        outcomes = [[a["source"], a.get("outcome", a["state"]), a.get("missing")] for a in group["members"]]
        body = json.dumps([group["owner"], outcomes], ensure_ascii=False).encode()
        cipher = _prior(store, data["work"])
        if "outcomes" not in data or cipher.decrypt(data["outcomes"].encode()) != body:
            data["outcomes"] = cipher.encrypt(body).decode()
        if data["end"] is None:
            data.update(end=group["ended"], outcome=group["stop"] or "success")
        group["schedule_closed"] = True
    else:
        _require(data["end"] is None)
        data["phase"] = _phase(group)
    _record(db, store, task, occurrence, data)


def reconcile(db, store, rows, task, occurrence, data):
    group = rows.get("groups", {}).get(data["group"])
    _check_link(group, data, task, occurrence)
    advance(rows, group)
    if "ended" in group:
        _project(db, store, task, occurrence, data, group, None)


def _archive_superseded(db, store, group):
    # A transfer leaves the old link in place. Only update that exact
    # occurrence, never the current schedule or its new owner's hold.
    task, occurrence = group["schedule_ref"]
    if db.scalar(sa.select(_steps.c.id).where(_steps.c.task == task, _steps.c.id == occurrence)):
        _project(db, store, task, occurrence, _step(db, store, task, occurrence), group, None)
    else:
        group["schedule_closed"] = "ended" in group


def reap(db, store, rows):
    for group in rows.get("groups", {}).values():
        if not group.get("scheduled") or group.get("schedule_closed"):
            continue
        task, occurrence = group["schedule_ref"]
        if not _task(db, task) or _registered(db, store, task)["epoch"] != group["schedule_epoch"]:
            stop(rows, group, "withdrawn")
            advance(rows, group)
            _archive_superseded(db, store, group)
            continue
        reconcile(db, store, rows, task, occurrence, _step(db, store, task, occurrence))


def retire(steps, db, rows, origin, host, adapter, task, state, group):
    _require(host.work_authority().work == origin.work)
    if group.get("schedule_closed"):
        return False
    data = None
    if state and state["epoch"] == group["schedule_epoch"]:
        data = _step(db, steps.store, origin.task, origin.occurrence)
        _check_link(group, data, origin.task, origin.occurrence)
        try:
            steps._check(db, task, state, origin)
            steps.review(origin, host, adapter)._access(group)
            _require(all(host.inspect_send(origin.actor, a["source"]) is True for a in group["members"]))
            _require(host.can_answer(origin.actor) is True and origin.actor in host.reviewers())
        except (ValueError, PermissionError):
            pass
        else:
            if not _terminal_withdrawal(db, origin, _locked_producer(db, origin)):
                return False
    advance(rows, group)
    if "ended" not in group:
        stop(rows, group, "withdrawn")
        advance(rows, group)
    if data:
        _project(db, steps.store, origin.task, origin.occurrence, data, group, task.next_run_at)
    else:
        _archive_superseded(db, steps.store, group)
    return True


class _Scheduled(_Member):
    def __init__(self, groups, key, **kwargs):
        super().__init__(groups, key, **kwargs)
        self.steps, self.origin = groups.steps, groups.origin

    def _eligible(self, person, actor):
        return person == actor == self.origin.actor and super()._eligible(person, actor)

    def _access(self, a, *, delegate=False):
        auth, person = super()._access(a)
        _require(auth.credential_sign_in and auth.actor == person == self.origin.actor and auth.work == self.origin.work)
        return auth, person

    def access(self, group, *, delegate=False):
        # A colleague's attempt must not retire the requester's work.
        _require(self.host.person() == self.origin.actor and self.host.work_authority().work == self.origin.work)
        return super().access(group)

    def _reasons(self):
        return self.steps.reasons(self.origin, self.host, super()._reasons())

    def _finish(self, key, token, exchange, reply):
        self.receipt_member = key
        return super()._finish(key, token, exchange, reply)

    @contextmanager
    def _association(self, db, group, creating):
        connection = self.store.transaction()
        o = self.origin
        task = _task(connection, o.task)
        _require(task is not None and (task.context_mode != "agent_work" or self.host.company))
        state = _registered(connection, self.store, o.task)
        try:
            run = self.steps._check(connection, task, state, o)
        except ValueError:
            # Losing the launch prevents new handoffs, never a receipt for
            # the exact exchange that was already released.
            _require(self.finishing and group.get("scheduled") == o.work)
            data = _step(connection, self.store, o.task, o.occurrence)
            _check_link(group, data, o.task, o.occurrence)
            _require(o.work == self.store.seal(["scheduled", o.task, group["schedule_epoch"], o.occurrence, o.run, o.actor]))
            _require(connection.scalar(sa.select(Run.launch_accounted).where(Run.task_id == o.task, Run.id == o.occurrence, Run.run_id == o.run).with_for_update()))
            lease = next((a["lease"] for a in group["members"] if a["key"] == self.receipt_member and a["state"] == "active" and a["lease"]["token"] == self.finishing[0]), None)
            _require(lease and lease["out"])
            stop(db, group, "withdrawn")
            yield
            _project(connection, self.store, o.task, o.occurrence, data, group, task.next_run_at)
            return
        self.task, self.run = task, run
        installing = not group["prepared"]
        if installing:
            _require(creating and group.get("schedule_issue") == o.work and run.status == "running" and task.schedule_type != "once")
            _require(state["last"] != o.occurrence)
            if state["last"]:
                _require(_step(connection, self.store, o.task, state["last"])["end"] is not None)
            _require(_producer(connection, o) == o.producer)
            group.update(scheduled=group.pop("schedule_issue"), schedule_ref=[o.task, o.occurrence], schedule_epoch=state["epoch"])
        else:
            data = _step(connection, self.store, o.task, o.occurrence)
            _require(data["work"] == o.work and data.get("group") == self.key and group.get("schedule_epoch") == state["epoch"])
            _check_link(group, data, o.task, o.occurrence)
            if not self.finishing and not self.checking:
                _require(state["last"] == o.occurrence and _producer(connection, o, continuation=True) == o.producer)
        yield
        if installing:
            _require(group["prepared"] and _producer(connection, o) == o.producer)
            state["last"] = o.occurrence
            _save(connection, self.store, state)
            data = dict(work=o.work, group=self.key, binding=self.store.seal(["delivery", group["owner"]]), order=group["order"], start=time.time(), end=None, outcome=None, phase="waiting")
            _record(connection, self.store, o.task, o.occurrence, data, new=True)
        _project(connection, self.store, o.task, o.occurrence, data, group, task.next_run_at)

    def _exchange(self, db, a, retry):
        result = super()._exchange(db, a, retry)
        _require(_producer(self.store.transaction(), self.origin, continuation=True) == self.origin.producer)
        return result


class ScheduledGroups(Groups):
    member = _Scheduled

    def __init__(self, steps, origin, host, adapter, certify, **kwargs):
        super().__init__(steps.store, host, adapter, certify, **kwargs)
        self.steps, self.origin = steps, origin

    def _issue(self, group):
        db = self.store.transaction()
        o = self.origin
        task = _task(db, o.task)
        _require(task and task.schedule_type != "once" and (task.context_mode != "agent_work" or self.host.company))
        state = _registered(db, self.store, o.task)
        run = self.steps._check(db, task, state, o)
        _require(run.status == "running" and state["last"] != o.occurrence and _producer(db, o) == o.producer)
        group["schedule_issue"] = o.work

    def _bind(self, group, items, previous=None):
        members = super()._bind(group, items, previous)
        for member in members:
            member["scheduled"] = self.origin.work
        return members

    def pending(self):
        return self._saved()[0]

    def status_saved(self, source):
        key, member = self._saved(source)
        self.status(key, member)

    def _saved(self, source=None):
        o = self.origin
        with self.store.write():
            data = _step(self.store.transaction(), self.store, o.task, o.occurrence)
            _require(data["work"] == o.work and data.get("group"))
            key = data["group"]
        worker = self.member(self, key, checking=source is not None)
        with worker._write() as rows:
            group = rows["groups"][key]
            worker.access(group)
            if source is None:
                return key, None
            matches = [a["key"] for a in group["members"] if a["source"] == source and a["state"] in _UNCERTAIN]
            _require(len(matches) == 1)
            return key, matches[0]

    def _review(self, db, group, worker):
        view = super()._review(db, group, worker)
        selected = (group["selection"] or {}).get("ids", [])
        row = current(group)
        remaining = [a["key"] for a in group["members"] if a["key"] in selected and a["state"] not in _DONE | _UNCERTAIN]
        view.update(
            occurrence=self.origin.occurrence,
            scheduled_for=utc(worker.run.scheduled_for),
            next_due=utc(worker.task.next_run_at) if worker.task.next_run_at and worker.task.status in ("enabled", "running") else None,
            remaining=remaining,
            current=row["key"] if row is not None else None,
            phase="ended" if "ended" in group else _phase(group),
        )
        for item in view["rows"]:
            if not row or item["id"] != row["key"]:
                item.update(decision=None, question=None, required=None)
        return view

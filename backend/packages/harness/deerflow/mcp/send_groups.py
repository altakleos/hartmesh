"""Private controlled selections. No endpoint, scheduler or service registration."""

import json
import time
from contextlib import contextmanager

from deerflow.mcp.action_review import _DONE, _END, _UNCERTAIN, Reviews, _all_actions, _close, _compact, _id, _limit, _release, _require, _tick
from deerflow.mcp.action_store import _encode
from deerflow.mcp.send_history import MAX_INPUT, MAX_SENDS, advance, current, stop
from deerflow.mcp.send_previews import combine, envelope
from deerflow.mcp.tool_descriptions import _canonical, _digest, _validate_json


def _items(items):
    _require(type(items) is list and 0 < len(items) <= MAX_SENDS)
    _validate_json(items)
    raw = _encode(items)
    _require(len(raw) <= MAX_INPUT)
    items = json.loads(raw)
    for item in items:
        _require(type(item) is dict and item.keys() == {"source", "args", "draft", "valid"})
        _require(type(item["source"]) is str and item["source"].strip() and type(item["args"]) is dict)
        _require(item["draft"] is None or (type(item["draft"]) is str and item["draft"]))
        _require(type(item["valid"]) in (float, int) and 0 < item["valid"] < _END)
    _require(len({item["source"] for item in items}) == len(items))
    drafts = [item["draft"] for item in items if item["draft"]]
    _require(len(set(drafts)) == len(drafts))
    return items


def _find(group, key):
    for a in group["members"]:
        if a["key"] == key:
            return a
    raise ValueError("Action unavailable")


class _Withdrawn(ValueError):
    """No longer authorized under the initiating worker's original admission."""


class _Member(Reviews):
    """One operation on a single member. All handoffs use Reviews' normal gates."""

    def __init__(self, groups, key, *, checking=False):
        super().__init__(groups.store, groups.host, groups.adapter, wait_seconds=groups.wait)
        self.key = key
        self.certify = groups.certify
        self.finishing = None
        self.respondent = None
        self.checking = checking
        self.detail = None

    @contextmanager
    def _write(self, *, creating=False):
        denied = False
        with super()._write() as db:
            group = db.get("groups", {}).get(self.key)
            _require(group and (group["prepared"] or creating))
            with self._association(db, group, creating):
                advance(db, group)
                try:
                    yield db
                    if self.respondent:
                        # Individual answers reprepare one call. A callback can
                        # withdraw inspection of a different member in that time.
                        _require(self.access(group, delegate=True)[:2] == self.respondent)
                except _Withdrawn:
                    stop(db, group, "withdrawn")
                    denied = True
                advance(db, group)
        _require(not denied)

    @contextmanager
    def _association(self, db, group, creating):
        _require("scheduled" not in group and "schedule_issue" not in group)
        yield

    def readers(self, group):
        people = self.host.reviewers()
        _require(type(people) is list and 0 < len(people) <= MAX_SENDS and all(type(p) is str and p for p in people))
        return sorted({p for p in people if self._eligible(p, group["actor"]) and all(self.host.inspect_send(p, a["source"]) is True for a in group["members"])})

    def access(self, group, *, delegate=False):
        person = self.host.person()
        actor = group["actor"]
        pending = current(group) is not None
        # Identify the work independently of the current grant. Even a
        # revoked grant must leave the accepted selection closed.
        _require(group["origin"] == self._origin(self.host.work_authority()))
        responsible = person == actor or (pending and (person == group["selection"]["person"] or any(a.get("approver") == person for a in group["members"])))
        _require(type(person) is str and person and (person == actor or delegate))
        try:
            auth, live = self._access(group, delegate=delegate)
            _require(person == live and group["origin"] == self._origin(auth))
            people = self.readers(group)
        except (ValueError, PermissionError):
            if responsible and pending:
                raise _Withdrawn from None
            raise ValueError("Action unavailable") from None
        if pending:
            if actor not in people or group["selection"]["person"] not in people or any(a.get("approver") and a["approver"] not in people for a in group["members"]):
                raise _Withdrawn
        _require(actor in people and person in people)
        return auth, person, people

    def _get(self, db, key, *, delegate=False):
        group = db["groups"][self.key]
        a = _find(group, key)
        if self.finishing:
            # Record the result under the original lease even if a stop won
            # after handoff. The caller receives no form or draft here.
            try:
                self.access(group)
            except ValueError:
                stop(db, group, "withdrawn")
            token, refusal = self.finishing
            lease = a.get("lease")
            if refusal and lease and lease["out"] and lease["token"] == token:
                stop(db, group, "refused")
            return a
        auth, person, _ = self.access(group, delegate=delegate)
        if delegate:
            self.respondent = auth, person
        if self.checking:
            _require(a["state"] in _UNCERTAIN)
        else:
            _require(current(group) is a)
        return a

    def _exchange(self, db, a, retry):
        result = super()._exchange(db, a, retry)
        self.access(db["groups"][self.key])
        return result

    def _finish(self, key, token, exchange, reply):
        self.finishing = (token, exchange.continuation and exchange.continuation["refusal"])
        try:
            return super()._finish(key, token, exchange, reply)
        finally:
            self.finishing = None

    def _call(self, a, *, new=False):
        try:
            call, original = super()._call(a, new=new)
            call, operation, rule, details, recipients, sender = envelope(self.host, self.certify, call, original)
            seal = self.store.seal([operation, recipients, sender])
            if new:
                a.update(operation=operation, envelope=seal)
            _require(operation == a["operation"] and seal == a["envelope"])
        except Exception:
            if new:
                raise ValueError("Action unavailable") from None
            raise _Withdrawn from None
        self.detail = (rule, details, recipients, call.proof, sender)
        return call, original

    def initialize(self, db, group, a, item, *, revised=False):
        a.update(args=None if a["draft"] else item["args"], state="ready", asked=True, number=0, decision=None, choice=None, approver=None, question=None)
        self._call(a, new=True)
        rule = self.detail[0]
        _require(len(group["members"]) == 1 or rule.form == "separate")
        _require(a["operation"] == group.setdefault("operation", a["operation"]))
        _require(group.setdefault("sender", self.detail[-1]) == self.detail[-1])
        group.update(form=rule.form, text=rule.text, subject=rule.subject)
        self._refresh(db, a)
        _require(revised or bool(a["reasons"]))


class Groups:
    """Issue once per intent. Save the command before retryable creation."""

    member = _Member

    def _issue(self, group):
        pass

    def __init__(self, store, host, adapter, certify, *, wait_seconds=72 * 3600):
        self.store, self.host, self.adapter = store, host, adapter
        self.core = Reviews(store, host, adapter, wait_seconds=wait_seconds)
        self.wait = self.core.wait
        self.certify = certify

    @classmethod
    def from_installation(cls, store, host, adapter, certify):
        core = Reviews.from_installation(store, host, adapter)
        return cls(store, host, adapter, certify, wait_seconds=core.wait)

    def _bind(self, group, items, previous=None):
        owner = group["owner"]
        members = []
        transfers = []
        vault = None
        for i, item in enumerate(items):
            _require(time.time() < item["valid"])
            key = previous[i]["key"] if previous else _id()
            deadline = previous[i]["deadline"] if previous else None
            a = dict(group=group["key"], owner=owner, source=item["source"], key=key, chain=_id(), born=group["born"], valid=item["valid"], deadline=deadline, draft=item["draft"], state="issued", size=len(_encode(item)))
            if a["draft"]:
                vault = vault or self.host.open().vault
                raw = vault.read(owner, a["draft"])
                _require(_canonical(json.loads(raw)[2]) == _canonical(item["args"]))
                a["material"] = self.store.seal(raw.decode())
                transfers.append((a["draft"], _digest([owner, a["chain"]]), raw))
            members.append(a)
        if transfers:
            deadlines = vault.claim_many(owner, transfers)
            for row, expires in zip((a for a in members if a["draft"]), deadlines, strict=True):
                row["valid"] = min(row["valid"], expires)
        return members

    def issue(self, items):
        items = _items(items)
        with self.core._write() as db:
            if sum(1 for _ in _all_actions(db)) + len(items) > 1024 or len(db["attempts"]) >= 1024:
                _compact(db)
            _require(sum(1 for _ in _all_actions(db)) + len(items) <= 1024)
            _require(len(db["attempts"]) < 1024)
            intent = _id()
            key = self.store.seal(["ordered", intent])
            auth = self.host.authorize()
            group = dict(key=key, actor=auth.actor, owner=auth.binding, origin=self.core._origin(auth), signature=self.store.seal(items), born=_tick(db), valid=time.time() + 86400, prepared=False, selection=None, stop=None)
            self._issue(group)
            group["members"] = items
            self.member(self, key).access(group)
            group["members"] = self._bind(group, items)
            group["order"] = _digest([[a["key"], a["source"]] for a in group["members"]])
            db.setdefault("groups", {})[key] = group
            return intent

    def create(self, intent, items):
        items = _items(items)
        key = self.store.seal(["ordered", intent])
        worker = self.member(self, key)
        with worker._write(creating=True) as db:
            group = db.get("groups", {}).get(key)
            _require(group and group["signature"] == self.store.seal(items))
            worker.access(group)
            if not group["prepared"]:
                _require(time.time() < group["valid"])
                for a, item in zip(group["members"], items, strict=True):
                    worker.initialize(db, group, a, item)
                group["prepared"] = True
            return key

    def _review(self, db, group, worker):
        auth, person, people = worker.access(group, delegate=True)
        proposed = not group["selection"] and not group["stop"]
        rows = []
        proofs = []
        stamps = []
        rule = None
        for a in group["members"]:
            worker.detail = None
            if a["state"] not in _DONE | _UNCERTAIN | {"active", "editing"}:
                worker._refresh(db, a)
            state = a["state"]
            details, recipients = None, []
            if worker.detail:
                rule, details, recipients, proof, sender = worker.detail
                _require(group["sender"] == sender)
                for entry in recipients:
                    name = self.host.display_name(person, entry["address"]) if hasattr(self.host, "display_name") else None
                    _require(name is None or type(name) is str)
                    entry["name"] = name
                if proposed:
                    proofs.append(proof)
            question = decision = None
            required = None
            if state == "service":
                required = [auth.actor]
                if person == auth.actor:
                    question = self.adapter.view(a["question"], **worker._options(person))
                    decision = a["decision"]
            elif state == "review":
                required = people
                decision = a["decision"]
            rows.append(
                dict(
                    id=a["key"],
                    state=a.get("outcome", state),
                    required=required,
                    decision=decision,
                    question=question,
                    preview=details,
                    recipients=recipients,
                    overlap=False,
                    risk=a.get("risk"),
                    inputs=a.get("input_facts") if details else None,
                    reasons=a.get("reasons", []),
                    deadline=a["deadline"],
                    expires=a.get("ends", _limit(a)),
                    missing=a.get("missing"),
                    completion="unknown" if state in _UNCERTAIN else None,
                )
            )
            names = _digest([entry["name"] for entry in recipients])
            stamps.append([a["key"], a["chain"], a.get("wire"), a.get("envelope"), names, a.get("stamp"), a.get("decision"), a["deadline"], a["valid"]])
        version = None
        eligible = [r for r in rows if not (group.get("scheduled") and r["state"] == "expired")]
        if proposed and eligible and len(proofs) == len(eligible):
            for i, proof in enumerate(proofs):
                for j in range(i):
                    if not proof.separate(proofs[j].record()):
                        eligible[i]["overlap"] = eligible[j]["overlap"] = True
            if all(row["state"] == "review" for row in eligible):
                version = self.store.seal([group["key"], group["order"], people, stamps])
        common = combine(rule, rows, self.host)
        _require(worker.access(group, delegate=True) == (auth, person, people))
        return dict(
            rows=rows,
            version=version,
            common=common,
            sender=group["sender"],
            account=auth.route.account,
            tool=auth.route.tool,
            service=auth.route.service,
            form=group["form"],
            text=group["text"],
            subject=group["subject"],
            stop=group["stop"],
        )

    def view(self, key):
        worker = self.member(self, key)
        with worker._write() as db:
            return self._review(db, db["groups"][key], worker)

    def select(self, key, version, ids):
        _require(type(version) is str and version and type(ids) is list and 0 < len(ids) <= MAX_SENDS and all(type(item) is str for item in ids))
        ids = ids.copy()
        worker = self.member(self, key)
        with worker._write() as db:
            group = db["groups"][key]
            _, person, _ = worker.access(group, delegate=True)
            _require(ids == [a["key"] for a in group["members"] if a["key"] in ids])
            receipt = dict(person=person, version=version, ids=ids)
            if group["selection"]:
                _require(group["selection"] == receipt)
                return
            available = [a for a in group["members"] if not (group.get("scheduled") and a["state"] == "expired")]
            _require(ids == [a["key"] for a in available if a["key"] in ids])
            if self._review(db, group, worker)["version"] == version and all(time.time() < _limit(a) for a in available):
                _require(len(db["attempts"]) + len(ids) <= 1024 and person == self.host.person())
                group.update(selection=receipt, accepted=_digest(receipt))
                for a in available:
                    if a["key"] in ids:
                        a.update(approver=person, decision=None, state="ready")
                    else:
                        _close(db, a, "cancelled")
                        a["outcome"] = "excluded"
                return
        raise ValueError("Decision unavailable")

    def cancel(self, key):
        worker = self.member(self, key)
        with worker._write() as db:
            group = db["groups"][key]
            worker.access(group, delegate=True)
            _require(not group["selection"] or current(group))
            stop(db, group, "cancelled")

    def answer(self, key, member, decision, choice):
        self.member(self, key).answer(member, decision, choice)

    def send(self, key, member, *, retry=False):
        return self.member(self, key).send(member, retry=retry)

    def status(self, key, member):
        self.member(self, key, checking=True).status(member)

    def edit(self, key, member):
        worker = self.member(self, key)
        with worker._write() as db:
            group = db["groups"][key]
            worker.access(group)
            a = _find(group, member)
            if a["state"] == "active":
                _require(not a["lease"]["out"])
                _release(db, a)
            _require(a["state"] in {"review", "ready", "service", "wait"})
            _close(db, a, "editing")

    def replace(self, key, member, item):
        item = _items([item])[0]
        worker = self.member(self, key)
        with worker._write() as db:
            group = db["groups"][key]
            worker.access(group)
            a = _find(group, member)
            _require(a["state"] == "editing" and a["source"] == item["source"])
            [replacement] = self._bind(group, [item], [a])
            _require(sum(row["size"] + 1 for row in group["members"] if row is not a) + replacement["size"] + 2 <= MAX_INPUT)
            worker.initialize(db, group, replacement, item, revised=True)
            group["members"][group["members"].index(a)] = replacement

    def change_sender(self, key, items):
        """Only a fresh review of the entire, still undecided proposal."""
        items = _items(items)
        worker = self.member(self, key)
        with self.core._write() as db:
            group = db.get("groups", {}).get(key)
            auth = self.host.authorize()
            _require(group and group["prepared"] and not group["selection"] and not group["stop"] and not group.get("scheduled"))
            _require(auth.credential_sign_in and self.core._origin(auth) == group["origin"] and group["owner"] != auth.binding)
            _require([a["source"] for a in group["members"]] == [item["source"] for item in items])
            group["owner"] = auth.binding
            del group["sender"]
            worker.access(group)
            _require(all(time.time() < _limit(a) for a in group["members"]))
            group["members"] = self._bind(group, items, group["members"])
            for replacement, item in zip(group["members"], items, strict=True):
                worker.initialize(db, group, replacement, item, revised=True)

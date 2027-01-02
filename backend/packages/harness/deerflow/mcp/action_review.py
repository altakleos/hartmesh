"""Private synchronous review for controlled catalogue actions only.

One transaction orders local checks, choices, leases and attempt evidence.
The host holds the original admissions and supplies only local attestations
inside these transactions. No receiver call runs inside a transaction.
"""

import json
import time
from contextlib import contextmanager, suppress
from uuid import uuid4

from deerflow.config.review_wait import DEFAULT_WAIT, installation_wait, validate_wait
from deerflow.config.review_wait import END as _END
from deerflow.mcp import input_reviews, tool_trust
from deerflow.mcp.action_questions import Adapter, Exchange
from deerflow.mcp.attempts import Evidence, _compare
from deerflow.mcp.protected_calls import Calls, Receipt
from deerflow.mcp.service_questions import catalogue_account
from deerflow.mcp.tool_descriptions import _digest

_DONE = {"success", "failed", "expired", "cancelled"}
_UNCERTAIN = {"unknown", "submitted"}


def _require(ok):
    if not ok:
        raise ValueError("Action unavailable")


def origin_seal(store, owner, actor, work, connection, service, destination, tool, company):
    """Stable across changes of sender on the same catalogue connection."""
    return store.seal([owner, actor, work, connection, service, destination, tool, company])


def _id():
    return uuid4().hex


def _tick(db):
    db["serial"] += 1
    return db["serial"]


def _limit(a):
    return min(a["valid"], a["deadline"] or _END, (a.get("question") or {}).get("expires") or _END)


def _settle(db, a, state):
    db["attempts"][a["chain"]].update(state=state, seq=_tick(db))


def _hide(a):
    for name in ("inputs", "input_binding", "input_facts", "input_risks", "basis", "item", "task_choice", "retry_choice"):
        a.pop(name, None)
    for name in ("question", "choice", "decision", "approver", "args", "draft", "lease", "reasons", "stamp", "lost", "wire", "material", "exchange"):
        a.pop(name, None)


def _close(db, a, state, missing=None):
    if "group" in a:
        a["ends"] = _limit(a)
    if a.get("chain") in db["attempts"]:
        _settle(db, a, "success" if state == "success" else "failure")
    _hide(a)
    a.update(state=state, missing=missing)


def _release(db, a):
    """Undo only a reservation with positive evidence of no handoff."""
    lease = a.pop("lease")
    previous = lease["previous"]
    if previous:
        db["attempts"][a["chain"]] = previous
    else:
        del db["attempts"][a["chain"]]
    a["state"] = lease["from"]


def _age(db, a):
    now = time.time()
    if a["state"] in _DONE or a["state"] == "issued":
        return
    if a["state"] == "active":
        lease = a["lease"]
        if now < lease["until"]:
            return
        if lease["out"]:
            if "scheduled" in a:
                a["schedule_expired"] = lease["until"]
            a.pop("lease")
            a["state"] = "unknown"
            _settle(db, a, "unknown")
        else:
            _release(db, a)
    if a.get("lost") and now >= a["protected"]:
        a["lost"] = False
    if a.get("checked") and now >= a["check_until"]:
        a["can_check"] = False
    if a["state"] in _UNCERTAIN and not a.get("lost") and not a.get("can_check"):
        _hide(a)
    if now >= _limit(a):
        if a["state"] in _UNCERTAIN:
            _hide(a)
        else:
            missing = None
            if a.get("asked") and not a.get("approver"):
                missing = "review"
            elif a.get("question") and not a.get("choice"):
                missing = "service"
            if "scheduled" in a:
                a["schedule_expired"] = _limit(a)
            _close(db, a, "expired", missing)


def _all_actions(db):
    yield from db["actions"].values()
    for group in db.get("groups", {}).values():
        yield from group["members"]


def _compact(db):
    if db.get("groups"):
        from deerflow.mcp.send_history import reclaim

        reclaim(db)
    for key, a in list(db["actions"].items()):
        _age(db, a)
        if (not a.get("scheduled") or a.get("schedule_closed")) and (a["state"] in _DONE or (a["state"] == "issued" and a["valid"] <= time.time())):
            del db["actions"][key]
    db["floor"] = min((a["born"] for a in _all_actions(db) if a["state"] not in _DONE | _UNCERTAIN or a.get("lost")), default=db["serial"])
    for chain, row in list(db["attempts"].items()):
        if row["state"] == "failure" or (row["state"] == "success" and row["seq"] <= db["floor"]):
            del db["attempts"][chain]


class Reviews:
    conditional = False

    def _checked(self, key, **options):
        """Conditional edits also acquire remote evidence before opening this transaction."""
        return self._write()

    @classmethod
    def from_installation(cls, store, host, adapter):
        """Read only the provider's configuration, never a runtime override."""
        return cls(store, host, adapter, wait_seconds=installation_wait())

    def __init__(self, store, host, adapter, *, wait_seconds=DEFAULT_WAIT):
        validate_wait(wait_seconds)
        _require(type(adapter) is Adapter)
        self.store, self.host, self.adapter, self.wait = store, host, adapter, wait_seconds
        self.calls = Calls(None, host)

    @contextmanager
    def _write(self):
        def grants(db):
            return {(_digest([a["owner"], a["chain"]]), a["draft"]) for a in _all_actions(db) if a.get("draft")}

        with self.store.write() as db:
            previous = grants(db)
            for action in db["actions"].values():
                if action.get("scheduled") and not action.get("schedule_closed"):
                    _age(db, action)
            yield db
            retired = previous - grants(db)
        for binding, draft in retired:
            # Only after commit. Unreachable grants also expire in the vault.
            with suppress(ValueError):
                self.host.open().vault.retire(binding, draft)

    def _eligible(self, person, actor):
        check = getattr(self.host, "can_answer", None)
        return check(person) is True if check else person == actor

    def _approved(self, a, actor, call):
        return self._eligible(a["approver"], actor)

    def _call_reasons(self, a, call):
        return ()

    def _access(self, a, *, delegate=False):
        _require(a.get("scheduled", a.get("schedule_issue")) == getattr(getattr(self, "origin", None), "work", None))
        auth = self.host.authorize()
        person = self.host.person()
        _require(not a.get("conditional") or self.conditional)
        _require(type(person) is str and person and auth.binding == a["owner"] and self.adapter.supports(auth.route))
        _require(person == auth.actor or (delegate and self._eligible(person, auth.actor)))
        definition, request, _ = self.host.checkpoint()
        route = auth.route
        _require(definition.enabled is True and definition.url == route.destination and request.name == route.tool)
        _require(definition.service_connection.get("connection_id") == route.connection and definition.service_connection.get("service_id") == route.service)
        _require(catalogue_account.get() == (route.connection, auth.sign_in))
        from deerflow.mcp.service_connections import StoredConnectionDefinition

        stored = isinstance(definition, StoredConnectionDefinition)
        if stored or auth.credential_sign_in is not None or hasattr(self.host, "account_context"):
            from deerflow.mcp.account_continuity import check_sender

            _require(auth.credential_sign_in and callable(getattr(self.host, "account_context", None)))
            if stored:
                from deerflow.mcp.service_credentials import _selected_sign_in

                _require(_selected_sign_in.get() == auth.credential_sign_in)
                _require(definition.store_for_use() is self.host.account_context()[0])
            check_sender(self.store.transaction(), self.host, auth)
        return auth, person

    def _get(self, db, key, *, delegate=False):
        a = db["actions"].get(key)
        _require(a and a.get("key") == key)
        self._access(a, delegate=delegate)
        _age(db, a)
        return a

    def issue(self):
        with self._write() as db:
            if sum(1 for _ in _all_actions(db)) >= 32 or len(db["attempts"]) >= 32:
                _compact(db)
            _require(sum(1 for _ in _all_actions(db)) < 1024)
            cmd = _id()
            a = dict(owner=self.host.authorize().binding, state="issued", born=_tick(db), valid=time.time() + 86400)
            if hasattr(self, "origin"):
                a["schedule_issue"] = self.origin.work
            self._access(a)
            db["actions"][self.store.seal(cmd)] = a
            return cmd

    def create(self, identity, args, valid_until, *, draft=None):
        key = self.store.seal(identity)
        with self._checked(key, initial="issued", proposed=(args, valid_until, draft)) as db:
            a = db["actions"].get(key)
            _require(a)
            auth, _ = self._access(a)
            inputs = [args, valid_until, draft]
            if auth.credential_sign_in:
                inputs.append(auth.binding)
            signature = self.store.seal(inputs)
            if a["state"] != "issued":
                _require(signature == a["signature"])
                return key
            _require(time.time() < a["valid"])
            a.update(key=key, signature=signature, deadline=None)
            if auth.credential_sign_in:
                a["origin"] = self._origin(auth)
            self._prepare(db, a, args, valid_until, draft, False)
            return key

    def _prepare(self, db, a, args, valid, draft, revised):
        _require(type(valid) in (int, float) and time.time() < valid < _END)
        _require(draft is None or (type(draft) is str and draft))
        chain = _id()
        a.update(chain=chain, valid=valid, draft=draft, args=args, state="ready", asked=revised, number=0, decision=None, choice=None, approver=None, question=None)
        call, _ = self._call(a, new=True)
        if draft:
            vault = self.host.open().vault
            raw = vault.read(call.owner, draft)
            a["args"] = None
            a["material"] = self.store.seal(raw.decode())
            a["valid"] = min(valid, vault.claim(call.owner, draft, _digest([call.owner, chain]), raw))
        self._refresh(db, a)

    def _arguments(self, a):
        if a["args"] is not None:
            return a["args"]
        body = self.host.open().vault.read(_digest([a["owner"], a["chain"]]), a["draft"])
        _require(self.store.seal(body.decode()) == a["material"])
        return json.loads(body)[2]

    def _prepared(self, a, original, unclaimed):
        _require("item" not in a)
        return self.calls._prepare(a["chain"], self._arguments(a), a["draft"], original, new=unclaimed)

    def _call(self, a, *, new=False):
        tool_trust.bind(self.store, self.host, a, new=new)
        draft, chain = a["draft"], a["chain"]
        # Group issuance has already taken custody before preparation can be retried.
        unclaimed = new and "group" not in a
        original = self.host.open()._check(draft, attempt=None if unclaimed else chain) if draft else None
        call = self._prepared(a, original, unclaimed)
        _require(call.owner == a["owner"] and self.adapter.supports(call.route) and type(self.host.company) is bool)
        evidence = call.proof.record()
        if "group" in a:
            # Qualified identity records can change without changing the
            # envelope. The comparison stamp binds both sets on every review.
            del evidence["work"], evidence["targets"]
        wire = self.store.seal([call.definition, call.payload.decode(), call.owner, self.host.company, evidence])
        if new:
            a["wire"] = wire
            input_reviews.capture(self.store, self.host, a, original)
        _require(wire == a["wire"])
        return call, original

    def _start(self, a, arrived=None):
        if a["deadline"] is None:
            deadline = (time.time() if arrived is None else arrived) + self.wait
            _require(deadline < _END)
            a["deadline"] = deadline

    def _options(self, actor):
        return dict(company=self.host.company, admin=self.host.admin(actor), now=time.time())

    def _reasons(self):
        return self.host.reasons()

    def _assess(self, db, a, call, original):
        chain = a["chain"]
        rows = db["attempts"].copy()
        rows[chain] = dict(state="draft", owner=call.owner, call=call.digest, born=a["born"], deadline=_limit(a), cancelled=False)
        d = _compare(rows, chain, call.owner, call.digest, call.proof)
        source = self._reasons()
        _require(type(source) in (list, tuple))
        restricted, permission, verified = tool_trust.assess(self.store, self.host, db, a, call)
        source = [*source, *self._call_reasons(a, call)]
        reasons = [*source, *permission]
        # Requiring the very approval already given adds no new risk.
        # Keep the requirement in unanswered decisions and retry stamps.
        exact = "team_run" in a.get("inputs", {}) and permission == ["approval"]
        if not exact:
            source.extend(permission)
        _require(all(type(item) is str and item for item in reasons))
        derived, unmatched = input_reviews.assess(self.store, self.host, a, call, original, verified)
        reasons.extend(derived)
        if d.risk in ("possible", "repeat"):
            reasons.append(d.risk)
        if original and "changed" in original.changes:
            reasons.append("changed")
        evidence = [d._stamp, list(source), a.get("input_binding")]
        if "tool_permission" in a:
            evidence.append(a["tool_permission"])
        basis = self.store.seal(evidence)
        risks = derived + unmatched
        # Removing a risk cannot answer an open question. A completed
        # approval still covers a subset of the same exact risks.
        stamp = self.store.seal([basis, risks, "approval"] if exact else [basis, risks])
        if a["approver"] and basis == a.get("basis") and set(risks).issubset(a.get("input_risks", ())):
            stamp = a["stamp"]
        else:
            a.update(basis=basis, input_risks=risks)
        return "wait" if restricted else d.risk, reasons, stamp

    def _refresh(self, db, a, *, preview=None):
        if a["state"] in _DONE | _UNCERTAIN | {"active", "editing"}:
            return None
        call, original = self._call(a)
        if preview is not None:
            # Show final typed arguments without the server's retry identifier.
            supplied = self._arguments(a)
            preview.update({name: value for name, value in json.loads(call.payload).items() if name in supplied})
        risk, reasons, stamp = self._assess(db, a, call, original)
        actor = self.host.authorize().actor
        if reasons:
            a["asked"] = True
        if stamp != a.get("stamp") or (a["approver"] and not self._approved(a, actor, call)):
            a.update(stamp=stamp, approver=None, choice=None, decision=None)
        a.update(risk=risk, reasons=reasons)
        if risk == "wait":
            a.update(state="wait", decision=None)
            return None
        if a["asked"] and not a["approver"]:
            self._start(a)
            a.update(state="review", decision=a["decision"] or _id())
            return None
        if a["question"]:
            if a["choice"]:
                try:
                    self.adapter.answer(a["question"], a["choice"], **self._options(actor))
                except ValueError:
                    a["choice"] = None
            if not a["choice"]:
                a.update(state="service", decision=a["decision"] or _id())
                return None
        a.update(state="ready", decision=None)
        return call

    def view(self, key):
        with self._checked(key, delegate=True) as db:
            a = self._get(db, key, delegate=True)
            preview = {}
            self._refresh(db, a, preview=preview)
            auth, person = self._access(a, delegate=a["state"] == "review")
            question = None
            if a["state"] == "service":
                question = self.adapter.view(a["question"], **self._options(person))
            state = a["state"]
            if state == "review":
                _require(self._eligible(person, auth.actor))
            args = preview if state in ("review", "ready", "service", "wait") else None
            return dict(
                state=state,
                arguments=args,
                **({"item": a["item"]["preview"]} if args is not None and "item" in a else {}),
                question=question,
                decision=a.get("decision") if state in ("review", "service") else None,
                reasons=a.get("reasons", []),
                inputs=a.get("input_facts") if args is not None else None,
                risk=a.get("risk"),
                deadline=a["deadline"],
                expires=_limit(a),
                missing=a.get("missing"),
                choices=["approve", "cancel"] if state == "review" else [],
                service=auth.route.service,
                account=auth.route.account,
                tool=auth.route.tool,
                completion="unknown" if state in _UNCERTAIN else None,
            )

    def answer(self, key, decision, choice):
        with self._checked(key, delegate=True) as db:
            a = self._get(db, key, delegate=True)
            self._refresh(db, a)
            auth, person = self._access(a, delegate=a["state"] == "review")
            if type(decision) is str and type(choice) is str and decision and decision == a.get("decision") and time.time() < _limit(a):
                if a["state"] == "review" and self._eligible(person, auth.actor):
                    if choice == "cancel":
                        _close(db, a, "cancelled")
                        return
                    _require(choice == "approve")
                    a.update(approver=person, decision=None)
                elif a["state"] == "service":
                    self.adapter.answer(a["question"], choice, **self._options(person))
                    a.update(choice=choice, decision=None)
                else:
                    raise ValueError
                self._refresh(db, a)
                return
        raise ValueError("Decision unavailable")

    def _stop(self, key, state):
        with self._write() as db:
            a = self._get(db, key)
            if a["state"] == "active":
                _require(not a["lease"]["out"])
                _release(db, a)
            if a["state"] in _UNCERTAIN and state == "cancelled":
                _hide(a)
                return
            _require(a["state"] not in _DONE | _UNCERTAIN)
            _close(db, a, state)

    def cancel(self, key):
        self._stop(key, "cancelled")

    def edit(self, key):
        self._stop(key, "editing")

    def _origin(self, auth):
        route = auth.route
        return origin_seal(self.store, auth.owner, auth.actor, auth.work, route.connection, route.service, route.destination, route.tool, self.host.company)

    def change_sender(self, key):
        """Retire the previous preparation. Require a separate new review."""
        with self._write() as db:
            auth = self.host.authorize()
            a = db["actions"].get(key)
            _require(a and "scheduled" not in a and auth.credential_sign_in and self._origin(auth) == a.get("origin") and auth.binding != a["owner"])
            self._access({"owner": auth.binding})
            _age(db, a)
            _require(a["state"] in {"ready", "review", "service", "editing", "wait"})
            _close(db, a, "editing")
            a["owner"] = auth.binding

    def replace(self, key, args, valid_until, *, draft=None):
        with self._checked(key, initial="editing", proposed=(args, valid_until, draft)) as db:
            a = self._get(db, key)
            _require(a["state"] == "editing")
            self._prepare(db, a, args, valid_until, draft, True)

    def _exchange(self, db, a, retry):
        if retry:
            _require(a["state"] == "unknown" and a.get("lost") and not a.get("checked") and time.time() < a["protected"])
            call, original = self._call(a)
            risk, _, stamp = self._assess(db, a, call, original)
            if risk == "wait":
                return None
            _require(call.seconds and stamp == a["stamp"])
            _require(a.get("task_choice") == a.get("retry_choice"))
            _require(not a["approver"] or self._approved(a, self.host.authorize().actor, call))
        else:
            call = self._refresh(db, a)
            if not call:
                return None
        answer = None
        if a["question"]:
            answer = self.adapter.answer(a["question"], a["choice"], **self._options(self.host.authorize().actor))
        return call, Exchange(call.route, a["chain"], call.payload, answer, retry, a["number"])

    def _reserve(self, key, retry):
        with self._checked(key, retry=retry) as db:
            a = self._get(db, key)
            result = self._exchange(db, a, retry)
            if not result:
                return None
            call, exchange = result
            chain = a["chain"]
            rows = db["attempts"]
            _require(len(rows) < 1024 or chain in rows)
            until = min(time.time() + 60, _limit(a), a["protected"] if retry else _END)
            lease = dict(token=_id(), until=until, out=False, previous=rows.get(chain))
            lease["from"] = a["state"]
            rows[chain] = dict(owner=call.owner, state="active", until=until, evidence=call.proof.record(), seq=_tick(db))
            a.update(state="active", lease=lease)
            return exchange, lease["token"]

    def _depart(self, key, exchange, token):
        with self._write() as db:
            a = self._get(db, key)
            lease = a.get("lease")
            if not lease or lease["token"] != token or lease["out"]:
                return None
            active = db["attempts"][a["chain"]]
            _release(db, a)
            result = self._exchange(db, a, exchange.retry)
            self._access(a)
            if not result or result[1] != exchange or time.time() >= lease["until"]:
                return None
            call, _ = result
            if not exchange.retry and not exchange.continuation:
                a["protected"] = time.time() + call.seconds
                if "task_choice" in a:
                    # A later identical choice cannot authorize replay.
                    a["retry_choice"] = a["task_choice"]
            lease.update(out=True, previous=None)
            if "item" in a:
                a["valid"] = _limit(a)
            digest = _digest([a["exchange"], exchange.digest]) if exchange.retry else exchange.digest
            a.update(state="active", lease=lease, question=None, choice=None, lost=False, exchange=digest, can_check=call.status is not None)
            db["attempts"][a["chain"]] = active
            return lease["until"]

    def send(self, key, *, retry=False):
        _require(type(retry) is bool)
        reserved = self._reserve(key, retry)
        _require(reserved)
        exchange, token = reserved

        def depart():
            limit = self._depart(key, exchange, token)
            _require(limit and time.time() < limit)

        reply = self.adapter.submit(exchange, before_send=depart)
        return self._finish(key, token, exchange, reply)

    def _finish(self, key, token, exchange, reply):
        arrived = time.time()
        with self._write() as db:
            a = self._get(db, key)
            lease = a.get("lease")
            if not lease or lease["token"] != token or not lease["out"]:
                return a["state"]
            del a["lease"]
            if a.get("scheduled") and exchange.continuation and exchange.continuation["refusal"] and reply.outcome in ("success", "unsent"):
                a["refused"] = True
            if reply.outcome == "success":
                _close(db, a, "success")
            elif reply.outcome == "stale" and "item" in a and not exchange.retry:
                _settle(db, a, "failure")
                a.update(state="checking", decision=None, question=None, choice=None, approver=None)
            elif reply.outcome == "unsent" and not exchange.retry:
                _close(db, a, "failed")
            elif reply.outcome == "expired" and exchange.continuation:
                _close(db, a, "expired", "service")
            else:
                a.update(state="submitted" if reply.outcome == "accepted" else "unknown", lost=reply.outcome == "lost" and time.time() < a["protected"] and not exchange.retry and not exchange.continuation)
                if reply.outcome == "question":
                    try:
                        form = self.adapter.question(reply, number=a["number"] + 1, retry=exchange.retry, now=time.time())
                    except ValueError:
                        pass
                    else:
                        self._start(a, arrived)
                        a.update(question=form, state="service", number=form["number"], decision=_id())
                _settle(db, a, "question" if a["state"] == "service" else "unknown")
                _age(db, a)
            return a["state"]

    def _reference(self, a, call):
        lookup = getattr(self.host, "reference", None)
        if not lookup or not call.status or self.host.allow_status(call.route, call.status.tool) is not True:
            return None
        identity = (call.route, a["chain"], a["exchange"])
        receipt = lookup(*identity)
        if type(receipt) is Receipt and (receipt.route, receipt.handle, receipt.call) == identity and type(receipt.reference) is str and receipt.reference:
            return receipt.reference
        return None

    def status(self, key):
        with self._write() as db:
            a = self._get(db, key)
            if a["state"] not in _UNCERTAIN or a.get("checked") or "args" not in a:
                return
            call, _ = self._call(a)
            reference = self._reference(a, call)
            if not reference:
                return
            target = tool_trust.status(self.store, self.host, db, call)
            a["checked"] = True
            a["check_until"] = min(_limit(a), time.time() + 60)
            a["lost"] = False
            digest = a["exchange"]

        def validate():
            with self._write() as db:
                current = self._get(db, key)
                _require(current.get("exchange") == digest and current["state"] in _UNCERTAIN and "args" in current)
                _require(self._call(current)[0] == call and self._reference(current, call) == reference and time.time() < current["check_until"])
                _require(target == tool_trust.status(self.store, self.host, db, call))

        rule = call.status
        try:
            result = self.calls._transport(call.route).lookup(call.route, rule.tool, {rule.field: reference}, before_send=validate)
            outcome = rule.settle(reference, result)
        except Exception:
            outcome = "unknown"
        with self._write() as db:
            a = self._get(db, key)
            if a["state"] in _UNCERTAIN and a.get("exchange") == digest and "args" in a:
                if outcome in ("success", "failure") and time.time() < a["check_until"]:
                    _close(db, a, "success" if outcome == "success" else "failed")
                else:
                    _hide(a)

    def cleanup(self):
        with self._write() as db:
            _compact(db)

    def forget(self, owner):
        from deerflow.scheduler.final_groups import forget

        with self._write() as db:
            forget(self.store, db, owner)
            if db.get("groups"):
                from deerflow.mcp.send_history import reclaim

                reclaim(db, owner)
            for key, a in list(db["actions"].items()):
                if a["owner"] == owner:
                    if a["state"] == "active" and not a["lease"]["out"]:
                        _release(db, a)
                    del db["actions"][key]
            for chain, row in list(db["attempts"].items()):
                if row.get("owner") == owner:
                    del db["attempts"][chain]
                    if row["state"] in {"failure", "question"}:
                        continue
                    # Keep the comparison age but invalidate old warning stamps.
                    state = "success" if row["state"] == "success" else "unknown"
                    db["attempts"][_id()] = dict(evidence=Evidence(None, None, None).record(), state=state, seq=row["seq"])

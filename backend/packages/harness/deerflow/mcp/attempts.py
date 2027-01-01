"""Durable local decisions. No credential read or remote call holds a writer lock."""

import time
from dataclasses import dataclass
from math import isfinite
from uuid import uuid4

from deerflow.mcp.tool_descriptions import _digest


@dataclass(frozen=True, repr=False)
class Evidence:
    family: str | None
    account: str | None
    scope: str | None
    work: tuple[str, ...] = ()
    targets: tuple[str, ...] = ()

    def separate(self, old):
        if not self.scope or self.scope != old["scope"]:
            return False
        if self.family and old["family"] and self.family != old["family"]:
            return True
        if not self.account or self.account != old["account"] or not self.family or self.family != old["family"]:
            return False
        return any(values and old[key] and set(values).isdisjoint(old[key]) for key, values in (("work", self.work), ("targets", self.targets)))

    def record(self):
        return dict(family=self.family, account=self.account, scope=self.scope, work=list(self.work), targets=list(self.targets))


@dataclass(frozen=True, repr=False)
class Decision:
    risk: str
    _stamp: str


def _require(condition):
    if not condition:
        raise ValueError("Attempt unavailable")


def _sequence(rows):
    return 1 + max((record["seq"] for record in rows.values()), default=0)


def _get(rows, key, owner, call):
    row = rows.get(key)
    _require(row and row["owner"] == owner and row["call"] == call and not row["cancelled"] and time.time() < row["deadline"])
    return row


def _compare(rows, key, owner, call, proof):
    row = _get(rows, key, owner, call)
    _require(row["state"] == "draft")
    risks = []
    now = time.time()
    for ref, other in rows.items():
        state = other["state"]
        if state in ("draft", "failure") or (state == "success" and other["seq"] < row["born"]):
            continue
        if proof.separate(other["evidence"]):
            continue
        if state == "active":
            state = "wait" if now < other["until"] else "unknown"
        risks.append((ref, state, other["seq"]))
    states = {state for _, state, _ in risks}
    risk = "wait" if "wait" in states else "possible" if states - {"success"} else "repeat" if states else "clear"
    return Decision(risk, _digest([key, owner, call, proof.record(), sorted(risks)]))


class Attempts:
    """Only trusted worker code can supply evidence, terminal outcomes or consent."""

    def __init__(self, store):
        self.store = store

    def propose(self, owner, call, proof, deadline, *, approval=False, key=None):
        _require(owner and call and isfinite(deadline) and deadline > time.time())
        key = key or uuid4().hex
        with self.store.write() as rows:
            _require(key not in rows)
            seq = _sequence(rows)
            rows[key] = dict(owner=owner, call=call, evidence=proof.record(), state="draft", deadline=deadline, approval=approval, born=seq, seq=seq, cancelled=False, checked=False, retry=False)
        return key

    def assess(self, key, owner, call, proof):
        with self.store.write() as rows:
            return _compare(rows, key, owner, call, proof)

    def start(self, key, owner, call, proof, decision, seconds, *, payload=None, validate=None):
        with self.store.write() as rows:
            if validate:
                validate()
            current = _compare(rows, key, owner, call, proof)
            row = rows[key]
            _require(current.risk != "wait")
            if row["approval"] or current.risk != "clear" or decision is not None:
                _require(decision == current)
            now = time.time()
            _require(now < row["deadline"])
            row["departed"] = False
            row["origin"] = _sequence(rows)
            row.update(state="active", until=min(now + 60, row["deadline"]), protection=min(now + seconds, row["deadline"]), seq=_sequence(rows), evidence=proof.record(), payload=payload)
        return key

    def finish(self, key, outcome, *, retry=False):
        _require(outcome in ("success", "unsent", "question", "unknown", "lost"))
        with self.store.write() as rows:
            row = rows[key]
            _require(row["state"] == "active" and row["retry"] == retry)
            state = "failure" if outcome == "unsent" and not retry else "success" if outcome == "success" else "question" if outcome == "question" else "unknown"
            row.update(state=state, seq=_sequence(rows), lost=outcome == "lost" and not retry)

    def cancel(self, key, owner):
        with self.store.write() as rows:
            row = rows.get(key)
            _require(row and row["owner"] == owner)
            row["cancelled"] = True

    def claim(self, key, owner, call):
        with self.store.write() as rows:
            row = _get(rows, key, owner, call)
            _require(row["state"] == "unknown" and row["lost"] and not row.get("claim") and time.time() < row["protection"])
            row["claim"] = uuid4().hex
            return row["claim"]

    def retry(self, key, owner, call, claim, *, payload=None, validate=None):
        with self.store.write() as rows:
            row = _get(rows, key, owner, call)
            if validate:
                validate()
            evidence = Evidence(**row["evidence"])
            for ref, other in rows.items():
                if ref != key and other["state"] not in {"failure", "draft"} and other["seq"] > row["origin"]:
                    _require(evidence.separate(other["evidence"]))
            _require(claim and row.get("claim") == claim and row["state"] == "unknown" and row["lost"] and not row["retry"])
            now = time.time()
            _require(now < row["protection"] and row["payload"] == payload)
            row.update(state="active", departed=False, retry=True, seq=_sequence(rows), until=min(now + 60, row["deadline"]), lost=False)

    def depart(self, key, owner, call, retry, validate):
        """Commit a single transport handoff. Call immediately before the first write."""
        with self.store.write() as rows:
            row = _get(rows, key, owner, call)
            _require(row["state"] == "active" and row["retry"] == retry and not row["departed"])
            validate()
            deadline = min(row["until"], row["protection"]) if retry else row["until"]
            _require(time.time() < deadline)
            row["departed"] = True
        _require(time.time() < deadline)

    def status(self, key, owner, call):
        with self.store.write() as rows:
            row = _get(rows, key, owner, call)
            if row["checked"] or not (row["state"] == "unknown" or (row["state"] == "active" and time.time() >= row["until"])):
                return False
            row["checked"] = True
            return True

    def settle(self, key, outcome):
        with self.store.write() as rows:
            row = rows[key]
            _require(row["checked"] and not row.get("settled"))
            row["settled"] = True
            if row["state"] in {"success", "failure"}:
                return
            if outcome == "success" or (outcome == "failure" and not (row["retry"] and row["departed"])):
                row.update(state=outcome, lost=False, seq=_sequence(rows))

    def forget(self, owner):
        """Keep an anonymous uncertainty marker when an owner leaves."""
        with self.store.write() as rows:
            for row in rows.values():
                if row["owner"] == owner:
                    state = "failure" if row["state"] in ("draft", "failure") else "unknown"
                    seq = _sequence(rows)
                    row.clear()
                    row.update(owner=None, state=state, seq=seq, evidence=Evidence(None, None, None).record())

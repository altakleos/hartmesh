"""States of model keys in the Gateway's database: written, read at start, and held for runs.

A state says that a key, or one model through a key, cannot answer for now
(``deerflow.config.key_states``). This module is the only writer of the two
tables (``deerflow.persistence.model_key_states``):

- ``begin``, ``change`` and ``end`` each write the state's row and a record of
  the change in one transaction, then hold the new set of states for runs,
  then log one line. Nothing in the product calls them yet;
- ``load_states`` runs once the company's keys are loaded when the Gateway starts;
- ``end_for_company_keys`` runs inside the transaction that changes the
  company's keys and closes the states of a replaced or deleted key, and of
  models the keys stopped serving.

A provider's key is named by its setting, or, where no setting names it, by
its row (``row:{row}``, the row's own entry's key). Its row carries
``key_digest``, HMAC-SHA256 over the key's value with a key HKDF derives
(label of its own) from ``HARTMESH_PROVIDER_KEYS_SECRET``. It is made when a
state is written and on load, compared only on load, and never leaves this
module: a state survives a restart only while the key keeps the same value.
With no secret, or no value to read, the row has no digest, and the
following start closes it, since a changed key could not be told from the
same one.

Log lines carry the setting or the words ``a company's key``, and leave out
keys, key ids and digests.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import delete, func, select, text

from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV, WrappingKeyInvalid, _secret
from deerflow.config import key_states
from deerflow.config.company_keys import ROW_REF, CompanyKey, Held, KeyRef, key_value, merge
from deerflow.config.key_states import KEY_KINDS, KINDS, NO_STATES, KeyState, States, capped, first_wait, hold_states, next_wait, try_again_in_force
from deerflow.persistence.model_key_states import ModelKeyState, ModelKeyStateEvent

logger = logging.getLogger(__name__)

LABEL = b"hartmesh-model-key-states/v1"
BY = frozenset({"check", "operator", "replaced", "removed"})
COMPANY = "a company's key"


# ── what a row says ───────────────────────────────────────────────────────────


def _utc(moment: datetime | None) -> datetime | None:
    # SQLite gives back the time without its zone; every time written here is UTC.
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


def state_of(row: ModelKeyState) -> KeyState:
    return KeyState(
        key=KeyRef(row.key_kind, row.key_ref),
        model=row.model or None,
        kind=row.kind,
        provider=row.provider,
        began_at=_utc(row.began_at),
        wait=row.wait_minutes,
        due_at=_utc(row.due_at),
        checked_at=_utc(row.checked_at),
    )


def _matching(subject: KeyRef, model: str | None):
    return (ModelKeyState.key_kind == subject.kind) & (ModelKeyState.key_ref == subject.ref) & (ModelKeyState.model == (model or ""))


def _subject_text(state: KeyState | ModelKeyState) -> str:
    key = state.key if isinstance(state, KeyState) else KeyRef(state.key_kind, state.key_ref)
    return key.ref if key.kind == "provider" else COMPANY


def _log(action: str, state: KeyState, *, was: str | None = None) -> None:
    """A single INFO line (setting or ``a company's key``, provider, kind) with no key, id or digest in it."""
    model = f" (model {state.model})" if state.model else ""
    change = f", was {was}" if was else ""
    logger.info("Model key state %s: %s%s at %s is %s%s.", action, _subject_text(state), model, state.provider or "an unknown model provider", state.kind, change)


def _checked(subject: KeyRef, kind: str, model: str | None, by: str) -> None:
    if subject.kind not in ("company", "provider") or kind not in KINDS or by not in BY:
        raise ValueError("unknown key, state or cause")
    if (kind in KEY_KINDS) != (model is None):
        raise ValueError("at_limit and refused are states of a key; not_answering and gone of one model through a key")


# ── digests of a setting's value ──────────────────────────────────────────────


def _digest_keys(environ: Mapping[str, str]) -> tuple[bytes, bytes | None] | None:
    """The current and previous keys of the digest, derived from the store's secrets; None without a usable secret."""
    try:
        current = _secret(environ, WRAPPING_KEY_ENV)
        previous = _secret(environ, PREVIOUS_WRAPPING_KEY_ENV)
    except WrappingKeyInvalid:
        return None
    if current is None:
        return None

    def derive(secret: str) -> bytes:
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=LABEL).derive(secret.encode("utf-8"))

    return derive(current), derive(previous) if previous else None


def _digest(key: bytes, setting: str, value: str) -> str:
    return hmac.new(key, f"{setting}\0{value}".encode(), hashlib.sha256).hexdigest()


def _key_value(subject: KeyRef, config: Any, environ: Mapping[str, str]) -> str | None:
    """What a provider-kind key calls with: its setting's value, or, for a key no setting names, the row's own entry's key."""
    if subject.kind != "provider":
        return None
    if not subject.ref.startswith(ROW_REF):
        return environ.get(subject.ref, "").strip() or None
    refs = getattr(config, "key_ref_of", None)
    for entry in getattr(config, "models", None) or ():
        if callable(refs) and refs(entry.name) == subject and (value := key_value(entry)):
            return value
    return None


def _digest_now(subject: KeyRef, config: Any, environ: Mapping[str, str]) -> str | None:
    keys = _digest_keys(environ)
    value = _key_value(subject, config, environ)
    if keys is None or value is None:
        return None
    return _digest(keys[0], subject.ref, value)


# ── the store ─────────────────────────────────────────────────────────────────


async def _lock(db) -> None:
    # Serialize the writers, even when there is no row yet.
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("LOCK TABLE model_key_states IN SHARE ROW EXCLUSIVE MODE"))
    else:
        await db.execute(text("UPDATE model_key_states SET kind=kind WHERE 0"))


async def snapshot(db) -> States:
    """Every state in the store, with its version: the largest id of the record of changes."""
    version = await db.scalar(select(func.max(ModelKeyStateEvent.id))) or 0
    rows = await db.scalars(select(ModelKeyState))
    return States({state.subject: state for state in map(state_of, rows)}, version)


def _event(db, row: ModelKeyState, action: str, by: str, at: datetime) -> None:
    db.add(ModelKeyStateEvent(key_kind=row.key_kind, key_ref=row.key_ref, model=row.model, kind=row.kind, action=action, by=by, at=at))


async def _ended(db, row: ModelKeyState, by: str, at: datetime) -> KeyState:
    state = state_of(row)
    _event(db, row, "ended", by, at)
    await db.execute(delete(ModelKeyState).where(ModelKeyState.id == row.id))
    return state


def _settle(states: States, began: Iterable[KeyState] = (), ended: Iterable[KeyState] = (), changed: Iterable[tuple[KeyState, str]] = ()) -> None:
    """Hold what was committed, then log each line."""
    hold_states(states.by_subject.values(), version=states.version)
    for state in began:
        _log("began", state)
    for state, was in changed:
        _log("changed", state, was=was)
    for state in ended:
        _log("ended", state)


async def begin(sessions, config: Any, subject: KeyRef, kind: str, *, model: str | None = None, provider: str | None = None, by: str = "check", environ: Mapping[str, str] | None = None) -> KeyState:
    """Begin a state of *subject* (with *model*, a state of that model through it), and hold it.

    Its wait is the first of ``try_again`` in force in *config*'s lists. A
    subject already in a state keeps it as it is: this returns that state.
    """
    _checked(subject, kind, model, by)
    environ = os.environ if environ is None else environ
    times = try_again_in_force(config)
    digest = _digest_now(subject, config, environ)
    now = key_states.clock()
    async with sessions.begin() as db:
        await _lock(db)
        row = await db.scalar(select(ModelKeyState).where(_matching(subject, model)))
        if row is not None:
            return state_of(row)
        wait = first_wait(kind, times)
        row = ModelKeyState(
            id=str(uuid4()),
            key_kind=subject.kind,
            key_ref=subject.ref,
            key_digest=digest,
            model=model or "",
            provider=provider,
            kind=kind,
            began_at=now,
            due_at=now + timedelta(minutes=wait),
            wait_minutes=wait,
            checked_at=now,
        )
        db.add(row)
        _event(db, row, "began", by, now)
        await db.flush()
        began = state_of(row)
        states = await snapshot(db)
    _settle(states, began=[began])
    return began


async def change(sessions, config: Any, subject: KeyRef, kind: str, *, model: str | None = None, by: str = "check") -> KeyState | None:
    """Record one more check that found *subject* still unable to answer; None when it is in no state.

    Finding the same kind twice in a row multiplies the wait by two, capped
    by ``try_again``'s ``longest``; a different kind restarts from its ``first``.
    """
    _checked(subject, kind, model, by)
    times = try_again_in_force(config)
    now = key_states.clock()
    async with sessions.begin() as db:
        await _lock(db)
        row = await db.scalar(select(ModelKeyState).where(_matching(subject, model)))
        if row is None:
            return None
        was = row.kind
        if was == kind:
            wait = next_wait(kind, row.wait_minutes, times)
        else:
            wait = first_wait(kind, times)
            row.kind, row.began_at = kind, now
        row.wait_minutes, row.due_at, row.checked_at = wait, now + timedelta(minutes=wait), now
        _event(db, row, "changed", by, now)
        await db.flush()
        changed = state_of(row)
        states = await snapshot(db)
    _settle(states, changed=[(changed, was)] if was != kind else ())
    return changed


async def end(sessions, subject: KeyRef, *, model: str | None = None, by: str) -> bool:
    """End the state of *subject* (with *model*, of that model through it); False when it is in none."""
    if by not in BY:
        raise ValueError("unknown cause")
    now = key_states.clock()
    async with sessions.begin() as db:
        await _lock(db)
        row = await db.scalar(select(ModelKeyState).where(_matching(subject, model)))
        if row is None:
            return False
        ended = await _ended(db, row, by, now)
        await db.flush()
        states = await snapshot(db)
    _settle(states, ended=[ended])
    return True


async def load_states(sessions, config: Any, *, environ: Mapping[str, str] | None = None) -> None:
    """Read every state into the harness's holder, as a Gateway start does.

    A provider's key keeps its states while it still has the value the digest
    was made of (its setting's, or for a key no setting names, its row's own
    entry's in *config*): under the previous secret, the digest is made again
    under the current one. A key now empty or of another value, or a state
    written with no digest or read with no secret, ends (``replaced``). A wait
    past the longest in force is brought back to it.
    """
    environ = os.environ if environ is None else environ
    keys = _digest_keys(environ)
    times = try_again_in_force(config)
    now = key_states.clock()
    ended: list[KeyState] = []
    async with sessions.begin() as db:
        await _lock(db)
        for row in list(await db.scalars(select(ModelKeyState))):
            if row.key_kind == "provider":
                value = _key_value(KeyRef("provider", row.key_ref), config, environ)
                kept = keys is not None and row.key_digest is not None and value is not None
                if kept and not hmac.compare_digest(row.key_digest, _digest(keys[0], row.key_ref, value)):
                    kept = keys[1] is not None and hmac.compare_digest(row.key_digest, _digest(keys[1], row.key_ref, value))
                    if kept:
                        row.key_digest = _digest(keys[0], row.key_ref, value)
                if not kept:
                    ended.append(await _ended(db, row, "replaced", now))
                    continue
            if row.kind in times and (wait := capped(row.kind, row.wait_minutes, times)) != row.wait_minutes:
                row.wait_minutes = wait
                row.due_at = min(_utc(row.due_at), _utc(row.checked_at or row.began_at) + timedelta(minutes=wait))
                _event(db, row, "changed", "operator", now)
        await db.flush()
        states = await snapshot(db)
    key_states.forget_states()
    _settle(states, ended=ended)


# ── the company's keys ────────────────────────────────────────────────────────

_ABSENT = object()


async def end_for_company_keys(db, before: Mapping[str, str | None], held: Sequence[CompanyKey], providers: Mapping[str, Any], config: Any) -> tuple[list[KeyState], States | None]:
    """End, inside a change to the company's keys, the states it leaves without a subject.

    *before* is each changed key's value at the start of the change (None:
    unreadable), by id; *held* is what runs are built from after it. A key
    gone ends its states (``removed``); a key whose value changed ends them
    (``replaced``); a key that no longer reaches a model ends that model's
    state (``removed``). States of a key no secret opens stay. Returns what ended
    and, when something did, the states to hold once the change is committed.
    """
    await _lock(db)
    rows = list(await db.scalars(select(ModelKeyState).where(ModelKeyState.key_kind == "company")))
    if not rows:
        return [], None
    now = key_states.clock()
    after = {key.id: key for key in held}
    reached: dict[str, set[str]] | None = None
    ended: list[KeyState] = []
    for row in rows:
        key = after.get(row.key_ref)
        if key is None:
            ended.append(await _ended(db, row, "removed", now))
            continue
        if key.key is None:
            continue
        was = before.get(row.key_ref, _ABSENT)
        if was is not _ABSENT and was != key.key:
            ended.append(await _ended(db, row, "replaced", now))
            continue
        if row.model:
            if reached is None:
                reached = _reached(config, held, providers)
            if row.model not in reached.get(row.key_ref, set()):
                ended.append(await _ended(db, row, "removed", now))
    if not ended:
        return [], None
    await db.flush()
    return ended, await snapshot(db)


def _reached(config: Any, held: Sequence[CompanyKey], providers: Mapping[str, Any]) -> dict[str, set[str]]:
    """The models each company key reaches in the list *held* gives, by id: the identifiers its entries send."""
    merged = merge(config, Held(tuple(held), dict(providers), -1), NO_STATES)
    found: dict[str, set[str]] = {}
    for model in merged.models:
        ref = merged.key_ref_of(model.name)
        if ref is not None and ref.kind == "company":
            found.setdefault(ref.ref, set()).add(merged.model_id_of(model.name))
    return found


def settle_company_change(ended: Sequence[KeyState], states: States | None) -> None:
    """After a change to the company's keys is committed: hold the states it left, and log each that ended."""
    if states is not None:
        _settle(states, ended=ended)


# ── what another process reads ────────────────────────────────────────────────


def read_states(session) -> tuple[States, frozenset[tuple[KeyRef, str | None]]]:
    """Every state, read through a synchronous session (``cn models``), and those a restart ends.

    The second: states of a provider's key written with no digest, since the
    Gateway had no secret.
    """
    version = session.scalar(select(func.max(ModelKeyStateEvent.id))) or 0
    rows = list(session.scalars(select(ModelKeyState).order_by(ModelKeyState.began_at, ModelKeyState.id)))
    states = [state_of(row) for row in rows]
    unsealed = frozenset(state.subject for state, row in zip(states, rows, strict=True) if row.key_kind == "provider" and row.key_digest is None)
    return States({state.subject: state for state in states}, version), unsealed

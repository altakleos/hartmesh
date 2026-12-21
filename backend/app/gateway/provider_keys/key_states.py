"""States of model keys in the Gateway's database: written, read at start, and held for runs.

A state says that a key, or one model through a key, cannot answer for now
(``deerflow.config.key_states``). This module is the only writer of the two
tables (``deerflow.persistence.model_key_states``):

- ``begin``, ``change`` and ``end`` each write the state's row and a record of
  the change in one transaction, then hold the new set of states for runs,
  then log one line. Their only caller is the probe module (``model_checks``);
- ``refresh`` holds what another process wrote (``cn models check``, through
  ``end_now``), at each run's admission;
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

import asyncio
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
from deerflow.persistence.company_models import CompanyModelKey
from deerflow.persistence.model_key_states import ModelKeyNote, ModelKeyState, ModelKeyStateEvent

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
        record_id=row.id,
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


def _subject_text(state: KeyState | ModelKeyState | KeyRef) -> str:
    if isinstance(state, KeyRef):
        key = state
    else:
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


def value_in(config: Any, subject: KeyRef) -> str | None:
    """The key value *config*'s entries call *subject* with; None when no entry of it carries one."""
    refs = getattr(config, "key_ref_of", None)
    for entry in getattr(config, "models", None) or ():
        if callable(refs) and refs(entry.name) == subject and (value := key_value(entry)):
            return value
    return None


def _live_config() -> Any:
    from deerflow.config.app_config import get_app_config

    return get_app_config()


async def _warm() -> None:
    """The first merge after a change of the states, done in a worker thread as ``company.warm`` does."""
    from app.gateway.provider_keys import company

    await company.warm()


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


async def begin(
    sessions,
    config: Any,
    subject: KeyRef,
    kind: str,
    *,
    model: str | None = None,
    provider: str | None = None,
    by: str = "check",
    environ: Mapping[str, str] | None = None,
    at: datetime | None = None,
) -> KeyState | None:
    """Begin a state of *subject* (with *model*, a state of that model through it), and hold it.

    *config* is the configuration the failed call was built from: the key's
    value is read there, never from the environment, and compared with the
    value in force under the lock (a company key's with the store's, under
    the company keys' lock first). When the value has changed since, the state
    would fall on a key nobody found failing: nothing begins and this returns
    None. Its wait is the first of ``try_again`` in force in *config*'s lists;
    it begins at *at*, the check's own time, else now. A subject already in a
    state keeps it as it is: this returns that state.
    """
    _checked(subject, kind, model, by)
    environ = os.environ if environ is None else environ
    times = try_again_in_force(config)
    now = key_states.clock() if at is None else at
    async with sessions.begin() as db:
        digest = await _locked_with_value(db, config, subject, environ)
        if digest is _CHANGED:
            logger.info("Model key state not begun: %s changed after the call that found it failing.", _subject_text(subject))
            return None
        began, new = await _began(db, subject, kind, model, provider, digest, by, now, times)
        if not new:
            return began
        states = await snapshot(db)
    _settle(states, began=[began])
    await _warm()
    return began


# What ``_locked_with_value`` gives when the key no longer has the value the failed call was made with.
_CHANGED = object()


async def _locked_with_value(db, config: Any, subject: KeyRef, environ: Mapping[str, str]) -> Any:
    """Take the locks a state's writer takes, then compare *subject*'s value in *config* with the one in force.

    The company keys' lock, then the states', for a company key: the order
    every change of the company keys takes; the states' alone for a
    provider's key. The value in force is read under them: a company key's
    in the store, a provider's key in the configuration the next message is
    built with. Gives ``_CHANGED`` when the two differ, else the digest to
    keep (a provider's key under a secret; else None).
    """
    from app.gateway.provider_keys import company

    called = value_in(config, subject)
    if subject.kind == "company":
        await company._lock(db)
        stored_key = await db.scalar(select(CompanyModelKey).where(CompanyModelKey.id == subject.ref))
        current = company._value(stored_key, company.cipher()) if stored_key is not None else None
        await _lock(db)
        if called is None or current != called:
            return _CHANGED
        # A slow probe of an obsolete URL must not pause a new one even
        # when the administrator supplied identical key material.
        return _CHANGED if config.company_destination(subject.ref) != stored_key.address else None
    await _lock(db)
    if value_in(await asyncio.to_thread(_live_config), subject) != called:
        return _CHANGED
    keys = _digest_keys(environ)
    return _digest(keys[0], subject.ref, called) if keys is not None and called is not None else None


async def _began(db, subject: KeyRef, kind: str, model: str | None, provider: str | None, digest: str | None, by: str, now: datetime, times) -> tuple[KeyState, bool]:
    """Write a state of *subject* and its record, under the locks; a subject already in one keeps it (False)."""
    row = await db.scalar(select(ModelKeyState).where(_matching(subject, model)))
    if row is not None:
        return state_of(row), False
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
    return state_of(row), True


async def change_kind(
    sessions,
    config: Any,
    subject: KeyRef,
    kind: str,
    *,
    ended_model: str | None,
    model: str | None,
    provider: str | None,
    by: str = "check",
    at: datetime | None = None,
    seen: datetime | None = None,
    environ: Mapping[str, str] | None = None,
) -> KeyState | None:
    """End *subject*'s state of the other scope (with *ended_model*) and begin one of *kind* (with *model*), in one transaction.

    A recheck that finds a key's state is about one model alone, or a
    model's about the whole key. Both happen or neither: a process stopped
    between them would lose the key's state and never begin the model's.
    With *seen*, as for ``change``: nothing changes once another probe moved
    the state on, and this returns None. The new state begins only while the
    key keeps the value *config* gave the check (as ``begin``); otherwise the
    old one still ends. Returns the state begun, or None.
    """
    if by not in BY:
        raise ValueError("unknown cause")
    _checked(subject, kind, model, by)
    environ = os.environ if environ is None else environ
    times = try_again_in_force(config)
    now = key_states.clock() if at is None else at
    async with sessions.begin() as db:
        digest = await _locked_with_value(db, config, subject, environ)
        row = await db.scalar(select(ModelKeyState).where(_matching(subject, ended_model)))
        if row is None or _moved_on(row, seen):
            return None
        ended = await _ended(db, row, by, now)
        began, new = (None, False) if digest is _CHANGED else await _began(db, subject, kind, model, provider, digest, by, now, times)
        await db.flush()
        states = await snapshot(db)
    _settle(states, began=[began] if new else [], ended=[ended])
    await _warm()
    return began


def _moved_on(row: ModelKeyState, seen: datetime | None) -> bool:
    """Whether a recheck requested for the due time *seen* comes after another probe already moved *row* on."""
    if seen is None or _utc(row.due_at) == _utc(seen):
        return False
    logger.info("Model key state left as it is: %s was checked again meanwhile.", _subject_text(row))
    return True


async def change(sessions, config: Any, subject: KeyRef, kind: str, *, model: str | None = None, by: str = "check", at: datetime | None = None, seen: datetime | None = None) -> KeyState | None:
    """Record one more check that found *subject* still unable to answer; None when it is in no state.

    Finding the same kind twice in a row multiplies the wait by two, capped
    by ``try_again``'s ``longest``; a different kind restarts from its ``first``.
    The check's own time is *at*, else now. With *seen*, the due time the
    check was requested for, nothing changes once the row has another (a
    second probe of the same pause): this returns None.
    """
    _checked(subject, kind, model, by)
    times = try_again_in_force(config)
    now = key_states.clock() if at is None else at
    async with sessions.begin() as db:
        await _lock(db)
        row = await db.scalar(select(ModelKeyState).where(_matching(subject, model)))
        if row is None or _moved_on(row, seen):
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
    await _warm()
    return changed


async def end(sessions, subject: KeyRef, *, model: str | None = None, by: str, at: datetime | None = None, seen: datetime | None = None, probe: key_states.CheckTarget | None = None) -> bool:
    """End the state of *subject* (with *model*, of that model through it); False when it is in none.

    With *seen*, as for ``change``: False once another probe moved it on.
    """
    if by not in BY:
        raise ValueError("unknown cause")
    now = key_states.clock() if at is None else at
    async with sessions.begin() as db:
        if probe is None:
            await _lock(db)
        elif await _locked_with_value(db, probe.config, subject, os.environ) is _CHANGED:
            return False
        row = await db.scalar(select(ModelKeyState).where(_matching(subject, model)))
        if row is None or _moved_on(row, seen):
            return False
        if probe is not None and (probe.observed is None or probe.observed.record_id != row.id or probe.observed != state_of(row)):
            return False
        ended = await _ended(db, row, by, now)
        await db.flush()
        states = await snapshot(db)
    _settle(states, ended=[ended])
    await _warm()
    return True


# ── notes ─────────────────────────────────────────────────────────────────────

NOTE_WORDS = "refuses, reason unknown"


def _note_matching(subject: KeyRef):
    return (ModelKeyNote.key_kind == subject.kind) & (ModelKeyNote.key_ref == subject.ref)


async def _noted_keys(db) -> dict[KeyRef, str]:
    return {KeyRef(kind, ref): uid for kind, ref, uid in await db.execute(select(ModelKeyNote.key_kind, ModelKeyNote.key_ref, ModelKeyNote.id))}


def _log_note(action: str, subject: KeyRef, status: int | None = None, code: str | None = None) -> None:
    found = f" (HTTP {status if status is not None else 'none'}, code {code or 'none'})" if action == "noted" else ""
    logger.info("Model key %s: %s %s%s.", action, _subject_text(subject), NOTE_WORDS, found)


async def note(sessions, config: Any, subject: KeyRef, *, model: str, provider: str | None, status: int | None, code: str | None, at: datetime | None = None, environ: Mapping[str, str] | None = None) -> bool:
    """Note *subject* as refusing for no known reason; whether a note was written (a key already noted keeps its own).

    A note is no state: nothing is held for runs but the key itself, so that
    the next answer through it ends the note. As ``begin``, it is written only
    while the key has the value *config* gave the failed probe.
    """
    if subject.kind not in ("company", "provider"):
        raise ValueError("unknown key")
    environ = os.environ if environ is None else environ
    now = key_states.clock() if at is None else at
    async with sessions.begin() as db:
        digest = await _locked_with_value(db, config, subject, environ)
        if digest is _CHANGED:
            return False
        if await db.scalar(select(ModelKeyNote.id).where(_note_matching(subject))) is not None:
            return False
        db.add(ModelKeyNote(id=str(uuid4()), key_kind=subject.kind, key_ref=subject.ref, key_digest=digest, model=model, provider=provider, began_at=now, status=status, code=code))
        await db.flush()
        keys_noted = await _noted_keys(db)
    key_states.hold_notes(keys_noted)
    _log_note("noted", subject, status, code)
    return True


async def end_note(sessions, subject: KeyRef, *, probe: key_states.CheckTarget | None = None) -> bool:
    """End *subject*'s note, after an answer through it; False when it had none."""
    async with sessions.begin() as db:
        condition = _note_matching(subject)
        if probe is None:
            await _lock(db)
        else:
            if probe.note_id is None or await _locked_with_value(db, probe.config, subject, os.environ) is _CHANGED:
                return False
            condition &= ModelKeyNote.id == probe.note_id
        result = await db.execute(delete(ModelKeyNote).where(condition))
        keys_noted = await _noted_keys(db)
    key_states.hold_notes(keys_noted)
    if result.rowcount:
        _log_note("note ended", subject)
    return bool(result.rowcount)


def end_note_now(session, subject: KeyRef) -> bool:
    """``end_note`` through a synchronous session in another process (``cn models check``)."""
    _lock_now(session, "model_key_states", "kind")
    return bool(session.execute(delete(ModelKeyNote).where(_note_matching(subject))).rowcount)


def read_notes(session) -> list[ModelKeyNote]:
    """Every note, oldest first, through a synchronous session (``cn models``)."""
    return list(session.scalars(select(ModelKeyNote).order_by(ModelKeyNote.began_at, ModelKeyNote.id)))


async def load_states(sessions, config: Any, *, environ: Mapping[str, str] | None = None) -> None:
    """Read every state into the harness's holder, as a Gateway start does.

    A provider's key keeps its states while it still has the value the digest
    was made of (its setting's, or for a key no setting names, its row's own
    entry's in *config*): under the previous secret, the digest is made again
    under the current one. A key now empty or of another value, or a state
    written with no digest or read with no secret, ends (``replaced``). A
    state of a company key the store no longer has (removed, or deleted by the
    move at a start) ends (``removed``), whether or not a secret opens the
    store. A wait past the longest in force is brought back to it.
    """
    environ = os.environ if environ is None else environ
    keys = _digest_keys(environ)
    times = try_again_in_force(config)
    now = key_states.clock()
    ended: list[KeyState] = []
    async with sessions.begin() as db:
        await _lock(db)
        companys = set(await db.scalars(select(CompanyModelKey.id)))
        for row in list(await db.scalars(select(ModelKeyState))):
            if row.key_kind == "company" and row.key_ref not in companys:
                ended.append(await _ended(db, row, "removed", now))
                continue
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
        # Notes end with their key as states do: a company key gone, a provider's key of another value.
        notes_ended: list[KeyRef] = []
        for row in list(await db.scalars(select(ModelKeyNote))):
            subject = KeyRef(row.key_kind, row.key_ref)
            if row.key_kind == "company":
                kept = row.key_ref in companys
            else:
                value = _key_value(subject, config, environ)
                kept = keys is not None and row.key_digest is not None and value is not None
                if kept and not hmac.compare_digest(row.key_digest, _digest(keys[0], row.key_ref, value)):
                    kept = keys[1] is not None and hmac.compare_digest(row.key_digest, _digest(keys[1], row.key_ref, value))
                    if kept:
                        row.key_digest = _digest(keys[0], row.key_ref, value)
            if not kept:
                await db.delete(row)
                notes_ended.append(subject)
        await db.flush()
        states = await snapshot(db)
        keys_noted = await _noted_keys(db)
    key_states.forget_states()
    _settle(states, ended=ended)
    key_states.hold_notes(keys_noted)
    for subject in notes_ended:
        _log_note("note ended", subject)


async def refresh(sessions) -> bool:
    """Hold the store's states when another process wrote since this one held them; whether anything was read.

    Called at each run's admission. Only the version is read when nothing
    changed. What changed is logged as this process's own writes are: one
    line for each state that began, changed or ended.
    """
    held = key_states.held_states()
    async with sessions() as db:
        version = await db.scalar(select(func.max(ModelKeyStateEvent.id))) or 0
        if version <= held.version:
            return False
        states = await snapshot(db)
    held = key_states.held_states()
    if not hold_states(states.by_subject.values(), version=states.version):
        # This process held as new or newer meanwhile, and logged it itself.
        return False
    before = held.by_subject
    for subject, state in states.by_subject.items():
        if subject not in before:
            _log("began", state)
        elif before[subject].kind != state.kind:
            _log("changed", state, was=before[subject].kind)
    for subject, state in before.items():
        if subject not in states.by_subject:
            _log("ended", state)
    await _warm()
    return True


# ── the company's keys ────────────────────────────────────────────────────────

_ABSENT = object()


async def end_for_company_keys(db, before: Mapping[str, str | None], held: Sequence[CompanyKey], providers: Mapping[str, Any], config: Any, *, relocated: str | None = None) -> tuple[list[KeyState], States | None, dict[KeyRef, str] | None]:
    """End, inside a change to the company's keys, the states and notes it leaves without a subject.

    *before* is each changed key's value at the start of the change (None:
    unreadable), by id; *held* is what runs are built from after it. A key
    gone ends its states (``removed``); a key whose value changed ends them
    (``replaced``); a key that no longer reaches a model ends that model's
    state (``removed``). A key gone or of another value ends its note too.
    States of a key no secret opens stay. Returns what ended and, when
    something did, the states and the noted keys to hold once the change is
    committed.
    """
    await _lock(db)
    after = {key.id: key for key in held}
    notes = None
    for row in list(await db.scalars(select(ModelKeyNote).where(ModelKeyNote.key_kind == "company"))):
        key = after.get(row.key_ref)
        was = before.get(row.key_ref, _ABSENT)
        if key is None or row.key_ref == relocated or (key.key is not None and was is not _ABSENT and was != key.key):
            await db.delete(row)
            notes = True
    if notes:
        await db.flush()
        notes = await _noted_keys(db)
    rows = list(await db.scalars(select(ModelKeyState).where(ModelKeyState.key_kind == "company")))
    if not rows:
        return [], None, notes
    now = key_states.clock()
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
        if row.key_ref == relocated or (was is not _ABSENT and was != key.key):
            ended.append(await _ended(db, row, "replaced", now))
            continue
        if row.model:
            if reached is None:
                reached = _reached(config, held, providers)
            if row.model not in reached.get(row.key_ref, set()):
                ended.append(await _ended(db, row, "removed", now))
    if not ended:
        return [], None, notes
    await db.flush()
    return ended, await snapshot(db), notes


def _reached(config: Any, held: Sequence[CompanyKey], providers: Mapping[str, Any]) -> dict[str, set[str]]:
    """The models each company key reaches in the list *held* gives, by id: the identifiers its entries send."""
    merged = merge(config, Held(tuple(held), dict(providers), -1), NO_STATES)
    found: dict[str, set[str]] = {}
    for model in merged.models:
        ref = merged.key_ref_of(model.name)
        if ref is not None and ref.kind == "company":
            found.setdefault(ref.ref, set()).add(merged.model_id_of(model.name))
    return found


def settle_company_change(ended: Sequence[KeyState], states: States | None, notes: Mapping[KeyRef, str] | None = None) -> None:
    """After a change to the company's keys is committed: hold the states and notes it left, and log each state that ended."""
    if states is not None:
        _settle(states, ended=ended)
    if notes is not None:
        key_states.hold_notes(notes)


async def checked_again(sessions, state_id: str) -> tuple[KeyState, States] | None:
    """The entry *state_id* names, and every entry the store holds beside it; None when it holds no such entry."""
    async with sessions() as db:
        asked = await db.get(ModelKeyState, state_id)
        if asked is None:
            return None
        return state_of(asked), await snapshot(db)


async def noted_key(sessions, note_id: str) -> KeyRef | None:
    """The key the note *note_id* is about; None when there is no such note."""
    async with sessions() as db:
        row = await db.get(ModelKeyNote, note_id)
        return None if row is None else KeyRef(row.key_kind, row.key_ref)


# ── what another process reads and writes ─────────────────────────────────────


def _lock_now(session, table: str, column: str) -> None:
    """The writers' lock of *table*, taken through a synchronous session."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text(f"LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE"))
    else:
        session.execute(text(f"UPDATE {table} SET {column}={column} WHERE 0"))


def end_now(session, subject: KeyRef, *, model: str | None = None, by: str = "operator", at: datetime | None = None) -> KeyState | None:
    """``end`` through a synchronous session in another process (``cn models check``); the state ended, or None.

    It takes the company keys' lock, then the states', as the Gateway's
    writers do, and writes the record of the change: its id is the version
    the Gateway reads at its next run's admission, when it holds the states
    again and logs the line.
    """
    if by not in BY:
        raise ValueError("unknown cause")
    now = key_states.clock() if at is None else at
    _lock_now(session, "company_model_keys", "version")
    _lock_now(session, "model_key_states", "kind")
    row = session.scalar(select(ModelKeyState).where(_matching(subject, model)))
    if row is None:
        return None
    state = state_of(row)
    _event(session, row, "ended", by, now)
    session.execute(delete(ModelKeyState).where(ModelKeyState.id == row.id))
    session.flush()
    return state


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

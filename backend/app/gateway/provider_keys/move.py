"""Keys and models a previous release saved, moved once into the company's key store.

An earlier release kept model keys in two places: a key saved under "Provider
keys" (``provider_keys``, one per environment setting, applied by rendering the
configuration again) and the models the ``/api/managed-models`` routes stored
(``managed-models/catalog.enc`` in the runtime home, sealed with the ``key``
file beside it). This release keeps every model key in the company's store. The
Gateway moves both there when it starts: after the migrations and the rewrap of
the company store, before the store is read into the holder. It is not a
migration: only the Gateway knows the secret the store is sealed with.

A ``provider_keys`` row for a model provider's setting becomes a
``company_model_keys`` row at each model provider that setting's rows name (one
setting can name two, as Volcengine's does), with ``setting`` set and those
rows on it: each under its name, with the fields the lists gave it. ``first``
is set where the deployment's own environment also has a key for the setting,
so the stored key is tried before the environment's, as the earlier release
applied it. Where the environment has none, the named rows alone list them.
A deployment on an operator file of the earlier form never applied stored keys;
its keys are moved with no models. Rows for search settings are not moved, nor
is a setting whose value another setting's key already has at one of its
providers (``_held_back``): a key stands for one setting.

Each saved model becomes a named model of a company key at its model provider,
or at its address for a custom one, with the entry
``ManagedModel.runtime_config()`` gives, without the key. A disabled model is
marked ``off``; a disabled model with no key is dropped. A model this release
cannot build, or whose provider the catalogue lacks, stays in the file. A key
whose ciphertext no longer opens is moved sealed, marked ``unreadable``.

``_equal`` decrypts each row as ``company.change`` does: a value already held
at that provider (or address) gets the models on that row. Everything is
written in one transaction, which also records each saved model written, by
name and revision (``company_moved_models``), and deletes the moved
``provider_keys`` rows; their events stay. A row that changed or went since it
was read rolls the transaction back. Only once it is committed are the moved
models taken out of ``catalog.enc``, which is removed when empty, and the
``key`` file after it. A later start that finds a recorded model still in the
file only takes it out: what an administrator did to its key since stays.

Without the wrapping secret nothing moves: the file still serves the saved
models, and no key can be added until the secret is set. While a key saved
under "Provider keys" (``unopened``) or a company key (``shut``) opens under
neither secret, the saved models stay in their file too, so their keys are
not sealed under a secret that may be the wrong one (``waiting_reason``).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Iterable, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select

from app.gateway.provider_keys import company, key_states
from app.gateway.provider_keys.cipher import PREVIOUS_WRAPPING_KEY_ENV, WRAPPING_KEY_ENV, ProviderKeyCipher, UnreadableProviderKey, WrappingKeyInvalid
from app.gateway.provider_keys.company import Actor, binding, load, read_key, rewrap
from app.gateway.provider_keys.discovery import ProbeError, address
from app.gateway.provider_keys.key_states import load_states
from app.gateway.provider_keys.model_choices import convert_moved_marks, load_choices
from app.gateway.provider_keys.profile import ProfileRenderer
from app.gateway.provider_keys.service import CONFIG_PATH_ENV, ProviderKeyService, setting_rows
from deerflow.config import company_keys
from deerflow.config.key_states import held_states
from deerflow.config.managed_models import ManagedModelStore
from deerflow.config.model_choices import held_choices
from deerflow.config.saved_model_kinds import ADDRESS
from deerflow.persistence.company_models import CompanyKey, CompanyModelEvent, CompanyModelKey, CompanyMovedModel
from deerflow.persistence.provider_keys import ProviderKeyEventRow, ProviderKeyRepository, ProviderKeyRow

logger = logging.getLogger(__name__)

MOVED = "moved"
# Who the keys' history (``company_model_events``) names for the move: no
# administrator made it. A moved key's ``added_by`` is who saved it, or "".
MOVER = Actor("gateway-move", "Moved from an earlier release")


@dataclass
class _Moving:
    """A key to write: where it goes, its value, and the models it brings."""

    provider: str | None
    address: str
    key: str | None = field(repr=False)
    # The value as the previous release sealed it, when it no longer opens.
    sealed: str | None = field(default=None, repr=False)
    setting: str | None = None
    first: bool = False
    models: list[dict[str, Any]] = field(default_factory=list)
    added_at: datetime | None = None
    # The administrator who saved the key, as "Provider keys" recorded them; "" for nobody (a saved model).
    added_by: str = ""
    added_by_id: str = ""
    # A saved model's (name, revision): recorded once written, skipped after.
    record: tuple[str, str | None] | None = None


class _NotReadBack(Exception):
    """What was written does not read back as it was meant: nothing is kept."""


class _ChangedMeanwhile(Exception):
    """A ``provider_keys`` row changed or went while it was being moved: nothing is kept."""


def unopened(cipher: ProviderKeyCipher, stored: Mapping[str, str], marked: Iterable[str]) -> list[str]:
    """The settings whose key saved under "Provider keys" neither the current nor the previous secret opens.

    *stored* maps each ``provider_keys`` setting to its ciphertext; *marked*
    names the moved keys still marked ``unreadable``. While any is left, the
    saved models stay in their file: moved, their keys would be sealed under a
    secret that may not be the one the keys were saved under.
    """
    found = set(marked)
    for variable, ciphertext in stored.items():
        try:
            cipher.unwrap(variable, ciphertext)
        except UnreadableProviderKey:
            found.add(variable)
    return sorted(found)


def shut(rows: Iterable[CompanyKey], wrapper: ProviderKeyCipher | None) -> tuple[list[str], list[str]]:
    """The company keys *wrapper* does not open, moved keys marked ``unreadable`` among them.

    By setting for a key that has one, and by provider or address for one that
    has none. Without a secret nothing can be told, beyond the marks.
    """
    closed = [row for row in rows if row.unreadable or (wrapper is not None and read_key(row, wrapper) is None)]
    return sorted({row.setting for row in closed if row.setting}), sorted({row.provider or row.address for row in closed if not row.setting})


def waiting_reason(settings: list[str], places: list[str]) -> str:
    """Why the saved models stay in their file while keys no secret opens are left, and what lets them move."""
    keys, ways = [], []
    if settings:
        keys.append(f"the key saved under Provider keys for {', '.join(settings)}")
        ways.append("remove a setting's key under Provider keys")
    if places:
        keys.append(f"the company key for {', '.join(places)}")
        ways.append("remove a company key under the company keys (/api/company-model-keys)")
    return (
        f"The saved models stay in their file while neither {WRAPPING_KEY_ENV} nor {PREVIOUS_WRAPPING_KEY_ENV} opens {' or '.join(keys)}: "
        f"moved now, their keys would be sealed under a secret that may be the wrong one. Give the secret those keys were sealed under as "
        f"{PREVIOUS_WRAPPING_KEY_ENV}, or {' or '.join(ways)}; the next start moves them."
    )


def _remove(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.error("model keys: %s could not be removed (%s); the next start tries again", path.name, type(exc).__name__)


def _drop(store: ManagedModelStore, taken: set[tuple[str, str | None]]) -> bool:
    """Take the moved models out of ``catalog.enc``; True once it and ``key`` are both gone."""
    try:
        return store.drop(taken, remove=_remove)
    except (OSError, ValueError) as exc:
        logger.error("saved models: the moved models could not be taken out of their file (%s); the next start tries again", type(exc).__name__)
        return False


# Why a key saved under "Provider keys", or a saved model, is still where the
# earlier release kept it, as ``cn models`` lists it (``unmoved``).
NO_PROVIDER = "this installation lacks a model provider its rows name"
NO_PROVIDER_MODEL = "it names a model provider this installation does not have"
UNBUILT = "this release cannot build it"
HELD = "another setting's company key already holds its value"
NO_SECRET = f"{WRAPPING_KEY_ENV} is not set, and the Gateway start after it is set moves it"
SHUT = "a key neither secret opens holds the saved models in their file"
UNREADABLE = "the saved-models file cannot be read"
NEXT_START = "the Gateway moves it when it starts; if it could not, its log says why"


def _model_variables(renderer: ProfileRenderer, stored: Mapping[str, Any]) -> list[str]:
    return [provider.variable for provider in renderer.providers if provider.kind == "models" and provider.variable in stored]


def _places(renderer: ProfileRenderer, environ: Mapping[str, str], variables: list[str], catalog: Mapping[str, Any]) -> tuple[dict[str, list[tuple[str, str, list[dict[str, Any]]]]], list[str]]:
    """Each setting's (provider, address, rows) at every model provider its rows name, and the settings whose rows name one this installation does not have."""
    # The rows each setting brought, as the earlier release rendered them with
    # its stored keys; none where it did not apply them.
    layered = renderer.pin_model_inputs(environ)
    rows = setting_rows(renderer, environ, variables, applying=layered or renderer.operator_models_file(environ) is None)
    places: dict[str, list[tuple[str, str, list[dict[str, Any]]]]] = {}
    undescribed: list[str] = []
    for variable in variables:
        found = []
        for provider_id, named in rows[variable].items():
            provider = catalog.get(provider_id)
            try:
                where = address(provider.address) if provider is not None else None
            except ProbeError:
                where = None
            if where is None:
                break
            found.append((provider_id, where, named))
        if found and len(found) == len(rows[variable]):
            places[variable] = found
        else:
            undescribed.append(variable)
    return places, undescribed


def _settings(places: Mapping[str, list[tuple[str, str, list[dict[str, Any]]]]], environ: Mapping[str, str], stored: Mapping[str, Any], old: ProviderKeyCipher, setters: Mapping[str, str]) -> tuple[list[_Moving], dict[str, str]]:
    """The keys saved under "Provider keys" for the settings in *places*, and each one's ciphertext as read."""
    movings: list[_Moving] = []
    moved: dict[str, str] = {}
    for variable, found in places.items():
        saved = stored[variable]
        try:
            key = old.unwrap(variable, saved.ciphertext).key
        except UnreadableProviderKey:
            key = None
        seeded = bool(environ.get(variable, "").strip())
        for provider_id, where, named in found:
            movings.append(
                _Moving(
                    provider_id,
                    where,
                    key,
                    None if key is not None else saved.ciphertext,
                    variable,
                    seeded,
                    named,
                    added_at=saved.changed_at,
                    added_by=saved.changed_by or "",
                    added_by_id=setters.get(variable, ""),
                )
            )
        moved[variable] = saved.ciphertext
    return movings, moved


async def _setters(sessions, variables: list[str]) -> dict[str, str]:
    """The account that last saved each setting's key under "Provider keys", from that store's history (``provider_key_events``)."""
    if not variables:
        return {}
    async with sessions() as db:
        query = select(ProviderKeyEventRow.variable, ProviderKeyEventRow.actor_id).where(ProviderKeyEventRow.variable.in_(variables), ProviderKeyEventRow.action.in_(("added", "replaced"))).order_by(ProviderKeyEventRow.occurred_at)
        return {variable: actor_id for variable, actor_id in await db.execute(query)}


def dropped(model) -> bool:
    """A disabled preset model saved with no key: it was never called, and there is no key to keep it with.

    The move writes nothing for it and takes it out with the file. A
    disabled ``openai-compatible`` model moves, with its off mark.
    """
    return not model.enabled and model.provider != ADDRESS and not (model.api_key and model.api_key.get_secret_value())


def _saved_models(store: ManagedModelStore, catalog: Mapping[str, Any]) -> tuple[list[_Moving], set[tuple[str, str | None]] | None]:
    """The keys of the saved models, and the (name, revision) of each model taken from the file; None leaves the file alone."""
    if not store.path.exists():
        return [], None
    try:
        records = store.list()
    except ValueError:
        logger.error("saved models: the saved models cannot be read, so they stay where they are")
        return [], None
    movings, taken, staying = _sort_saved(records, catalog)
    for model in records:
        if dropped(model):
            logger.warning("saved models: %s is disabled and has no key, so it is dropped", model.name)
    for name, reason in staying:
        logger.warning("saved models: %s stays where it is: %s", name, reason)
    return movings, taken


def _sort_saved(records: list, catalog: Mapping[str, Any]) -> tuple[list[_Moving], set[tuple[str, str | None]], list[tuple[str, str]]]:
    """The keys of the saved models, the (name, revision) of each taken from the file, and each one that stays with why."""
    movings: list[_Moving] = []
    taken: set[tuple[str, str | None]] = set()
    staying: list[tuple[str, str]] = []
    for place, model in enumerate(records):
        if dropped(model):
            taken.add((model.name, model.revision))
            continue
        try:
            runtime = model.runtime_config()
        except ValueError:
            staying.append((model.name, UNBUILT))
            continue
        entry = runtime.model_dump(mode="json", exclude_unset=True)
        key = entry.pop("api_key")
        entry.pop("name", None)
        named: dict[str, Any] = {"id": model.model, "name": model.name, "entry": entry, "place": place}
        if not model.enabled:
            named["off"] = True
        if model.provider == ADDRESS:
            provider_id = None
            try:
                where = address(model.base_url)
            except ProbeError:
                # An address the company keys screen would refuse (plain HTTP):
                # it is moved as written, and answers as it did.
                where = model.base_url
        else:
            provider_id = model.provider
            provider = catalog.get(provider_id)
            try:
                where = address(provider.address) if provider is not None else None
            except ProbeError:
                where = None
            if where is None:
                staying.append((model.name, NO_PROVIDER_MODEL))
                continue
        movings.append(_Moving(provider_id, where, key, models=[named], record=(model.name, model.revision)))
        taken.add((model.name, model.revision))
    return movings, taken, staying


def _equal(rows: list[CompanyModelKey], moving: _Moving, wrapper: ProviderKeyCipher) -> CompanyModelKey | None:
    """The key of the store this one is, by its value as ``company.change`` decides it."""
    for row in rows:
        if row.provider != moving.provider or (row.provider is None and row.address != moving.address):
            continue
        if moving.key is not None:
            opened = read_key(row, wrapper)
            if opened is not None and opened.key == moving.key:
                return row
        elif row.unreadable and row.ciphertext == moving.sealed:
            return row
    return None


def _seal(row: CompanyModelKey, moving: _Moving, wrapper: ProviderKeyCipher) -> None:
    row.unreadable = moving.key is None
    if moving.key is not None:
        row.ciphertext = wrapper.wrap(binding(row), moving.key)
        row.last_four = moving.key[-4:] if len(moving.key) >= 20 else None
    else:
        row.ciphertext = moving.sealed
        row.last_four = None


def _later(rows: list[CompanyModelKey], moving: _Moving) -> CompanyModelKey | None:
    """The key a setting already moved to, when *moving* brings it another value (saved by an earlier-release Gateway since)."""
    if moving.setting is None or moving.key is None:
        return None
    return next((row for row in rows if row.setting == moving.setting and row.provider == moving.provider), None)


def _held_back(rows: list[CompanyModelKey], movings: list[_Moving], wrapper: ProviderKeyCipher) -> set[str]:
    """The settings whose value another setting's key already has at one of its providers.

    A key stands for one setting, as the Provider keys route's ``409
    duplicate`` says: such a setting stays in ``provider_keys``, at every
    provider its rows name.
    """
    held: set[str] = set()
    claimed: list[_Moving] = []
    for moving in movings:
        if moving.setting is None or moving.key is None:
            continue
        row = _equal(rows, moving, wrapper)
        if (row is not None and row.setting not in (None, moving.setting)) or any(other.setting != moving.setting and other.provider == moving.provider and other.key == moving.key for other in claimed):
            held.add(moving.setting)
        else:
            claimed.append(moving)
    return held


async def _write(sessions, movings: list[_Moving], settings: Mapping[str, str], wrapper: ProviderKeyCipher, catalog: Mapping[str, Any] | None = None, config: Any = None) -> tuple[int, set[str]]:
    """Write the keys, record the saved models, and delete the moved settings, in one transaction.

    Returns how many keys changed, and the settings moved. A saved model
    already recorded is not written again. A setting's row that changed or
    went since it was read rolls the whole transaction back, for the next start.
    With *config* (and the providers *catalog*), the states and notes the
    change leaves without a subject end in the same transaction, as for any
    change to the company's keys: a key resealed with a newer value, a key
    deleted, a model taken off a key.
    """
    now = datetime.now(UTC)
    ended, states, notes = [], None, None
    async with sessions.begin() as db:
        await company._lock(db)
        rows = list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)))
        # Each key's value before anything below reseals or detaches it.
        before = {row.id: company._value(row, wrapper) for row in rows}
        recorded = {(name, revision) for name, revision in await db.execute(select(CompanyMovedModel.name, CompanyMovedModel.revision))}
        held = _held_back(rows, movings, wrapper)
        if held:
            logger.warning("provider keys: another setting's company key already holds the value saved for %s, so it stays where it is", ", ".join(sorted(held)))
        movings = [moving for moving in movings if moving.setting not in held and moving.record not in recorded]
        settings = {variable: ciphertext for variable, ciphertext in settings.items() if variable not in held}
        stored = {row.id for row in rows}
        changed: dict[str, CompanyModelKey] = {}
        placed: list[tuple[_Moving, str]] = []
        for moving in movings:
            row = _equal(rows, moving, wrapper)
            current = _later(rows, moving)
            if row is not None and current is not None and row is not current:
                # The newer value is already another row's: the setting leaves its
                # row for that one, with its models, as a Provider keys PUT does.
                moving.models = [*moving.models, *company.release(current)]
                changed[current.id] = current
            if row is None and current is not None:
                # The newer value takes the setting's place; other models keep the old one.
                row = company.detach(db, current)
                if row is not current:
                    rows.append(row)
                    changed[current.id] = current
                _seal(row, moving, wrapper)
                row.added_by_id, row.added_by, row.added_at = moving.added_by_id, moving.added_by, moving.added_at or now
                changed[row.id] = row
            elif row is None:
                row = CompanyModelKey(
                    id=str(uuid4()),
                    provider=moving.provider,
                    address=moving.address,
                    added_by_id=moving.added_by_id,
                    added_by=moving.added_by,
                    added_at=moving.added_at or now,
                    models=[],
                    first=moving.first,
                    version=0,
                    setting=moving.setting,
                )
                _seal(row, moving, wrapper)
                db.add(row)
                rows.append(row)
                changed[row.id] = row
            for model in moving.models:
                # One copy of each saved model: the file's latest, wherever its key is now.
                if company.saved(model):
                    for other in rows:
                        if other is not row and any(company.saved(m) and m.get("name") == model["name"] for m in other.models):
                            other.models = [m for m in other.models if not (company.saved(m) and m.get("name") == model["name"])]
                            changed[other.id] = other
            if company.join(row, moving.models, moving.setting, moving.first):
                changed[row.id] = row
            if moving.record is not None:
                db.add(CompanyMovedModel(name=moving.record[0], revision=moving.record[1]))
            placed.append((moving, row.id))
        for row in changed.values():
            if row.id in stored and not row.models and row.setting is None:
                # Its models went to other rows and no setting holds it: it goes.
                await db.delete(row)
                db.add(CompanyModelEvent(key_id=row.id, action="removed", actor_id=MOVER.id, actor=MOVER.label, occurred_at=now))
                continue
            row.version += 1
            db.add(CompanyModelEvent(key_id=row.id, action=MOVED, actor_id=MOVER.id, actor=MOVER.label, occurred_at=now, setting=row.setting))
        await db.flush()
        # Read back from the database, before anything earlier is deleted.
        db.expire_all()
        written = {row.id: row for row in await db.scalars(select(CompanyModelKey))}
        for moving, key_id in placed:
            row = written.get(key_id)
            if row is None:
                raise _NotReadBack
            if moving.key is not None:
                opened = read_key(row, wrapper)
                if opened is None or opened.key != moving.key:
                    raise _NotReadBack
            elif row.ciphertext != moving.sealed:
                raise _NotReadBack
            if not {model["name"] for model in moving.models} <= {model.get("name") for model in row.models}:
                raise _NotReadBack
        if config is not None:
            # Under the company keys' lock taken above, then the states': the order every change takes.
            held = company._held(sorted(written.values(), key=lambda row: row.sequence), wrapper, catalog or {}, warn=False)
            ended, states, notes = await key_states.end_for_company_keys(db, before, held, catalog or {}, config)
        # Only rows still holding the value that was read: a Gateway on the
        # earlier release may have saved another since, or removed it. Then
        # nothing is kept, and the next start moves what is stored then.
        for variable, ciphertext in settings.items():
            result = await db.execute(delete(ProviderKeyRow).where(ProviderKeyRow.variable == variable, ProviderKeyRow.ciphertext == ciphertext))
            if not result.rowcount:
                raise _ChangedMeanwhile
    key_states.settle_company_change(ended, states, notes)
    return len(changed), set(settings)


def _renderer(environ: Mapping[str, str]) -> ProfileRenderer | None:
    return ProfileRenderer.from_environ(environ) if environ.get(CONFIG_PATH_ENV, "").strip() else None


async def _shut(sessions, wrapper: ProviderKeyCipher) -> tuple[list[str], list[str]]:
    """``shut`` over every company key."""
    async with sessions() as db:
        return shut(await db.scalars(select(CompanyKey).order_by(CompanyKey.sequence)), wrapper)


async def _model_settings_left(sessions, renderer: ProfileRenderer | None) -> list[str]:
    """The model provider settings whose key "Provider keys" still keeps in its own store."""
    if renderer is None:
        return []
    model_settings = {provider.variable for provider in renderer.providers if provider.kind == "models"}
    return sorted(variable for variable in await ProviderKeyRepository(sessions).stored() if variable in model_settings)


def unmoved(renderer, environ, stored, catalog, rows, wrapper, records, recorded, waiting: bool) -> list[tuple[str, str]]:
    """Each model key and saved model an earlier release saved that is still where it saved it, with why: for ``cn models``.

    By the move's own decisions. *stored* maps each ``provider_keys`` setting
    to its row and *rows* are the company's keys; *records* are the
    saved-models file's entries (None when it cannot be read), *recorded* the
    (name, revision) of those moved, and *waiting* whether a key no secret
    opens holds the saved models in their file. A search key is no model key,
    and a dropped saved model is not left: neither is listed.
    """
    left: list[tuple[str, str]] = []
    variables = _model_variables(renderer, stored)
    if variables:
        try:
            places, undescribed = _places(renderer, environ, variables, catalog)
        except Exception:  # noqa: BLE001 - the move fails on it too, and its log says why
            places, undescribed = {}, []
        held: set[str] = set()
        try:
            old = ProviderKeyCipher.from_environ(environ)
        except WrappingKeyInvalid:
            old = None
        if wrapper is not None and old is not None and places:
            held = _held_back(rows, _settings(places, environ, stored, old, {})[0], wrapper)
        for variable in variables:
            reason = NO_PROVIDER if variable in undescribed else NO_SECRET if wrapper is None else HELD if variable in held else NEXT_START
            left.append((f"the key saved under Provider keys for {variable}", reason))
    if records is None:
        left.append(("the saved models", UNREADABLE))
    elif records:
        try:
            why = dict(_sort_saved(records, catalog)[2])
        except Exception:  # noqa: BLE001 - as above
            why = {}
        for model in records:
            if dropped(model) or (model.name, model.revision) in recorded:
                continue
            reason = why.get(model.name) or (NO_SECRET if wrapper is None else SHUT if waiting else NEXT_START)
            left.append((f"saved model {model.name}", reason))
    return left


async def reopen_moved_keys(sessions, *, environ: Mapping[str, str] | None = None) -> int:
    """Open a moved key that could not be read, once the secret it was saved under is given again.

    A start with another secret moves a saved key sealed as it was; a later
    start with the secret it was saved under (now, or as the previous one)
    seals it for the company's store and clears its mark.
    """
    environ = os.environ if environ is None else environ
    wrapper = company.cipher()
    if wrapper is None:
        return 0
    try:
        earlier = ProviderKeyCipher.from_environ(environ)
    except WrappingKeyInvalid:
        return 0
    if earlier is None:
        return 0
    reopened = 0
    async with sessions.begin() as db:
        await company._lock(db)
        rows = list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)))
        for row in [row for row in rows if row.unreadable and row.setting is not None]:
            try:
                key = earlier.unwrap(row.setting, row.ciphertext).key
            except UnreadableProviderKey:
                continue
            reopened += 1
            equal = _equal([other for other in rows if other is not row], _Moving(row.provider, row.address, key), wrapper)
            if equal is not None and equal.setting not in (None, row.setting):
                # Another setting's key has this value, and a key stands for one
                # setting: this one goes back to "Provider keys", sealed as it was.
                if await db.get(ProviderKeyRow, row.setting) is None:
                    db.add(ProviderKeyRow(variable=row.setting, ciphertext=row.ciphertext, changed_at=row.added_at, changed_by=row.added_by))
                db.add(CompanyModelEvent(key_id=row.id, action="removed", actor_id=MOVER.id, actor=MOVER.label, occurred_at=datetime.now(UTC)))
                rows.remove(row)
                await db.delete(row)
                continue
            if equal is not None:
                # The same value was added since: one key, as the move makes it.
                company.join(equal, row.models, row.setting, row.first)
                equal.version += 1
                db.add(CompanyModelEvent(key_id=equal.id, action=MOVED, actor_id=MOVER.id, actor=MOVER.label, occurred_at=datetime.now(UTC), setting=equal.setting))
                rows.remove(row)
                await db.delete(row)
                continue
            row.ciphertext = wrapper.wrap(binding(row), key)
            row.last_four = key[-4:] if len(key) >= 20 else None
            row.unreadable = False
            row.version += 1
    if reopened:
        logger.info("model keys: %d moved keys that could not be read are read again", reopened)
    return reopened


async def move_saved_keys(sessions, config, *, environ: MutableMapping[str, str] | None = None) -> bool:
    """Move the saved model keys and saved models; True when none is left in the old rows or file.

    Without the secret, or when the move cannot be completed, nothing moves and
    the next start tries again. What names a model provider this installation
    does not have stays where it is and is served from there: a model key in
    "Provider keys", a saved model alone in its file.
    """
    environ = os.environ if environ is None else environ
    renderer = await asyncio.to_thread(_renderer, environ)
    left = await _model_settings_left(sessions, renderer)
    store = await asyncio.to_thread(ManagedModelStore)
    cleared = True
    if not await asyncio.to_thread(store.path.exists):
        if await asyncio.to_thread(store.key_path.exists):
            # A key file whose models file is gone: a start stopped between the two.
            cleared = await asyncio.to_thread(_drop, store, set())
        if not left:
            return cleared
    wrapper = company.cipher()
    if wrapper is None:
        logger.warning("model keys: %s is not set, so the keys saved by an earlier release are not moved; the saved-models file still serves its models, and no key can be added until it is set", company.WRAPPING_KEY_ENV)
        return False
    catalog = await asyncio.to_thread(company.catalogue, config)
    moved: set[str] = set()
    try:
        stored = await ProviderKeyRepository(sessions).stored()
        old = ProviderKeyCipher.from_environ(environ)
        movings: list[_Moving] = []
        settings: dict[str, str] = {}
        if left:
            places, undescribed = await asyncio.to_thread(_places, renderer, environ, _model_variables(renderer, stored), catalog)
            for variable in undescribed:
                logger.warning("provider keys: the key saved for %s names no model provider this installation has, so it stays where it is", variable)
            setters = await _setters(sessions, list(places))
            movings, settings = await asyncio.to_thread(_settings, places, environ, stored, old, setters)
        waiting: list[str] = []
        closed_places: list[str] = []
        if await asyncio.to_thread(store.path.exists):
            # Any key no secret opens holds the saved models back: a Provider key, or a company key.
            closed_settings, closed_places = await _shut(sessions, wrapper)
            waiting = unopened(old, {variable: row.ciphertext for variable, row in stored.items()}, closed_settings)
        if waiting or closed_places:
            logger.warning("model keys: %s", waiting_reason(waiting, closed_places))
            saved, taken = [], None
        else:
            saved, taken = await asyncio.to_thread(_saved_models, store, catalog)
        if movings or saved:
            count, moved = await _write(sessions, [*movings, *saved], settings, wrapper, catalog, config)
            if count:
                logger.info("model keys: %d keys saved by an earlier release are in the company's store now", count)
    except _ChangedMeanwhile:
        logger.warning("model keys: a key saved under Provider keys changed or was removed while it was being moved, so nothing is moved; the next start moves what is stored then")
        return False
    except Exception as exc:  # noqa: BLE001 - whatever failed, the old rows and file stay as they were
        logger.error("model keys: the keys saved by an earlier release could not be moved (%s); they stay where they are, and the next start tries again", type(exc).__name__)
        return False
    # Committed: the moved models leave the file, so each answers through its
    # company key alone. A model saved or edited meanwhile stays, and so does
    # the file then; otherwise it goes, and its key file after it.
    emptied = await asyncio.to_thread(_drop, store, taken) if taken is not None else not await asyncio.to_thread(store.path.exists)
    return moved == set(left) and emptied and cleared


async def start_key_stores(sessions, config, *, register_search=None, environ: MutableMapping[str, str] | None = None) -> tuple[ProviderKeyService | None, bool]:
    """The Gateway's key stores, ready before anything is built from the configuration.

    *config* is the configuration the Gateway started with. Returns the service
    behind "Provider keys" (None where the deployment has no catalog), started,
    and whether the configuration must be read again: a key it stores was
    applied, or the holder has company keys, moved saved models, states or
    administrators' choices that *config* was read without.
    """
    environ = os.environ if environ is None else environ
    await rewrap(sessions)
    await reopen_moved_keys(sessions, environ=environ)
    await move_saved_keys(sessions, config, environ=environ)
    if register_search:
        await register_search(sessions, config)
    # Load the keys once each disabled model has its own switch.
    await convert_moved_marks(sessions, config)
    await load(sessions, config)
    # Each model provider's key is the company's from here, unless the move
    # left it behind; the service decides that per key.
    service = ProviderKeyService.from_environ(ProviderKeyRepository(sessions), environ=environ, company=sessions)
    applied = service is not None and await service.start()
    # The states last: a provider's key is read from the environment as the service left it.
    await load_states(sessions, config, environ=environ)
    # The choices once every key is held: the default kept at the upgrade is the one in force with them.
    await load_choices(sessions, config)
    choices = held_choices()
    # A switch that is on counts where the list starts the row switched off: *config* was read without it.
    kept_on = bool(choices.switches) and any(info.marked for info in config.row_infos())
    chosen = bool(choices.off()) or kept_on or (choices.default is not None and choices.default.name != config.default_row())
    return service, applied or bool(company_keys.held().keys) or bool(company_keys.moved()) or bool(held_states().by_subject) or chosen

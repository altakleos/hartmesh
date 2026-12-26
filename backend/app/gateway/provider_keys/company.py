"""Encrypted company model keys. Network requests finish before taking a writer lock."""

import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, func, select, text

from app.connections.authority import lock_company_administrator
from app.gateway.provider_keys import key_states
from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV, ProviderKeyCipher, UnreadableProviderKey, WrappingKeyInvalid
from app.gateway.provider_keys.discovery import ProbeError, address
from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config
from deerflow.config.model_choices import hold_choices
from deerflow.config.model_provider_catalog import canonical, load_providers
from deerflow.persistence.company_models import CompanyKey, CompanyModelCheck, CompanyModelEvent, CompanyModelKey, CompanyMovedModel, CompanySearchKey
from deerflow.persistence.readers import reader_session
from deerflow.persistence.user.directory import shown_name

logger = logging.getLogger(__name__)

LABEL = b"hartmesh-company-models/v1"


@dataclass(frozen=True)
class Actor:
    id: str
    label: str
    # An account at a request, whose role ``lock_for`` reads again. A start of the Gateway and a command have none.
    account: bool = False

    @classmethod
    def of(cls, user) -> "Actor":
        """Under the name others see, else the address."""
        email = getattr(user, "email", None) or ""
        return cls(str(user.id), shown_name(getattr(user, "display_name", None), email) or email or str(user.id), account=True)


class Conflict(Exception):
    """The caller maps these codes to fixed messages; *facts* is what is so now, where the caller shows it."""

    def __init__(self, code: str, *, facts: dict | None = None) -> None:
        super().__init__(code)
        self.facts = facts

    @property
    def status(self) -> int:
        return {"busy": 429, "not_administrator": 403}.get(str(self), 409)


def cipher():
    try:
        return ProviderKeyCipher.from_environ(os.environ, label=LABEL)
    except WrappingKeyInvalid:
        return None


def binding(row):
    if isinstance(row, CompanySearchKey):
        return f"search:{row.id}:{row.provider}:{row.address}"
    return f"{row.id}:{row.provider or ''}:{row.address}"


def read_key(row, wrapper):
    # A moved key the previous release's secret no longer opened is kept as
    # that release sealed it: no secret of this store opens it.
    if wrapper and not getattr(row, "unreadable", False):
        try:
            return wrapper.unwrap(binding(row), row.ciphertext)
        except UnreadableProviderKey:
            pass
    return None


def describe(row, wrapper, providers):
    return dict(
        id=row.id,
        provider=row.provider,
        address=row.address if row.provider is None else None,
        last_four=row.last_four,
        added_by_id=row.added_by_id,
        added_by=row.added_by,
        added_at=row.added_at.replace(tzinfo=UTC),
        first=row.first,
        models=[v["id"] for v in row.models],
        readable=read_key(row, wrapper) is not None,
        version=row.version,
        address_changed=address_changed(row, providers),
    )


def secret_problem(wrapper):
    return None if wrapper else f"Set {WRAPPING_KEY_ENV} to store company keys."


async def _lock(session):
    # Serialize duplicate checks, even when there are no rows yet.
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("LOCK TABLE company_model_keys IN SHARE ROW EXCLUSIVE MODE"))
    else:
        await session.execute(text("UPDATE company_model_keys SET version=version WHERE 0"))


async def lock_for(db, actor):
    """``_lock`` for an act of *actor*, refused where they are no administrator any more.

    The role read at the request can be gone by the time the act has the lock.
    On PostgreSQL the person comes before the keys, so their role stays as it
    is read until the act ends. SQLite's writer has to come before any read.
    """
    postgres = db.get_bind().dialect.name == "postgresql"
    if not postgres:
        await _lock(db)
    if actor.account and not await db.run_sync(lock_company_administrator, actor.id):
        raise Conflict("not_administrator")
    if postgres:
        await _lock(db)


async def reserve_check(sessions, now):
    async with sessions.begin() as db:
        await _lock(db)
        await db.execute(delete(CompanyModelCheck).where(CompanyModelCheck.started <= now - 60))
        if await db.scalar(select(func.count()).select_from(CompanyModelCheck)) >= 5:
            raise Conflict("busy")
        db.add(CompanyModelCheck(started=now))


def reserve_check_now(session, now):
    """``reserve_check`` through a synchronous session in another process (``cn models check``), inside its transaction."""
    from app.gateway.provider_keys.key_states import _lock_now

    _lock_now(session, "company_model_keys", "version")
    session.execute(delete(CompanyModelCheck).where(CompanyModelCheck.started <= now - 60))
    if session.scalar(select(func.count()).select_from(CompanyModelCheck)) >= 5:
        raise Conflict("busy")
    session.add(CompanyModelCheck(started=now))


async def keys(sessions):
    async with reader_session(sessions) as db:
        return list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)))


def _check_version(row, version, providers):
    if row.version != version:
        raise Conflict("changed", facts=describe(row, cipher(), providers))


async def check_revision(sessions, key_id, version):
    """Avoid running any probe for a client that has already fallen behind.

    The write transaction checks this snapshot again after any remote calls.
    """
    providers = await asyncio.to_thread(catalogue)
    async with sessions.begin() as db:
        await _lock(db)
        row = await db.scalar(select(CompanyModelKey).where(CompanyModelKey.id == key_id))
        if row:
            _check_version(row, version, providers)
        return row


async def save_inventory(sessions, original, ids):
    """Refreshing a listing changes neither the credential nor its configuration.

    Keep this outside the version counter and the audit stream.
    """
    async with sessions.begin() as db:
        await _lock(db)
        row = await db.scalar(select(CompanyModelKey).where(CompanyModelKey.id == original.id))
        if row is None or row.version != original.version:
            raise Conflict("changed")
        previous = set(row.reached) if row.reached is not None else set(ids)
        since = row.reached_at.replace(tzinfo=UTC).isoformat() if row.reached_at else None
        row.reached = ids
        row.reached_at = datetime.now(UTC)
        return dict(new=[name for name in ids if name not in previous], since=since, reached=len(ids))


async def events(sessions):
    async with reader_session(sessions) as db:
        records = await db.scalars(select(CompanyModelEvent).order_by(CompanyModelEvent.sequence.desc()).limit(200))
        return [dict(id=row.key_id, actor_id=row.actor_id, actor=row.actor, action=row.action, occurred_at=row.occurred_at.replace(tzinfo=UTC)) for row in records]


async def rewrap(sessions):
    wrapper = cipher()
    if not wrapper:
        return
    async with sessions.begin() as db:
        await _lock(db)
        for row in await db.scalars(select(CompanyKey)):
            opened = read_key(row, wrapper)
            if opened and opened.under_previous:
                row.ciphertext = wrapper.wrap(binding(row), opened.key)


def new_key(provider, address, actor, first):
    return CompanyModelKey(id=str(uuid4()), provider=provider, address=address, added_by_id=actor.id, added_by=actor.label, added_at=datetime.now(UTC), models=[], first=first, version=0)


def saved(model):
    """Whether *model* came from an earlier release's saved-models file: only those have a place."""
    return "place" in model


def join(row, models, setting=None, first=False):
    """Add *models* to *row* as the move does: a saved model replaces its earlier copy; others join by name.

    Returns whether *row* changed. A setting fills an empty one, and the
    row's own ``first`` is kept for ``release``; ``first`` only turns on.
    """
    changed = False
    for model in models:
        if saved(model):
            copies = [index for index, m in enumerate(row.models) if saved(m) and m.get("name") == model["name"]]
            if not copies:
                row.models = [*row.models, model]
                changed = True
            elif len(copies) > 1 or row.models[copies[0]] != model:
                kept = [m for index, m in enumerate(row.models) if index not in copies[1:]]
                kept[copies[0]] = model
                row.models = kept
                changed = True
        elif (model.get("name") or model["id"]) not in {m.get("name") or m["id"] for m in row.models}:
            row.models = [*row.models, model]
            changed = True
    if setting is not None and row.setting is None:
        row.setting = setting
        row.own_first = bool(row.first)
        changed = True
    if first and not row.first:
        row.first = True
        changed = True
    return changed


def brought(model):
    """Whether *model* is one of the rows a setting brings (``setting_rows``): named, with no place.

    A saved model has a place too; a model added through the company keys
    route has only an id.
    """
    return "name" in model and not saved(model)


def release(row):
    """Take the setting off *row*, and return the models it brought.

    Every other model stays on *row*, with *row*'s value; *row* no longer
    stands for the setting, and gets back the ``first`` it had of its own
    (``own_first``: set by ``join``, or by an administrator since), or none.
    When nothing else is left, ``row.models`` is empty and the caller deletes
    *row*.
    """
    taken = [model for model in row.models if brought(model)]
    row.models = [model for model in row.models if not brought(model)]
    row.setting = None
    row.first = bool(row.own_first)
    row.own_first = None
    return taken


def detach(db, row):
    """The row to give *row*'s setting a new value: *row* itself when it carries only the setting's models.

    Otherwise the setting's models go to a new row, with the setting and
    ``first``, that the caller seals with the new value; every other model
    (saved, or added through the company keys route) stays on *row* with
    the old value, and the caller records the change to *row*.
    """
    if all(brought(model) for model in row.models):
        return row
    moved = CompanyModelKey(
        id=str(uuid4()),
        provider=row.provider,
        address=row.address,
        added_by_id=row.added_by_id,
        added_by=row.added_by,
        added_at=row.added_at,
        models=[],
        first=row.first,
        version=0,
        setting=row.setting,
    )
    moved.models = release(row)
    db.add(moved)
    return moved


def pack_providers(path):
    """What ``load_providers`` reads at *path*: for ``cn models``, which loads no configuration."""
    return load_providers(path).providers


def catalogue(config=None):
    """The model providers of the installed pack: what the store holds and what the key routes read."""
    return pack_providers((config or get_app_config()).product_pack.path)


def _own_address(row, providers):
    provider = providers.get(row.provider) if row.provider is not None else None
    if provider is None:
        return False
    try:
        return row.address == address(provider.address)
    except ProbeError:
        return False


def address_changed(row, providers):
    """Whether *row* is a key saved at an address its model provider's entry in *providers* no longer gives.

    The one check for this: what the keys' list marks and what the routes
    refuse. A changed endpoint cannot receive the saved key. Chat uses
    the address it was saved with, as before. A typed-in address is never
    changed, and a key whose model provider *providers* lacks is not this.
    """
    return row.provider is not None and row.provider in providers and not _own_address(row, providers)


def _named(model):
    """A model an earlier release named, as the holder takes it."""
    return company_keys.NamedModel(id=model["id"], name=model["name"], entry=model.get("entry") or {}, place=model.get("place"))


def _held(rows, wrapper, providers, *, warn=True):
    """What runs are built from: each key decrypted, or None where it cannot be read.

    A named model is held with its row name, place and entry; one marked
    ``off`` is skipped. *warn* false: a reader that reports unreadable keys
    itself (``cn models``) logs nothing.
    """
    keys = []
    for row in rows:
        opened = read_key(row, wrapper)
        keys.append(
            company_keys.CompanyKey(
                id=row.id,
                sequence=row.sequence,
                provider=row.provider,
                address=row.address,
                key=opened.key if opened else None,
                models=tuple(m["id"] for m in row.models if "name" not in m),
                first=row.first,
                own_address=_own_address(row, providers),
                named=tuple(_named(m) for m in row.models if "name" in m and not m.get("off")),
            )
        )
    unread = sum(1 for key in keys if key.key is None)
    if unread and warn:
        # A key marked to be used first would otherwise give way to the
        # lists' own key without a word: say so, never what the key is.
        logger.warning("%d of %d company model keys cannot be opened with the wrapping secret and are not used; the models' other keys answer.", unread, len(keys))
    return keys


async def load(sessions, config):
    """Read the whole store into the harness's holder, as a Gateway start does.

    *config* is the configuration the Gateway started with: its pack names the
    model providers, whatever another reading of the configuration would find.
    The saved models the move recorded are held first (``hold_moved``), so a
    saved-models file that stays serves none of them. Without the secret no
    key can be read: no key is held, and the model providers are held alone,
    since the model handler reads its signs from their entries.
    """
    wrapper = cipher()
    company_keys.forget()
    async with reader_session(sessions) as db:
        company_keys.hold_moved(tuple(record) for record in await db.execute(select(CompanyMovedModel.name, CompanyMovedModel.revision)))
    providers = await asyncio.to_thread(catalogue, config)
    if not wrapper:
        company_keys.hold((), providers, version=-1)
        return
    await refresh_keys(sessions, config, providers, wrapper)


async def refresh_keys(sessions, config, providers, wrapper):
    """Publish one complete snapshot. Keep the existing one until the read succeeds."""
    async with reader_session(sessions) as db:
        # The version first: the rows read after it are at least that recent.
        version = await db.scalar(select(func.max(CompanyModelEvent.sequence))) or 0
        rows = list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)))
    company_keys.hold(_held(rows, wrapper, providers), providers, version=version)
    # The first merge can import a model client's module; done in a worker
    # thread, so the event loop never waits for it.
    await asyncio.to_thread(company_keys.apply_company_keys, config)


def _at_endpoint(model, provider):
    """A migrated preset includes a copy of its adapter settings. Drop any old endpoint aliases."""
    if "entry" not in model:
        return model
    entry = {k: v for k, v in model["entry"].items() if k not in ("base_url", "api_base", "openai_api_base")}
    if provider.address_field:
        entry[provider.address_field] = provider.address
    entry["use"] = provider.use
    return {**model, "entry": entry}


async def change(sessions, original, actor, action, *, key=None, models=None, first=None, last_model=False, checked_address=None, reached=None, keep_ids=None, failed=None, lost=None, asked=None):
    """Make one change of one key, refused (``model_choices.keep_default``) where it would take the default row away.

    *last_model* is the administrator's consent to a change after which every
    model is off; without it such a change is refused too. *asked*
    (``new_companies.Asked``) refuses a change that brings a company they
    were not shown.
    """
    from app.gateway.provider_keys import model_choices

    wrapper = cipher()
    config = await asyncio.to_thread(get_app_config)
    providers = await asyncio.to_thread(catalogue, config)
    async with sessions.begin() as db:
        await lock_for(db, actor)
        if action != "added":
            row = await db.scalar(select(CompanyModelKey).where(CompanyModelKey.id == original.id))
            if not row:
                raise Conflict("changed")
            _check_version(row, original.version, providers)
        if checked_address is not None:
            # Use the already loaded keys for the guard. Never reopen the
            # ciphertext that was sealed for the previous endpoint.
            snapshot = company_keys.held()
            if snapshot.version != (await db.scalar(select(func.max(CompanyModelEvent.sequence))) or 0):
                raise Conflict("changed")
            current = snapshot.keys
        else:
            current = _held(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)), wrapper, providers, warn=False)
        if action == "added":
            row = original
            before = {}
        else:
            if checked_address is None:
                before = {row.id: _value(row, wrapper)}
            else:
                previous = next((item for item in current if item.id == row.id), None)
                if previous is None or previous.address != row.address or action != "replaced" or key is None:
                    raise Conflict("changed")
                before = {row.id: previous.key}
                if row.provider is not None:
                    provider = providers.get(row.provider)
                    try:
                        matches = provider is not None and address(provider.address) == checked_address
                    except ProbeError:
                        matches = False
                    if not matches:
                        raise Conflict("changed")
                    if row.address != checked_address:
                        row.models = [_at_endpoint(model, provider) for model in row.models]
                elif checked_address != row.address:
                    raise Conflict("changed")
                row.address = checked_address
                if failed:
                    await model_choices.check_replacement(db, config, current, providers, row.id, failed)
                if lost:
                    raise Conflict("lost", facts={"lost": lost})
                if keep_ids is not None:
                    row.models = [m for m in row.models if m["id"] in keep_ids]
        if key is not None:
            row.reached = reached
            row.reached_at = datetime.now(UTC) if reached is not None else None
            if not wrapper:
                raise Conflict("secret")
            query = select(CompanyModelKey).where(CompanyModelKey.provider == row.provider, CompanyModelKey.id != row.id)
            if row.provider is None:
                query = query.where(CompanyModelKey.address == row.address)
            for other in await db.scalars(query):
                value = read_key(other, wrapper)
                if value and value.key == key:
                    raise Conflict("duplicate")
            row.ciphertext = wrapper.wrap(binding(row), key)
            row.last_four = key[-4:] if len(key) >= 20 else None
            row.unreadable = False
        if models is not None:
            row.models = models
        if first is not None:
            row.first = first
            if row.setting is not None:
                # The administrator's own choice: what the setting leaving puts back.
                row.own_first = first
        if action == "removed":
            await db.delete(row)
        else:
            row.version += 1
            db.add(row)
        await db.flush()
        event = CompanyModelEvent(key_id=row.id, action=action, actor_id=actor.id, actor=actor.label, occurred_at=datetime.now(UTC), setting=row.setting)
        db.add(event)
        await db.flush()
        # Read under the same lock as the change, and held only once committed:
        # the next message uses what is now stored, a run under way keeps its own.
        held = _held(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)), wrapper, providers)
        ticked = [canonical(providers, row.provider, model["id"]) for model in row.models if not model.get("off")] if action != "removed" and row.provider is not None else []
        # Before a ticked model is written down as on: that is part of what the change does.
        was = (await model_choices.merged_with(db, config, company_keys.Held(tuple(current), providers)))[0] if asked is not None else None
        choices = await model_choices.ticked(db, config, providers, ticked, actor) if ticked else None
        if asked is not None:
            await asked.settle(was, (await model_choices.merged_with(db, config, company_keys.Held(tuple(held), providers)))[0])
        left_none = await model_choices.keep_default(db, config, current, held, providers, last_model=last_model)
        # In this transaction: close the states of a replaced or deleted key, and of models the keys stopped serving.
        ended, states, notes = await key_states.end_for_company_keys(db, before, held, providers, config, relocated=row.id if checked_address and original.address != row.address else None)
        changed = row.id
    # The states first: no message is built with a new value and a state the old value left.
    key_states.settle_company_change(ended, states, notes)
    company_keys.hold(held, providers, version=event.sequence)
    if choices is not None:
        hold_choices(choices, version=choices.version)
    if left_none:
        model_choices.left_none(actor.label, f"company key {changed} {action}")
    await warm()
    return changed


async def warm():
    """As at a start: the first merge after a stored change runs off the event loop.

    The change stands either way: a configuration that no longer loads fails
    the next read as it would have, not the change.
    """
    try:
        await asyncio.to_thread(get_app_config)
    except Exception as exc:  # noqa: BLE001 - whatever failed, the change is already stored
        logger.debug("company keys: the first merge after a change failed (%s); the next read tries again", type(exc).__name__)


def _value(row, wrapper):
    """A key's value as the holder would read it, or None: what tells a replaced key from a narrowed one."""
    opened = read_key(row, wrapper)
    return opened.key if opened else None

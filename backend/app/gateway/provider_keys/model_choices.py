"""Administrators' choices of models in the Gateway's database: rows switched off, the default, and their record.

Every write takes the company keys' lock (``company._lock``), so a choice and a
change of keys never interleave, and is held (``deerflow.config.model_choices``)
once committed: the next message is built with it, a run under way keeps the
configuration it started with. The guard ``keep_default`` runs wherever the
company's keys change, under the same lock, before the change commits.

At a start, ``convert_moved_marks`` runs before the company keys are read, and
``load_choices`` after the keys and their states.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from sqlalchemy import delete, func, select

from app.gateway.provider_keys import company
from app.gateway.provider_keys.cipher import ProviderKeyCipher, UnreadableProviderKey, WrappingKeyInvalid
from deerflow.config import company_keys, key_states
from deerflow.config import model_choices as held
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import Held, _list_places, _lists_with_choices, _requested_default, preview
from deerflow.config.model_provider_catalog import canonical
from deerflow.persistence.company_models import CompanyModelKey
from deerflow.persistence.model_choices import ModelChoiceEvent, ModelDefaultChoice, ModelRowSwitch
from deerflow.persistence.provider_keys import ProviderKeyRow

logger = logging.getLogger(__name__)

# The actors of choices no person made; every one starts with ``GATEWAY_ACTOR``.
MOVED_BY = "gateway-move"
UPGRADE_BY = "gateway-upgrade"
START_BY = "gateway-start"
# How many of the latest choices ``cn models`` prints.
LATEST = 10


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _identity(row) -> held.Identity | None:
    return (row.model_provider, row.model_id) if row.model_id is not None else None


def _columns(identity: held.Identity | None) -> dict[str, str | None]:
    """The stored columns of a row's model (``held.Identity``)."""
    return {"model_provider": identity[0], "model_id": identity[1]} if identity is not None else {"model_provider": None, "model_id": None}


def choices_of(switches: Iterable[ModelRowSwitch], default: ModelDefaultChoice | None, version: int) -> held.Choices:
    """The stored rows as the holder takes them."""
    return held.Choices(
        {row.name: held.RowSwitch(row.name, bool(row.off), row.by_id, row.by, _utc(row.at), _identity(row)) for row in switches},
        held.DefaultChoice(default.name, bool(default.kept), default.by_id, default.by, _utc(default.at), _identity(default)) if default is not None else None,
        version,
    )


def _merge_or_none(config, held_keys: Held, states, choices: held.Choices):
    """``preview``, or None when the merge fails; the error's class alone is logged, as its text can quote a key."""
    try:
        return preview(config, held_keys, states, choices)
    except Exception as error:  # noqa: BLE001 - the caller answers as the serving path does
        logger.error("models: the company's keys could not be merged to check the administrators' choices (%s)", type(error).__name__)
        return None


async def _unreadable(db, environ: Mapping[str, str]) -> bool:
    """Whether a key stored here is one this start cannot open: a company key, or one saved under Provider keys."""
    wrapper = company.cipher()
    for row in await db.scalars(select(CompanyModelKey)):
        if company.read_key(row, wrapper) is None:
            return True
    stored = list(await db.scalars(select(ProviderKeyRow)))
    if not stored:
        return False
    try:
        old = ProviderKeyCipher.from_environ(environ)
    except WrappingKeyInvalid:
        return True
    if old is None:
        return True
    for row in stored:
        try:
            old.unwrap(row.variable, row.ciphertext)
        except UnreadableProviderKey:
            return True
    return False


async def _read(db) -> held.Choices:
    # The version first: the rows read after it are at least that recent.
    version = await db.scalar(select(func.max(ModelChoiceEvent.sequence))) or 0
    switches = list(await db.scalars(select(ModelRowSwitch)))
    default = await db.get(ModelDefaultChoice, 1)
    return choices_of(switches, default, version)


def read_now(session) -> held.Choices:
    """``_read`` through a synchronous session in another process (``cn models``)."""
    version = session.scalar(select(func.max(ModelChoiceEvent.sequence))) or 0
    return choices_of(list(session.scalars(select(ModelRowSwitch))), session.get(ModelDefaultChoice, 1), version)


def latest_now(session) -> list[SimpleNamespace]:
    """The latest choices, newest first, through a synchronous session; read whole, for after it closes."""
    fields = ("sequence", "action", "name", "actor_id", "actor", "at")
    rows = session.scalars(select(ModelChoiceEvent).order_by(ModelChoiceEvent.sequence.desc()).limit(LATEST))
    return [SimpleNamespace(**{field: getattr(row, field) for field in fields}) for row in rows]


def _hold(choices: held.Choices) -> None:
    held.hold_choices(choices, version=choices.version)


def _listed(config) -> set[str]:
    """The names the lists give a row, also of a row they leave out while its setting is not set."""
    return {model.name for model in config.listed_models()} | set(_list_places(config))


def _named_identity(model: Mapping[str, Any], providers: Mapping[str, Any]) -> held.Identity | None:
    """The model a moved, named model is, as the merge joins its row; None for one known by its address."""
    entry = model.get("entry") or {}
    provider, model_id = entry.get("model_provider"), entry.get("model")
    return canonical(providers, provider, model_id) if isinstance(provider, str) and isinstance(model_id, str) else None


async def convert_moved_marks(sessions, config) -> int:
    """Turn each moved model an earlier release had switched off into a row switched off; how many were.

    A named model of a company key marked ``off``, under a name the lists do
    not give, becomes a stored switch (``gateway-move``, no person, dated when
    its key was added) and loses its mark. Under a name the lists give, the
    mark stays: the earlier release never offered that model, and turning the
    lists' own model off would take it from everyone. Without the wrapping
    secret nothing is converted, as nothing is moved.
    """
    if company.cipher() is None:
        return 0
    listed = await asyncio.to_thread(_listed, config)
    providers = await asyncio.to_thread(company._providers, config)
    converted: set[str] = set()
    async with sessions.begin() as db:
        await company._lock(db)
        for row in list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence))):
            models, changed = [], False
            for model in row.models:
                if "name" in model and model.get("off") and model["name"] not in listed:
                    name = model["name"]
                    if name not in converted and await db.get(ModelRowSwitch, name) is None:
                        at = _utc(row.added_at)
                        db.add(ModelRowSwitch(name=name, off=True, by_id=MOVED_BY, by="", at=at, **_columns(_named_identity(model, providers))))
                        db.add(ModelChoiceEvent(action="off", name=name, actor_id=MOVED_BY, actor="", at=at))
                    converted.add(name)
                    models.append({field: value for field, value in model.items() if field != "off"})
                    changed = True
                else:
                    models.append(model)
            if changed:
                row.models = models
    if converted:
        logger.info("models: %d models switched off in an earlier release are switched off rows now", len(converted))
    return len(converted)


async def load_choices(sessions, config, *, environ: Mapping[str, str] | None = None) -> None:
    """Read the choices into the holder, as a start does, and write down the upgrade's default once.

    At the first start of this release on a database (an empty one too), with
    no default named by the lists, the default then in force is kept as the
    upgrade's: reordering the lists later leaves it where it is. That start is
    recorded either way. A start that cannot tell the default in force (a
    stored key it cannot open, or a merge that fails) writes nothing, and
    leaves the upgrade to the first start that can. Once the lists name a
    default, the kept one is released.
    """
    environ = os.environ if environ is None else environ
    held.forget_choices()
    requested = _requested_default(config)
    async with sessions.begin() as db:
        await company._lock(db)
        choices = await _read(db)
        _hold(choices)
        upgraded = await db.scalar(select(ModelChoiceEvent.sequence).where(ModelChoiceEvent.action == "upgraded").limit(1)) is not None
        now = datetime.now(UTC)
        if not upgraded:
            if await _unreadable(db, environ):
                logger.warning("models: a stored key cannot be opened at this start, so the default in force is not written down yet; a start that opens every key does it")
                return
            kept = None
            if not requested and choices.default is None:
                # The switches are held: the default in force is never a row switched off.
                # From *config* with what is held, not the file: the start may have been handed it.
                merged = await asyncio.to_thread(_merge_or_none, config, company_keys.held(), key_states.held_states(), choices)
                if merged is None:
                    return
                kept = next((info for info in merged.row_infos() if info.name == merged.default_row()), None)
            if kept is not None:
                db.add(ModelDefaultChoice(id=1, name=kept.name, kept=True, by_id=UPGRADE_BY, by="", at=now, **_columns(kept.identity)))
                db.add(ModelChoiceEvent(action="kept", name=kept.name, actor_id=UPGRADE_BY, actor="", at=now))
            db.add(ModelChoiceEvent(action="upgraded", name=None, actor_id=UPGRADE_BY, actor="", at=now))
        elif requested and choices.default is not None and choices.default.kept:
            await db.execute(delete(ModelDefaultChoice).where(ModelDefaultChoice.id == 1))
            db.add(ModelChoiceEvent(action="released", name=choices.default.name, actor_id=START_BY, actor="", at=now))
        await db.flush()
        choices = await _read(db)
    _hold(choices)


async def _merged(db, config, providers) -> tuple[Any, held.Choices]:
    """The configuration the next message would be built with, from what is stored now, under the caller's lock."""
    keys = company._held(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)), company.cipher(), providers, warn=False)
    choices = await _read(db)
    merged = await asyncio.to_thread(_merge_or_none, config, Held(tuple(keys), providers), key_states.held_states(), choices)
    if merged is None:
        # As the serving path answers a merge that fails: the lists alone, under the choices.
        merged = await asyncio.to_thread(_lists_with_choices, config._company_base or config, choices, providers)
    return merged, choices


def _switch_facts(name: str, switch: held.RowSwitch | None) -> dict[str, Any]:
    return {"name": name, "on": switch is None or not switch.off, "by": (switch.by or None) if switch else None, "at": switch.at.isoformat() if switch else None}


def default_facts(facts: held.DefaultFacts | None) -> dict[str, Any]:
    if facts is None:
        return {"name": None, "source": None, "by": None, "at": None}
    return {"name": facts.name, "source": facts.source, "by": facts.by or None, "at": facts.at.isoformat() if facts.at else None}


async def switch(sessions, name: str, on: bool, actor: company.Actor) -> dict[str, Any]:
    """Switch a row on or off; its facts after the change.

    Asking for the state a row already has writes nothing: when its last
    switch was this administrator's, the page is repeating itself and gets the
    facts; otherwise a colleague acted first (``changed``, with the facts).
    """
    config = await asyncio.to_thread(get_app_config)
    providers = await asyncio.to_thread(company._providers, config)
    async with sessions.begin() as db:
        await company._lock(db)
        merged, choices = await _merged(db, config, providers)
        rows = [(info.name, info.identity) for info in merged.row_infos()]
        identity = dict(rows).get(name, False)
        if identity is False:
            raise company.Conflict("absent")
        # The switch that applies to the row, made under this name or under one its model had before.
        last = held.switches_of(rows, choices).get(name)
        if (last is not None and last.off) == (not on):
            if last is not None and last.by_id == actor.id:
                return _switch_facts(name, last)
            raise company.Conflict("changed", facts=_switch_facts(name, last))
        if not on:
            offered = [model.name for model in merged.rows()]
            if offered == [name]:
                raise company.Conflict("only_model")
            if merged.default_row() == name:
                raise company.Conflict("default")
        now = datetime.now(UTC)
        if identity is not None:
            # The switches the model left under names no row has now: this one takes their place.
            names = {row_name for row_name, _ in rows}
            stale = [switch.name for switch in choices.switches.values() if switch.identity == identity and switch.name not in names]
            if stale:
                await db.execute(delete(ModelRowSwitch).where(ModelRowSwitch.name.in_(stale)))
        row = await db.get(ModelRowSwitch, name)
        if row is None:
            db.add(ModelRowSwitch(name=name, off=not on, by_id=actor.id, by=actor.label, at=now, **_columns(identity)))
        else:
            row.off, row.by_id, row.by, row.at = not on, actor.id, actor.label, now
            row.model_provider, row.model_id = identity if identity is not None else (None, None)
        db.add(ModelChoiceEvent(action="on" if on else "off", name=name, actor_id=actor.id, actor=actor.label, at=now))
        await db.flush()
        choices = await _read(db)
    _hold(choices)
    logger.info("models: %s switched %s by %s", name, "on" if on else "off", actor.label)
    await company.warm()
    return _switch_facts(name, choices.switches.get(name))


async def choose_default(sessions, name: str, actor: company.Actor, *, seen: str | None = None) -> dict[str, Any]:
    """Make a row the default; the default's facts after the change.

    *seen* is the default as displayed when the administrator acted. If
    *name* is the default in force, the call writes nothing and succeeds only
    for the administrator who chose it (``changed`` for anyone else). If
    *seen* is given and the default in force differs from it, something
    changed it meanwhile: ``changed``, with no write.
    """
    config = await asyncio.to_thread(get_app_config)
    providers = await asyncio.to_thread(company._providers, config)
    async with sessions.begin() as db:
        await company._lock(db)
        merged, choices = await _merged(db, config, providers)
        infos = {info.name: info for info in merged.row_infos()}
        if name not in infos:
            raise company.Conflict("absent")
        if infos[name].off is not None:
            raise company.Conflict("off")
        facts = merged.default_facts()
        if facts is not None and facts.name == name:
            if facts.source == "administrator" and choices.default is not None and choices.default.by_id == actor.id:
                return default_facts(facts)
            raise company.Conflict("changed", facts=default_facts(facts))
        if seen is not None and (facts is None or facts.name != seen):
            raise company.Conflict("changed", facts=default_facts(facts))
        now = datetime.now(UTC)
        row = await db.get(ModelDefaultChoice, 1)
        if row is None:
            db.add(ModelDefaultChoice(id=1, name=name, kept=False, by_id=actor.id, by=actor.label, at=now, **_columns(infos[name].identity)))
        else:
            row.name, row.kept, row.by_id, row.by, row.at = name, False, actor.id, actor.label, now
            row.model_provider, row.model_id = infos[name].identity if infos[name].identity is not None else (None, None)
        db.add(ModelChoiceEvent(action="chosen", name=name, actor_id=actor.id, actor=actor.label, at=now))
        await db.flush()
        choices = await _read(db)
    _hold(choices)
    logger.info("models: %s chosen as the default by %s", name, actor.label)
    await company.warm()
    return default_facts(held.DefaultFacts(name, "administrator", actor.label, now))


async def keep_default(db, config, before: Iterable[Any], after: Iterable[Any], providers: Mapping[str, Any], *, last_model: bool = False) -> bool:
    """Refuse a change of the company's keys that takes away the default row; True when the change empties ``rows()``.

    *before* and *after* are the held keys (``company._held``) read under the
    caller's lock, before and with the change. The change may go on while
    the default's model is still offered, under its name or another (a
    setting joining or leaving a key renames the row it serves). When it
    would not: ``default`` while any row is offered afterwards (a model that
    stays is chosen first, or one the change brings is added and chosen
    first); otherwise ``last_model``, unless the caller passed *last_model*
    to say it knows. Only ``rows()`` count, so a row that is off never keeps
    a change going. When either merge fails, the guard stands aside, as the
    lists then answer alone.
    """
    choices = await _read(db)
    states = key_states.held_states()
    now = await asyncio.to_thread(_merge_or_none, config, Held(tuple(before), providers), states, choices)
    current = now.default_row() if now is not None else None
    if current is None:
        return False
    then = await asyncio.to_thread(_merge_or_none, config, Held(tuple(after), providers), states, choices)
    if then is None:
        return False
    offered = [model.name for model in then.rows()]
    identity = next((info.identity for info in now.row_infos() if info.name == current), None)
    if current in offered or (identity is not None and identity in {info.identity for info in then.row_infos() if info.off is None}):
        return False
    if offered:
        raise company.Conflict("default")
    if not last_model:
        raise company.Conflict("last_model")
    return True


def left_none(actor: str, act: str) -> None:
    """The line an operator tells an administrator's act from a broken secret by."""
    logger.warning("models: every model is off now: %s by %s", act, actor)

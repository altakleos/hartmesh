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
from collections.abc import Iterable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, inspect, select

from app.gateway.provider_keys import company
from deerflow.config import key_states
from deerflow.config import model_choices as held
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import Held, _list_places, _lists_with_choices, _requested_default, keyed, preview
from deerflow.config.model_provider_catalog import canonical
from deerflow.persistence.company_models import CompanyModelEvent, CompanyModelKey
from deerflow.persistence.model_choices import ModelChoiceEvent, ModelDefaultChoice, ModelRowSwitch
from deerflow.persistence.provider_keys import ProviderKeyRow

if TYPE_CHECKING:
    from app.gateway.provider_keys.new_companies import Asked

logger = logging.getLogger(__name__)

# The actors of choices no person made; every one starts with ``GATEWAY_ACTOR``.
MOVED_BY = "gateway-move"
UPGRADE_BY = "gateway-upgrade"
START_BY = "gateway-start"
# What keeps the earlier release's default from being recorded (``upgrade_waits_now``).
NO_SECRET = "model keys are stored that only the wrapping secret opens; supply the secret, or replace or remove those keys"
NEXT_START = "the next Gateway start keeps it"
# How many of the latest choices ``cn models`` prints.
LATEST = 10


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _identity(row) -> held.Identity | None:
    return (row.model_provider, row.model_id) if row.model_id is not None else None


def _columns(row: held.Row) -> dict[str, Any]:
    """The stored columns of the row a choice is made on: its model (``held.Identity``) and whether the lists give it."""
    provider, model_id = row.identity if row.identity is not None else (None, None)
    return {"model_provider": provider, "model_id": model_id, "listed": row.listed}


def _set_columns(record, row: held.Row) -> None:
    for column, value in _columns(row).items():
        setattr(record, column, value)


def choices_of(switches: Iterable[ModelRowSwitch], default: ModelDefaultChoice | None, version: int) -> held.Choices:
    """The stored rows as the holder takes them."""
    return held.Choices(
        {row.name: held.RowSwitch(row.name, bool(row.off), row.by_id, row.by, _utc(row.at), _identity(row), bool(row.listed)) for row in switches},
        held.DefaultChoice(default.name, bool(default.kept), default.by_id, default.by, _utc(default.at), _identity(default), bool(default.listed)) if default is not None else None,
        version,
    )


def model_settings(providers: Mapping[str, Any]) -> set[str]:
    """The settings a model provider's key is saved under; a search key's are none of them."""
    return {setting for provider in providers.values() for setting in provider.key.settings}


def _waits(company_key: bool, saved: Iterable[str], providers: Mapping[str, Any]) -> bool:
    """Whether the wrapping secret is absent while some model key is stored."""
    return company.cipher() is None and (company_key or bool(set(saved) & model_settings(providers)))


async def _waits_for_the_secret(db, providers: Mapping[str, Any]) -> bool:
    company_key = await db.scalar(select(CompanyModelKey.id).limit(1)) is not None
    return _waits(company_key, await db.scalars(select(ProviderKeyRow.variable)), providers)


def upgrade_waits_now(session, providers: Mapping[str, Any]) -> str | None:
    """What keeps the earlier release's default from being recorded, through a synchronous session (``cn models``); None once it is."""
    tables = inspect(session.connection())
    if not tables.has_table(ModelChoiceEvent.__tablename__):
        return NEXT_START
    if session.scalar(select(ModelChoiceEvent.sequence).where(ModelChoiceEvent.action == "upgraded").limit(1)) is not None:
        return None
    company_key = tables.has_table(CompanyModelKey.__tablename__) and session.scalar(select(CompanyModelKey.id).limit(1)) is not None
    saved = list(session.scalars(select(ProviderKeyRow.variable))) if tables.has_table(ProviderKeyRow.__tablename__) else []
    return NO_SECRET if _waits(company_key, saved, providers) else NEXT_START


def _merge_or_none(config, held_keys: Held, states, choices: held.Choices):
    """``preview``, or None when the merge fails; the error's class alone is logged, as its text can quote a key."""
    try:
        return preview(config, held_keys, states, choices)
    except Exception as error:  # noqa: BLE001 - the caller answers as the serving path does
        logger.error("models: the company's keys could not be merged to check the administrators' choices (%s)", type(error).__name__)
        return None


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
    its key first moved) and loses its mark. Under a name the lists give, the
    mark stays: the earlier release never offered that model, and turning the
    lists' own model off would take it from everyone. Without the wrapping
    secret nothing is converted, as nothing is moved.
    """
    if company.cipher() is None:
        return 0
    from app.gateway.provider_keys.move import MOVED, MOVER

    listed = await asyncio.to_thread(_listed, config)
    providers = await asyncio.to_thread(company.catalogue, config)
    converted: set[str] = set()
    async with sessions.begin() as db:
        await company._lock(db)
        for row in list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence))):
            names = {model["name"] for model in row.models if "name" in model and model.get("off")} - listed
            if not names:
                continue
            # A key can predate the move. Later moves can add more models to that same key.
            moved = await db.scalar(select(CompanyModelEvent.occurred_at).where(CompanyModelEvent.key_id == row.id, CompanyModelEvent.action == MOVED).order_by(CompanyModelEvent.sequence).limit(1))
            if moved is None:
                logger.warning("models: no move record for a disabled model's key, leaving its mark in place")
                continue
            at = _utc(moved)
            models = []
            for model in row.models:
                if model.get("off") and model.get("name") in names:
                    name = model["name"]
                    if name not in converted and await db.get(ModelRowSwitch, name) is None:
                        # A moved model is a row only its key brings, never one of the lists'.
                        db.add(ModelRowSwitch(name=name, off=True, by_id=MOVED_BY, by="", at=at, **_columns(held.Row(name, _named_identity(model, providers), False))))
                        db.add(ModelChoiceEvent(action="off", name=name, actor_id=MOVED_BY, actor="", at=at))
                    converted.add(name)
                    models.append({field: value for field, value in model.items() if field != "off"})
                else:
                    models.append(model)
            row.models = models
            row.version += 1
            db.add(CompanyModelEvent(key_id=row.id, action="selection", actor_id=MOVER.id, actor=MOVER.label, occurred_at=datetime.now(UTC)))
    if converted:
        logger.info("models: %d models switched off in an earlier release are switched off rows now", len(converted))
    return len(converted)


async def _stored_keys(db, providers) -> Held:
    """The keys at the time the caller acquired the company lock."""
    rows = await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence))
    keys = company._held(rows, company.cipher(), providers, warn=False)
    return Held(tuple(keys), providers)


async def load_choices(sessions, config) -> None:
    """Read the choices into the holder, as a start does, and write down the upgrade's default once.

    At the first start of this release on a database (an empty one too), with
    no default named by the lists, the default then in force is kept as the
    upgrade's: reordering the lists later leaves it where it is. That start is
    recorded either way. With no wrapping secret beside a stored model key,
    the start cannot serve the default the
    earlier release had, and writes nothing: the first start with the secret
    does it. A key the present secret cannot open, or a search key, does
    not hold it back. A merge that fails writes nothing either. Once the
    lists name a default, the kept one is released.

    Every start also writes down the models in use that the list has come to
    start switched off (``_keep_marked``).
    """
    held.forget_choices()
    requested = _requested_default(config)
    providers = await asyncio.to_thread(company.catalogue, config)
    async with sessions.begin() as db:
        await company._lock(db)
        choices = await _read(db)
        _hold(choices)
        upgraded = await db.scalar(select(ModelChoiceEvent.sequence).where(ModelChoiceEvent.action == "upgraded").limit(1)) is not None
        known = upgraded or await _record_upgrade(db, config, providers, choices)
        # Before a kept default is released: it was the default until this start.
        await _keep_marked(db, config, providers, default=known)
        if upgraded and requested and choices.default is not None and choices.default.kept:
            await db.execute(delete(ModelDefaultChoice).where(ModelDefaultChoice.id == 1))
            db.add(ModelChoiceEvent(action="released", name=choices.default.name, actor_id=START_BY, actor="", at=datetime.now(UTC)))
        await db.flush()
        choices = await _read(db)
    _hold(choices)


async def _record_upgrade(db, config, providers, choices: held.Choices) -> bool:
    """Record the first start of this release, with the default in force where nothing names one; False where that has to wait."""
    if await _waits_for_the_secret(db, providers):
        logger.warning("models: earlier release's default: waiting, %s", NO_SECRET)
        return False
    now = datetime.now(UTC)
    kept = None
    if not _requested_default(config) and choices.default is None:
        # The switches are held: the default in force is never a row switched off.
        # Use the supplied configuration with the keys read under the lock.
        merged = await asyncio.to_thread(_merge_or_none, config, await _stored_keys(db, providers), key_states.held_states(), choices)
        if merged is None:
            return False
        kept = next((info for info in merged.row_infos() if info.name == merged.default_row()), None)
    if kept is not None:
        db.add(ModelDefaultChoice(id=1, name=kept.name, kept=True, by_id=UPGRADE_BY, by="", at=now, **_columns(kept.row())))
        db.add(ModelChoiceEvent(action="kept", name=kept.name, actor_id=UPGRADE_BY, actor="", at=now))
    db.add(ModelChoiceEvent(action="upgraded", name=None, actor_id=UPGRADE_BY, actor="", at=now))
    await db.flush()
    return True


async def _merged(db, config, providers) -> tuple[Any, held.Choices]:
    """The configuration the next message would be built with, from what is stored now, under the caller's lock."""
    return await merged_with(db, config, await _stored_keys(db, providers))


async def merged_with(db, config, keys: Held) -> tuple[Any, held.Choices]:
    """The same with *keys*, for a change of them that is not stored yet."""
    choices = await _read(db)
    merged = await asyncio.to_thread(_merge_or_none, config, keys, key_states.held_states(), choices)
    if merged is None:
        # As the serving path answers a merge that fails: the lists alone, under the choices.
        merged = await asyncio.to_thread(_lists_with_choices, config._company_base or config, choices, keys)
    return merged, choices


def _unsettled(infos: Iterable[held.RowInfo], choices: held.Choices) -> list[held.RowInfo]:
    """The rows the list starts switched off and nobody has switched: only these can go off with a mark."""
    infos = list(infos)
    switches = held.switches_of([info.row() for info in infos], choices)
    return [info for info in infos if info.marked and info.name not in switches]


def _write_on(db, infos: Iterable[held.RowInfo], actor: company.Actor, at: datetime) -> None:
    """Write down that rows are on, as a switch does, so that no mark of the list ever takes them away."""
    for info in infos:
        db.add(ModelRowSwitch(name=info.name, off=False, by_id=actor.id, by=actor.label, at=at, **_columns(info.row())))
        db.add(ModelChoiceEvent(action="on", name=info.name, actor_id=actor.id, actor=actor.label, at=at))


async def _keep_marked(db, config, providers, *, default: bool) -> None:
    """At a start: write down each marked model that is in use here, before anything can make its mark count.

    In use is a model a company's key has, one an administrator chose as the
    default at any time, the default chosen or kept, and, with *default*,
    the default in force.
    """
    choices = await _read(db)
    keys = await _stored_keys(db, providers)
    merged = await asyncio.to_thread(_merge_or_none, config, keys, key_states.held_states(), choices)
    if merged is None:
        merged = await asyncio.to_thread(_lists_with_choices, config._company_base or config, choices, keys)
        default = False
    unsettled = _unsettled(merged.row_infos(), choices)
    if not unsettled:
        return
    had = keyed(keys)
    chosen = set(await db.scalars(select(ModelChoiceEvent.name).where(ModelChoiceEvent.action == "chosen")))
    chosen.add(held.chosen_row(choices.default, [info.row() for info in merged.row_infos()]))
    if default:
        chosen.add(merged.default_row())
    _write_on(db, [info for info in unsettled if info.identity in had or info.name in chosen], company.Actor(START_BY, ""), datetime.now(UTC))
    await db.flush()


async def ticked(db, config, providers, models: Iterable[held.Identity], actor: company.Actor) -> held.Choices | None:
    """Write down that an administrator ticked *models* for a company's key, where the list starts them switched off.

    Runs in the key's own transaction. Returns what to hold once it is
    committed, None where nothing was written. A model somebody switched off
    stays off.
    """
    merged, choices = await _merged(db, config, providers)
    models = set(models)
    found = [info for info in _unsettled(merged.row_infos(), choices) if info.identity in models]
    if not found:
        return None
    _write_on(db, found, actor, datetime.now(UTC))
    await db.flush()
    return await _read(db)


def _switch_facts(name: str, switch: held.RowSwitch | None, on: bool) -> dict[str, Any]:
    """*on* is said apart: a row the list starts switched off is off without a switch, by nobody and on no day."""
    return {"name": name, "on": on, "by": (switch.by or None) if switch else None, "at": switch.at.isoformat() if switch else None}


def default_facts(facts: held.DefaultFacts | None) -> dict[str, Any]:
    if facts is None:
        return {"name": None, "source": None, "by": None, "at": None}
    return {"name": facts.name, "source": facts.source, "by": facts.by or None, "at": facts.at.isoformat() if facts.at else None}


async def switch(sessions, name: str, on: bool, actor: company.Actor, *, asked: Asked | None = None) -> dict[str, Any]:
    """Switch a row on or off; its facts after the change.

    *asked* refuses a company the administrator was not shown (``new_companies``).

    Asking for the state a row already has writes nothing: when its last
    switch was this administrator's, the page is repeating itself and gets the
    facts; otherwise a colleague acted first (``changed``, with the facts).
    """
    config = await asyncio.to_thread(get_app_config)
    providers = await asyncio.to_thread(company.catalogue, config)
    async with sessions.begin() as db:
        await company.lock_for(db, actor)
        merged, choices = await _merged(db, config, providers)
        infos = merged.row_infos()
        rows = [info.row() for info in infos]
        found = next((info for info in infos if info.name == name), None)
        if found is None:
            raise company.Conflict("absent")
        target = found.row()
        # The switch that applies to the row: made under this name, or followed from a name gone.
        last = held.switches_of(rows, choices).get(name)
        if found.on == on:
            if last is not None and last.by_id == actor.id:
                return _switch_facts(name, last, on)
            raise company.Conflict("changed", facts=_switch_facts(name, last, on))
        if not on:
            offered = [model.name for model in merged.rows()]
            if offered == [name]:
                raise company.Conflict("only_model")
            if merged.default_row() == name:
                raise company.Conflict("default")
        now = datetime.now(UTC)
        # A default that is on only because every other marked row was off keeps its place.
        _write_on(db, [info for info in _unsettled(infos, choices) if info.name != name and info.name == merged.default_row()], company.Actor(START_BY, ""), now)
        # A switch followed from a name gone is replaced by this one; any other
        # row it reached keeps it, under that row's own name.
        kept, stale = held.inherited(rows, choices, name)
        if stale:
            await db.execute(delete(ModelRowSwitch).where(ModelRowSwitch.name.in_(stale)))
        for other, inherited in kept.items():
            db.add(ModelRowSwitch(name=other, off=inherited.off, by_id=inherited.by_id, by=inherited.by, at=inherited.at, **_columns(held.Row(other, inherited.identity, inherited.listed))))
        row = await db.get(ModelRowSwitch, name)
        if row is None:
            db.add(ModelRowSwitch(name=name, off=not on, by_id=actor.id, by=actor.label, at=now, **_columns(target)))
        else:
            row.off, row.by_id, row.by, row.at = not on, actor.id, actor.label, now
            _set_columns(row, target)
        db.add(ModelChoiceEvent(action="on" if on else "off", name=name, actor_id=actor.id, actor=actor.label, at=now))
        await db.flush()
        choices = await _read(db)
        if asked is not None:
            await asked.settle(merged, (await _merged(db, config, providers))[0])
    _hold(choices)
    logger.info("models: %s switched %s by %s", name, "on" if on else "off", actor.label)
    await company.warm()
    return _switch_facts(name, choices.switches.get(name), on)


async def choose_default(sessions, name: str, actor: company.Actor, *, seen: str | None = None, company_pays: bool = False) -> dict[str, Any]:
    """Make a row the default; the default's facts after the change.

    *seen* is the default as displayed when the administrator acted. If
    *name* is the default in force, the call writes nothing and succeeds only
    for the administrator who chose it (``changed`` for anyone else). If
    *seen* is given and the default in force differs from it, something
    changed it meanwhile: ``changed``, with no write.
    """
    config = await asyncio.to_thread(get_app_config)
    providers = await asyncio.to_thread(company.catalogue, config)
    async with sessions.begin() as db:
        await company.lock_for(db, actor)
        merged, choices = await _merged(db, config, providers)
        infos = {info.name: info for info in merged.row_infos()}
        if name not in infos:
            raise company.Conflict("absent")
        if not infos[name].on:
            raise company.Conflict("off")
        facts = merged.default_facts()
        if facts is not None and facts.name == name:
            if facts.source == "administrator" and choices.default is not None and choices.default.by_id == actor.id:
                return default_facts(facts)
            raise company.Conflict("changed", facts=default_facts(facts))
        if seen is not None and (facts is None or facts.name != seen):
            raise company.Conflict("changed", facts=default_facts(facts))
        # Recheck the source order here. It can change while the page is open.
        first = infos[name].sources[0]
        if first.kind == "company" and not company_pays:
            raise company.Conflict("company_pays", facts={"asked": asdict(first)})
        now = datetime.now(UTC)
        row = await db.get(ModelDefaultChoice, 1)
        if row is None:
            db.add(ModelDefaultChoice(id=1, name=name, kept=False, by_id=actor.id, by=actor.label, at=now, **_columns(infos[name].row())))
        else:
            row.name, row.kept, row.by_id, row.by, row.at = name, False, actor.id, actor.label, now
            _set_columns(row, infos[name].row())
        db.add(ModelChoiceEvent(action="chosen", name=name, actor_id=actor.id, actor=actor.label, at=now))
        # The mark no longer counts on this row, nor on the default it takes over from.
        _write_on(db, [info for info in _unsettled(infos.values(), choices) if info.name in (name, facts.name if facts else None)], actor, now)
        await db.flush()
        choices = await _read(db)
    _hold(choices)
    logger.info("models: %s chosen as the default by %s", name, actor.label)
    await company.warm()
    return default_facts(held.DefaultFacts(name, "administrator", actor.label, now))


async def check_replacement(db, config, current, providers, key_id, failed):
    """A default with no alternate source must work on the new credential.

    Use the actual remote id behind the row, which may be an alias. The
    default can have changed during the tests, so resolve it under the lock.
    """
    merged = await asyncio.to_thread(_merge_or_none, config, Held(tuple(current), providers), key_states.held_states(), await _read(db))
    if merged is None:
        return
    name = merged.default_row()
    info = next((i for i in merged.row_infos() if i.name == name), None)
    if not info or len(info.sources) != 1 or info.sources[0].key != key_id:
        return
    # Discovery tests the saved ID. A listed row may call the same model by
    # a different name when the company key supplies just the credential.
    if info.sources[0].model_id in failed or merged.without_states().model_id_of(name) in failed:
        raise company.Conflict("default")


async def keep_default(db, config, before: Iterable[Any], after: Iterable[Any], providers: Mapping[str, Any], *, last_model: bool = False) -> bool:
    """Refuse a change of the company's keys that takes away the default row; True when the change empties ``rows()``.

    *before* and *after* are the held keys (``company._held``) read under the
    caller's lock, before and with the change. The change may go on while
    the default's row is still offered: under its name, or under the name a
    setting joining or leaving a key gives it (``held.carried``). When it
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
    default_row = next(info.row() for info in now.row_infos() if info.name == current)
    if held.carried(default_row, [info.row() for info in then.row_infos() if info.on]):
        return False
    if offered:
        raise company.Conflict("default")
    if not last_model:
        raise company.Conflict("last_model")
    return True


def left_none(actor: str, act: str) -> None:
    """The line an operator tells an administrator's act from a broken secret by."""
    logger.warning("models: every model is off now: %s by %s", act, actor)

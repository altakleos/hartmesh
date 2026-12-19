"""A company's own model keys, held in memory, and the list of models a run uses.

The Gateway reads its store of company keys when it starts and after every
change it commits, and hands them here with ``hold``; the store stays the
source of truth. The harness never reads the store and never imports the
Gateway. The keys are held in this process only.

``apply_company_keys`` lays the held keys over the configuration the lists
gave, whose entries are the rows people choose from. A key's model joins each
row whose ``model_provider`` and ``model`` match it, directly or through the
catalogue's ``same_as``, as one more key of that row. A model no row matches
becomes a new row, ``{model provider}:{identifier}`` (for an address key, see
``address_row_name``), placed after every listed row by key sequence.

Every key of a row gets its own entry. The row's name goes to the key asked
first, and that entry's ``fallbacks`` list the remaining keys, at most 8, so
no other model stands in for a row that has company keys. The
order: company keys marked to be used first, oldest first; the row's own key
from the lists; the remaining company keys, oldest first.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from deerflow.config.model_config import ModelConfig
from deerflow.config.model_provider_catalog import canonical

if TYPE_CHECKING:
    from deerflow.config.app_config import AppConfig
    from deerflow.config.model_provider_catalog import Provider

logger = logging.getLogger(__name__)

PROVIDER_SUFFIX = "provider"
# What an address's own model is called with: requests written for OpenAI.
ADDRESS_CLIENT = "langchain_openai:ChatOpenAI"
# DeerFlow's bound on a model's ``fallbacks``.
MAX_FALLBACKS = 8


@dataclass(frozen=True)
class CompanyKey:
    """One key of the company store, as the Gateway read it."""

    id: str
    sequence: int
    provider: str | None
    address: str
    # None: the wrapping secret does not open it, so it makes no entry.
    key: str | None = field(repr=False)
    models: tuple[str, ...] = ()
    first: bool = False
    # False for an address an administrator wrote: no model provider, or not
    # its model provider's own address. Its entries carry ``endpoint_policy``.
    own_address: bool = True


@dataclass(frozen=True)
class Held:
    """What ``hold`` was given, swapped whole and never changed."""

    keys: tuple[CompanyKey, ...] = ()
    providers: Mapping[str, Provider] = field(default_factory=dict, repr=False)
    version: int = -1


_lock = threading.Lock()
_held = Held()


def hold(keys: Iterable[CompanyKey], providers: Mapping[str, Provider], *, version: int) -> bool:
    """Replace the held keys, unless what is held already came from a later state of the store.

    *version* is the store's last change at the time it was read. Readers that
    finish out of order cannot put an earlier state back.
    """
    global _held
    snapshot = Held(tuple(sorted(keys, key=lambda k: k.sequence)), dict(providers), version)
    with _lock:
        if version < _held.version:
            return False
        _held = snapshot
    return True


def held() -> Held:
    return _held


def forget() -> None:
    """Hold nothing, whatever was held: a Gateway start reads the store afresh."""
    global _held
    with _lock:
        _held = Held()


def apply_company_keys(config: AppConfig) -> AppConfig:
    """Return *config* with the held keys laid over the rows its lists gave.

    Given a configuration this built, it builds again from the one beneath with
    what is held now. With no key that reaches a model it returns that
    configuration itself. A new snapshot is returned for every change, so a run
    keeps the one it started with. Each configuration keeps the last result
    built from it, so configurations in use side by side never undo each
    other's. A merge that fails leaves the lists as they are, with an error
    in the log, until what is held changes.
    """
    from deerflow.config.app_config import AppConfig

    if not isinstance(config, AppConfig):
        return config
    base = config._company_base or config
    snapshot = _held
    if not any(key.key is not None and key.models for key in snapshot.keys):
        return base
    cached = base._company_merged
    # A copy of a configuration carries its private fields: the result is
    # this one's only when it was built from this very configuration.
    if cached is not None and cached[0] is snapshot and cached[1] is base:
        return cached[2]
    try:
        result = _merge(base, snapshot)
    except Exception as error:
        # The error's type only: its text can quote an entry, key included.
        logger.error("The company's keys could not be added to the models of the lists (%s); the lists answer alone.", type(error).__name__)
        result = base
    base._company_merged = (snapshot, base, result)
    return result


def _key_fields(use: str) -> frozenset[str]:
    from deerflow.config.model_lists import _key_fields as fields_of

    return fields_of(use) | {"api_key"}


def _has_key(row: ModelConfig) -> bool:
    """A row's own entry asks with a key unless the key it names is empty."""
    present = [value for name, value in (row.model_extra or {}).items() if name in _key_fields(row.use)]
    return not present or any(isinstance(value, str) and value.strip() for value in present)


def _with_key(row: ModelConfig, secret: str) -> dict[str, Any]:
    """A copy of the row's entry in which only the key differs."""
    values = row.model_dump(exclude_unset=True)
    for name in _key_fields(row.use):
        values.pop(name, None)
    values["api_key"] = secret
    return values


def _provider_entry(provider: Provider, key: CompanyKey, model_id: str) -> dict[str, Any] | None:
    """The entry a model provider's catalogue gives a model, called with a company key."""
    values = provider.settings(model_id, key.key)
    if not key.own_address:
        if provider.address_field is None:
            logger.warning("A company key for %s is not at an address its client can be sent to; it is not used.", provider.id)
            return None
        values[provider.address_field] = key.address
        values["endpoint_policy"] = "public"
    return {**values, "model": model_id, "model_provider": provider.id}


def address_row_name(address: str, model_id: str) -> str:
    """The row name for a model that only a key at a typed-in address offers.

    Everyone is sent the names of the models, so the name carries the
    model's identifier and a short digest of the address, never the address.
    """
    return f"{model_id}@{hashlib.sha256(address.encode()).hexdigest()[:8]}"


def _address_entry(key: CompanyKey, model_id: str) -> dict[str, Any]:
    return {"use": ADDRESS_CLIENT, "base_url": key.address, "api_key": key.key, "model": model_id, "endpoint_policy": "public"}


def _row_identity(row: ModelConfig, providers: Mapping[str, Provider]) -> tuple[str | None, str] | None:
    provider_id = (row.model_extra or {}).get("model_provider")
    if not isinstance(provider_id, str):
        # A row with no model provider is never joined.
        return None
    return canonical(providers, provider_id, row.model)


class _Row:
    """A row being built: the keys that reach it, each with the entry it calls."""

    def __init__(self, name: str, template: ModelConfig | None) -> None:
        self.name = name
        self.template = template
        self.own: dict[str, Any] | None = None
        self.keys: list[tuple[CompanyKey, dict[str, Any]]] = []

    def add(self, key: CompanyKey, values: dict[str, Any]) -> None:
        # A key reaches a row once, by the first of its models that is that row.
        if all(known.id != key.id for known, _ in self.keys):
            self.keys.append((key, values))

    def line(self) -> list[tuple[str, CompanyKey | None, dict[str, Any]]]:
        """``(suffix, key, entry)`` for each key, in the order they are asked."""
        line = [(key.id, key, values) for key, values in self.keys if key.first]
        if self.own is not None:
            line.append((PROVIDER_SUFFIX, None, self.own))
        line.extend((key.id, key, values) for key, values in self.keys if not key.first)
        return line


def _merge(base: AppConfig, snapshot: Held) -> AppConfig:
    providers = snapshot.providers
    listed = list(base.models)
    identities = [_row_identity(row, providers) for row in listed]
    rows: dict[int, _Row] = {}
    new_rows: dict[tuple[str | None, ...], _Row] = {}
    taken = {row.name for row in listed}

    for key in snapshot.keys:
        if key.key is None:
            continue
        provider = providers.get(key.provider) if key.provider is not None else None
        for model_id in key.models:
            identity = canonical(providers, key.provider, model_id) if key.provider is not None else None
            joined = [index for index, value in enumerate(identities) if identity is not None and value == identity]
            for index in joined:
                row = listed[index]
                own_provider = (row.model_extra or {}).get("model_provider") == key.provider
                if own_provider and key.own_address:
                    values = _with_key(row, key.key)
                elif provider is not None:
                    values = _provider_entry(provider, key, model_id)
                else:
                    logger.warning("A company key names a model provider this installation does not have; it is not used for %s.", row.name)
                    values = None
                if values is not None:
                    rows.setdefault(index, _Row(row.name, row)).add(key, values)
            if joined:
                continue
            if identity is None:
                group: tuple[str | None, ...] = ("", key.address, model_id)
                name = address_row_name(key.address, model_id)
                values = _address_entry(key, model_id)
            elif provider is None:
                logger.warning("A company key names a model provider this installation does not have; its models are not offered.")
                continue
            else:
                group = identity
                name = f"{identity[0]}:{identity[1]}"
                values = _provider_entry(provider, key, model_id)
                if values is None:
                    continue
            entry = new_rows.get(group)
            if entry is None:
                if name in taken:
                    logger.warning("A model a company key brings has the name of a model of the lists; it is not offered.")
                    continue
                taken.add(name)
                entry = new_rows[group] = _Row(name, None)
                display = _display_name(providers, identity, key.provider, model_id)
            else:
                display = entry.keys[0][1]["display_name"]
            entry.add(key, {**values, "display_name": display})

    if not rows and not new_rows:
        return base

    models: list[ModelConfig] = []
    key_entries: list[ModelConfig] = []
    key_rows: dict[str, str] = {}
    entry_keys: dict[str, str] = {}

    def build(row: _Row) -> ModelConfig:
        line = row.line()
        named = [(row.name, *line[0])]
        for suffix, key, values in line[1:]:
            name = f"{row.name}~{suffix}"
            if name in taken:
                logger.warning("A key of %s would have the name of another entry; it is not used.", row.name)
                continue
            taken.add(name)
            named.append((name, suffix, key, values))
        if len(named) > MAX_FALLBACKS + 1:
            logger.warning("%s has more keys than can stand in for it; the last %d are not used.", row.name, len(named) - MAX_FALLBACKS - 1)
            named = named[: MAX_FALLBACKS + 1]
        fallbacks = [name for name, *_ in named[1:]]
        built = []
        for position, (name, _, key, values) in enumerate(named):
            data = {**values, "name": name, "fallbacks": [] if position else fallbacks, "aliases": []}
            if row.template is not None:
                # People know the row by these, whichever key is asked first.
                data["display_name"] = row.template.display_name
                data["description"] = row.template.description
                if not position:
                    data["aliases"] = list(row.template.aliases)
            built.append(ModelConfig.model_validate(data))
            if key is not None:
                entry_keys[name] = key.id
            if position:
                key_rows[name] = row.name
        key_entries.extend(built[1:])
        return built[0]

    for index, row in enumerate(listed):
        found = rows.get(index)
        if found is None:
            models.append(row)
            continue
        found.own = row.model_dump(exclude_unset=True) if _has_key(row) else None
        models.append(build(found))
    models.extend(build(row) for row in new_rows.values())

    result = base.model_copy(update={"models": [*models, *key_entries]})
    by_name: dict[str, ModelConfig] = {}
    for model in result.models:
        by_name.setdefault(model.name, model)
    result._models_by_name = by_name
    result._managed_model_names = set(base._managed_model_names)
    result._listed_models = listed
    result._key_entries = key_rows
    result._entry_keys = entry_keys
    result._company_base = base
    # The copy carried the base's cache, which holds the result before this
    # one: dropped, so a removed key's secret is not kept alive by its successor.
    result._company_merged = None
    return result


def _display_name(providers: Mapping[str, Provider], identity: tuple[str | None, str] | None, provider_id: str | None, model_id: str) -> str:
    for pid, mid in ((identity or (None, model_id)), (provider_id, model_id)):
        provider = providers.get(pid) if pid is not None else None
        for model in provider.models if provider else ():
            if model.id == mid:
                return model.name
    return model_id

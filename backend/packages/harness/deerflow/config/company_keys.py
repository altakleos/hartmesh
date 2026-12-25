"""A company's own model keys, held in memory, and the list of models a run uses.

The Gateway reads its store of company keys when it starts and after every
change it commits, and hands them here with ``hold``; the store stays the
source of truth. The harness never reads the store and never imports the
Gateway. The keys are held in this process only, and so, with
``hold_moved``, are the saved models the store records as moved.

``apply_company_keys`` lays the held keys over the configuration the lists
gave, whose entries are the rows people choose from. A key's model joins each
row whose ``model_provider`` and ``model`` match it, directly or through the
catalogue's ``same_as``, as one more key of that row. A model no row matches
becomes a new row, ``{model provider}:{identifier}`` (for an address key, see
``address_row_name``), placed after every listed row by key sequence, or after
those under its heading where models have one (``_in_order``).

Every key of a row gets its own entry. The row's name goes to the key asked
first. The order: company keys marked to be used first, oldest first; the
row's own key from the lists; the remaining company keys, oldest first.

The merge runs whether or not a company key is held. Each entry learns the
key it calls through (``KeyRef``), its address and the model identifier it
sends, and each row gets its line, written into its ``fallbacks`` in place of
any the lists gave (see ``_place_lines``).

The states held in ``key_states`` apply too, with or without a company key:
``_may_stand_in`` keeps entries under a state out of every line, and the row's
name moves to the earliest free key. With no free key the row is still
listed, named on its first key, and the factory
builds for it a model that sends nothing (``models.unanswered``). The same
keys with no state give the line before states, kept beside it
(``AppConfig.without_states``).

The administrators' choices held in ``model_choices`` apply too, whether or
not any company key is held: a row that is off is removed from ``models``
together with every entry its keys gave it (``AppConfig.row_infos`` still
lists it), and the default in force goes first (``AppConfig.default_facts``),
before any line is written. A row the lists start switched off is removed the
same way while nobody set it up (``model_choices.starting_off``).
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from deerflow.config import key_states, model_choices, where_text_goes
from deerflow.config.key_states import NO_STATES, States
from deerflow.config.model_choices import NO_CHOICES, Choices, Row, RowInfo, Source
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
class NamedModel:
    """A model an earlier release offered under a name of its own, moved with its key.

    *entry* is what that release called it with, without the key. *place* is
    its position among the models it was saved with, where they had one.
    """

    id: str
    name: str
    entry: Mapping[str, Any] = field(repr=False)
    place: int | None = None


# The ref of a row's own key when no setting names it: ``row:{row name}``.
ROW_REF = "row:"


@dataclass(frozen=True)
class KeyRef:
    """Which key an entry calls through: a company key by its id, or the provider's key by its setting.

    A row whose setting is not known (a configuration written by hand) is its
    own key, ``("provider", "row:{row name}")``.
    """

    kind: Literal["company", "provider"]
    ref: str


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
    # Models an earlier release named, each kept under that name.
    named: tuple[NamedModel, ...] = ()


@dataclass(frozen=True)
class Held:
    """What ``hold`` was given, swapped whole and never changed."""

    keys: tuple[CompanyKey, ...] = ()
    providers: Mapping[str, Provider] = field(default_factory=dict, repr=False)
    version: int = -1


_lock = threading.Lock()
_held = Held()
# The saved models the store records as moved, by name and revision.
_moved: frozenset[tuple[str, str | None]] = frozenset()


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


def hold_moved(records: Iterable[tuple[str, str | None]]) -> None:
    """Replace the held saved models the store records as moved, by name and revision.

    The company's store serves each of them from then on: ``merge_managed_models``
    leaves them out of a saved-models file that stays.
    """
    global _moved
    snapshot = frozenset(records)
    with _lock:
        _moved = snapshot


def moved() -> frozenset[tuple[str, str | None]]:
    return _moved


def forget() -> None:
    """Hold nothing, whatever was held: a Gateway start reads the store afresh."""
    global _held, _moved
    with _lock:
        _held = Held()
        _moved = frozenset()


def apply_company_keys(config: AppConfig) -> AppConfig:
    """Return *config* with the held keys, states and choices laid over the rows its lists gave.

    Given a configuration this built, it builds again from the one beneath with
    what is held now, also when nothing is held, so each row's stand-ins are written. A
    new snapshot is returned for every change of the keys, the states or the
    choices, so a run keeps the one it started with. Each configuration keeps the last result
    built from it, so configurations in use side by side never undo each
    other's, and builds again once one of its fields is replaced. A merge
    that fails leaves the lists without their company keys, with an error in
    the log, until what is held or the configuration changes; the choices
    still apply to them (``_lists_with_choices``).
    """
    from deerflow.config.app_config import AppConfig

    if not isinstance(config, AppConfig):
        return config
    base = config._company_base or config
    snapshot = _held
    states = key_states.held_states()
    choices = model_choices.held_choices()
    fields = _fields(base)
    cached = base._company_merged
    # A copy of a configuration carries its private fields: the result is
    # this one's only when it was built from this very configuration, and
    # only while that configuration still holds the objects it was built from.
    if cached is not None and cached[0][0] is snapshot and cached[0][1] is states and cached[0][2] is choices and cached[1] is base and _same(cached[3], fields):
        return cached[2]
    try:
        result = merge(base, snapshot, states, choices)
    except Exception as error:
        # The error's type only: its text can quote an entry, key included.
        logger.error("The company's keys could not be added to the models of the lists (%s); the lists answer alone.", type(error).__name__)
        result = _lists_with_choices(base, choices, snapshot)
    base._company_merged = ((snapshot, states, choices), base, result, fields)
    return result


def merge(config: AppConfig, held_keys: Held, states: States = NO_STATES, choices: Choices = NO_CHOICES) -> AppConfig:
    """The list *held_keys*, *states* and *choices* give over *config*'s lists, whatever this process holds.

    ``apply_company_keys`` calls it with what is held; a process that reads the
    store itself (``cn models``) calls it with what it read. When a state
    applies, the same keys with no state are merged too, for the line before
    states (``AppConfig.without_states``).
    """
    base = config._company_base or config
    result = _merge(base, held_keys, states, choices)
    if result._blocked:
        result._without_states = _merge(base, held_keys, NO_STATES, choices)
    return result


def _fields(config: AppConfig) -> tuple[tuple[str, Any], ...]:
    """Every field of *config*, its extra ones included, with the object it holds now."""
    return (*config.__dict__.items(), *(config.__pydantic_extra__ or {}).items())


def _same(before: tuple[tuple[str, Any], ...], now: tuple[tuple[str, Any], ...]) -> bool:
    """Whether each field still holds the very object it held: a field replaced in place is a change."""
    return len(before) == len(now) and all(name == other and value is current for (name, value), (other, current) in zip(before, now, strict=True))


def preview(config: AppConfig, held_keys: Held, states: States = NO_STATES, choices: Choices = NO_CHOICES) -> AppConfig:
    """What the next message would be built with after a change: the merge alone, kept in no cache."""
    return _merge(config._company_base or config, held_keys, states, choices)


def _lists_with_choices(base: AppConfig, choices: Choices, held_keys: Held = Held()) -> AppConfig:
    """The lists alone under *choices*, for a merge that failed: no row switched off, the default first.

    Uses no key, only which models the held ones name, so it cannot fail on
    one; whatever else fails, the lists answer as they are.
    """
    try:
        rows = [Row(row.name, _row_identity(row, held_keys.providers), True) for row in base.models]
        models = _in_order(base, list(base.models), _headings(base, rows, held_keys.providers))
        rows = [Row(row.name, _row_identity(row, held_keys.providers), True) for row in models]
        off, infos = _switched(base, choices, rows, models, {}, held_keys)
        kept = [row.model_copy(update={"fallbacks": [name for name in row.fallbacks if name not in off]}) for row in models if row.name not in off]
        choice = model_choices.following(choices.default, rows, [row.name for row in kept])
        found = model_choices.effective_default([row.name for row in kept], [row.name for row in kept], choice, _requested_default(base))
        if found is not None:
            kept.sort(key=lambda row: row.name != found[0])
        result = base.model_copy(update={"models": kept})
        result._models_by_name = {row.name: row for row in reversed(kept)}
        result._listed_models = list(base.models)
        result._company_base = base
        result._company_merged = None
        result._without_states = None
        result._row_infos = infos
        result._default_facts = model_choices.facts_of(found, choice)
        return result
    except Exception as error:  # noqa: BLE001 - the lists as they are, rather than none
        logger.error("The administrators' choices could not be applied to the models of the lists (%s).", type(error).__name__)
        return base


def _requested_default(config: AppConfig) -> str | None:
    """The default the lists name, whether or not its row is offered."""
    policy = getattr(config, "model_policy", None)
    value = policy.get("requested_default") if isinstance(policy, Mapping) else None
    return value if isinstance(value, str) and value else None


def _said(config: AppConfig, field: str) -> dict[str, Any]:
    """What the lists say in *field* about their rows, by name (``model_lists._marks``)."""
    policy = getattr(config, "model_policy", None)
    rows = policy.get("rows") if isinstance(policy, Mapping) else None
    return {row["name"]: row[field] for row in (rows if isinstance(rows, list) else ()) if isinstance(row, Mapping) and row.get(field) and isinstance(row.get("name"), str)}


def _headings(config: AppConfig, rows: Iterable[Row], providers: Mapping[str, Provider]) -> dict[str, str]:
    """The heading of each row that has one: the lists' word, else that of the row's model at its model provider."""
    said = _said(config, "good_for")
    found = {}
    for row in rows:
        heading = said.get(row.name)
        if heading is None and row.identity is not None and row.identity[0] in providers:
            heading = next((model.good_for for model in providers[row.identity[0]].models if model.id == row.identity[1]), None)
        if heading in model_choices.HEADINGS:
            found[row.name] = heading
    return found


def _in_order(config: AppConfig, models: list[ModelConfig], headings: Mapping[str, str]) -> list[ModelConfig]:
    """Sort *models* by group, then list position. All surfaces use this result.

    Rows from company keys alone keep their sequence at the end of their group.
    A no-op if there are no groups.
    """
    if not headings:
        return models
    policy = getattr(config, "model_policy", None)
    order = policy.get("order") if isinstance(policy, Mapping) else None
    places = {name: place for place, name in enumerate(order if isinstance(order, list) else ())}
    return sorted(models, key=lambda model: (model_choices.rank(headings.get(model.name)), places.get(model.name, len(places))))


def keyed(held_keys: Held) -> frozenset[tuple[str | None, str]]:
    """The models the company's keys have, as rows are joined; also of a key no secret opens."""
    return frozenset(canonical(held_keys.providers, key.provider, model) for key in held_keys.keys if key.provider is not None for model in (*key.models, *(named.id for named in key.named)))


def _switched(config: AppConfig, choices: Choices, choice_rows: list[Row], models: Iterable[ModelConfig], sources: Mapping[str, tuple[Source, ...]], held_keys: Held) -> tuple[set[str], list[RowInfo]]:
    """The names of the rows that are off, for either reason, and every row as ``RowInfo``."""
    marked = _said(config, "starts_off")
    headings = _headings(config, choice_rows, held_keys.providers)
    switches = model_choices.switches_of(choice_rows, choices)
    # Without the pages that explain a mark, it takes no model from anybody. ``RowInfo.marked`` still
    # has it, so what administrators do with the row is recorded and protects it later.
    ready = where_text_goes.WHERE_TEXT_GOES_READY
    waiting = model_choices.starting_off(choice_rows, marked, choices, _requested_default(config), keyed(held_keys) if marked else ())
    infos = []
    for model, row in zip(models, choice_rows, strict=True):
        provider = (model.model_extra or {}).get("model_provider")
        switch = switches.get(row.name)
        infos.append(
            RowInfo(
                row.name,
                model.display_name,
                provider if isinstance(provider, str) else None,
                config.row_model_id(row.name) or model.model,
                sources.get(row.name, (Source("provider"),)),
                switch if switch is not None and switch.off else None,
                row.identity,
                row.listed,
                marked=row.name in marked,
                starts_off=ready and row.name in waiting,
                will_start_off=not ready and row.name in waiting,
                good_for=headings.get(row.name),
            )
        )
    return {info.name for info in infos if not info.on}, infos


def _may_stand_in(config: AppConfig, entry: str) -> bool:
    """Whether *entry* may take a place in a line: its row is offered, a row of ``config.rows()``, and it is in no state.

    The one place that decides it: whatever else keeps an entry out of every
    line is added here.
    """
    row = config.row_of(entry)
    return row is not None and config.get_row_config(row) is not None and config.state_of(entry) is None


def _key_fields(use: str) -> frozenset[str]:
    from deerflow.config.model_lists import _key_fields as fields_of

    return fields_of(use) | {"api_key"}


def key_value(entry: ModelConfig) -> str | None:
    """The key an entry's own settings carry (its ``api_key`` or its adapter's key field); None when it has none."""
    for name, value in (entry.model_extra or {}).items():
        if name in _key_fields(entry.use) and isinstance(value, str) and value.strip():
            return value.strip()
    return None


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

    def __init__(self, name: str, template: ModelConfig | None, *, place: int | None = None, order: tuple[int, ...] = ()) -> None:
        self.name = name
        self.template = template
        self.own: dict[str, Any] | None = None
        self.keys: list[tuple[CompanyKey, dict[str, Any]]] = []
        self.model_ids: dict[str, str] = {}
        # Where a row of no list goes: an earlier place first, then the order it was added in.
        self.place = place
        self.order = order

    def add(self, key: CompanyKey, model_id: str, values: dict[str, Any]) -> None:
        # A key reaches a row once, by the first of its models that is that row.
        if key.id not in self.model_ids:
            self.model_ids[key.id] = model_id
            self.keys.append((key, values))

    def line(self) -> list[tuple[str, CompanyKey | None, dict[str, Any]]]:
        """``(suffix, key, entry)`` for each key, in the order they are asked."""
        keys = sorted(self.keys, key=lambda pair: pair[0].sequence)
        line = [(key.id, key, values) for key, values in keys if key.first]
        if self.own is not None:
            line.append((PROVIDER_SUFFIX, None, self.own))
        line.extend((key.id, key, values) for key, values in keys if not key.first)
        return line


def _row_values(row: ModelConfig, key: CompanyKey, provider: Provider | None, model_id: str) -> dict[str, Any] | None:
    """The entry a key calls a row's model with: the row's own, or its model provider's."""
    own_provider = (row.model_extra or {}).get("model_provider") == key.provider
    if own_provider and key.own_address:
        return _with_key(row, key.key)
    if provider is not None:
        return _provider_entry(provider, key, model_id)
    logger.warning("A company key names a model provider this installation does not have; it is not used for %s.", row.name)
    return None


def _list_places(config: AppConfig) -> dict[str, int]:
    """Each row's position in the lists, also of a row they leave out, as the render reports them."""
    policy = getattr(config, "model_policy", None)
    rows = policy.get("rows") if isinstance(policy, Mapping) else None
    places: dict[str, int] = {}
    for position, row in enumerate(rows if isinstance(rows, list) else ()):
        name = row.get("name") if isinstance(row, Mapping) else None
        if isinstance(name, str):
            places.setdefault(name, position)
    return places


def _template(model: NamedModel) -> ModelConfig | None:
    try:
        return ModelConfig.model_validate({**model.entry, "name": model.name})
    except ValueError:
        logger.warning("A model a previous release saved has fields this release cannot read; it is not offered.")
        return None


def _key_ref(row: str, key: CompanyKey | None, settings: Mapping[str, str]) -> KeyRef:
    """The key an entry of *row* calls through: the company key, else the row's own by its setting."""
    if key is not None:
        return KeyRef("company", key.id)
    return KeyRef("provider", settings.get(row) or f"{ROW_REF}{row}")


def _merge(base: AppConfig, snapshot: Held, states: States = NO_STATES, choices: Choices = NO_CHOICES) -> AppConfig:
    providers = snapshot.providers
    settings = _settings(base)
    listed = list(base.models)
    identities = [_row_identity(row, providers) for row in listed]
    listed_names: dict[str, int] = {}
    for index, row in enumerate(listed):
        listed_names.setdefault(row.name, index)
    rows: dict[int, _Row] = {}
    named_rows: dict[str, _Row] = {}
    new_rows: dict[tuple[str | None, ...], _Row] = {}
    taken = {row.name for row in listed}
    readable = [key for key in snapshot.keys if key.key is not None]

    # Models an earlier release named keep that name: the row of the lists
    # that has it, when it is that model, or a row of their own.
    for key in readable:
        provider = providers.get(key.provider) if key.provider is not None else None
        for position, model in enumerate(key.named):
            index = listed_names.get(model.name)
            if index is not None:
                identity = canonical(providers, key.provider, model.id) if key.provider is not None else None
                if identity is None or identities[index] != identity:
                    logger.warning("A model a previous release saved has the name of another model of the lists; it is not offered.")
                    continue
                values = _row_values(listed[index], key, provider, model.id)
                if values is not None:
                    rows.setdefault(index, _Row(listed[index].name, listed[index])).add(key, model.id, values)
                continue
            entry = named_rows.get(model.name)
            if entry is None:
                template = _template(model)
                if template is None:
                    continue
                taken.add(model.name)
                entry = named_rows[model.name] = _Row(model.name, template, place=model.place, order=(key.sequence, 0, position))
            entry.add(key, model.id, {**model.entry, "api_key": key.key})
    named_identities = {name: _row_identity(row.template, providers) for name, row in named_rows.items()}

    for key in readable:
        provider = providers.get(key.provider) if key.provider is not None else None
        for position, model_id in enumerate(key.models):
            identity = canonical(providers, key.provider, model_id) if key.provider is not None else None
            joined = [index for index, value in enumerate(identities) if identity is not None and value == identity]
            for index in joined:
                values = _row_values(listed[index], key, provider, model_id)
                if values is not None:
                    rows.setdefault(index, _Row(listed[index].name, listed[index])).add(key, model_id, values)
            kept = [name for name, value in named_identities.items() if identity is not None and value == identity]
            for name in kept:
                values = _row_values(named_rows[name].template, key, provider, model_id)
                if values is not None:
                    named_rows[name].add(key, model_id, values)
            if joined or kept:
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
                entry = new_rows[group] = _Row(name, None, order=(key.sequence, 1, position))
                display = _display_name(providers, identity, key.provider, model_id)
            else:
                display = entry.keys[0][1]["display_name"]
            entry.add(key, model_id, {**values, "display_name": display})

    models: list[ModelConfig] = []
    key_entries: list[ModelConfig] = []
    key_rows: dict[str, str] = {}
    entry_keys: dict[str, str] = {}
    row_models: dict[str, str] = {}
    # Each row's keys in the order they are asked, before any state moves its name.
    sources: dict[str, tuple[Source, ...]] = {}

    def build(row: _Row) -> ModelConfig:
        line = _buildable(row.name, row.line())
        sources[row.name] = tuple(Source("provider") if key is None else Source("company", key.id, key.provider, row.model_ids[key.id]) for _, key, _ in line)
        if row.template is not None and all(key is None for _, key, _ in line):
            # Every company key of the row was dropped: it is the row the lists give.
            return row.template
        # What people are sent as the row's model: the lists' own value, or the
        # canonical one for a row only keys bring; never the first key's.
        row_models[row.name] = row.template.model if row.template is not None else canonical(providers, line[0][1].provider, line[0][2]["model"])[1]
        # The name moves to the earliest free key; with none free it stays on
        # the first, which is then built to answer nothing.
        free = next((at for at, (_, key, values) in enumerate(line) if key_states.blocking(states, _key_ref(row.name, key, settings), values.get("model")) is None), 0)
        line = [line[free], *line[:free], *line[free + 1 :]]
        named = [(row.name, *line[0])]
        for suffix, key, values in line[1:]:
            name = f"{row.name}~{suffix}"
            if name in taken:
                logger.warning("A key of %s would have the name of another entry; it is not used.", row.name)
                continue
            taken.add(name)
            named.append((name, suffix, key, values))
        built = []
        for position, (name, _, key, values) in enumerate(named):
            # The line is placed once every entry exists (``_place_lines``).
            data = {**values, "name": name, "fallbacks": [], "aliases": []}
            if row.template is not None:
                # People know the row by these, whichever key is asked first.
                data["display_name"] = row.template.display_name
                data["description"] = row.template.description
                if not position:
                    data["aliases"] = list(row.template.aliases)
            built.append(ModelConfig.model_validate(data))
            if key is not None:
                # Preserve the original adapter only for the saved entry,
                # never for a relay or a replacement from the lists.
                if row.name in named_rows and any(item.name == row.name for item in key.named):
                    built[-1]._moved_profile = True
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
    # A named row the lists name but leave out (its setting is not set) goes
    # back to the place they give it; every other row of no list follows them.
    places = _list_places(base)
    ordered = [(places.get(model.name), model) for model in models]
    for place, row in sorted(((places[name], row) for name, row in named_rows.items() if name in places), key=lambda pair: pair[0]):
        earlier = [at for at, (other, _) in enumerate(ordered) if other is not None and other < place]
        placed = [at for at, (other, _) in enumerate(ordered) if other is not None]
        at = earlier[-1] + 1 if earlier else (placed[0] if placed else len(ordered))
        ordered.insert(at, (place, build(row)))
    models = [model for _, model in ordered]
    rest = [row for name, row in named_rows.items() if name not in places] + list(new_rows.values())
    models.extend(build(row) for row in sorted(rest, key=lambda row: (row.place is None, row.place or 0, row.order)))

    # The model each row is, as rows are joined, and whether the lists give
    # the row: what a choice follows once its row's name is gone.
    choice_rows = {listed[index].name: Row(listed[index].name, identities[index], True) for index in reversed(range(len(listed)))}
    # A moved model under a name the lists give, while they leave that row out, counts as theirs.
    choice_rows.update({name: Row(name, identity, name in places) for name, identity in named_identities.items()})
    choice_rows.update({row.name: Row(row.name, group if len(group) == 2 else None, False) for group, row in new_rows.items()})
    models = _in_order(base, models, _headings(base, choice_rows.values(), providers))

    result = base.model_copy(update={"models": [*models, *key_entries]})
    by_name: dict[str, ModelConfig] = {}
    for model in result.models:
        by_name.setdefault(model.name, model)
    result._models_by_name = by_name
    result._managed_model_names = set(base._managed_model_names)
    result._listed_models = listed
    result._key_entries = key_rows
    result._entry_keys = entry_keys
    result._company_destinations = {item.id: item.address for item in readable}
    result._row_models = row_models
    result._choice_rows = choice_rows
    result._company_base = base
    # The copy carried the base's cache, which holds the result before this
    # one: dropped, so a removed key's secret is not kept alive by its successor.
    result._company_merged = None
    result._without_states = None
    _apply_choices(result, choices, sources, snapshot)
    _place_lines(result, providers, states)
    return result


def _apply_choices(config: AppConfig, choices: Choices, sources: Mapping[str, tuple[Source, ...]], held_keys: Held) -> None:
    """Remove each row that is off from ``models``, keys' entries included, then move the default's own entry to the front.

    Every row, switched off or not, is recorded in the list's order
    (``AppConfig.row_infos``). The default is derived here, from what is
    offered once the switches apply (``model_choices.effective_default``).
    """
    every = config.rows()
    choice_rows = [config._choice_rows.get(row.name) or Row(row.name, None, True) for row in every]
    off, config._row_infos = _switched(config, choices, choice_rows, every, sources, held_keys)
    if off:
        dropped = {model.name for model in config.models if model.name in off or config._key_entries.get(model.name) in off}
        config.models = [model for model in config.models if model.name not in dropped]
        config._key_entries = {name: row for name, row in config._key_entries.items() if name not in dropped}
        config._entry_keys = {name: key for name, key in config._entry_keys.items() if name not in dropped}
        config._row_models = {name: model for name, model in config._row_models.items() if name not in dropped}
    rows = [model.name for model in config.rows()]
    choice = model_choices.following(choices.default, choice_rows, rows)
    found = model_choices.effective_default(rows, rows, choice, _requested_default(config))
    config._default_facts = model_choices.facts_of(found, choice)
    if found is not None and rows[0] != found[0]:
        # Rows come before keys' entries in ``models``: the default moves among the rows alone.
        at = next(index for index, model in enumerate(config.models) if model.name == found[0])
        config.models = [config.models[at], *config.models[:at], *config.models[at + 1 :]]
    by_name: dict[str, ModelConfig] = {}
    for model in config.models:
        by_name.setdefault(model.name, model)
    config._models_by_name = by_name


def _place_lines(config: AppConfig, providers: Mapping[str, Provider], states: States = NO_STATES) -> None:
    """Record what each entry calls through (key, address, model id) and its state, and write each row's stand-ins.

    Candidates for a row come in this order: the row's remaining entries, as
    they are tried; the first row of the list (the default) when the row is
    another; the rest of the rows, top to bottom. ``_may_stand_in`` filters
    them and ``MAX_FALLBACKS`` cuts them. ``_fill`` then gives every key a
    place that the cut left out but that some offered row would use, keys
    taken by their first such row's position: an empty slot while one is
    free, otherwise the rearmost slot held by a key that appears twice. The
    chosen row's key is in its line already, through the row itself. Slots
    replaced this way are put back in list order. A key's place is the entry of its
    first row: the row's own name if the key is the one the row carries,
    otherwise ``{row}~{key}``.
    """
    from deerflow.models.call_failures import catalogue

    known = providers or catalogue()
    settings = _settings(config)
    refs: dict[str, KeyRef] = {}
    for model in config.models:
        row = config.row_of(model.name) or model.name
        company = config.key_of(model.name)
        refs[model.name] = KeyRef("company", company) if company is not None else _key_ref(row, None, settings)
    config._key_refs = refs
    config._addresses = {model.name: _address(model, known) for model in config.models}
    config._model_ids = {model.name: model.model for model in config.models}
    blocked = {}
    for model in config.models:
        found = key_states.blocking(states, refs[model.name], model.model)
        if found is not None:
            blocked[model.name] = found
    config._blocked = blocked

    rows = [model.name for model in config.rows()]
    entries: dict[str, list[str]] = {name: [name] for name in rows}
    for model in config.models:
        row = config._key_entries.get(model.name)
        if row in entries:
            entries[row].append(model.name)
    # For each key, walking the rows top to bottom: the first row that may stand in with it, and that row's entry for it.
    first_place: dict[KeyRef, tuple[str, str]] = {}
    for row in rows:
        for entry in entries[row]:
            if _may_stand_in(config, entry):
                first_place.setdefault(refs[entry], (row, entry))
    default = rows[0] if rows else None
    lines: dict[str, list[str]] = {}
    for row in rows:
        candidates = [*entries[row][1:], *([default] if default != row else []), *(other for other in rows if other not in (row, default))]
        places = [entry for entry in candidates if _may_stand_in(config, entry)][:MAX_FALLBACKS]
        lines[row] = _fill(row, places, first_place, refs)

    config.models = [model.model_copy(update={"fallbacks": lines[model.name]}) if model.name in lines else model for model in config.models]
    by_name: dict[str, ModelConfig] = {}
    for model in config.models:
        by_name.setdefault(model.name, model)
    config._models_by_name = by_name


def _fill(row: str, places: list[str], first_place: Mapping[KeyRef, tuple[str, str]], refs: Mapping[str, KeyRef]) -> list[str]:
    """*places* with a place for each key that has none, taken from the back (see ``_place_lines``)."""
    own = refs[row]
    line = list(places)
    counts = Counter(refs[entry] for entry in line)
    taken: list[int] = []
    for key, (reached, entry) in first_place.items():
        if key == own or counts[key]:
            continue
        if len(line) < MAX_FALLBACKS:
            line.append(entry)
            counts[key] += 1
            continue
        at = next((i for i in reversed(range(len(line))) if i not in taken and (refs[line[i]] == own or counts[refs[line[i]]] > 1)), None)
        if at is None:
            logger.info("%s: a key that reaches %s finds no place among its stand-ins.", row, reached)
            continue
        counts[refs[line[at]]] -= 1
        counts[key] += 1
        line[at] = entry
        taken.append(at)
    # Taken from the back one by one, they are put back in the list's order.
    for at, entry in zip(sorted(taken), [line[at] for at in taken]):
        line[at] = entry
    return line


def _settings(config: AppConfig) -> dict[str, str]:
    """Each row's setting, the environment variable its key is read from, as the rendered lists give it."""
    policy = getattr(config, "model_policy", None)
    rows = policy.get("rows") if isinstance(policy, Mapping) else None
    found: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else ():
        name = row.get("name") if isinstance(row, Mapping) else None
        setting = row.get("setting") if isinstance(row, Mapping) else None
        if isinstance(name, str) and isinstance(setting, str) and setting:
            found.setdefault(name, setting)
    return found


def _address(model: ModelConfig, providers: Mapping[str, Provider]) -> str:
    """The host an entry's requests reach: the value of the provider's ``address_field`` on the entry, the catalogue address when that is empty, or the entry name when no provider is known."""
    provider_id = (model.model_extra or {}).get("model_provider")
    provider = providers.get(provider_id) if isinstance(provider_id, str) else None
    if provider is None:
        return model.name
    field = provider.address_field
    value = getattr(model, field, None) if field else None
    if isinstance(value, str) and value.strip():
        return value.strip().rstrip("/")
    return provider.address.rstrip("/")


def _display_name(providers: Mapping[str, Provider], identity: tuple[str | None, str] | None, provider_id: str | None, model_id: str) -> str:
    for pid, mid in ((identity or (None, model_id)), (provider_id, model_id)):
        provider = providers.get(pid) if pid is not None else None
        for model in provider.models if provider else ():
            if model.id == mid:
                return model.name
    return model_id


def _buildable(row: str, line: list[tuple[str, CompanyKey | None, dict[str, Any]]]) -> list[tuple[str, CompanyKey | None, dict[str, Any]]]:
    """The line without the company keys whose entry the model factory would refuse; all of it when nothing else is left.

    The row is then asked through what remains, as when an undecryptable key
    is skipped. The provider's own entry is never checked. If every entry of
    the line is a refused key, nothing is dropped: the model keeps its keys
    and its calls keep failing.
    """
    from deerflow.models.factory import build_refusal

    refusals = [None if key is None else build_refusal({**values, "name": row}) for _, key, values in line]
    kept = [item for item, refusal in zip(line, refusals, strict=True) if refusal is None]
    for (_, key, _), refusal in zip(line, refusals, strict=True):
        if key is not None and refusal is not None:
            # Logged: provider, key id and error kind. Never the secret.
            if kept:
                logger.warning("A company key cannot be used for %s and is dropped: %s key %s (%s).", row, key.provider or "address", key.id, refusal)
            else:
                logger.warning("A company key cannot be used for %s, which has no other key: %s key %s (%s).", row, key.provider or "address", key.id, refusal)
    return kept or line

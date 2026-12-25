"""Derives the recipients of messages from the merged configuration and the provider catalogue.

Pure functions over ``AppConfig.row_infos`` and ``ProviderCatalog``, shared by
every surface that talks about recipients. Gaps in the data become parties of
kind ``unknown`` so that callers have to display them. Reference:
``backend/docs/WHERE_TEXT_GOES.md``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from deerflow.config.company_keys import address_row_name
from deerflow.config.model_choices import RowInfo, Source
from deerflow.config.model_provider_catalog import canonical
from deerflow.config.recipient_catalog import BUILT_IN_SEARCH, Facts, Recipient

if TYPE_CHECKING:
    from deerflow.config.app_config import AppConfig
    from deerflow.config.model_provider_catalog import ProviderCatalog


@dataclass(frozen=True)
class Party:
    """A recipient on a way. Compare by *id*; ``adds`` and ``drops`` are lists of these."""

    # ``company``: the pack has a file on it. ``provider``: a model provider without one.
    # ``address``: one an administrator wrote, named by its host.
    kind: Literal["company", "provider", "address", "unknown"]
    id: str
    name: str | None = None
    # What holds for text that comes this way.
    facts: Facts = Facts()
    # The day the facts were read.
    read: str | None = None


# A model provider passes on, and no company says that it runs the model.
ONWARD = Party("unknown", "unknown:onward")
# An external memory service, which a pack can't describe.
MEMORY = Party("unknown", "unknown:memory")


@dataclass(frozen=True)
class Way:
    """One way a model is asked: by one key, first to *first*, who may pass it on."""

    source: Source
    first: Party
    # Who runs the model, where that is known: one of them, when there are several. Empty: *first* does.
    runs: tuple[Party, ...] = ()
    # The model provider passes text on, and nobody says who runs any of its models.
    passes_on: bool = False

    def parties(self) -> tuple[Party, ...]:
        """Everyone who can get the text this way, each once."""
        return (self.first, *(party for party in self.runs if party.id != self.first.id))

    def runners(self) -> tuple[Party, ...]:
        return self.runs or (self.first,)


@dataclass(frozen=True)
class Handling:
    """Where text is handled, over all who can get it.

    ``anywhere``: at least one names no place. ``partly``: all name places,
    not all of them every country. ``countries``: all name every country.
    None: nobody gets anything.
    """

    state: Literal["anywhere", "partly", "countries"] | None
    places: tuple[str, ...] = ()


def handling(parties: Iterable[Party]) -> Handling:
    named = [party.facts.handles_in for party in parties]
    if not named:
        return Handling(None)
    # A note can stand alone; it names no place.
    if any(entry is None or not entry.places for entry in named):
        return Handling("anywhere")
    places = tuple(dict.fromkeys(place for entry in named for place in entry.places))
    return Handling("countries" if all(entry.names_every_country() for entry in named) else "partly", places)


def address_host(address: str) -> str | None:
    try:
        url = urlsplit(address)
        return f"{url.hostname}:{url.port}" if url.hostname and url.port else url.hostname
    except ValueError:
        return None


def _company(recipient: Recipient, provider: str | None) -> Party:
    return Party("company", f"company:{recipient.id}", recipient.name, recipient.facts_by(provider), recipient.read)


def _own_provider(config: AppConfig, info: RowInfo, catalog: ProviderCatalog) -> str | None:
    """The model provider the lists' own key of a row goes to; None where that is not known.

    A versioned list and the bundle send every row to the model provider they
    name. A file of the earlier form, or a configuration written by hand, may
    name one and send elsewhere: there the class and the address decide.
    """
    from deerflow.config.model_lists import _infer

    policy = getattr(config, "model_policy", None)
    if isinstance(policy, Mapping) and policy.get("mode") in ("layered", "bundle"):
        return info.model_provider
    row = next((row for row in config.listed_models() if row.name == info.name), None)
    found = _infer(row.model_dump(exclude_unset=True), catalog.providers) if row is not None else None
    return found.id if found is not None else None


def model_provider(catalog: ProviderCatalog, provider: str) -> tuple[Party, bool]:
    """Who a model provider of the pack is, and whether it passes text on while no company says that it runs a model of it."""
    entry = catalog.providers[provider]
    owner = next((recipient for recipient in catalog.recipients.values() if provider in recipient.model_providers), None)
    first = _company(owner, provider) if owner is not None else Party("provider", f"provider:{provider}", entry.name)
    named = any(run.startswith(f"{provider}:") for recipient in catalog.recipients.values() for run in recipient.runs)
    return first, entry.passes_on and not named


def _through(catalog: ProviderCatalog, source: Source, provider: str, model: str) -> Way:
    first, passes_on = model_provider(catalog, provider)
    # Exactly the identifier that is sent: the same model under another name can be run by somebody else.
    runs = tuple(_company(recipient, provider) for _, recipient in sorted(catalog.recipients.items()) if f"{provider}:{model}" in recipient.runs)
    return Way(source, first, runs or ((ONWARD,) if catalog.providers[provider].passes_on else ()), passes_on)


def _at(source: Source, address: str) -> Way:
    """An address an administrator wrote: nothing is known of who is there.

    Its id is an opaque one, as an address can say more than its host.
    """
    return Way(source, Party("address", f"address:{sha256(address.encode()).hexdigest()[:16]}", address_host(address)))


def way_by_key(config: AppConfig, catalog: ProviderCatalog, provider: str | None, address: str, model: str) -> tuple[Way, list[RowInfo]]:
    """Where text goes by a company key that has *model*, stored or not, and the rows that model is.

    *provider* None: the key is for *address* itself.
    """
    source = Source("company", None, provider, model)
    if provider is None or provider not in catalog.providers:
        name = address_row_name(address, model)
        return _at(source, address), [info for info in config.row_infos() if info.name == name]
    identity = canonical(catalog.providers, provider, model)
    rows = [info for info in config.row_infos() if info.identity == identity]
    sent = next((info.model_id for info in rows if info.listed and info.model_provider == provider), model)
    return _through(catalog, source, provider, sent), rows


def ways_of(config: AppConfig, catalog: ProviderCatalog, info: RowInfo) -> tuple[Way, ...]:
    """Every way *info*'s model can be asked, on or off, whether or not a key answers now."""
    own = _own_provider(config, info, catalog) if info.listed else None
    found = []
    for source in info.sources:
        nothing_known = Way(source, Party("unknown", f"unknown:model:{info.name}"))
        if source.kind == "provider":
            provider, model, address = own, info.model_id, None
        else:
            provider, model = source.model_provider, source.model_id or info.model_id
            address = config._company_destinations.get(source.key)
            entry = catalog.providers.get(provider) if provider is not None else None
            if provider is not None and entry is None:
                found.append(nothing_known)
                continue
            if entry is not None and (address is None or address.rstrip("/") == entry.address.rstrip("/")):
                address = None
                if info.listed and provider == info.model_provider:
                    # The list's own identifier is sent, whichever name of the model was ticked for the key.
                    model = info.model_id
        if address is not None:
            found.append(_at(source, address))
        elif provider is None or provider not in catalog.providers:
            found.append(nothing_known)
        else:
            found.append(_through(catalog, source, provider, model))
    return tuple(found)


def parties_of(ways: Iterable[Way]) -> dict[str, Party]:
    """Everyone the text can reach by *ways*, by id. For the facts of one way, ask the way."""
    found: dict[str, Party] = {}
    for way in ways:
        for party in way.parties():
            found.setdefault(party.id, party)
    return found


def memory_goes_elsewhere(config: AppConfig) -> bool:
    """Whether the memory can send text to a service the models here say nothing about."""
    memory = config.memory
    if not memory.enabled:
        return False
    if memory.prescreen.mode != "off" or memory.signal_classification.mode != "off":
        return True
    if memory.manager_class == "noop":
        return False
    if memory.manager_class != "deermem":
        return True
    model: Any = memory.backend_config.get("model")
    return bool(model.get("model") if isinstance(model, Mapping) else model)


@dataclass(frozen=True)
class Everybody:
    """Who can get anybody's chats now: by every key of every model that is on.

    Another model answers when the chosen one can't, and titles, summaries
    and helpers use the same models, so nobody's choice narrows it.
    """

    # Ways by row name, for all rows, including disabled ones.
    ways: Mapping[str, tuple[Way, ...]]
    on: tuple[str, ...]
    memory: bool

    def _ids(self, names: Iterable[str]) -> set[str]:
        return {id for name in names for id in parties_of(self.ways[name])} | ({MEMORY.id} if self.memory and self.on else set())

    def parties(self) -> list[tuple[Party, Way | None]]:
        """Each party with the way it is reached, over all models that are on; a party reached twice stands twice."""
        found: list[tuple[Party, Way | None]] = [(party, way) for name in self.on for way in self.ways[name] for party in way.parties()]
        return [*found, (MEMORY, None)] if self.memory and self.on else found

    def handling(self) -> Handling:
        return handling(party for party, _ in self.parties()) if self.on else Handling(None)

    def adds(self, name: str) -> list[str]:
        """Ids gained by enabling *name*; empty if it is enabled."""
        return sorted(parties_of(self.ways[name]).keys() - self._ids(self.on))

    def drops(self, name: str) -> list[str]:
        """Ids lost by disabling *name*; empty if it is disabled."""
        if name not in self.on:
            return []
        return sorted(parties_of(self.ways[name]).keys() - self._ids(other for other in self.on if other != name))


def everybody(config: AppConfig, catalog: ProviderCatalog) -> Everybody:
    infos = config.row_infos()
    return Everybody({info.name: ways_of(config, catalog, info) for info in infos}, tuple(info.name for info in infos if info.on), memory_goes_elsewhere(config))


def changed(before: Everybody, after: Everybody) -> tuple[list[Party], list[Party]]:
    """Whom everybody's chats can go to only after an act, and whom only before it. The memory is in neither."""
    had, has = ({id: party for name in everyone.on for id, party in parties_of(everyone.ways[name]).items()} for everyone in (before, after))
    return [party for id, party in has.items() if id not in had], [party for id, party in had.items() if id not in has]


def search_companies(catalog: ProviderCatalog, search: str | None) -> tuple[Party, ...]:
    """The companies that get the words a web search looks for; *search* None: the built-in one. Empty: not known."""
    wanted = BUILT_IN_SEARCH if search is None else search
    return tuple(_company(recipient, None) for _, recipient in sorted(catalog.recipients.items()) if wanted in recipient.web_search)

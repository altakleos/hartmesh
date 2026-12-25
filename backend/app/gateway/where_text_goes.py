"""The two answers about recipients: a reduced one for everybody signed in, the full one for administrators.

Built from ``deerflow.config.recipients`` at every request, so a switch, a key
or another pack is in the next answer. A person reads no key, no address, no
identifier of a model provider and nothing of the product's own provider;
``Teller`` is the one place that decides what is told to whom. Fields:
``backend/docs/WHERE_TEXT_GOES.md``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from typing import Any

from deerflow.config.app_config import AppConfig
from deerflow.config.model_choices import RowInfo
from deerflow.config.model_costs import compared
from deerflow.config.model_provider_catalog import Maker, ProviderCatalog, load_providers, maker_of
from deerflow.config.place_names import Language, place_in_text, place_name
from deerflow.config.product_identity import identity_for
from deerflow.config.recipient_catalog import Note, Places, Recipient
from deerflow.config.recipients import MEMORY, ONWARD, Everybody, Handling, Party, Way, address_host, everybody, model_provider, search_companies

# Stands for the product's provider where a sentence of the pack names it.
_PROVIDER_IN_NOTES = {"en": "the IT company that runs your company's server", "zh": "运行你公司服务器的 IT 公司"}


@dataclass(frozen=True)
class Search:
    """One web search that can be asked: *company* is its id in the pack, None for the built-in one."""

    company: str | None = None
    name: str | None = None
    # Whether the pages people's questions lead to are opened through it, too.
    opens_pages: bool = False
    # False for tools of the configuration itself, of which the pack says nothing.
    described: bool = True


@dataclass
class Teller:
    """Turns what is known into what one reader is told, in their language."""

    language: Language
    administrator: bool
    # The names of the product's provider, which only administrators read.
    provider: _Names

    @classmethod
    def of(cls, language: Language, administrator: bool, provider: str | None, catalog: ProviderCatalog) -> Teller:
        return cls(language, administrator, _Names(provider, catalog))

    def name(self, name: str | None) -> dict[str, Any]:
        if name is not None and _plain(name) in self.provider.own:
            return {"name": name if self.administrator else None, "is_your_provider": True}
        return {"name": name, "is_your_provider": False}

    def note(self, note: Note | None) -> str | None:
        if note is None:
            return None
        text = getattr(note, self.language)
        return text if self.administrator else self.provider.hide(text, _PROVIDER_IN_NOTES[self.language])

    def place(self, code: str | None) -> dict[str, str] | None:
        return None if code is None else {"code": code, "name": place_name(code, self.language), "in_text": place_in_text(code, self.language)}

    def places(self, places: Places | None) -> dict[str, Any] | None:
        if places is None:
            return None
        return {
            "places": [self.place(code) for code in places.places],
            "mostly": places.mostly,
            "note": self.note(places.note),
            "names_every_country": places.names_every_country(),
        }

    def handling(self, handling: Handling) -> dict[str, Any]:
        return {"state": handling.state, "places": [self.place(code) for code in handling.places]}

    def party(self, party: Party) -> dict[str, Any]:
        """What a party is and what is known of it. A company's file says who reads what: the rest is not known."""
        facts = party.facts
        told = {
            "kind": _kind(party),
            **self.name(party.name if party.kind != "address" or self.administrator else None),
            "based_in": self.place(facts.based_in),
            "owner_in": self.place(facts.owner_in),
            "handles_in": self.places(facts.handles_in),
            "trains": facts.trains,
            "trains_note": self.note(facts.trains_note),
            "read": party.read,
        }
        return {"id": party.id, **told} if self.administrator else told


def catalog_of(app: Any, config: AppConfig) -> ProviderCatalog:
    """The catalogue the Gateway started with: the one source of every answer here, and of what an act is checked by."""
    service = getattr(app.state, "connection_service", None)
    return getattr(service, "model_providers", None) or load_providers(config.product_pack.path)


def provider_name(config: AppConfig) -> str | None:
    """The product's provider; a ``ValueError`` where the identity can't be read."""
    return (identity_for(config).get("provider") or {}).get("name")


def _plain(name: str) -> str:
    return name.strip().casefold()


class _Names:
    """What the product's provider is called: *provider*, and what the pack calls the same company.

    A company's file says which model providers and makers it is
    (``model_providers``, ``makers``); where one of these has the name, all do.
    """

    def __init__(self, provider: str | None, catalog: ProviderCatalog) -> None:
        wanted = _plain(provider or "")
        self.own = {wanted} if wanted else set()
        for recipient in catalog.recipients.values() if wanted else ():
            records = (*(catalog.providers.get(name) for name in recipient.model_providers), *(catalog.makers.get(name) for name in recipient.makers))
            names = {_plain(recipient.name), *(_plain(record.name) for record in records if record is not None)}
            if wanted in names:
                self.own |= names
        written = {(provider or "").strip(), *(record.name.strip() for records in (catalog.recipients, catalog.providers, catalog.makers) for record in records.values())}
        self._patterns = [(_plain(name) in self.own, re.compile(_whole(name), re.IGNORECASE)) for name in written if name and self.own]

    def hide(self, text: str, instead: str) -> str:
        """*text* with *instead* wherever it names the provider.

        A name that stands inside a longer one of another company belongs to that
        one. Where the two only overlap, nobody can say which is meant: hidden.
        """
        found = [(own, *match.span()) for own, pattern in self._patterns for match in pattern.finditer(text)]
        others = [(start, end) for own, start, end in found if not own]
        parts, told = [], 0
        for start, end in sorted((start, end) for own, start, end in found if own):
            if any(first <= start and end <= last and last - first > end - start for first, last in others):
                continue
            if start >= told:
                parts += [text[told:start], instead]
            told = max(told, end)
        return "".join([*parts, text[told:]])


def _whole(name: str) -> str:
    """The pattern of *name* as a whole. Chinese has no spaces between words, so only other letters beside it make it part of one."""
    letter = r"[^\W\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]"
    before, after = (rf"(?<!{letter})" if re.match(letter, name) else ""), (rf"(?!{letter})" if re.match(letter, name[-1]) else "")
    return f"{before}{re.escape(name)}{after}"


def _kind(party: Party) -> str:
    if party == ONWARD:
        return "unknown_onward"
    return "memory" if party == MEMORY else party.kind


@dataclass
class _Entry:
    party: Party
    # Whether any chat's text reaches it now.
    gets_text: bool = False
    # From whom it gets the text; empty where people's text goes to it first.
    through: dict[str, None] = field(default_factory=dict)
    first: bool = False
    # The models that are on and that it runs, by name, with how many companies it could be.
    models: dict[str, int] = field(default_factory=dict)


class _Entries:
    """Every party once for each set of facts, in the order it is met, under a reference of this answer alone."""

    def __init__(self) -> None:
        self.found: dict[Party, _Entry] = {}

    def ref(self, party: Party) -> str:
        self.found.setdefault(party, _Entry(party))
        return str(list(self.found).index(party) + 1)

    def add(self, way: Way, model: str, *, on: bool) -> dict[str, Any]:
        first = self.ref(way.first)
        runs = [self.ref(party) for party in way.runners()]
        if on:
            entry = self.found[way.first]
            entry.gets_text = entry.first = True
            for party in way.runners():
                entry = self.found[party]
                entry.gets_text = True
                entry.models[model] = max(entry.models.get(model, 0), len(runs))
                if party.id != way.first.id:
                    entry.through[first] = None
        return {"first": first, "runs": runs}


def _label(info: RowInfo) -> str:
    # As the list of models does it. The identifier is for administrators alone.
    return info.display_name or info.name


def _companies(teller: Teller, entries: _Entries, labels: Mapping[str, str]) -> list[dict[str, Any]]:
    return [
        {
            "ref": entries.ref(party),
            **teller.party(party),
            "gets_text": entry.gets_text,
            "gets_it_first": entry.first,
            "gets_it_from": list(entry.through),
            "runs": [{"model": labels[name], "one_of": number} for name, number in entry.models.items()],
        }
        for party, entry in entries.found.items()
    ]


def _searches(teller: Teller, catalog: ProviderCatalog, searches: Iterable[Search]) -> list[dict[str, Any]]:
    return [
        {
            "built_in": search.described and search.company is None,
            **teller.name(search.name),
            "opens_pages": search.opens_pages,
            # Empty: it is not known who gets the words.
            "companies": [teller.party(party) for party in search_companies(catalog, search.company)] if search.described else [],
        }
        for search in searches
    ]


def _memory(entries: _Entries, everyone: Everybody) -> None:
    if any(party == MEMORY for party, _ in everyone.parties()):
        entries.ref(MEMORY)
        entries.found[MEMORY].gets_text = entries.found[MEMORY].first = True


def _budget(config: AppConfig) -> bool:
    """Whether the use of AI comes out of something the IT provider included.

    Its own line says so. A customer whose own keys go first is charged for each use.
    """
    policy = getattr(config, "model_policy", None)
    if not isinstance(policy, Mapping):
        return False
    keys = policy.get("company_keys")
    return bool(policy.get("included")) and not (isinstance(keys, Mapping) and keys.get("first") is True)


def _costs(config: AppConfig, catalog: ProviderCatalog, infos: Iterable[RowInfo]) -> dict[str, dict[str, Any] | None]:
    """What a usual question costs with each model beside the default, or who bills for it; None where nothing can be said.

    By the key that is asked first. The lists' prices are those of the provider's own key.
    The default is the unit of the comparison, so it has an entry only next to one of them.
    """
    infos = {info.name: info for info in infos}
    prices = {row.name: getattr(row, "pricing", None) for row in config.listed_models()}
    default = infos.get(config.default_row() or "")
    if default is not None and default.sources[0].kind == "company":
        default = None
    costs: dict[str, dict[str, Any] | None] = {}
    for name, info in infos.items():
        first = info.sources[0]
        costs[name] = None
        if first.kind == "company":
            address = config._company_destinations.get(first.key)
            costs[name] = {"billed_by": catalog.label(first.model_provider)["name"] if first.model_provider else address_host(address or "")}
        elif default is not None and (found := compared(prices.get(name), prices.get(default.name))):
            costs[name] = asdict(found)
    if default is not None and not any(cost and "step" in cost for name, cost in costs.items() if name != default.name):
        costs[default.name] = None
    return costs


def _owner(catalog: ProviderCatalog, maker: Maker | None) -> Recipient | None:
    return next((recipient for recipient in catalog.recipients.values() if maker is not None and maker.id in recipient.makers), None)


def made_by(catalog: ProviderCatalog, provider: str | None, model: str) -> str | None:
    """The id of the company that built a model, among those that can get text; None where that is not known."""
    owner = _owner(catalog, maker_of(catalog, provider, model))
    return f"company:{owner.id}" if owner is not None else None


def _maker_left_out(catalog: ProviderCatalog, info: RowInfo, ways: Iterable[Way]) -> bool:
    """Whether the company that made a model is known, and known not to get its text: each one on every way has a file."""
    parties = [party for way in ways for party in way.parties()]
    maker = made_by(catalog, info.model_provider, info.model_id)
    return maker is not None and all(party.kind == "company" and party.id != maker for party in parties)


def _model_providers(teller: Teller, catalog: ProviderCatalog) -> dict[str, dict[str, Any]]:
    """Each model provider a key can be added for: who it is, before anything is asked of it."""
    found = {}
    for name, entry in sorted(catalog.providers.items()):
        if catalog.offered(entry, catalog.verification):
            party, passes_on = model_provider(catalog, name)
            found[name] = {**teller.party(party), "passes_on": passes_on}
    return found


def builders(config: AppConfig, catalog: ProviderCatalog, *, administrator: bool, language: Language, provider: str | None) -> dict[str, dict[str, Any] | None]:
    """Who built each model that is on, by the name people read; None where the pack doesn't say.

    A model's own name is no evidence. The company goes by the name its file has,
    as everywhere else in the answer.
    """
    teller = Teller.of(language, administrator, provider, catalog)
    found: dict[str, dict[str, Any] | None] = {}
    for info in config.row_infos():
        if not info.on:
            continue
        maker = maker_of(catalog, info.model_provider, info.model_id)
        named = _owner(catalog, maker) or maker
        told = teller.name(named.name) if named is not None else None
        # Two models can share a name; then neither is told of the other's.
        found[_label(info)] = told if found.get(_label(info), told) == told else None
    return found


def for_a_person(config: AppConfig, catalog: ProviderCatalog, searches: Iterable[Search], *, language: Language, provider: str | None) -> dict[str, Any]:
    """Everybody's chats, as anybody signed in here may read it. The same answer for all of them."""
    everyone, teller, entries = everybody(config, catalog), Teller.of(language, False, provider, catalog), _Entries()
    infos = {info.name: info for info in config.row_infos()}
    for name in everyone.on:
        for way in everyone.ways[name]:
            entries.add(way, name, on=True)
    _memory(entries, everyone)
    return {
        "handling": teller.handling(everyone.handling()),
        "companies": _companies(teller, entries, {name: _label(info) for name, info in infos.items()}),
        "web_search": _searches(teller, catalog, searches),
    }


def for_an_administrator(config: AppConfig, catalog: ProviderCatalog, searches: Iterable[Search], *, language: Language, provider: str | None) -> dict[str, Any]:
    """The unreduced answer: real names throughout, plus an entry per row with its ways and the effect of its switch."""
    everyone, teller, entries = everybody(config, catalog), Teller.of(language, True, provider, catalog), _Entries()
    infos = config.row_infos()
    models = []
    # Those that are on first, so the companies stand in the order the person's answer has them.
    ways = {info.name: [{"key": way.source.key, "passes_on": way.passes_on, **entries.add(way, info.name, on=info.on)} for way in everyone.ways[info.name]] for info in sorted(infos, key=lambda info: not info.on)}
    _memory(entries, everyone)
    costs = _costs(config, catalog, infos)
    for info in infos:
        own = [party for way in everyone.ways[info.name] for party in way.parties()]

        def refs(ids: list[str | None]) -> list[str]:
            return [entries.ref(party) for party in dict.fromkeys(own) if party.id in ids]

        models.append(
            {
                "name": info.name,
                "display_name": info.display_name,
                "on": info.on,
                "starts_off": info.starts_off,
                "ways": ways[info.name],
                "adds": refs(everyone.adds(info.name)),
                "drops": refs(everyone.drops(info.name)),
                "maker": next(iter(refs([made_by(catalog, info.model_provider, info.model_id)])), None),
                "maker_left_out": _maker_left_out(catalog, info, everyone.ways[info.name]),
                "cost": costs[info.name],
            }
        )
    policy = getattr(config, "model_policy", None)
    included = policy.get("included") if isinstance(policy, Mapping) else None
    return {
        "handling": teller.handling(everyone.handling()),
        "companies": _companies(teller, entries, {info.name: _label(info) for info in infos}),
        "models": models,
        "model_providers": _model_providers(teller, catalog),
        "web_search": _searches(teller, catalog, searches),
        "included": included.get(language) if isinstance(included, Mapping) else None,
        "budget": _budget(config),
    }

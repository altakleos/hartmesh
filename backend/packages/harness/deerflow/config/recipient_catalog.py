"""Loads ``models/companies/`` of a pack: the businesses behind the models, called recipients here.

Tolerant by design. Without a valid ``format``, ``id`` and ``name`` there is no
recipient; any other mistake empties the value it concerns. Models and keys are
unaffected. Problems state file, field and check, and never quote the value.
Reference: ``backend/docs/WHERE_TEXT_GOES.md``.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from deerflow.mcp.service_catalog import _ID
from deerflow.mcp.service_pack import _count, _localized, _PackReader, _Problem, _text

FOLDER = "models/companies"
# What a file calls the search the installation runs itself.
BUILT_IN_SEARCH = "built-in"

# ISO 3166-1. A code is told by the name the reader's language gives it, so one that has none is a fault.
_COUNTRIES = frozenset(
    """
    AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ
    CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR
    GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP
    KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT
    MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW
    SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ
    UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
    """.split()
)
# UN M49: parts of the world. 001, the world itself, says nothing.
_REGIONS = frozenset("002 003 005 009 011 013 014 015 017 018 019 021 029 030 034 035 039 053 054 057 061 142 143 145 150 151 154 155 202 419".split())
_IDENTIFIER = re.compile(_ID)
_FIELDS = {"format", "id", "name", "model_providers", "makers", "runs", "web_search", "facts", "through", "read", "sources"}


class Note(NamedTuple):
    """A sentence of the pack, in both languages."""

    en: str
    zh: str


class Places(NamedTuple):
    """Where text is handled: country codes and numbers of parts of the world. ``mostly``: others are not excluded.

    Without ``places`` there is a ``note`` alone, and no place is known.
    """

    places: tuple[str, ...]
    mostly: bool = False
    note: Note | None = None

    def names_every_country(self) -> bool:
        return bool(self.places) and not self.mostly and self.note is None and not any(place in _REGIONS for place in self.places)


@dataclass(frozen=True)
class Facts:
    """What is known of a company; None: not known. ``owner_in`` is given only where the owner sits in another country."""

    based_in: str | None = None
    owner_in: str | None = None
    handles_in: Places | None = None
    trains: str | None = None
    # Takes the place of everything said about ``trains``.
    trains_note: Note | None = None


_FACTS = tuple(Facts.__dataclass_fields__)


@dataclass(frozen=True)
class Recipient:
    """A business that receives messages, from one file."""

    id: str
    name: str
    # Ids of model providers it stands behind.
    model_providers: tuple[str, ...] = ()
    # Ids of makers, if it builds models.
    makers: tuple[str, ...] = ()
    # Hosted models sold by others, as ``reseller:model string``.
    runs: tuple[str, ...] = ()
    # Ids of search engines that send it queries.
    web_search: tuple[str, ...] = ()
    facts: Facts = Facts()
    # Differing facts by reseller.
    through: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    # The day the facts were read.
    read: str | None = None
    # For whoever keeps the pack; shown nowhere.
    sources: tuple[str, ...] = ()

    def facts_by(self, provider: str | None) -> Facts:
        """The facts that hold for text that comes through *provider*."""
        instead = dict(self.through.get(provider) or {}) if provider is not None else {}
        if "trains" in instead:
            instead.setdefault("trains_note", None)
        if not instead:
            return self.facts
        facts = replace(self.facts, **instead)
        # The two can come from different parts of the file; one country is said once.
        return replace(facts, owner_in=None) if facts.owner_in == facts.based_in else facts


def _list(value, what, valid) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not valid(item) for item in value):
        raise _Problem(f"expected a list of {what}")
    return tuple(dict.fromkeys(value))


def _is_model(value: str) -> bool:
    provider, _, model = value.partition(":")
    return bool(_IDENTIFIER.fullmatch(provider)) and bool(model) and model.isprintable() and " " not in model


def _is_page(value: str) -> bool:
    try:
        url = urlsplit(value)
        return value.isprintable() and url.scheme == "https" and bool(url.hostname) and url.username is None
    except ValueError:
        return False


def _day(value) -> str:
    try:
        if isinstance(value, str) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise _Problem("expected a day, YYYY-MM-DD")


def _note(value, place) -> Note:
    text, ignored = _localized(value, 300, place)
    if ignored:
        raise _Problem("a field this release does not know")
    return Note(text.en, text.zh)


def _country(value) -> str:
    if not isinstance(value, str) or value not in _COUNTRIES:
        raise _Problem("expected the two letters of a country")
    return value


def _places(value) -> Places:
    if not isinstance(value, dict):
        raise _Problem("not a JSON object")
    # A caveat this release cannot read would be lost without a word.
    if value.keys() - set(Places._fields):
        raise _Problem("a field this release does not know")
    if "note" in value and "places" not in value:
        if "mostly" in value:
            raise _Problem("mostly without places")
        return Places((), note=_note(value["note"], "note"))
    places = _list(value.get("places"), "country or region codes", lambda item: item in _COUNTRIES or item in _REGIONS)
    if not places:
        raise _Problem("expected a list of country or region codes")
    mostly = value.get("mostly", False)
    if type(mostly) is not bool:
        raise _Problem("mostly is not true or false")
    return Places(places, mostly, _note(value["note"], "note") if "note" in value else None)


def _trains(value) -> str:
    if value not in ("no", "may") or not isinstance(value, str):
        raise _Problem("expected no or may")
    return value


_READERS = {"based_in": _country, "owner_in": _country, "handles_in": _places, "trains": _trains, "trains_note": lambda value: _note(value, "trains_note")}


class _File:
    """One file's fields, each read by itself."""

    def __init__(self, name: str, problems: list[str]) -> None:
        self.name = name
        self.problems = problems

    def problem(self, place: str, rule: str) -> None:
        self.problems.append(f"{self.name}: {place}: {rule}")

    def ignored(self, place: str, amount: int) -> None:
        if amount:
            self.problem(place, f"{_count(amount, 'field')} this release does not know, ignored")

    def optional(self, document, place, read, missing):
        if place not in document:
            return missing
        try:
            return read(document[place])
        except _Problem as exc:
            self.problem(place, f"{exc.rule}; not known")
            return missing

    def facts(self, raw: dict, place: str) -> dict[str, Any]:
        """The facts *raw* gives; a faulty one is given as not known."""
        self.ignored(place, len(raw.keys() - set(_FACTS)))
        found: dict[str, Any] = {}
        for name in _FACTS:
            if name not in raw:
                continue
            try:
                found[name] = None if raw[name] is None else _READERS[name](raw[name])
            except _Problem as exc:
                found[name] = None
                self.problem(f"{place}.{name}", f"{exc.rule}; not known")
        if found.get("owner_in") is not None and found["owner_in"] == found.get("based_in"):
            found["owner_in"] = None
            self.problem(f"{place}.owner_in", "the same country as based_in; left out")
        return found

    def through(self, raw) -> dict[str, dict[str, Any]]:
        if not isinstance(raw, dict):
            raise _Problem("not a JSON object")
        found = {}
        for provider, facts in raw.items():
            if not _IDENTIFIER.fullmatch(provider):
                self.problem("through", "not the id of a model provider; ignored")
            elif not isinstance(facts, dict):
                self.problem(f"through.{provider}", "not a JSON object; nothing is known on this way")
                found[provider] = dict.fromkeys(_FACTS)
            else:
                found[provider] = self.facts(facts, f"through.{provider}")
        return found


def _recipient(name: str, document: dict, file: _File) -> Recipient:
    if type(document.get("format")) is not int or document["format"] != 1:
        raise _Problem("expected version 1", "format")
    if document.get("id") != name:
        raise _Problem("must match file", "id")
    label = _text(document.get("name"), 80, "name")
    file.ignored("file", len(document.keys() - _FIELDS))
    raw = document.get("facts", {})
    if not isinstance(raw, dict):
        file.problem("facts", "not a JSON object; nothing is known")
        raw = {}

    def identifiers(value):
        return _list(value, "ids", _IDENTIFIER.fullmatch)

    return Recipient(
        id=name,
        name=label,
        model_providers=file.optional(document, "model_providers", identifiers, ()),
        makers=file.optional(document, "makers", identifiers, ()),
        runs=file.optional(document, "runs", lambda value: _list(value, "models, each {model provider}:{identifier}", _is_model), ()),
        web_search=file.optional(document, "web_search", identifiers, ()),
        facts=Facts(**file.facts(raw, "facts")),
        through=file.optional(document, "through", file.through, {}),
        read=file.optional(document, "read", _day, None),
        sources=file.optional(document, "sources", lambda value: _list(value, "https pages", _is_page), ()),
    )


def load_recipients(reader: _PackReader, providers: Collection[str], makers: Collection[str], problems: list[str], notes: list[str]) -> dict[str, Recipient]:
    """Every company *reader*'s pack describes; faults go to *problems*, names the pack does not have to *notes*."""
    result: dict[str, Recipient] = {}
    before = len(reader.problems)
    for name in reader.files(FOLDER):
        file = _File(f"{FOLDER}/{name}.json", problems)
        try:
            result[name] = _recipient(name, reader.read_json(file.name), file)
        except _Problem as exc:
            file.problem(exc.field or "file", f"{exc.rule}; the file is left out")
        except (RecursionError, ValueError):
            file.problem("file", "invalid data; the file is left out")
    problems.extend(line for _, line in reader.problems[before:])

    for place in ("model_providers", "makers"):
        claimed: dict[str, list[str]] = defaultdict(list)
        for recipient in result.values():
            for name in getattr(recipient, place):
                claimed[name].append(recipient.id)
        for name, owners in sorted(claimed.items()):
            if len(owners) > 1:
                files = " and ".join(f"{FOLDER}/{owner}.json" for owner in owners)
                problems.append(f"{files}: {place}: {name} is named by {_count(len(owners), 'file')}; it belongs to none of them")
                for owner in owners:
                    result[owner] = replace(result[owner], **{place: tuple(item for item in getattr(result[owner], place) if item != name)})

    for name, recipient in result.items():
        for place, given, known in (
            ("model_providers", recipient.model_providers, providers),
            ("makers", recipient.makers, makers),
            ("runs", (model.partition(":")[0] for model in recipient.runs), providers),
            ("through", recipient.through, providers),
        ):
            notes.extend(f"{FOLDER}/{name}.json: {place}: no {'maker' if place == 'makers' else 'model provider'} {item} here" for item in dict.fromkeys(given) if item not in known)
    return result

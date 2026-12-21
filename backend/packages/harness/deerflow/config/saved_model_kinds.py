"""How an earlier release called saved models (``/api/managed-models``).

Each such model was saved with a kind: a model provider, or an address the
administrator wrote. ``saved_model_kinds.json`` beside this module holds what
that release knew of each kind beyond the model provider's own entry
(``model_providers/<id>.json``), so a model it saved is called exactly as it
was, whatever later entries learn:

- ``models``: the identifiers it knew at that model provider. One of them is
  called with its entry under ``models``, less the fields ``left_out`` names;
  any other identifier with the model provider's entry alone, as before.
- ``forced_tool``: the connection check asks for its tool by name.
- ``chosen_address``: the one kind with no model provider; ``name`` is what
  people saw it called. A model at a model provider's address in
  ``own_addresses`` (scheme, host and port, and one of the ``paths``) was called
  with that model provider's client and the ``entry`` given there; any other
  address with ``company_keys.ADDRESS_CLIENT``.

The file, and the bundled entries it names, are read when this module is
imported. The Gateway imports it at startup; a process without the Gateway
reads it on first import, which can be inside its first ``get_app_config()``.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator

from deerflow.config import model_provider_catalog
from deerflow.config.company_keys import ADDRESS_CLIENT
from deerflow.config.model_provider_catalog import ENTRY_FIELDS, Provider, _Options, _Record, _Text, origin

DATA = Path(__file__).with_name("saved_model_kinds.json")


class _OwnAddress(_Options):
    paths: list[Annotated[str, Field(pattern=r"^(/[A-Za-z0-9_.-]+)*$")]] = Field(min_length=1)


class _Kind(_Record):
    models: list[_Text] = []
    left_out: dict[str, list[str]] = {}
    forced_tool: bool = False
    chosen_address: bool = False
    name: _Text | None = None
    own_addresses: dict[str, _OwnAddress] = {}

    @model_validator(mode="after")
    def one_shape(self):
        if self.chosen_address:
            if self.name is None or self.models or self.left_out:
                raise ValueError("an address kind has a name and no models")
        elif self.name is not None or self.own_addresses:
            raise ValueError("a model provider's kind takes its name from its entry")
        if self.left_out.keys() - set(self.models) or any(set(fields) - ENTRY_FIELDS for fields in self.left_out.values()):
            raise ValueError("left_out names a model or field this kind does not have")
        return self


class _Kinds(_Record):
    format: Literal[1]
    kinds: dict[str, _Kind]


def _read() -> dict[str, _Kind]:
    kinds = _Kinds.model_validate_json(DATA.read_bytes()).kinds
    providers = model_provider_catalog.carried()
    if sum(kind.chosen_address for kind in kinds.values()) != 1:
        raise ValueError("saved model kinds: exactly one kind is an address")
    for kind_id, kind in kinds.items():
        for provider_id in [kind_id] if not kind.chosen_address else list(kind.own_addresses):
            provider = providers.get(provider_id)
            if provider is None or provider.address_field is None:
                raise ValueError(f"saved model kinds: {provider_id} has no bundled entry with an address field")
        if kind.chosen_address:
            continue
        entries = {model.id: model.entry for model in providers[kind_id].models}
        for model_id in kind.models:
            if model_id not in entries or not set(kind.left_out.get(model_id, ())) <= entries[model_id].keys():
                raise ValueError(f"saved model kinds: {kind_id} does not list {model_id} with the fields it leaves out")
    return kinds


_KINDS = _read()
# The kind of a model saved with a base URL the administrator typed.
ADDRESS = next(kind_id for kind_id, kind in _KINDS.items() if kind.chosen_address)


@dataclass(frozen=True)
class Kind:
    id: str
    name: str
    # None: the administrator typed the base URL.
    provider: Provider | None
    forced_tool: bool


def kind(kind_id: str) -> Kind:
    found = _KINDS.get(kind_id)
    if found is None:
        raise ValueError("Unknown model provider")
    provider = None if found.chosen_address else model_provider_catalog.carried()[kind_id]
    return Kind(kind_id, found.name if provider is None else provider.name, provider, found.forced_tool)


def kinds() -> list[Kind]:
    """Every kind, in the order the earlier release offered them."""
    return [kind(kind_id) for kind_id in _KINDS]


def preset(kind_id: str, model_id: str, key: str) -> dict[str, Any]:
    """What a saved model of a model provider is called with, key included."""
    found = kind(kind_id).provider
    if found is None:
        raise ValueError("Custom providers require an endpoint")
    settings = {"use": found.use, found.address_field: found.address, found.key_field: key, **deepcopy(found.entry)}
    known = _KINDS[kind_id]
    if model_id in known.models:
        entry = deepcopy(next(model.entry for model in found.models if model.id == model_id))
        for field in known.left_out.get(model_id, ()):
            entry.pop(field)
        settings.update(entry)
    # Saved profiles retain their original sampling and tool protocol.
    settings.pop("leaves_out", None)
    settings.pop("tool_call_ids", None)
    return settings


def at_address(base_url: str) -> dict[str, Any]:
    """What a saved model at an address the administrator wrote is called with, without its key."""
    providers = model_provider_catalog.carried()
    for provider_id, rule in _KINDS[ADDRESS].own_addresses.items():
        provider = providers[provider_id]
        try:
            same = origin(base_url) == origin(provider.address) and urlsplit(base_url).path.rstrip("/") in rule.paths
        except ValueError:
            same = False
        if same:
            return {"use": provider.use, provider.address_field: base_url, **deepcopy(rule.entry)}
    return {"use": ADDRESS_CLIENT, "base_url": base_url}

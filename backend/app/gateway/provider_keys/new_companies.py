"""Before an administrator's act lets a company get everybody's chats, they must have been shown it.

The page sends the ids of the companies it named. The act is worked out under
the company keys' lock, in its own transaction: when it brings another one,
because the pack, a key or a switch has changed meanwhile, it is refused with
what is so now, and nothing is written. Rules: ``backend/docs/WHERE_TEXT_GOES.md``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Any

from app.gateway.provider_keys import company
from app.gateway.where_text_goes import Teller, catalog_of, made_by, provider_name
from deerflow.config.app_config import AppConfig, get_app_config
from deerflow.config.model_provider_catalog import ProviderCatalog
from deerflow.config.place_names import language_of
from deerflow.config.recipients import Everybody, Party, changed, everybody, way_by_key
from deerflow.utils.file_io import run_file_io

REFUSED = "This sends everyone's chats to a company you have not been shown yet. Look at it first."
# More than any question can name; one address alone can bring as many as a key has models.
MOST = 200


def ids(value: Any) -> frozenset[str] | None:
    """The companies a page says it named; None where that is no list of ids."""
    if not isinstance(value, list) or len(value) > MOST or not all(isinstance(one, str) and 1 <= len(one) <= 255 and one.isprintable() for one in value):
        return None
    return frozenset(value)


class Asked:
    """One act: which companies the administrator was shown, and afterwards what the act changed (``told``)."""

    def __init__(self, shown: frozenset[str], catalog: ProviderCatalog, teller: Teller) -> None:
        self._shown, self._catalog, self._teller = shown, catalog, teller
        self.told: dict[str, list[dict[str, Any]]] = {"added": [], "gone": []}

    def _tell(self, parties: Iterable[Party]) -> list[dict[str, Any]]:
        return [self._teller.party(party) for party in parties]

    def _compare(self, before: AppConfig, after: AppConfig) -> None:
        added, gone = changed(everybody(before, self._catalog), everybody(after, self._catalog))
        if any(party.id not in self._shown for party in added):
            # All of them: the question that stood there can name one that wouldn't come any more.
            raise company.Conflict("new_companies", facts={"companies": self._tell(added)})
        self.told = {"added": self._tell(added), "gone": self._tell(gone)}

    async def settle(self, before: AppConfig, after: AppConfig) -> None:
        """Refuse an act that brings a company they weren't shown; for inside the act's transaction, before it commits."""
        await asyncio.to_thread(self._compare, before, after)

    def of_a_key(self, provider: str | None, address: str, models: list[dict[str, Any]]) -> dict[str, Any]:
        """*models*, which a key can have, each with where its text would go; and those companies, each once.

        What a model would add is told for the page alone: the act is checked by itself.
        """
        config = get_app_config()
        everyone: Everybody = everybody(config, self._catalog)
        now = {id for name in everyone.on for way in everyone.ways[name] for id in (party.id for party in way.parties())}
        found: dict[str, Party] = {}
        told = []
        for model in models:
            way, rows = way_by_key(config, self._catalog, provider, address, model["id"])
            parties = way.parties()
            for party in parties:
                found.setdefault(party.id, party)
            # A model somebody switched off stays off, whatever is chosen for a key.
            stays_off = bool(rows) and all(info.off is not None for info in rows)
            adds = [] if stays_off else [party.id for party in parties if party.id not in now]
            maker = made_by(self._catalog, provider, model["id"])
            told.append({**model, "first": way.first.id, "runs": [party.id for party in way.runs], "adds": adds, "maker": maker if maker in {party.id for party in parties} else None})
        companies = [{**self._teller.party(party), "gets_text": party.id in now} for party in found.values()]
        return {"models": told, "companies": companies}


async def asked(request: Any, shown: frozenset[str] = frozenset()) -> Asked:
    """For the administrator of *request*, in the ``language`` it names."""

    def build() -> Asked:
        config = get_app_config()
        try:
            provider = provider_name(config)
        except ValueError:
            # Only says which company is the product's provider; an administrator reads its name anyway.
            provider = None
        catalog = catalog_of(request.app, config)
        return Asked(shown, catalog, Teller.of(language_of(request.query_params.get("language")), True, provider, catalog))

    return await run_file_io(build)

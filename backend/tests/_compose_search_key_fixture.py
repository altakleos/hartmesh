"""Run inside each signed Gateway: save one synthetic web-search key, and read where it is.

It runs on releases older than this file, so it asks the image which stores it
has and uses that release's own code to write: company search keys where there
are any, else the store of the "Provider keys" settings, else nothing.
"""

import asyncio
import json
import os
import sys
from datetime import UTC
from importlib.util import find_spec

import sqlalchemy as sa

KEY = "rehearsal-only-not-a-real-search-key"
SEARCH = "tavily"
SETTING = "TAVILY_API_KEY"
# The newest store first.
STORES = {"company": "app.gateway.provider_keys.search_keys", "setting": "deerflow.persistence.provider_keys"}


def has(module):
    try:
        return find_spec(module) is not None
    except ModuleNotFoundError:
        return False


def stores():
    return [name for name, module in STORES.items() if has(module)]


async def seed(sessions, actor_id, actor_email):
    held = stores()
    if not held:
        return
    if held[0] == "company":
        from app.gateway.provider_keys import company, search_keys
        from deerflow.config.search_catalog import carried

        version = (await search_keys.read(sessions)).version
        await search_keys.add(sessions, company.Actor(actor_id, actor_email), SEARCH, search_keys.destination(carried()[SEARCH]), KEY, version=version)
        return
    from app.gateway.provider_keys.cipher import ProviderKeyCipher
    from deerflow.persistence.provider_keys import ProviderKeyRepository

    cipher = ProviderKeyCipher.from_environ(os.environ)
    assert cipher is not None, "the wrapping secret must be available in the signed Gateway"
    await ProviderKeyRepository(sessions).put(SETTING, cipher.wrap(SETTING, KEY), actor_id=actor_id, actor_email=actor_email)


def fact(store, added_by, added_by_id, added_at, value):
    if added_at.tzinfo is not None:
        added_at = added_at.astimezone(UTC).replace(tzinfo=None)
    return {"store": store, "added_by": added_by, "added_by_id": added_by_id, "added_at": added_at.isoformat(), "opens": value == KEY}


async def read(sessions):
    held, keys = stores(), []
    async with sessions() as db:
        if "company" in held:
            from app.gateway.provider_keys import company
            from deerflow.persistence.company_models import CompanySearchKey

            for row in await db.scalars(sa.select(CompanySearchKey).where(CompanySearchKey.provider == SEARCH)):
                opened = company.read_key(row, company.cipher())
                keys.append(fact("company", row.added_by, row.added_by_id, row.added_at, opened and opened.key))
        if "setting" in held:
            from app.gateway.provider_keys.cipher import ProviderKeyCipher, UnreadableProviderKey
            from deerflow.persistence.provider_keys import ProviderKeyEventRow, ProviderKeyRow

            for row in await db.scalars(sa.select(ProviderKeyRow).where(ProviderKeyRow.variable == SETTING)):
                event = ProviderKeyEventRow
                author = await db.scalar(sa.select(event.actor_id).where(event.variable == SETTING, event.occurred_at == row.changed_at, event.action.in_(("added", "replaced"))))
                try:
                    value = ProviderKeyCipher.from_environ(os.environ).unwrap(SETTING, row.ciphertext).key
                except UnreadableProviderKey:
                    value = None
                keys.append(fact("setting", row.changed_by, author, row.changed_at, value))
    return {"stores": held, "keys": keys}


def compare_upgrade(saved, candidate):
    """The one saved key is on the candidate, in the newest store it has, added by the same person at the same time."""
    if not saved["stores"]:
        return "the older release saves no web-search keys; nothing was checked"
    [before] = saved["keys"]
    assert candidate["stores"], "the candidate has no store for web-search keys"
    assert candidate["keys"] == [{**before, "store": candidate["stores"][0]}], f"saved {before}, the candidate holds {candidate['keys']}"
    return candidate["keys"][0]


def compare_return(saved, returned):
    """After the way back the older release holds exactly what it saved."""
    if not saved["stores"]:
        return "the older release saves no web-search keys; nothing was checked"
    assert returned == saved, f"saved {saved['keys']}, the older release now holds {returned['keys']}"
    return returned["keys"][0]


async def main(action, actor_id, actor_email):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from deerflow.config.app_config import AppConfig

    engine = create_async_engine(AppConfig.from_file().database.app_sqlalchemy_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        assert action in {"seed", "inspect"}
        if action == "seed":
            await seed(sessions, actor_id, actor_email)
        found = await read(sessions)
        if action == "seed" and found["stores"]:
            assert [(key["store"], key["opens"]) for key in found["keys"]] == [(found["stores"][0], True)], found
        return found
    finally:
        await engine.dispose()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main(*sys.argv[1:])), sort_keys=True))

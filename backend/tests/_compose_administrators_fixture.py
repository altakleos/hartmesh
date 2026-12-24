"""Run inside each signed Gateway: who has the administrator role, where it comes from, and whether that could be removed.

It runs on releases older than this file and reads tables, never that release's own classes.
"""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import sqlalchemy as sa

TABLE = "administrator_sources"
MIGRATION = "0087_administrator_sources.py"


def read(connection):
    """Role and session count of every account, and the sources of the role; None on a release that records none."""
    users = {
        row.id: {"role": row.system_role, "sessions": row.token_version, "company": bool(row.oauth_provider and row.oauth_id), "deleted": row.released_at is not None}
        for row in connection.execute(sa.text("SELECT id, system_role, token_version, oauth_provider, oauth_id, released_at FROM users"))
    }
    if not sa.inspect(connection).has_table(TABLE):
        return {"users": users, "sources": None}
    rows = connection.execute(sa.text(f"SELECT account_id, source, by_kind, by_id, at FROM {TABLE}"))
    return {"users": users, "sources": sorted([row.account_id, row.source, row.by_kind, row.by_id, None if row.at is None else str(row.at)] for row in rows)}


def expected_sources(saved):
    """What an upgrade records: one source for each administrator there still is, without a person and a date that nobody knows."""
    if saved["sources"] is not None:
        return saved["sources"]
    return sorted([account, "provider" if user["company"] else "start", None, None, None] for account, user in saved["users"].items() if user["role"] == "admin" and not user["deleted"])


def compare_upgrade(saved, candidate):
    """The upgrade took no role, gave none and ended no session, and it says of every administrator where the role comes from."""
    assert candidate["users"] == saved["users"], f"saved {saved['users']}, the candidate holds {candidate['users']}"
    expected = expected_sources(saved)
    assert any(user["role"] == "admin" for user in saved["users"].values()), "the older release had no administrator; nothing was checked"
    assert candidate["sources"] == expected, f"expected the sources {expected}, the candidate holds {candidate['sources']}"
    return {"accounts": len(saved["users"]), "sources": [[source, by, at] for _account, source, by, _by_id, at in expected]}


def compare_return(saved, returned):
    """After the way back the roles are the saved ones; what was decided since is gone with them."""
    assert returned == saved, f"saved {saved}, the older release now holds {returned}"
    return {"accounts": len(saved["users"]), "administrators": sum(user["role"] == "admin" for user in saved["users"].values())}


def remove_sources(connection):
    """The migration's own way back, in the caller's transaction. Its refusal, or None where it went through."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    from deerflow.persistence.bootstrap import _MIGRATIONS_DIR

    spec = importlib.util.spec_from_file_location("rehearsed_migration", Path(_MIGRATIONS_DIR) / "versions" / MIGRATION)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    with Operations.context(MigrationContext.configure(connection)):
        try:
            migration.downgrade()
        except RuntimeError as refusal:
            return str(refusal)
    return None


def try_removal(connection):
    """What the way back answers now. The caller undoes it, whatever it was."""
    if connection.dialect.name == "postgresql":
        connection.execute(sa.text("SET LOCAL lock_timeout = '20s'"))
    refusal = remove_sources(connection)
    assert sa.inspect(connection).has_table(TABLE) == (refusal is not None), "the way back did only a part"
    return {"refusal": refusal}


async def main(action):
    from sqlalchemy.ext.asyncio import create_async_engine

    from deerflow.config.app_config import AppConfig

    work = {"inspect": read, "try-removal": try_removal}[action]
    engine = create_async_engine(AppConfig.from_file().database.app_sqlalchemy_url)
    try:
        async with engine.connect() as connection:
            try:
                return await connection.run_sync(work)
            finally:
                await connection.rollback()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main(*sys.argv[1:])), sort_keys=True))

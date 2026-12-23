"""Backfill the directory without requiring people to sign in again."""

import asyncio
import logging
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from test_migration_0059_synths import template as template

from app.gateway.auth.repositories.sqlite import SQLiteUserRepository
from deerflow.persistence.user.directory import normalize_display_name

PREVIOUS = "0062_user_display_name"
REVISION = "0063_directory_name_search"


def test_name_backfill_order_and_rollback_on_each_store(template, caplog):
    caplog.set_level(logging.DEBUG)
    db = template.blank()
    db.upgrade(PREVIOUS)
    names = ["Raúl Pêra-Hart", "Rau\u0301l Pe\u0302ra-Hart", "Søren Døm", None]
    addresses = ["willow@example.com", "maple@example.com", "fir@example.com", "ash@example.com"]
    for name, address in zip(names, addresses, strict=True):

        def seed(connection, name=name, address=address):
            connection.execute(
                sa.text("INSERT INTO users (id, email, display_name, system_role, created_at, needs_setup, token_version) VALUES (:id, :email, :name, 'user', CURRENT_TIMESTAMP, FALSE, 0)"),
                {"id": str(uuid4()), "email": address, "name": name},
            )

        db.run(seed)
    db.write("INSERT INTO user_preferences (user_id, key, value) SELECT id, 'notification_enabled', 'true' FROM users")
    before = db.contents()
    db.upgrade(REVISION)

    expected = {address: normalize_display_name(name) if name is not None else None for name, address in zip(names, addresses, strict=True)}
    assert dict(db.execute("SELECT email, display_name_search FROM users")) == expected

    db.downgrade(PREVIOUS)
    assert db.contents() == before
    db.upgrade(REVISION)
    assert dict(db.execute("SELECT email, display_name_search FROM users")) == expected

    # The search of today needs the layout of today.
    db.upgrade("head")

    async def search():
        engine = create_async_engine(db.url, hide_parameters=True)
        try:
            repo = SQLiteUserRepository(async_sessionmaker(engine))
            assert {user.email for user in await repo.lookup_users(query="raúl")} == set(addresses[:2])
        finally:
            await engine.dispose()

    asyncio.run(search())
    assert "raul pera hart" not in caplog.text
    assert "raúl" not in caplog.text

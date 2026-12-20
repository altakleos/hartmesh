"""Encrypted company model keys. Network requests finish before taking a writer lock."""

import asyncio
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, func, select, text

from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV, ProviderKeyCipher, UnreadableProviderKey, WrappingKeyInvalid
from app.gateway.provider_keys.discovery import ProbeError, address
from deerflow.config import company_keys
from deerflow.config.app_config import get_app_config
from deerflow.config.model_provider_catalog import load_providers
from deerflow.persistence.company_models import CompanyModelCheck, CompanyModelEvent, CompanyModelKey
from deerflow.persistence.readers import reader_session

logger = logging.getLogger(__name__)

LABEL = b"hartmesh-company-models/v1"


@dataclass(frozen=True)
class Actor:
    id: str
    label: str


class Conflict(Exception):
    """The caller maps these codes to fixed messages."""


def cipher():
    try:
        return ProviderKeyCipher.from_environ(os.environ, label=LABEL)
    except WrappingKeyInvalid:
        return None


def binding(row):
    return f"{row.id}:{row.provider or ''}:{row.address}"


def read_key(row, wrapper):
    if wrapper:
        try:
            return wrapper.unwrap(binding(row), row.ciphertext)
        except UnreadableProviderKey:
            pass
    return None


def describe(row, wrapper):
    return dict(
        id=row.id,
        provider=row.provider,
        address=row.address if row.provider is None else None,
        last_four=row.last_four,
        added_by_id=row.added_by_id,
        added_by=row.added_by,
        added_at=row.added_at.replace(tzinfo=UTC),
        first=row.first,
        models=[v["id"] for v in row.models],
        readable=read_key(row, wrapper) is not None,
    )


def secret_problem(wrapper):
    return None if wrapper else f"Set {WRAPPING_KEY_ENV} to store company keys."


async def _lock(session):
    # Serialize duplicate checks, even when there are no rows yet.
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("LOCK TABLE company_model_keys IN SHARE ROW EXCLUSIVE MODE"))
    else:
        await session.execute(text("UPDATE company_model_keys SET version=version WHERE 0"))


async def reserve_check(sessions, now):
    async with sessions.begin() as db:
        await _lock(db)
        await db.execute(delete(CompanyModelCheck).where(CompanyModelCheck.started <= now - 60))
        if await db.scalar(select(func.count()).select_from(CompanyModelCheck)) >= 5:
            raise Conflict("busy")
        db.add(CompanyModelCheck(started=now))


async def keys(sessions):
    async with reader_session(sessions) as db:
        return list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)))


async def events(sessions):
    async with reader_session(sessions) as db:
        records = await db.scalars(select(CompanyModelEvent).order_by(CompanyModelEvent.sequence.desc()).limit(200))
        return [dict(id=row.key_id, actor_id=row.actor_id, actor=row.actor, action=row.action, occurred_at=row.occurred_at.replace(tzinfo=UTC)) for row in records]


async def rewrap(sessions):
    wrapper = cipher()
    if not wrapper:
        return
    async with sessions.begin() as db:
        await _lock(db)
        for row in await db.scalars(select(CompanyModelKey)):
            opened = read_key(row, wrapper)
            if opened and opened.under_previous:
                row.ciphertext = wrapper.wrap(binding(row), opened.key)


def new_key(provider, address, actor, first):
    return CompanyModelKey(id=str(uuid4()), provider=provider, address=address, added_by_id=actor.id, added_by=actor.label, added_at=datetime.now(UTC), models=[], first=first, version=0)


def _providers(config=None):
    """The model providers of the installed pack, as the key routes read them."""
    return load_providers((config or get_app_config()).product_pack.path).providers


def _own_address(row, providers):
    provider = providers.get(row.provider) if row.provider is not None else None
    if provider is None:
        return False
    try:
        return row.address == address(provider.address)
    except ProbeError:
        return False


def _held(rows, wrapper, providers):
    """What runs are built from: each key decrypted, or None where it cannot be read."""
    keys = []
    for row in rows:
        opened = read_key(row, wrapper)
        keys.append(
            company_keys.CompanyKey(
                id=row.id,
                sequence=row.sequence,
                provider=row.provider,
                address=row.address,
                key=opened.key if opened else None,
                models=tuple(m["id"] for m in row.models),
                first=row.first,
                own_address=_own_address(row, providers),
            )
        )
    unread = sum(1 for key in keys if key.key is None)
    if unread:
        # A key marked to be used first would otherwise give way to the
        # lists' own key without a word: say so, never what the key is.
        logger.warning("%d of %d company model keys cannot be opened with the wrapping secret and are not used; the models' other keys answer.", unread, len(keys))
    return keys


async def load(sessions, config):
    """Read the whole store into the harness's holder, as a Gateway start does.

    *config* is the configuration the Gateway started with: its pack names the
    model providers, whatever another reading of the configuration would find.
    Without the secret no key can be read, so nothing is held.
    """
    wrapper = cipher()
    company_keys.forget()
    if not wrapper:
        return
    providers = await asyncio.to_thread(_providers, config)
    async with reader_session(sessions) as db:
        # The version first: the rows read after it are at least that recent.
        version = await db.scalar(select(func.max(CompanyModelEvent.sequence))) or 0
        rows = list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)))
    company_keys.hold(_held(rows, wrapper, providers), providers, version=version)


async def change(sessions, original, actor, action, *, key=None, models=None, first=None):
    wrapper = cipher()
    providers = await asyncio.to_thread(_providers)
    async with sessions.begin() as db:
        await _lock(db)
        if action == "added":
            row = original
        else:
            row = await db.scalar(select(CompanyModelKey).where(CompanyModelKey.id == original.id))
            if not row or row.version != original.version:
                raise Conflict("changed")
        if key is not None:
            if not wrapper:
                raise Conflict("secret")
            query = select(CompanyModelKey).where(CompanyModelKey.provider == row.provider)
            if row.provider is None:
                query = query.where(CompanyModelKey.address == row.address)
            for other in await db.scalars(query):
                value = read_key(other, wrapper)
                if value and value.key == key:
                    raise Conflict("duplicate")
            row.ciphertext = wrapper.wrap(binding(row), key)
            row.last_four = key[-4:] if len(key) >= 20 else None
        if models is not None:
            row.models = models
        if first is not None:
            row.first = first
        if action == "removed":
            await db.delete(row)
        else:
            row.version += 1
            db.add(row)
        await db.flush()
        event = CompanyModelEvent(key_id=row.id, action=action, actor_id=actor.id, actor=actor.label, occurred_at=datetime.now(UTC))
        db.add(event)
        await db.flush()
        # Read under the same lock as the change, and held only once committed:
        # the next message uses what is now stored, a run under way keeps its own.
        held = _held(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)), wrapper, providers)
        changed = row.id
    company_keys.hold(held, providers, version=event.sequence)
    return changed

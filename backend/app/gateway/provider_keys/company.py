"""Encrypted company model keys. Network requests finish before taking a writer lock."""

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import delete, func, select, text

from app.gateway.provider_keys.cipher import WRAPPING_KEY_ENV, ProviderKeyCipher, UnreadableProviderKey, WrappingKeyInvalid
from deerflow.persistence.company_models import CompanyModelCheck, CompanyModelEvent, CompanyModelKey
from deerflow.persistence.readers import reader_session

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


async def change(sessions, original, actor, action, *, key=None, models=None, first=None):
    wrapper = cipher()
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
        db.add(CompanyModelEvent(key_id=row.id, action=action, actor_id=actor.id, actor=actor.label, occurred_at=datetime.now(UTC)))
        return row.id

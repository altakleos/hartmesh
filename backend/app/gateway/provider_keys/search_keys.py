"""Company web search settings. A search and a model never share a key."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from sqlalchemy import select

from app.gateway.provider_keys import company
from deerflow.persistence.company_models import CompanySearchKey, SearchChange
from deerflow.persistence.readers import reader_session


@dataclass(frozen=True)
class Choice:
    provider: str | None
    source: Literal["company", "operator", "builtin"]

    def __post_init__(self):
        if self.source not in ("company", "operator", "builtin") or (self.provider is None) != (self.source == "builtin"):
            raise ValueError("Invalid search selection")


@dataclass(frozen=True)
class Snapshot:
    version: int
    choice: Choice | None
    keys: tuple[CompanySearchKey, ...] = field(repr=False)

    # The change that made ``choice``. None where nobody did.
    chosen_by: SearchChange | None = field(default=None, repr=False)


def destination(entry):
    # The probe endpoint alone does not identify the adapter making requests.
    primary = next(tool.use for tool in entry.tools if tool.name == "web_search")
    return json.dumps([entry.check.address, entry.check.key_in, primary], separators=(",", ":"))


async def _latest(db):
    return await db.scalar(select(SearchChange).order_by(SearchChange.sequence.desc()).limit(1))


async def _read(db):
    # Read the change number before the keys. Under READ COMMITTED a writer
    # between reads invalidates this result, including when no keys remain.
    for _ in range(3):
        last = await _latest(db)
        rows = tuple(await db.scalars(select(CompanySearchKey).order_by(CompanySearchKey.sequence).execution_options(populate_existing=True)))
        # Other changes keep the choice, or clear it until one of these again.
        made = await db.scalar(select(SearchChange).where(SearchChange.action.in_(("add", "choose"))).order_by(SearchChange.sequence.desc()).limit(1))
        if last is await _latest(db):
            choice = Choice(last.provider, last.source) if last and last.source else None
            if made and (not choice or (made.provider, made.source) != (choice.provider, choice.source)):
                made = None
            return Snapshot(last.sequence if last else 0, choice, rows, made)
    raise company.Conflict("changed")


async def read(sessions):
    async with reader_session(sessions) as db:
        return await _read(db)


def _seal(row, value):
    wrapper = company.cipher()
    if not wrapper:
        raise company.Conflict("secret")
    if not value or not value.strip():
        raise company.Conflict("invalid")
    row.ciphertext = wrapper.wrap(company.binding(row), value)
    row.last_four = value[-4:] if len(value) >= 20 else None
    row.unreadable = False
    row.version += 1


async def _start(db, actor, version):
    await company.lock_for(db, actor)
    before = await _read(db)
    if version != before.version:
        raise company.Conflict("changed")
    return before


def _record(db, actor, action, choice, key_id=None):
    db.add(
        SearchChange(
            action=action,
            key_id=key_id,
            actor_id=actor.id,
            actor=actor.label,
            occurred_at=datetime.now(UTC),
            provider=choice.provider if choice else None,
            source=choice.source if choice else None,
        )
    )


def _find(snapshot, key_id):
    for row in snapshot.keys:
        if row.id == key_id:
            return row
    raise company.Conflict("changed")


async def add(sessions, actor, provider, address, value, *, version):
    async with sessions.begin() as db:
        before = await _start(db, actor, version)
        if any(row.provider == provider for row in before.keys):
            raise company.Conflict("duplicate")
        row = CompanySearchKey(id=str(uuid4()), provider=provider, address=address, added_by_id=actor.id, added_by=actor.label, added_at=datetime.now(UTC), models=[], first=False, version=0)
        _seal(row, value)
        db.add(row)
        _record(db, actor, "add", Choice(provider, "company"), row.id)


async def choose(sessions, actor, choice, *, version):
    async with sessions.begin() as db:
        before = await _start(db, actor, version)
        if choice.source == "company" and not any(row.provider == choice.provider for row in before.keys):
            raise company.Conflict("changed")
        _record(db, actor, "choose", choice)


async def replace(sessions, actor, key_id, address, value, *, version):
    async with sessions.begin() as db:
        before = await _start(db, actor, version)
        row = _find(before, key_id)
        row.address = address
        _seal(row, value)
        _record(db, actor, "replace", before.choice, row.id)


async def remove(sessions, actor, key_id, *, version):
    async with sessions.begin() as db:
        before = await _start(db, actor, version)
        row = _find(before, key_id)
        choice = before.choice
        if choice == Choice(row.provider, "company"):
            choice = None
        await db.delete(row)
        _record(db, actor, "remove", choice, row.id)

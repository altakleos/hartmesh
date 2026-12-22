"""Import previous search credentials without making a selection or remote call."""

import logging
import os
from collections import Counter
from uuid import uuid4

from sqlalchemy import delete, select

from app.gateway.provider_keys import company, move, search_keys
from app.gateway.provider_keys.cipher import ProviderKeyCipher, UnreadableProviderKey
from app.gateway.provider_keys.profile import ProfileRenderer
from deerflow.persistence.company_models import CompanySearchKey, SearchChange
from deerflow.persistence.provider_keys import ProviderKeyEventRow, ProviderKeyRow

logger = logging.getLogger(__name__)


def _destinations(renderer, bundled, installed):
    # A pack can rename a search or update its options. It cannot claim
    # credentials by declaring another setting, adapter or check endpoint.
    targets = {}
    if renderer is None:
        return targets
    uses = Counter(provider.variable for provider in renderer.providers)
    claims = Counter(setting for item in installed.values() for setting in item.key.settings)
    for provider, fragment in zip(renderer.providers, renderer._catalog, strict=True):
        setting = provider.variable
        if provider.kind != "tools" or uses[setting] != 1 or claims[setting] != 1:
            continue
        original = bundled.get(provider.id)
        current = installed.get(provider.id)
        if not original or not current or original.id != provider.id or current.id != provider.id:
            continue
        if setting not in original.key.settings or setting not in current.key.settings or original.check != current.check:
            continue
        adapters = {tool.name: tool.use for tool in original.tools}
        if {tool["name"]: tool.get("use") for tool in fragment.tools} != adapters:
            continue
        if any(tool.get("api_key") != f"${setting}" for tool in fragment.tools):
            continue
        if any(adapters.get(tool.name) != tool.use for tool in current.tools):
            continue
        targets[setting] = original
    return targets


async def _write(db, sources, targets, wrapper):
    old = ProviderKeyCipher.from_environ(os.environ)
    before = await search_keys._read(db)
    existing = {row.provider: row for row in before.keys}
    history = select(ProviderKeyEventRow.variable, ProviderKeyEventRow.occurred_at, ProviderKeyEventRow.actor_id).where(ProviderKeyEventRow.variable.in_(sources), ProviderKeyEventRow.action.in_(("added", "replaced")))
    authors = {(variable, when): actor for variable, when, actor in await db.execute(history)}
    placed = {}
    for setting, target in targets.items():
        saved = sources.get(setting)
        if saved is None:
            continue
        try:
            opened = old.unwrap(setting, saved.ciphertext)
        except UnreadableProviderKey:
            continue
        if not opened.key.strip():
            continue
        row = existing.get(target.id)
        if row is not None:
            # An older Gateway might have written this setting again. Never
            # overwrite an administrator's change or create a second copy.
            found = company.read_key(row, wrapper)
            if row.setting not in (None, setting) or row.address != search_keys.destination(target) or found is None or found.key != opened.key:
                continue
        else:
            row = CompanySearchKey(
                id=str(uuid4()),
                provider=target.id,
                address=search_keys.destination(target),
                setting=setting,
                added_at=saved.changed_at,
                added_by=saved.changed_by,
                added_by_id=authors.get((setting, saved.changed_at), ""),
                models=[],
                first=False,
                version=0,
            )
            search_keys._seal(row, opened.key)
            db.add(row)
            search_keys._record(db, move.MOVER, move.MOVED, before.choice, row.id)
        placed[setting] = (row.id, row.setting, opened, saved.ciphertext)

    if placed:
        await db.flush()
        db.expire_all()
        after = await search_keys._read(db)
        new_ids = {key_id for setting, (key_id, *_) in placed.items() if targets[setting].id not in existing}
        events = select(SearchChange.key_id).where(SearchChange.sequence > before.version, SearchChange.action == move.MOVED, SearchChange.actor_id == move.MOVER.id)
        if after.choice != before.choice or set(await db.scalars(events)) != new_ids:
            raise company.Conflict("changed")
        for setting, (key_id, origin, opened, _) in placed.items():
            row = search_keys._find(after, key_id)
            check = company.read_key(row, wrapper)
            target = targets[setting]
            if row.provider != target.id or row.address != search_keys.destination(target) or row.setting != origin or not check or check.key != opened.key:
                raise company.Conflict("readback")
        for setting, (_, _, _, ciphertext) in placed.items():
            result = await db.execute(delete(ProviderKeyRow).where(ProviderKeyRow.variable == setting, ProviderKeyRow.ciphertext == ciphertext))
            if result.rowcount != 1:
                raise company.Conflict("changed")
    return len(placed)


async def move_search_keys(sessions, renderer: ProfileRenderer | None, *, bundled, installed) -> bool:
    """Use the original ordered search map and its installed counterpart.

    Return False if a known setting remains. Load the resulting search
    snapshot only after this transaction completes. No key needs retesting.
    """
    try:
        settings = {setting for item in bundled.values() for setting in item.key.settings}
        if renderer:
            settings.update(provider.variable for provider in renderer.providers if provider.kind == "tools")
        targets = _destinations(renderer, bundled, installed)
        async with sessions.begin() as db:
            await company._lock(db)
            sources = {row.variable: row for row in await db.scalars(select(ProviderKeyRow).where(ProviderKeyRow.variable.in_(settings)))}
            if not sources:
                return True
            wrapper = company.cipher()
            if not wrapper:
                logger.warning("Search credentials remain in the old store until the wrapping secret is configured")
                return False
            moved = await _write(db, sources, targets, wrapper)
    except Exception as exc:  # noqa: BLE001 - preserve the original credentials for a later start
        logger.error("Search credential import failed (%s)", type(exc).__name__)
        return False
    if moved != len(sources):
        logger.warning("Search credentials retained in the old store: %d. Check the profile, destination, wrapping secret and existing keys.", len(sources) - moved)
        return False
    return True

"""Resolve web searches once per call. Keep the catalogue and secrets server-side."""

import asyncio
import os
import secrets
import time
from dataclasses import dataclass, field
from datetime import UTC
from functools import partial

from pydantic import SecretStr
from sqlalchemy import inspect, select

from app.gateway.provider_keys import company, key_states, search_keys
from app.gateway.provider_keys.cipher import (
    PREVIOUS_WRAPPING_KEY_ENV,
    WRAPPING_KEY_ENV,
    WRAPPING_KEY_MIN_LENGTH,
    ProviderKeyCipher,
    UnreadableProviderKey,
    WrappingKeyInvalid,
)
from app.gateway.provider_keys.search_health import Health, Target
from app.gateway.provider_keys.service import KEY_MAX_LENGTH
from deerflow.community.search_runtime import check_search
from deerflow.config.search_catalog import Search, carried
from deerflow.config.tool_config import ToolConfig
from deerflow.persistence.company_models import CompanySearchKey, SearchChange, SearchHealth
from deerflow.persistence.provider_keys import ProviderKeyRepository, ProviderKeyRow

BUILTIN = "builtin"
_PROCESS_KEY = secrets.token_bytes(32)


def _identifier(choice):
    if not choice.provider:
        return BUILTIN
    return ("provider:" if choice.source == "operator" else "company:") + choice.provider


def _tool(entry, name, value):
    item = next((tool for tool in entry.tools if tool.name == name), None)
    if not item or not value:
        return None
    return ToolConfig(**item.model_dump(exclude_none=True), group="web", api_key=SecretStr(value))


@dataclass(frozen=True)
class Option:
    choice: search_keys.Choice
    entry: Search | None = field(default=None, repr=False)
    value: str | None = field(default=None, repr=False)
    saved: CompanySearchKey | None = field(default=None, repr=False)
    setting: str | None = None

    @property
    def id(self):
        return _identifier(self.choice)

    @property
    def name(self):
        return self.entry.name if self.entry else BUILTIN

    def target(self, config, env):
        if not self.entry:
            tool = config.get_builtin_search_tool("web_search")
            return Target(BUILTIN, "local", partial(check_search, tool, classify=None))
        probe = partial(check_search, _tool(self.entry, "web_search", self.value), classify=self.entry.classify)
        if self.saved:
            return Target(self.id, f"{self.saved.id}:{self.saved.version}", probe)
        keys = key_states._digest_keys(os.environ)
        if not keys:
            keys = (_PROCESS_KEY, None)
        setting = "search:" + self.setting
        current, previous = keys
        return Target(self.id, key_states._digest(current, setting, self.value), probe, key_states._digest(previous, setting, self.value) if previous else None)


def _options(catalog, rows, env, wrapper, retained=()):
    options = [Option(search_keys.Choice(None, BUILTIN))]
    previous = {row.provider: row for row in rows}
    native = carried()
    for slug, item in catalog.searches.items():
        original = native.get(slug)
        current = next(tool.use for tool in item.tools if tool.name == "web_search")
        # An operator setting only belongs to the adapter it was installed for.
        if original and any(tool.name == "web_search" and tool.use == current for tool in original.tools):
            for setting in original.key.settings:
                value = env.get(setting, "").strip()
                if value and setting not in retained and setting in item.key.settings:
                    options.append(Option(search_keys.Choice(slug, "operator"), item, value, setting=setting))
                    break
        if row := previous.get(slug):
            opened = company.read_key(row, wrapper) if row.address == search_keys.destination(item) else None
            options.append(Option(search_keys.Choice(slug, "company"), item, opened.key if opened else None, row))
    return {o.id: o for o in options}


def _select(options, choice, policy):
    if choice and (current := options.get(_identifier(choice))) and (current.value or current.id == BUILTIN):
        return current
    default = policy.get("web_search", {}).get("default")
    if default == BUILTIN:
        return options[BUILTIN]
    for slug in dict.fromkeys([default, *(o.choice.provider for o in options.values())]):
        if slug:
            for source in ("company", "provider"):
                option = options.get(f"{source}:{slug}")
                if option and option.value:
                    return option
    return options[BUILTIN]


def _stamp(value):
    return value.replace(tzinfo=UTC).isoformat() if value else None


class SearchService:
    def __init__(self, sessions, config, catalog, environ):
        self.sessions = sessions
        self.config = config
        self.policy = getattr(config, "model_policy", None) or {}
        self.catalog = catalog
        self.env = environ
        self.retained = set()
        self.health = Health(sessions, config)
        self.lock = asyncio.Lock()
        self.loop = asyncio.get_running_loop()
        self.targets = {}
        self.options = {}
        self.version = -1

    @property
    def managed(self):
        return self.policy.get("mode") == "earlier form" or not self.policy.get("company_keys", {}).get("allowed", True)

    async def refresh(self):
        async with self.lock:
            snapshot = await search_keys.read(self.sessions)
            rows = () if self.policy.get("mode") == "earlier form" else snapshot.keys
            options = _options(self.catalog, rows, self.env, company.cipher(), self.retained)
            targets = {item.id: item.target(self.config, self.env) for item in options.values() if item.value or item.id == BUILTIN}
            await self.health.load(targets.values())
            self.targets = targets
            self.options = options
            self.selected = _select(options, snapshot.choice, self.policy)
            self.version = snapshot.version
            # Another search can stand in for the chosen one.
            made = snapshot.chosen_by if self.selected.choice == snapshot.choice else None
            self.by = made.actor if made else None
            self.at = _stamp(made.occurred_at) if made else None

    async def release(self, setting):
        """Stop masking the installation's value once a leftover key is cleared."""
        if setting in self.retained:
            self.retained.discard(setting)
            await self.refresh()

    async def resolve(self, name):
        if asyncio.get_running_loop() is not self.loop:
            return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(self.resolve(name), self.loop))
        if self.version < 0:

            async def ignore(*_):
                pass

            return None, ignore, None
        local = self.targets[BUILTIN]
        item = self.selected
        target = self.targets[item.id]
        for active in self.targets.values():
            self.health.due(active)
        tool = _tool(item.entry, name, item.value) if item.entry and not self.health.get(target) else None

        async def observe(builtin, result):
            if not builtin or name == "web_search":
                observation = self.health.observe(local if builtin else target, result)
                if asyncio.get_running_loop() is self.loop:
                    await observation
                else:
                    await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(observation, self.loop))

        return tool, observe, item.entry.classify if tool else None

    def needs_attention(self):
        if self.version < 0:
            return False
        current = self.health.get(self.targets[self.selected.id])
        return bool(self.health.get(self.targets[BUILTIN]) or (current and current.kind in ("at_limit", "refused")))

    async def picture(self, slug):
        return self.catalog.pictures.get(slug)

    def _info(self, item):
        return {
            "name": item.name,
            "picture": f"/api/ai-models/web-search/pictures/{item.id}" if item.id in self.catalog.pictures else None,
            "found": item.key.found.model_dump() if item.key.found else None,
            "page": item.key.page,
            "web_fetch": any(t.name == "web_fetch" for t in item.tools),
        }

    async def describe(self):
        if self.version < 0:
            await self.refresh()
        rows = []
        offers = []
        problem = company.secret_problem(company.cipher())
        for option in self.options.values():
            target = self.targets.get(option.id)
            state = self.health.get(target) if target else None
            row = self._info(option.entry) if option.entry else {"name": BUILTIN, "picture": None}
            row.update(id=option.id, source=option.id.split(":")[0], state=state.kind if state else ("working" if target else "needs_replacing"), since=_stamp(state.since) if state else None)
            if saved := option.saved:
                row.update(last_four=saved.last_four, added_by=saved.added_by, added_at=_stamp(saved.added_at))
            rows.append(row)
        if not self.managed and not problem:
            for slug, item in self.catalog.searches.items():
                if self.catalog.offered(item) and "company:" + slug not in self.options:
                    offers.append(dict(id=slug, verified=item.verified, **self._info(item)))
        remaining = {k: v for k, v in self.options.items() if k != self.selected.id or not v.saved}
        return dict(
            rows=rows,
            offers=offers,
            chosen=self.selected.id,
            version=self.version,
            provider_keeps_keys=self.managed,
            problem="unavailable" if problem else None,
            by=self.by,
            at=self.at,
            after_removal=_select(remaining, None, self.policy).name,
        )

    async def _test(self, item, key):
        if not key or len(key) > KEY_MAX_LENGTH or not key.isprintable() or any(c.isspace() for c in key):
            raise company.Conflict("invalid_key")
        await company.reserve_check(self.sessions, time.time())
        result = await check_search(_tool(item, "web_search", key), classify=item.classify)
        self._require_success(result)

    @staticmethod
    def _require_success(result):
        if result is None:
            raise company.Conflict("not_answering")
        if result.kind != "ok":
            raise company.Conflict({"key_refused": "key_refused", "limit_reached": "at_limit"}.get(result.sign, "slow" if result.kind == "no_answer" else "not_answering"))

    async def change(self, actor, action, id, version, key=None):
        if version != self.version:
            raise company.Conflict("stale")
        option = self.options.get(id)
        try:
            if action == "check" and id in self.targets:
                self._require_success(await self.health.manual(self.targets[id]))
            elif action == "choose" and id in self.targets:
                await search_keys.choose(self.sessions, actor, option.choice, version=version)
            elif action == "remove" and option and option.saved:
                await search_keys.remove(self.sessions, actor, option.saved.id, version=version)
            elif action in ("add", "replace") and not self.managed and company.cipher():
                if action == "add":
                    item = self.catalog.searches.get(id)
                    if not item or not self.catalog.offered(item) or "company:" + id in self.options:
                        raise company.Conflict("stale")
                    await self._test(item, key)
                    await search_keys.add(self.sessions, actor, id, search_keys.destination(item), key, version=version)
                else:
                    if not option or not option.saved:
                        raise company.Conflict("stale")
                    await self._test(option.entry, key)
                    await search_keys.replace(self.sessions, actor, option.saved.id, search_keys.destination(option.entry), key, version=version)
            else:
                raise company.Conflict("unavailable")
        except company.Conflict as exc:
            if str(exc) in ("busy", "changed", "duplicate"):
                raise company.Conflict("too_many" if str(exc) == "busy" else "stale") from None
            raise
        if action != "check":
            # Retire the old snapshot even if the committed change cannot be reloaded.
            self.version = -1
            await self.refresh()
        return await self.describe()


def _too_short(environ):
    """Why no secret can be used. Never advises a new one: a saved key needs its own."""
    values = {name: environ.get(name, "").strip() for name in (WRAPPING_KEY_ENV, PREVIOUS_WRAPPING_KEY_ENV)}
    short = [name for name, value in values.items() if value and len(value) < WRAPPING_KEY_MIN_LENGTH]
    told = f"{' and '.join(short)} {'is' if len(short) == 1 else 'are'} shorter than {WRAPPING_KEY_MIN_LENGTH} characters"
    give = "Give the secret the key was saved under"
    if not values[WRAPPING_KEY_ENV]:
        told = f"{WRAPPING_KEY_ENV} is not set, and {told}"
        give = f"{give} as {WRAPPING_KEY_ENV}"
    return f"{told}. {give}, and the next Gateway start moves it"


def _unmoved(rows, environ):
    """Search keys an earlier release saved that are still where it saved them, with why."""
    from app.gateway.provider_keys import move

    settings = {setting for item in carried().values() for setting in item.key.settings}
    invalid = None
    try:
        cipher = ProviderKeyCipher.from_environ(environ)
    except WrappingKeyInvalid:
        cipher, invalid = None, _too_short(environ)
    for setting, ciphertext in sorted(rows.items()):
        if setting not in settings:
            continue
        reason = move.NEXT_START
        if cipher is None:
            reason = invalid or move.NO_SECRET
        else:
            try:
                cipher.unwrap(setting, ciphertext)
            except UnreadableProviderKey:
                reason = "no secret given opens it"
        yield f"Not moved: the search key saved for {setting}: {reason}. No search uses it or that setting until then."


def operator_report(session, config, environ, catalog):
    """Read one database snapshot without sending a request or changing state."""
    tables = set(inspect(session.connection()).get_table_names())
    latest = None
    rows = []
    if "web_search_changes" in tables:
        latest = session.scalar(select(SearchChange).order_by(SearchChange.sequence.desc()).limit(1))
        rows = list(session.scalars(select(CompanySearchKey)))
    choice = search_keys.Choice(latest.provider, latest.source) if latest and latest.source else None
    saved = {row.variable: row.ciphertext for row in session.scalars(select(ProviderKeyRow))} if "provider_keys" in tables else {}
    if (config.get("model_policy") or {}).get("mode") == "earlier form":
        # Such a list never applied a key saved in the product.
        rows, saved = [], {}
    options = _options(catalog, rows, environ, company.cipher(), saved)
    selected = _select(options, choice, config.get("model_policy") or {})
    states = {row.source: row for row in session.scalars(select(SearchHealth))} if "web_search_health" in tables else {}
    lines = []
    failing = []
    for item in options.values():
        name = item.entry.name if item.entry else "Built-in search"
        details = [name, item.id.split(":")[0]]
        if item.id == selected.id:
            details.append("chosen")
        if item.entry and not item.entry.signs.get("limit_reached"):
            details.append("limit not recognised")
        if item.saved and not item.value:
            details.append("needs replacing")
        state = states.get(item.id)
        if state and item.entry:
            target = item.target(None, environ)
            if state.generation not in (target.generation, target.previous) and (item.saved or key_states._digest_keys(os.environ)):
                state = None
        if state:
            details.append(f"{state.kind.replace('_', ' ')} since {_stamp(state.since)}")
        line = " · ".join(details)
        lines.append(line)
        if state and (item.id == BUILTIN or item.setting and state.kind in ("at_limit", "refused")):
            failing.append(line)
    return [*lines, *_unmoved(saved, environ)], failing


async def register(app, stack, sessions, config):
    """Activate only on installations that preserve their original built-in search."""
    from app.gateway.provider_keys import move, search_move
    from deerflow.community.search_runtime import install_search_resolver
    from deerflow.config.search_catalog import load_searches

    env = dict(os.environ)
    pack = config.product_pack
    catalog = await asyncio.to_thread(load_searches, pack.path, verification=pack.model_verification)
    renderer = await asyncio.to_thread(move._renderer, env)
    moved = await search_move.move_search_keys(sessions, renderer, bundled=await asyncio.to_thread(carried), installed=catalog.searches)
    service = SearchService(sessions, config, catalog, env)
    if not moved and service.policy.get("mode") != "earlier form":
        # An unreadable or retained setting must still mask its operator value.
        service.retained = set(await ProviderKeyRepository(sessions).stored())
    await service.refresh()
    app.state.search_service = service
    stack.callback(setattr, app.state, "search_service", None)
    stack.push_async_callback(service.health.drain)
    stack.callback(install_search_resolver(service.resolve))

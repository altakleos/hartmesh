"""Provider keys an administrator sets in the product, applied over the deployment's environment.

What follows describes search keys, and a model provider's key the move left
in ``provider_keys``; any other model provider's key is one of the company's
keys (``_in_company``), whose own rules ``company.py`` and ``move.py`` give.

How a key reaches the model. Every place that uses a provider key reads it
from the Gateway's process environment: ``config.yaml`` carries
``api_key: $OPENAI_API_KEY`` and the config loader resolves the reference,
and the search tools read their variable at call time. So the product's
keys are applied *to that environment* -- for each catalog variable, the
product's key when one is stored, the value the process started with when
none is -- and the profile's own renderer renders ``config.yaml`` again
from it, which is what includes the fragment of a provider that had no key
and drops one whose key is gone. The render goes to a second file beside
the one ``gateway/run.sh`` wrote (``config.effective.yaml``), the Gateway's
``DEER_FLOW_CONFIG_PATH`` is pointed at it and the config is reloaded. The
first file stays what the environment alone renders, so every command the
deployer runs inside the container, with that environment, still loads it.

When. At start, before anything is built from the config, and after every
write -- no restart. A run already going keeps the configuration it
started with -- its models and their keys -- to its end;
the next run uses the new key, and so does a search tool's next call, since
those read their variable when they are called.

Precedence. A stored key outranks the environment's for its provider at
every start, so it survives a restart, a redeploy whose ``.env`` still
carries the seed, and a restore of a database taken after it was set. A
restore taken *before* it was set has no stored key, and the environment's
applies again. A stored key the wrapping key does not open leaves its
provider with **no** key: never the environment's, which is the key the
company believes it replaced.

The operator model file (``HARTMESH_MODELS_FILE``) makes the deployer the
curator of the tenant's models: writes are refused. Legacy files ignore stored keys.
Versioned files resolve the same saved settings as the shared list.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Iterable, Mapping, MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from app.gateway.provider_keys import company, key_states
from app.gateway.provider_keys.cipher import (
    PREVIOUS_WRAPPING_KEY_ENV,
    WRAPPING_KEY_ENV,
    ProviderKeyCipher,
    UnreadableProviderKey,
    WrappingKeyInvalid,
)
from app.gateway.provider_keys.discovery import ProbeError, address
from app.gateway.provider_keys.probe import ProbeOutcome, probe_model, with_key
from app.gateway.provider_keys.profile import CatalogProvider, ProfileRenderer, RenderRefused
from deerflow.config import company_keys
from deerflow.config.company_keys import _key_fields
from deerflow.config.model_provider_catalog import ProviderCatalog
from deerflow.utils.file_io import await_drained

logger = logging.getLogger(__name__)

CONFIG_PATH_ENV = "DEER_FLOW_CONFIG_PATH"
EFFECTIVE_CONFIG_NAME = "config.effective.yaml"
KEY_MAX_LENGTH = 4096
# What a setting is given to render the rows it brings; never stored or sent.
_PRESENT = "provider-key-placeholder"
# The changes of a company key that "Provider keys" shows as its own.
_SHOWN_ACTIONS = ("added", "replaced", "removed")


def _without_key(entry: Mapping[str, Any], variable: str) -> dict[str, Any]:
    """A row as the lists wrote it, without its key, its name or the models standing in for it."""
    use = entry.get("use")
    fields = _key_fields(use) if isinstance(use, str) else frozenset({"api_key"})
    reference = f"${variable}"
    return {name: value for name, value in entry.items() if name not in fields and name not in ("name", "fallbacks") and value != reference}


def setting_rows(renderer: ProfileRenderer, environ: Mapping[str, str], variables: Iterable[str], *, applying: bool = True) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """The rows each model provider setting brings, by model provider, as a company key carries them.

    Rendered with every setting present, as the stored keys were applied: each
    row the lists then offer, under its name and with the fields they give it,
    without its key. A setting that brings no row (or, where stored keys are not
    applied, every setting) maps to each model provider its catalog file names,
    with no models.
    """
    found: dict[str, dict[str, list[dict[str, Any]]]] = {variable: {} for variable in variables}
    if applying and found:
        document = yaml.safe_load(renderer.render({**environ, **dict.fromkeys(found, _PRESENT)}))
        active = {entry.get("name"): entry for entry in document.get("models") or () if isinstance(entry, Mapping)}
        for row in (document.get("model_policy") or {}).get("rows") or ():
            if not isinstance(row, Mapping) or row.get("setting") not in found or row.get("name") not in active or not isinstance(row.get("provider"), str):
                continue
            entry = active[row["name"]]
            found[row["setting"]].setdefault(row["provider"], []).append({"id": entry["model"], "name": entry["name"], "entry": _without_key(entry, row["setting"])})
    for variable, providers in found.items():
        if not providers:
            providers.update((provider_id, []) for provider_id in renderer.model_providers(variable))
    return found


def _opens_to(row: Any, wrapper: Any, key: str) -> bool:
    """Whether the company key *row* opens to *key*."""
    opened = company.read_key(row, wrapper)
    return opened is not None and opened.key == key


def _provider_keeps_keys() -> bool:
    """Whether the lists leave model keys to the provider: the earlier form of the operator's file, or its switch."""
    from deerflow.config.app_config import get_app_config

    policy = getattr(get_app_config(), "model_policy", None) or {}
    keys = policy.get("company_keys") or {}
    return policy.get("mode") == "earlier form" or not keys.get("allowed", True)


class ProviderKeysRefused(Exception):
    """A write refused; ``code`` is stable, ``message`` names the cause and never a key."""

    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


@dataclass(frozen=True)
class _Reading:
    """What one stored row means under this deployment's wrapping key."""

    key: str | None
    unreadable: bool = False
    under_previous: bool = False

    def __repr__(self) -> str:
        return f"_Reading(unreadable={self.unreadable}, under_previous={self.under_previous})"


# What these routes say when the guard refuses: what is so, since they have no way to confirm the last model goes.
_KEEPS_DEFAULT = {
    "default": "This change would make the current default unavailable. Select a different default in AI models first.",
    "last_model": "This change would leave no model available. Open AI models to manage the last key.",
}


async def _keep_default(db: Any, config: Any, before: Iterable[Any], after: Iterable[Any], catalog: Mapping[str, Any], key_ids: Iterable[str]) -> None:
    """``model_choices.keep_default`` for these routes: never the last model, and its refusal as theirs."""
    from app.gateway.provider_keys import model_choices

    try:
        await model_choices.keep_default(db, config, before, after, catalog)
    except company.Conflict as exc:
        code = str(exc)
        logger.warning("provider keys: a change of company key %s refused (%s)", ", ".join(key_ids) or "none", code)
        raise ProviderKeysRefused(code, _KEEPS_DEFAULT[code], status=409) from None


def _default_reload() -> None:
    from deerflow.config.app_config import reload_app_config

    reload_app_config()


def _check_key(key: str) -> str:
    candidate = key.strip()
    if not candidate or len(candidate) > KEY_MAX_LENGTH or not candidate.isprintable() or any(character.isspace() for character in candidate):
        raise ProviderKeysRefused("key_invalid", f"a provider key is one token of at most {KEY_MAX_LENGTH} printable characters, with no spaces or line breaks", status=422)
    return candidate


class ProviderKeyService:
    def __init__(
        self,
        *,
        renderer: ProfileRenderer,
        repository: Any,
        environ: MutableMapping[str, str],
        reload: Callable[[], None] = _default_reload,
        probe: Callable[[Mapping[str, Any], str], Awaitable[ProbeOutcome]] = probe_model,
        company: Any = None,
    ) -> None:
        self._layered = False
        # The company's key store's sessions. A model provider's key is read
        # from and written to that store (``_in_company``); a search key, and a
        # model key the move left behind, stay in this service's own.
        self._company = company
        self._model_settings = frozenset(provider.variable for provider in renderer.providers if provider.kind == "models")
        # Whether the operator's file leaves model keys to the provider, read off
        # the event loop before the first answer (``_read_policy``).
        self._keeps_keys: bool | None = None
        self._renderer = renderer
        self._repository = repository
        self._environ = environ
        self._reload = reload
        self._probe = probe
        self._providers = {provider.id: provider for provider in renderer.providers}
        # What the process started with, for every catalog variable: what a
        # provider falls back to when no key is stored for it.
        self._seed = {provider.variable: environ.get(provider.variable, "") for provider in renderer.providers}
        self._base_path = Path(environ[CONFIG_PATH_ENV])
        self._effective_path = self._base_path.with_name(EFFECTIVE_CONFIG_NAME)
        # Whether the config path names the effective file this service wrote.
        self._installed = False
        self._cipher: ProviderKeyCipher | None = None
        self._cipher_problem: str | None = None
        try:
            self._cipher = ProviderKeyCipher.from_environ(environ)
        except WrappingKeyInvalid as exc:
            self._cipher_problem = str(exc)
        self._lock = asyncio.Lock()

    @classmethod
    def from_environ(cls, repository: Any, *, environ: MutableMapping[str, str] | None = None, company: Any = None) -> ProviderKeyService | None:
        """The service for this deployment, or None where keys are not managed in the product."""
        environ = os.environ if environ is None else environ
        renderer = ProfileRenderer.from_environ(environ)
        if renderer is None or not environ.get(CONFIG_PATH_ENV, "").strip():
            return None
        return cls(renderer=renderer, repository=repository, environ=environ, company=company)

    # ── reading ────────────────────────────────────────────────────────────

    def refusal(self) -> dict[str, str] | None:
        """Why a write would be refused now, or None when writes are accepted.

        With the company's store, the operator's file refuses them only where
        it leaves the keys to the provider, as the company's own routes do.
        """
        models_file = self._renderer.operator_models_file(self._environ)
        if models_file is not None and (self._company is None or self._keeps_keys is not False):
            return {
                "code": "operator_model_file",
                "message": f"{self._renderer.operator_models_variable} is set: the deployer curates this deployment's models, so provider keys are managed in its environment, not here",
            }
        if self._cipher_problem is not None:
            return {"code": "wrapping_key_invalid", "message": self._cipher_problem}
        if self._cipher is None:
            return {
                "code": "no_wrapping_key",
                "message": f"{WRAPPING_KEY_ENV} is not set: a key set here is stored encrypted under it, and without it none can be stored. The deployer sets it in the deployment's environment",
            }
        return None

    def _read(self, variable: str, ciphertext: str) -> _Reading:
        if self._cipher is None:
            return _Reading(key=None, unreadable=True)
        try:
            unwrapped = self._cipher.unwrap(variable, ciphertext)
        except UnreadableProviderKey:
            return _Reading(key=None, unreadable=True)
        return _Reading(key=unwrapped.key, under_previous=unwrapped.under_previous)

    def _describe(self, provider: CatalogProvider, stored: Mapping[str, Any], applying: bool) -> dict[str, Any]:
        row = stored.get(provider.variable)
        reading = self._read(provider.variable, row.ciphertext) if row is not None else None
        seeded = bool(self._seed.get(provider.variable, "").strip())
        if applying and reading is not None:
            source = "none" if reading.unreadable else "product"
        else:
            source = "environment" if seeded else "none"
        return {
            "provider": provider.id,
            "variable": provider.variable,
            "kind": provider.kind,
            "source": source,
            "product_key": "absent" if reading is None else ("unreadable" if reading.unreadable else "set"),
            "wrapped_with": None if reading is None or reading.unreadable else ("previous" if reading.under_previous else "current"),
            "changed_at": row.changed_at.isoformat() if row is not None else None,
            "changed_by": row.changed_by if row is not None else None,
        }

    def _describe_company(self, provider: CatalogProvider, rows: Iterable[Any], applying: bool) -> dict[str, Any]:
        """A model provider's key as the company's store keeps it, in the shape of ``_describe``."""
        wrapper = company.cipher()
        mine = [row for row in rows if row.setting == provider.variable]
        readable = [opened for opened in (company.read_key(row, wrapper) for row in mine) if opened is not None]
        seeded = bool(self._seed.get(provider.variable, "").strip())
        # An unreadable key makes no entry: the environment's key answers.
        source = "product" if applying and readable else ("environment" if seeded else "none")
        latest = max(mine, key=lambda row: row.sequence) if mine else None
        return {
            "provider": provider.id,
            "variable": provider.variable,
            "kind": provider.kind,
            "source": source,
            "product_key": "absent" if not mine else ("set" if readable else "unreadable"),
            "wrapped_with": None if not readable else ("previous" if any(opened.under_previous for opened in readable) else "current"),
            "changed_at": latest.added_at.replace(tzinfo=latest.added_at.tzinfo or UTC).isoformat() if latest is not None else None,
            "changed_by": latest.added_by if latest is not None else None,
        }

    def _applying(self) -> bool:
        return self._layered or self._renderer.operator_models_file(self._environ) is None

    def _in_company(self, variable: str, stored: Mapping[str, Any]) -> bool:
        """Whether *variable*'s key is kept in the company's store: a model provider's, unless the move left it here."""
        return self._company is not None and variable in self._model_settings and variable not in stored

    async def _read_policy(self) -> None:
        """Whether the operator's file leaves model keys to the provider, read once and off the event loop."""
        if self._company is not None and self._keeps_keys is None and self._renderer.operator_models_file(self._environ) is not None:
            self._keeps_keys = await asyncio.to_thread(_provider_keeps_keys)

    async def status(self) -> dict[str, Any]:
        """Every catalog provider's key source; never a key."""
        await self._read_policy()
        stored = await self._repository.stored()
        applying = self._applying()
        rows = await company.keys(self._company) if self._company is not None else []
        return {
            "available": True,
            "refusal": self.refusal(),
            "wrapping_key": "invalid" if self._cipher_problem else ("set" if self._cipher else "absent"),
            "providers": [self._describe_company(provider, rows, applying) if self._in_company(provider.variable, stored) else self._describe(provider, stored, applying) for provider in self._renderer.providers],
        }

    async def events(self, *, limit: int = 50) -> list[dict]:
        own = await self._repository.events(limit=limit)
        if self._company is None:
            return own
        from sqlalchemy import select

        from deerflow.persistence.company_models import CompanyModelEvent
        from deerflow.persistence.readers import reader_session
        from deerflow.utils.time import coerce_iso

        # One change of a setting whose rows name two providers writes one event
        # per row, in one transaction and at one time: it shows as one line.
        # Read twice over, so the limit still counts changes.
        query = select(CompanyModelEvent).where(CompanyModelEvent.setting.is_not(None), CompanyModelEvent.action.in_(_SHOWN_ACTIONS)).order_by(CompanyModelEvent.sequence.desc()).limit(limit * 2)
        async with reader_session(self._company) as db:
            rows = list(await db.scalars(query))
        models, seen = [], set()
        for row in rows:
            change = (row.setting, row.action, row.actor_id, row.occurred_at)
            if change not in seen:
                seen.add(change)
                models.append({"event_id": f"company-{row.sequence}", "variable": row.setting, "action": row.action, "actor_id": row.actor_id, "actor_email": row.actor, "occurred_at": coerce_iso(row.occurred_at)})
        return sorted([*own, *models], key=lambda event: event["occurred_at"], reverse=True)[:limit]

    # ── testing a key before it is set ─────────────────────────────────────

    async def check(self, provider_id: str, key: str) -> dict[str, Any]:
        """Ask the provider whether it accepts *key*. Nothing is stored, applied or changed.

        For a model provider, one short message is sent with the client a run
        would build from the catalog's first model for it. ``accepted`` means
        the provider started answering, ``rejected`` that it refused the key,
        and ``inconclusive`` that the question could not be settled -- no
        answer in time, or a refusal that is not about the key -- with the
        cause in ``reason``. A search or page-reading provider has no request
        every one of them answers the same way, so its result is
        ``not_testable``: its key is first exercised by the next search.
        """
        await self._read_policy()
        self._refuse_unless_managed(needs_cipher=False)
        provider = self._provider(provider_id)
        key = _check_key(key)
        entry = self._renderer.first_model(provider.variable) if provider.kind == "models" else None
        if entry is None:
            return {"provider": provider.id, "kind": provider.kind, "result": "not_testable", "reason": None, "model": None}
        outcome = await self._probe(with_key(entry, provider.variable, key), key)
        logger.info("provider keys: a key for %s (%s) was tested: %s", provider.id, provider.variable, outcome.result)
        return {"provider": provider.id, "kind": provider.kind, "result": outcome.result, "reason": outcome.reason, "model": entry.get("name")}

    # ── applying ───────────────────────────────────────────────────────────

    def read_settings(self, ciphertexts: Mapping[str, str]) -> dict[str, str | None]:
        """Resolve the startup values for inspection without installing or rewrapping keys."""
        return self._effective(self._read_settings(ciphertexts))

    def _read_settings(self, ciphertexts: Mapping[str, str]) -> dict[str, _Reading]:
        return {name: self._read(name, ciphertext) for name, ciphertext in ciphertexts.items() if name in self._seed}

    def _effective(self, readings: Mapping[str, _Reading]) -> dict[str, str | None]:
        """Each catalog variable's value: the stored key, nothing for an unreadable one, else the seed."""
        values: dict[str, str | None] = {}
        for provider in self._renderer.providers:
            reading = readings.get(provider.variable)
            if reading is None:
                values[provider.variable] = self._seed.get(provider.variable) or None
            else:
                values[provider.variable] = reading.key
        return values

    def _render(self, values: Mapping[str, str | None]) -> str:
        environ = dict(self._environ)
        for variable, value in values.items():
            if value:
                environ[variable] = value
            else:
                environ.pop(variable, None)
        return self._renderer.render(environ)

    def _install(self, values: Mapping[str, str | None], rendered: str) -> None:
        """Put the values in the environment, write the render, point the config at it and reload.

        In the order a config read in between still resolves: a variable the
        new file names is set before the file is in place, and one only the
        old file named is dropped after the reload. A failure before the
        file is in place leaves the environment as it was.
        """
        self._effective_path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self._effective_path.parent, prefix=".config.effective.", delete=False)
        try:
            with handle:
                handle.write(rendered)
            os.chmod(handle.name, 0o640)
            before = {variable: self._environ.get(variable) for variable in values}
            try:
                for variable, value in values.items():
                    if value:
                        self._environ[variable] = value
                os.replace(handle.name, self._effective_path)
            except BaseException:
                self._set_environ(before)
                raise
        finally:
            Path(handle.name).unlink(missing_ok=True)
        self._installed = True
        self._environ[CONFIG_PATH_ENV] = str(self._effective_path)
        self._reload()
        for variable, value in values.items():
            if not value:
                self._environ.pop(variable, None)

    def _set_environ(self, values: Mapping[str, str | None]) -> None:
        for variable, value in values.items():
            if value:
                self._environ[variable] = value
            else:
                self._environ.pop(variable, None)

    def _install_base(self) -> None:
        """Back on the file ``gateway/run.sh`` rendered and the environment the process started with."""
        self._set_environ({variable: seed or None for variable, seed in self._seed.items()})
        self._environ[CONFIG_PATH_ENV] = str(self._base_path)
        self._reload()
        self._discard_effective()

    async def start(self) -> bool:
        """Apply what is stored, before anything is built from the config; True when anything was applied."""
        await self._read_policy()
        async with self._lock:
            self._layered = await asyncio.to_thread(self._renderer.pin_model_inputs, self._environ)
            # Only search keys, and any model key the move left behind.
            stored = await self._repository.stored()
            if not self._applying():
                if stored:
                    logger.warning(
                        "provider keys: %s is set, so the keys stored in the product for %s are not applied",
                        self._renderer.operator_models_variable,
                        ", ".join(sorted(stored)),
                    )
                self._discard_effective()
                return False
            readings = self._read_settings({variable: row.ciphertext for variable, row in stored.items()})
            if not readings:
                self._discard_effective()
                return False
            await self._rewrap(stored, readings)
            values = self._effective(readings)
            try:
                rendered = await asyncio.to_thread(self._render, values)
            except RenderRefused as exc:
                # Never the base file in its place: that is the environment's keys.
                logger.error("provider keys: the configuration does not render with the stored keys, so the Gateway does not start: %s", exc)
                raise
            await asyncio.to_thread(self._install, values, rendered)
            unreadable = sorted(variable for variable, reading in readings.items() if reading.unreadable)
            logger.info("provider keys: set in the product for %s", ", ".join(sorted(variable for variable, reading in readings.items() if not reading.unreadable)) or "none")
            if unreadable:
                if self._cipher is not None:
                    why = f"{WRAPPING_KEY_ENV} does not open them"
                else:
                    why = self._cipher_problem or f"{WRAPPING_KEY_ENV} is not set"
                logger.warning(
                    "provider keys: the keys stored for %s cannot be read (%s), so those providers have no key until the right %s is supplied or a key is set again in the product",
                    ", ".join(unreadable),
                    why,
                    WRAPPING_KEY_ENV,
                )
            return True

    def _discard_effective(self) -> None:
        # A file a previous start left is never read (the config path points
        # at the base file), but a second config.yaml on the disk is a question.
        self._effective_path.unlink(missing_ok=True)
        self._installed = False

    async def _rewrap(self, stored: Mapping[str, Any], readings: Mapping[str, _Reading]) -> None:
        if self._cipher is None:
            return
        for variable, reading in readings.items():
            if reading.under_previous and reading.key is not None:
                if await self._repository.rewrap(variable, expected=stored[variable].ciphertext, ciphertext=self._cipher.wrap(variable, reading.key)):
                    logger.info("provider keys: rewrapped %s under %s; %s can be removed once every stored key is rewrapped", variable, WRAPPING_KEY_ENV, PREVIOUS_WRAPPING_KEY_ENV)

    # ── writing ────────────────────────────────────────────────────────────

    def _provider(self, provider_id: str) -> CatalogProvider:
        provider = self._providers.get(provider_id)
        if provider is None:
            raise ProviderKeysRefused("unknown_provider", "no provider of that name is in this release's catalog", status=404)
        return provider

    def _refuse_unless_managed(self, *, needs_cipher: bool) -> None:
        refusal = self.refusal()
        if refusal is None:
            return
        if not needs_cipher and refusal["code"] in {"no_wrapping_key", "wrapping_key_invalid"}:
            return
        raise ProviderKeysRefused(refusal["code"], refusal["message"])

    async def _apply_change(self, variable: str, reading: _Reading | None, commit: Callable[[], Any]) -> Any:
        """Render with the change (a refusal changes nothing), install it, then commit it.

        Installed before it is committed, so a change the Gateway could not
        apply is never recorded as made -- a key reported removed while it is
        still in use is the failure this ordering rules out. A commit that
        fails puts the Gateway back on what is stored. Once installation
        begins, cancellation waits for the install/commit-or-restore outcome
        before releasing the caller's mutation lock.
        """
        stored = await self._repository.stored()
        readings = {name: self._read(name, row.ciphertext) for name, row in stored.items() if name in self._seed}
        previous = self._effective(readings)
        was_installed = self._installed
        readings = dict(readings)
        if reading is None:
            readings.pop(variable, None)
        else:
            readings[variable] = reading
        values = self._effective(readings)
        try:
            rendered = await asyncio.to_thread(self._render, values)
        except RenderRefused as exc:
            raise ProviderKeysRefused("render_refused", f"the deployment's configuration would not render with this change: {exc}", status=422) from None

        async def install_and_commit() -> Any:
            try:
                await asyncio.to_thread(self._install, values, rendered)
                return await commit()
            except BaseException as exc:
                await self._restore(previous, was_installed)
                # await_drained propagates caller cancellation after settling
                # this task. Record its failure before that consumes it, without
                # exception text that might contain provider credentials.
                logger.error("provider keys: change failed (%s)", type(exc).__name__)
                raise

        # Shield the entire transaction, including commit: shielding only the
        # install could restore the old config after the DB already committed.
        return await await_drained(install_and_commit())

    async def _restore(self, previous: Mapping[str, str | None], was_installed: bool) -> None:
        try:
            if was_installed:
                rendered = await asyncio.to_thread(self._render, previous)
                await asyncio.to_thread(self._install, previous, rendered)
            else:
                await asyncio.to_thread(self._install_base)
        except Exception as exc:
            logger.error("provider keys: could not restore the stored keys (%s); restart the Gateway to apply them", type(exc).__name__)

    async def put(self, provider_id: str, key: str, *, actor_id: str, actor_email: str | None) -> dict[str, Any]:
        await self._read_policy()
        self._refuse_unless_managed(needs_cipher=True)
        provider = self._provider(provider_id)
        key = _check_key(key)
        if self._in_company(provider.variable, await self._repository.stored()):
            return await self._put_company(provider, key, actor_id=actor_id, actor_email=actor_email)
        if self._company is not None and provider.variable in self._model_settings:
            # A model key still in this service's own table: no new value is written there.
            raise ProviderKeysRefused(
                "unknown_provider",
                "this key was not moved to the company's keys (`cn models` gives the reason); it can be removed here, not changed",
                status=409,
            )
        assert self._cipher is not None
        cipher = self._cipher
        async with self._lock:
            action = await self._apply_change(
                provider.variable,
                _Reading(key=key),
                lambda: self._repository.put(provider.variable, cipher.wrap(provider.variable, key), actor_id=actor_id, actor_email=actor_email),
            )
            logger.info("provider keys: %s the key for %s (%s) by %s", action, provider.id, provider.variable, actor_email or actor_id)
            return {"action": action, "provider": self._describe(provider, await self._repository.stored(), True)}

    async def remove(self, provider_id: str, *, actor_id: str, actor_email: str | None) -> dict[str, Any]:
        # Removing needs no wrapping key: it is how an administrator puts an
        # unreadable key's provider back on the environment's key.
        await self._read_policy()
        self._refuse_unless_managed(needs_cipher=False)
        provider = self._provider(provider_id)
        in_company = self._company is not None and provider.variable in self._model_settings
        if in_company:
            # A key the company's store holds for the setting goes; so does one a
            # Gateway on the earlier release saved in this service's own since.
            removed_company = await self._remove_company(provider, actor_id=actor_id, actor_email=actor_email)
            if provider.variable not in await self._repository.stored():
                return removed_company
        # One removal is one line of history: the company's store records it when it held the key.
        recorded = in_company and removed_company["action"] == "removed"
        async with self._lock:
            if provider.variable not in await self._repository.stored():
                return {"action": "none", "provider": self._describe(provider, {}, True)}
            removed = await self._apply_change(
                provider.variable,
                None,
                lambda: self._repository.remove(provider.variable, actor_id=actor_id, actor_email=actor_email, record=not recorded),
            )
            action = "removed" if removed or recorded else "none"
            logger.info("provider keys: %s the key for %s (%s) by %s", action, provider.id, provider.variable, actor_email or actor_id)
            stored = await self._repository.stored()
            described = await self._company_describe(provider) if in_company and self._in_company(provider.variable, stored) else self._describe(provider, stored, True)
            return {"action": action, "provider": described}

    # ── a model provider's key, in the company's store ──────────────────────

    @staticmethod
    async def _to_hold(db, wrapper, catalog) -> tuple[list[Any], int]:
        """What runs are built from after this change, read under its lock; held only once it is committed.

        As ``company.change`` does: the holder is replaced in one step, never
        emptied first, so a run starting meanwhile keeps the keys it had.
        """
        from sqlalchemy import func, select

        from deerflow.persistence.company_models import CompanyModelEvent, CompanyModelKey

        await db.flush()
        rows = await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence))
        return company._held(rows, wrapper, catalog), await db.scalar(select(func.max(CompanyModelEvent.sequence))) or 0

    async def _company_describe(self, provider: CatalogProvider) -> dict[str, Any]:
        return self._describe_company(provider, await company.keys(self._company), self._applying())

    async def _put_company(self, provider: CatalogProvider, key: str, *, actor_id: str, actor_email: str | None) -> dict[str, Any]:
        """The company's key at each model provider the setting's rows name, used first, carrying those rows.

        Where the setting already has a key at a provider, the models it
        brought take the new value; every other model on that row (saved, or
        added through the company keys route) keeps the old one. A value that
        is already a company key at that provider, standing for no setting,
        takes the setting and its models, and is used first as a whole; the
        setting leaving puts back the key's own ``first`` (``company.release``).
        Nothing is written to this service's own store.
        """
        from sqlalchemy import select

        from deerflow.config.app_config import get_app_config
        from deerflow.persistence.company_models import CompanyModelEvent, CompanyModelKey

        wrapper = company.cipher()
        assert wrapper is not None
        variable = provider.variable
        async with self._lock:
            targets = (await asyncio.to_thread(setting_rows, self._renderer, self._environ, [variable], applying=self._applying()))[variable]
            config = await asyncio.to_thread(get_app_config)
            catalog = await asyncio.to_thread(company.catalogue, config)
            places = {}
            if not targets:
                raise ProviderKeysRefused("unknown_provider", "this release's catalog names no model provider for that key", status=409)
            for provider_id in targets:
                try:
                    places[provider_id] = address(catalog[provider_id].address)
                except (KeyError, ProbeError):
                    raise ProviderKeysRefused("unknown_provider", "this release's catalog names no model provider for that key", status=409) from None
            now = datetime.now(UTC)
            actor = actor_email or actor_id
            replaced = False
            async with self._company.begin() as db:
                await company._lock(db)
                rows = list(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)))
                held_before = company._held(rows, wrapper, catalog, warn=False)
                touched = [row.id for row in rows if row.setting == variable]
                before = {row.id: company._value(row, wrapper) for row in rows}

                async def left(row) -> None:
                    """Record what the setting leaving *row* did to it: emptied, it goes."""
                    if row.models:
                        row.version += 1
                        db.add(CompanyModelEvent(key_id=row.id, action="selection", actor_id=actor_id, actor=actor, occurred_at=now))
                    else:
                        await db.delete(row)
                        db.add(CompanyModelEvent(key_id=row.id, action="removed", actor_id=actor_id, actor=actor, occurred_at=now))

                for provider_id, models in targets.items():
                    current = next((row for row in rows if row.setting == variable and row.provider == provider_id), None)
                    action = "added" if current is None else "replaced"
                    replaced = replaced or current is not None
                    fresh = False
                    if current is not None and _opens_to(current, wrapper, key):
                        row = current
                    else:
                        row = next((other for other in rows if other is not current and other.provider == provider_id and _opens_to(other, wrapper, key)), None)
                        if row is not None and row.setting is not None:
                            # A key stands for one setting, and another one holds this value.
                            raise ProviderKeysRefused("duplicate", "another setting already uses this key for that model provider", status=409)
                        if row is not None and current is not None:
                            # The setting leaves its row for the one with this value, taking
                            # the models it brought; every other model keeps the old value.
                            models = [*models, *company.release(current)]
                            await left(current)
                        elif current is not None:
                            row = company.detach(db, current)
                            if row is not current:
                                await left(current)
                            fresh = True
                        elif row is None:
                            row = CompanyModelKey(id=str(uuid.uuid4()), provider=provider_id, address=places[provider_id], models=[], version=0)
                            fresh = True
                    # Detaching a setting from saved models also creates a second credential.
                    if fresh and row is not current and not ProviderCatalog.offered(catalog[provider_id], config.product_pack.model_verification):
                        raise ProviderKeysRefused("unknown_provider", "this release's catalog names no model provider for that key", status=409)
                    company.join(row, models, variable)
                    row.ciphertext = wrapper.wrap(company.binding(row), key)
                    row.last_four = key[-4:] if len(key) >= 20 else None
                    row.unreadable = False
                    # The setting is used first: on a row it joined, the row's models with
                    # it, until the setting leaves and ``release`` puts back the row's own.
                    row.first = True
                    if fresh:
                        row.reached = row.reached_at = None
                        # A row that already held this value keeps who added it, and when.
                        row.added_at, row.added_by_id, row.added_by = now, actor_id, actor
                    row.version += 1
                    db.add(row)
                    db.add(CompanyModelEvent(key_id=row.id, action=action, actor_id=actor_id, actor=actor, occurred_at=now, setting=variable))
                held, version = await self._to_hold(db, wrapper, catalog)
                await _keep_default(db, config, held_before, held, catalog, touched)
                ended, states, notes = await key_states.end_for_company_keys(db, before, held, catalog, config)
            # The states first, as in ``company.change``.
            key_states.settle_company_change(ended, states, notes)
            company_keys.hold(held, catalog, version=version)
            await company.warm()
        action = "replaced" if replaced else "added"
        logger.info("provider keys: %s the company's key for %s (%s) by %s", action, provider.id, variable, actor)
        return {"action": action, "provider": await self._company_describe(provider)}

    async def _remove_company(self, provider: CatalogProvider, *, actor_id: str, actor_email: str | None) -> dict[str, Any]:
        from sqlalchemy import select

        from deerflow.config.app_config import get_app_config
        from deerflow.persistence.company_models import CompanyModelEvent, CompanyModelKey

        actor = actor_email or actor_id
        # Removing needs no secret; without one nothing is held to replace.
        wrapper = company.cipher()
        async with self._lock:
            config = await asyncio.to_thread(get_app_config)
            catalog = await asyncio.to_thread(company.catalogue, config)
            async with self._company.begin() as db:
                await company._lock(db)
                held_before = company._held(await db.scalars(select(CompanyModelKey).order_by(CompanyModelKey.sequence)), wrapper, catalog, warn=False)
                rows = list(await db.scalars(select(CompanyModelKey).where(CompanyModelKey.setting == provider.variable)))
                before = {row.id: company._value(row, wrapper) for row in rows}
                now = datetime.now(UTC)
                for row in rows:
                    # Only the models the setting brought go: every other model keeps
                    # this value, on a row no setting stands for.
                    company.release(row)
                    if row.models:
                        row.version += 1
                    else:
                        await db.delete(row)
                    db.add(CompanyModelEvent(key_id=row.id, action="removed", actor_id=actor_id, actor=actor, occurred_at=now, setting=provider.variable))
                held, version = await self._to_hold(db, wrapper, catalog)
                await _keep_default(db, config, held_before, held, catalog, [row.id for row in rows])
                ended, states, notes = await key_states.end_for_company_keys(db, before, held, catalog, config)
            key_states.settle_company_change(ended, states, notes)
            if rows and wrapper is not None:
                company_keys.hold(held, catalog, version=version)
            if (rows and wrapper is not None) or states is not None:
                # States that ended change the next merge too, with or without a secret to hold keys with.
                await company.warm()
        action = "removed" if rows else "none"
        logger.info("provider keys: %s the company's key for %s (%s) by %s", action, provider.id, provider.variable, actor)
        return {"action": action, "provider": await self._company_describe(provider)}

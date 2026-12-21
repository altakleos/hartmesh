"""Resolve and build the model-fallback chain declared on a model profile.

A profile's ``fallbacks`` list is an ordered availability policy: when the
primary provider stays unavailable past the retry budget (or its circuit
breaker opens), the run may continue on the next entry. This module owns the
assembly-time half — which names are usable for this caller, and a model
instance for each — so the runtime error path only has to swap a request.

The chain is deliberately flat and one-level: entries are tried in declared
order, an entry is never expanded into *its* fallbacks, and a name resolves to
at most one model. That keeps the policy operator-legible and bounds worst-case
failover latency by the list length.

Fallbacks are a provider-level availability measure, not a quality ranking:

* The fallback inherits the run's resolved thinking and reasoning-effort
  request (its own contract normalizes what it cannot honor).
* The primary profile's per-agent sampling overrides are **not** applied to
  another model: they were authored for the primary model and may be invalid
  on another provider. An entry of the same model through another key (whose
  ``row_of`` is the primary's) is that model, so it gets them.
* Authorization is re-checked per name with the same ``model:use`` contract the
  primary passed. An unauthorized entry is skipped, never used as a bypass.

Each entry also carries what the runtime needs to honour its own limits, and a
sanitized identity for the assembly release policy (provider, model and a hash
of the profile's provider settings, never a credential value).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from deerflow.authz.principal import build_principal_from_context
from deerflow.authz.provider import AuthzDecision, AuthzRequest
from deerflow.authz.runtime import resolve_authorization_provider
from deerflow.config.app_config import AppConfig
from deerflow.models.factory import _MODEL_METADATA_FIELDS, create_chat_model

logger = logging.getLogger(__name__)

# Credential-shaped profile fields, as suffixes. Deliberately not the sandbox
# ``*TOKEN*`` glob: it also matches ``max_tokens`` and ``max_completion_tokens``,
# which are behaviour-affecting settings and belong in the policy hash.
_CREDENTIAL_FIELD_SUFFIXES = ("_authorization", "_apikey", "_key", "_secret", "_password", "_token", "_credential", "_credentials")
_CREDENTIAL_FIELD_NAMES = frozenset({"key", "token", "authorization", "apikey", "secret", "password", "credential", "credentials", "dsn"})


@dataclass(frozen=True)
class ModelFallback:
    """One usable fallback entry: its configured name and a built model.

    ``context_window``, ``output_cap`` and ``supports_vision`` are copied from
    the entry's profile so a switch can apply the fallback's own limits and
    content capabilities instead of inheriting the primary's. ``policy`` is the
    JSON-safe identity exported through the middleware's release policy.
    """

    name: str
    model: Any
    context_window: int | None = None
    output_cap: int | None = None
    supports_vision: bool | None = None
    # Excluded from hashing: a dict is unhashable, and entries are never set
    # members. Comparison still includes it so two entries stay distinguishable.
    policy: Mapping[str, Any] = field(default_factory=dict, hash=False)


class ModelFallbacks(tuple):
    """The usable fallback chain, and what identifies it in a run's release identity.

    ``identity`` is None when no held state applies to the configuration: the
    chain identifies itself. While one does, it is the chain the same caller
    gets with no state (``AppConfig.without_states``), as entries with no built
    model, and the fingerprint is the same before, during and after a state.
    """

    identity: tuple[ModelFallback, ...] | None

    def __new__(cls, fallbacks: Sequence[ModelFallback] = (), identity: Sequence[ModelFallback] | None = None) -> ModelFallbacks:
        made = super().__new__(cls, fallbacks)
        made.identity = tuple(identity) if identity is not None else None
        return made


def row_identity_config(app_config: Any, name: str | None, model_config: Any) -> Any:
    """The profile a run's descriptor records for the model it asked: the entry with no state applied.

    While a state applies, a row's name can go to another of its keys; what
    identifies the run is the entry the row has with no state.
    """
    if not isinstance(app_config, AppConfig) or not isinstance(name, str):
        return model_config
    stateless = app_config.without_states()
    if stateless is app_config:
        return model_config
    return stateless.get_model_config(name) or model_config


def client_retries_for(stand_ins: Sequence[Any]) -> dict[str, Any]:
    """The ``create_chat_model`` arguments for the asked model, given its line *stand_ins*.

    A non-empty line: ``client_retries=False``, so DeerFlow's handler retries
    and sees every failure in time to move on. An empty line: nothing, and the
    client retries as configured.
    """
    return {"client_retries": False} if stand_ins else {}


def _authorized_fallback_names(
    names: Sequence[str],
    *,
    app_config: AppConfig,
    context: Mapping[str, Any] | None,
    authorization_provider: Any,
) -> list[str]:
    """Filter ``names`` through the caller's action-scoped ``model:use`` policy.

    Mirrors the primary model's ``_authorize_model_name`` decision so a fallback
    can never reach a model the caller could not have selected directly. A
    provider error skips the entry (fail closed for that entry) instead of
    falling back to an unverified model.
    """
    authz_config = app_config.authorization
    if authz_config.enabled is not True:
        return list(names)

    provider = authorization_provider
    if provider is None:
        provider = resolve_authorization_provider(authz_config)
    if provider is None:
        logger.warning("Model fallbacks disabled: authorization is enabled but no provider could be resolved.")
        return []

    principal = build_principal_from_context(context or {}, default_role=authz_config.default_role)
    allowed: list[str] = []
    for name in names:
        # Another key of a model is that model: the policy names models people
        # know, never a key's own entry.
        target = app_config.row_of(name) or name
        try:
            decision = provider.authorize(AuthzRequest(principal=principal, resource="model", action="use", target=target))
            if not isinstance(decision, AuthzDecision):
                raise TypeError("AuthorizationProvider.authorize must return AuthzDecision")
            if decision.allow:
                allowed.append(name)
            else:
                logger.warning("Fallback model '%s' is not authorized for the current role; skipping.", target)
        except Exception:
            logger.warning(
                "Authorization provider failed while checking fallback model '%s'; skipping.",
                target,
            )
    return allowed


def _is_credential_field_name(name: str) -> bool:
    lowered = name.strip().casefold().replace("-", "_")
    if lowered in _CREDENTIAL_FIELD_NAMES:
        return True
    return lowered.endswith(_CREDENTIAL_FIELD_SUFFIXES)


def _without_credentials(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _without_credentials(item) for key, item in value.items() if not _is_credential_field_name(str(key))}
    if isinstance(value, list):
        return [_without_credentials(item) for item in value]
    return value


def _fallback_policy(config: Any) -> Mapping[str, Any]:
    """Return the fallback's release-policy identity, without credential values.

    Provider and model are readable; every other provider setting is reduced to
    one canonical hash, so changing a backup's endpoint, sampling or timeout
    changes the assembly fingerprint that an observer compares, while a
    credential rotation does not.
    """
    provider = getattr(config, "use", None)
    model = getattr(config, "model", None)
    try:
        dumped = config.model_dump(mode="json")
    except Exception:
        logger.debug("Could not dump fallback model config for the release policy")
        dumped = None
    settings_hash: str | None = None
    if isinstance(dumped, Mapping):
        settings = _without_credentials({key: value for key, value in dumped.items() if key not in _MODEL_METADATA_FIELDS})
        try:
            from deerflow_extension_api import canonical_hash

            settings_hash = canonical_hash(settings)
        except Exception:
            logger.debug("Could not hash fallback model settings for the release policy")
    return {"provider": provider, "model": model, "settings_hash": settings_hash}


def resolve_model_fallbacks(
    model_name: str,
    *,
    app_config: AppConfig,
    context: Mapping[str, Any] | None = None,
    authorization_provider: Any = None,
    thinking_enabled: bool = False,
    reasoning_effort: str | None = None,
    model_overrides: Mapping[str, Any] | None = None,
) -> ModelFallbacks:
    """Return the usable fallback chain for ``model_name``, in declared order.

    Unknown names, the model itself and duplicates are skipped with a warning
    (the config validator already rejects the latter two, but a reloaded or
    hand-built config can still reach here). A model that cannot be constructed
    for this run — for example a reasoning request its contract rejects — is
    skipped rather than failing the whole run at assembly.

    ``model_overrides`` are the caller's settings for the primary (a custom
    agent's ``temperature`` and ``max_tokens``). They go to each entry that is
    the same model through another key, never to another model.

    While a held state applies, the chain with no state is resolved the same
    way for ``ModelFallbacks.identity``.
    """
    settings = {
        "context": context,
        "authorization_provider": authorization_provider,
        "thinking_enabled": thinking_enabled,
        "reasoning_effort": reasoning_effort,
        "model_overrides": model_overrides,
    }
    fallbacks = _resolve(model_name, app_config=app_config, announce=True, **settings)
    stateless = app_config.without_states() if isinstance(app_config, AppConfig) else app_config
    if stateless is app_config:
        return ModelFallbacks(fallbacks)
    before = _resolve(model_name, app_config=stateless, announce=False, **settings)
    return ModelFallbacks(fallbacks, identity=[replace(fallback, model=None) for fallback in before])


def _resolve(
    model_name: str,
    *,
    app_config: AppConfig,
    context: Mapping[str, Any] | None,
    authorization_provider: Any,
    thinking_enabled: bool,
    reasoning_effort: str | None,
    model_overrides: Mapping[str, Any] | None,
    announce: bool,
) -> tuple[ModelFallback, ...]:
    primary = app_config.get_model_config(model_name)
    if primary is None or not getattr(primary, "fallbacks", None):
        return ()

    candidates: list[str] = []
    seen = {model_name}
    for raw_name in primary.fallbacks:
        name = raw_name.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if app_config.get_model_config(name) is None:
            logger.warning("Model '%s' lists unknown fallback '%s'; skipping it.", model_name, name)
            continue
        candidates.append(name)
    if not candidates:
        return ()

    candidates = _authorized_fallback_names(
        candidates,
        app_config=app_config,
        context=context,
        authorization_provider=authorization_provider,
    )

    fallbacks: list[ModelFallback] = []
    for name in candidates:
        config = app_config.get_model_config(name)
        if config is None:
            continue
        # An entry of the primary's own row is the primary's model, so the caller's settings hold for it.
        overrides = dict(model_overrides) if model_overrides and app_config.row_of(name) == app_config.row_of(model_name) else None
        try:
            # Each place is built with its client's own retries off: DeerFlow's handler decides.
            model = create_chat_model(
                name=name,
                thinking_enabled=thinking_enabled,
                reasoning_effort=reasoning_effort,
                app_config=app_config,
                attach_tracing=False,
                stand_in_for=model_name,
                client_retries=False,
                **({"model_overrides": overrides} if overrides else {}),
            )
        except Exception:
            logger.warning(
                "Could not build fallback model '%s' for primary '%s'; skipping it.",
                name,
                model_name,
            )
            continue
        window = getattr(config, "context_window", None)
        output_cap = (overrides or {}).get("max_tokens") or getattr(config, "max_tokens", None)
        vision = getattr(config, "supports_vision", None)
        fallbacks.append(
            ModelFallback(
                name=name,
                model=model,
                context_window=window if isinstance(window, int) and window > 0 else None,
                output_cap=output_cap if isinstance(output_cap, int) and output_cap > 0 else None,
                supports_vision=vision if isinstance(vision, bool) else None,
                policy=_fallback_policy(config),
            )
        )

    if fallbacks and announce:
        logger.info(
            "Model '%s' has fallback chain: %s",
            model_name,
            ", ".join(fallback.name for fallback in fallbacks),
        )
    return tuple(fallbacks)

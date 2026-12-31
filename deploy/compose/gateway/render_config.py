#!/usr/bin/env python3
"""Render the tenant's effective config.yaml for the HartMesh compose profile.

Run by gateway/run.sh at every Gateway start with the backend's own Python
(PyYAML is a harness dependency). Inputs:

* ``--template``: deploy/compose/config.yaml, the static part of the config.
* ``--catalog``: deploy/compose/providers, one YAML fragment per provider key
  (``env: NAME`` plus ``models:`` and/or ``tools:``).
* the process environment: the tenant ``.env`` plus the Gateway's own
  variables; only variable *names* are inspected, never logged.

A fragment is included only when its ``env`` variable is present and
non-empty. Fragments write ``api_key: $NAME`` (the reference, never the value)
so the Gateway still expands the secret itself and nothing secret lands on
disk. Fragment ``models`` are appended in catalog file order; fragment
``tools`` replace the template entry with the same name, the first fragment
in file order winning, so keyless defaults survive when no key is present.

``sandbox.network`` is selected by ``SANDBOX_EGRESS``: ``allowlist`` (or
absent) keeps the template block, ``open`` reduces it to ``mode: open``, any
other value refuses to render. ``sandbox.ready_timeout`` is the template's
value unless the optional ``SANDBOX_READY_TIMEOUT`` names a whole number of
seconds from 60 to 600; anything else refuses to render, so no value can
disable the cold-start deadline. ``sandbox.capacity_wait_timeout`` works the
same way through ``SANDBOX_CAPACITY_WAIT_TIMEOUT`` (0 to 60): it is how long
an acquisition waits for one of the two slots before the hard budget refuses
it, and no value makes that wait unbounded. The rendered document is checked so that no
``$NAME`` reference remains for a variable that is absent or empty.

The sign-in mode is selected by the tenant ``.env`` and nothing is assumed:
the three sign-on keys (``HARTMESH_SIGN_ON_ISSUER``, ``_CLIENT_ID``,
``_CLIENT_SECRET``) render the identity provider as the one way in --
``auth.local.enabled: false``, registration off, one provider named ``sso``
whose callback is ``https://<HARTMESH_PUBLIC_HOST>/api/v1/auth/callback/sso``
-- while ``HARTMESH_LOCAL_PASSWORDS=allowed`` renders local passwords, with
``HARTMESH_LOCAL_REGISTRATION`` (``open`` or ``closed``, required in that
mode and refused in the other) saying whether a visitor may create their own
account. Neither mode, both, a half-set sign-on group, or local passwords
without a registration choice refuses to render and names every key involved
(README: "Sign-in"). The renderer owns ``auth.local.enabled`` and
``auth.local.allow_registration`` in both modes; the template names neither.
The client secret reaches the Gateway as the reference
``$HARTMESH_SIGN_ON_CLIENT_SECRET`` and is never written to disk. The optional
``HARTMESH_SIGN_ON_ACCESS_CLAIM`` / ``_ACCESS_VALUES`` pair makes admission
follow one claim of the token, and ``HARTMESH_SIGN_ON_ROLES`` makes the role
follow it too (README: "Membership follows the claim").

A versioned model list in ``HARTMESH_MODELS_FILE`` overlays the shared
catalogue. The earlier, unversioned file still replaces the entire list.
With neither list, fragment selection follows the installed settings.

The rendered ``tenant_bundle.path`` names the directory the operator writes
the company's brand, provider support and new-chat rows into. The render reads
it through the Gateway's own loader and reports one summary line -- whether a
company name and a logo are set, how many rows its starter list has -- plus
one ``warning:`` line per problem the loader names. A problem
never refuses the render: a brand typo is not a reason to deny the tenant a
Gateway, and the summary is how an operator sees it first.

Everything is validated before anything is written: the documented shape, the
Gateway's own ``ModelConfig`` on every rendered entry (its schema, not a second
copy of it, so what renders is what loads), an installed ``BaseChatModel``
class for operator entries, unique names, and credential fields that are
whole-string ``$NAME`` references the environment actually carries. Because the
output is replaced atomically, a refusal leaves the last valid rendered file in
place. ``--check`` runs the same render and writes nothing, which is how an
operator validates an edit while the Gateway still serves the previous one.

Diagnostics name the source, the entry's position, the field and the rule --
never a value, a source line or an environment content. An operator's paste or
a stray bracket can put a credential in any field, and a refusal is journalled.
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import re
import sys
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any, Literal

import yaml

EGRESS_ENV = "SANDBOX_EGRESS"
HOST_RESOLVER_VIEW = Path("/run/hartmesh-host-resolv.conf")
HOST_RESOLVER_DEFAULT = "/run/systemd/resolve/resolv.conf"
EGRESS_MODES = ("allowlist", "open")
READY_TIMEOUT_ENV = "SANDBOX_READY_TIMEOUT"
# Whole seconds, inclusive. The floor is the harness default (a smaller budget
# has never been useful); the ceiling keeps one cold start inside a single
# nginx proxy_read_timeout window (600 s) so a waiting turn is not cut off by
# the front door before the sandbox answers.
READY_TIMEOUT_RANGE = (60, 600)
CAPACITY_WAIT_ENV = "SANDBOX_CAPACITY_WAIT_TIMEOUT"
SYNTH_RUNS_ENV = "SANDBOX_MAX_RUNS_PER_SYNTH_SANDBOX"
# Whole seconds, inclusive. Zero is a legitimate setting -- refuse at once
# rather than wait -- and the ceiling is a minute because the wait ends in a
# refusal either way: past that a tenant is watching a spinner instead of
# being told the deployment is busy.
CAPACITY_WAIT_RANGE = (0, 60)
# How far the Gateway's clock may disagree with the provider's on an ID
# token's timestamps. A tenant VM between NTP polls is routinely a second or
# two out, and with no tolerance that refuses every sign-in by everyone. The
# upper bound is where a clock tolerance would start accepting tokens that
# have genuinely expired.
SIGN_ON_CLOCK_SKEW_RANGE = (0, 300)
SIGN_ON_DEFAULT_CLOCK_SKEW = 60
_WHOLE_SECONDS = re.compile(r"\A[0-9]+\Z")
USERS_ENV = "HARTMESH_USERS"
USER_STORAGE_ENV = "HARTMESH_USER_STORAGE_GIB"
SYNTHS_ENV = "HARTMESH_SYNTHS"
SYNTHS_PER_USER_ENV = "HARTMESH_SYNTHS_PER_USER"
SYNTH_STORAGE_ENV = "HARTMESH_SYNTH_STORAGE_GIB"
COMPANY_STORAGE_ENV = "HARTMESH_COMPANY_STORAGE_GIB"
# The four keys the synth keys replaced. They are never validated, translated or
# read: a key still in the tenant .env sets nothing and is named in a warning.
REMOVED_AGENT_ENVS = ("HARTMESH_AI_ASSISTANTS_PER_USER", "HARTMESH_AI_EMPLOYEES", "HARTMESH_AI_ASSISTANT_STORAGE_GIB", "HARTMESH_AI_EMPLOYEE_STORAGE_GIB")
USERS_RANGE = (1, 100)
SYNTHS_RANGE = (0, 100)
SYNTHS_PER_USER_RANGE = (0, 100)
CAPACITY_RANGE = (1, 1024)
DEFAULT_SYNTHS = 10
DEFAULT_SYNTHS_PER_USER = 5
# This renderer stays independent of backend imports. Offline tests check the
# mirrors, including the defaults when an environment key is absent.
ABSENT_MEANS_DEFAULT = True  # mirrors app.gateway.storage_init
AGENT_COUNTS_ACTIVE = True
TELEGRAM_ABSENT_MEANS_ON = True
TELEGRAM_ENV = "HARTMESH_TELEGRAM"
AGENT_CONNECTIONS_ENV = "HARTMESH_AGENT_CONNECTIONS"
TELEGRAM_VOICE_ENV = "HARTMESH_TELEGRAM_VOICE"
TELEGRAM_MAX_BOTS_ENV = "HARTMESH_TELEGRAM_MAX_BOTS"
TELEGRAM_MAX_BOTS_PER_PERSON_ENV = "HARTMESH_TELEGRAM_MAX_BOTS_PER_PERSON"
MODELS_ENV = "HARTMESH_MODELS_FILE"
# ── Sign-in mode ────────────────────────────────────────────────────────────
SIGN_ON_ISSUER_ENV = "HARTMESH_SIGN_ON_ISSUER"
SIGN_ON_CLIENT_ID_ENV = "HARTMESH_SIGN_ON_CLIENT_ID"
SIGN_ON_CLIENT_SECRET_ENV = "HARTMESH_SIGN_ON_CLIENT_SECRET"
SIGN_ON_KEYS = (SIGN_ON_ISSUER_ENV, SIGN_ON_CLIENT_ID_ENV, SIGN_ON_CLIENT_SECRET_ENV)
LOCAL_PASSWORDS_ENV = "HARTMESH_LOCAL_PASSWORDS"
LOCAL_PASSWORDS_VALUE = "allowed"
LOCAL_REGISTRATION_ENV = "HARTMESH_LOCAL_REGISTRATION"
LOCAL_REGISTRATION_VALUES = ("open", "closed")
SIGN_ON_ADMINS_ENV = "HARTMESH_SIGN_ON_ADMINS"
SIGN_ON_SCOPES_ENV = "HARTMESH_SIGN_ON_SCOPES"
SIGN_ON_CLIENT_AUTH_ENV = "HARTMESH_SIGN_ON_CLIENT_AUTH"
SIGN_ON_NAME_ENV = "HARTMESH_SIGN_ON_NAME"
SIGN_ON_ACCESS_CLAIM_ENV = "HARTMESH_SIGN_ON_ACCESS_CLAIM"
SIGN_ON_ACCESS_VALUES_ENV = "HARTMESH_SIGN_ON_ACCESS_VALUES"
SIGN_ON_ROLES_ENV = "HARTMESH_SIGN_ON_ROLES"
SIGN_ON_CLOCK_SKEW_ENV = "HARTMESH_SIGN_ON_CLOCK_SKEW"
SIGN_ON_OPTIONAL_KEYS = (SIGN_ON_ADMINS_ENV, SIGN_ON_SCOPES_ENV, SIGN_ON_CLIENT_AUTH_ENV, SIGN_ON_NAME_ENV, SIGN_ON_ACCESS_CLAIM_ENV, SIGN_ON_ACCESS_VALUES_ENV, SIGN_ON_ROLES_ENV)
SIGN_ON_ROLE_NAMES = ("admin", "user")
PUBLIC_HOST_ENV = "HARTMESH_PUBLIC_HOST"
PRODUCT_NAME_ENV = "HARTMESH_PRODUCT_NAME"
TECHNICAL_SCREENS_ENV = "HARTMESH_TECHNICAL_SCREENS"
TOKEN_EXPIRY_DAYS_ENV = "AUTH_TOKEN_EXPIRY_DAYS"
TOKEN_EXPIRY_DAYS_RANGE = (1, 30)
SIGN_IN_MODES = ("sign_on_only", "local")
# The provider's name is fixed so the callback a deployer registers is
# computable from the public host alone, before the VM exists.
SIGN_ON_PROVIDER_ID = "sso"
SIGN_ON_DEFAULT_NAME = "Single sign-on"
SIGN_ON_DEFAULT_SCOPES = ("openid", "email", "profile")
SIGN_ON_CLIENT_AUTH_METHODS = ("client_secret_post", "client_secret_basic")
_HOSTNAME = re.compile(r"\A[A-Za-z0-9.-]+\Z")
_SCOPE = re.compile(r"\A[A-Za-z0-9_.:/-]+\Z")
_EMAIL = re.compile(r"\A[^\s@]+@[^\s@]+\.[^\s@]+\Z")
OPERATOR_DIRECTORY = "<HARTMESH_DATA_DIR>/operator"
# A field is credential-bearing when its name's last `_`/`-` segment is one of
# these. Suffix matching on segments, not substrings, is what keeps `max_tokens`
# and `budget_tokens` out of it while catching `api_key`, `gemini_api_key`,
# `azure_ad_token` and a bare `Authorization` header.
CREDENTIAL_SEGMENTS = frozenset({"key", "apikey", "token", "secret", "password", "credential", "credentials", "authorization"})
_VARIABLE = re.compile(r"\A\$([A-Za-z_][A-Za-z0-9_]*)\Z")


class RenderError(ValueError):
    """A refusal to render; the message names the cause, never a value."""


@dataclass(frozen=True)
class Fragment:
    """One provider catalog fragment."""

    source: str
    env: str
    models: tuple[Mapping[str, Any], ...]
    tools: tuple[Mapping[str, Any], ...]


def _mapping(value: object, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise RenderError(f"{what} must be a mapping")
    return value


def _entries(value: object, what: str) -> tuple[Mapping[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(item, Mapping) or not isinstance(item.get("name"), str) for item in value):
        raise RenderError(f"{what} must be a list of named entries")
    return tuple(value)


def load_fragment(path: Path, *, root: Path) -> Fragment:
    """Parse one catalog fragment, refusing anything but the documented shape."""

    source = path.relative_to(root).as_posix()
    document = _mapping(yaml.safe_load(path.read_text(encoding="utf-8")), f"catalog fragment {source}")
    unknown = set(document) - {"env", "models", "tools"}
    if unknown:
        raise RenderError(f"catalog fragment {source} has unknown keys: {sorted(unknown)}")
    env = document.get("env")
    if not isinstance(env, str) or _VARIABLE.fullmatch(f"${env}") is None:
        raise RenderError(f"catalog fragment {source} needs an environment variable name in `env`")
    models = _entries(document.get("models"), f"catalog fragment {source} models")
    tools = _entries(document.get("tools"), f"catalog fragment {source} tools")
    if not models and not tools:
        raise RenderError(f"catalog fragment {source} declares neither models nor tools")
    return Fragment(source=source, env=env, models=models, tools=tools)


def load_catalog(root: Path) -> tuple[Fragment, ...]:
    """Load every ``*.yaml`` fragment under ``root`` in sorted path order."""

    paths = sorted(path for path in root.rglob("*.yaml") if path.is_file())
    return tuple(load_fragment(path, root=root) for path in paths)


def _client_problem(use: str) -> str | None:
    """Return why ``use`` cannot name a client class, or None if it can.

    The resolver's own exceptions quote the path they were handed, and that
    path is a field an operator typed -- a paste can put a credential in it as
    easily as in ``api_key``. So the cause is classified here, from the shape
    of the failure rather than from its message, and the message is discarded.
    """

    module_path, separator, attribute = use.rpartition(":")
    if not separator or not module_path.strip() or not attribute.strip():
        return "must name a class as `module.path:ClassName`"
    try:
        import_module(module_path)
    except ModuleNotFoundError:
        return "names a module this release does not install"
    except Exception:  # noqa: BLE001 - an import can raise anything, and none of it may be printed
        return "names a module that failed to import"
    try:
        _resolve_chat_model_class(use)
    except Exception:  # noqa: BLE001 - same reason: the message quotes the path
        module = sys.modules.get(module_path)
        if module is not None and not hasattr(module, attribute):
            return "names a module that defines no such attribute"
        return "does not name a chat model client (it must be a BaseChatModel subclass)"
    return None


def _resolve_chat_model_class(use: str) -> None:
    """Refuse a client class this release cannot construct.

    Deliberately not applied to the bundled catalog: those fragments ship with
    the release, and importing every one of them at start would turn a provider
    package the image happens not to carry into a new start requirement for
    tenants who never selected that model. The operator file is where a typo or
    a class from a package this release does not install can appear, and where
    the alternative to refusing is a model that only fails on first use.

    Imported lazily, so a tenant without an operator file pays nothing.
    """

    from langchain.chat_models import BaseChatModel

    from deerflow.reflection.resolvers import resolve_class

    resolve_class(use, BaseChatModel)


def _is_credential_field(name: str) -> bool:
    return name.replace("-", "_").rsplit("_", 1)[-1].lower() in CREDENTIAL_SEGMENTS


def _is_role_responsibility_key(path: tuple[object, ...]) -> bool:
    """Recognize the public Work-policy identifier at its exact schema path."""
    return len(path) == 7 and path[:2] == ("ui", "roles") and isinstance(path[2], int) and path[3:5] == ("work_policy", "responsibilities") and isinstance(path[5], int) and path[6] == "key"


def _positions(places: list[tuple[str, int]]) -> str:
    """Name colliding entries by file and position, one file at a time."""

    by_source: dict[str, list[int]] = {}
    for source, index in places:
        by_source.setdefault(source, []).append(index)
    return "; ".join(f"{source} {', '.join(f'models[{index}]' for index in indexes)}" for source, indexes in by_source.items())


def _safe_location(path: tuple[object, ...]) -> str:
    """The structural head of a path, with operator-typed keys left out.

    A path is kept as components rather than as text, because text cannot tell
    a generated index from a bracket someone typed, nor a schema field from a
    key someone pasted. Only two kinds of component are safe to print: a list
    index, which this renderer generated, and the document's own top-level key,
    which comes from the template. Everything from the first operator-typed key
    onwards is dropped -- including any index below it, which means nothing
    without the key above it.

    ``("models", 0, "api_key")`` and ``("models", 0, "x_options", 0, "token")``
    both locate ``models[0]``, and the operator looks inside that entry.
    """

    rendered: list[str] = []
    for component in path:
        if isinstance(component, int):
            rendered.append(f"[{component}]")
        elif not rendered:
            # The top level of the rendered document is the template's, and the
            # operator file cannot add a key to it (`load_operator_models`).
            rendered.append(str(component))
        else:
            break
    return "".join(rendered) or "the document root"


def _credential_problems(value: object, path: tuple[object, ...], problems: list[str], locate: Callable[[tuple[object, ...]], str] = _safe_location) -> None:
    """Collect the paths of credential fields that are not ``$NAME`` references.

    Only paths are collected. The contract this profile documents is that a
    secret exists in the tenant environment and nowhere else -- not in an
    operator file, not in the generated config.yaml, not in a refusal and not
    in the journal -- so a value that breaks the rule must not travel in the
    diagnostic that reports it either. A credential field is never descended
    into, for the same reason. *locate* prints a path; the default prints the
    template's top-level key, so a caller walking one operator row passes a
    locator that knows that row's own vocabulary instead.
    """

    if isinstance(value, Mapping):
        for key, item in value.items():
            child = (*path, key)
            if _is_credential_field(str(key)) and not _is_role_responsibility_key(child):
                # An absent credential is the documented way to configure a
                # client that needs none; null is the same statement in YAML.
                if item is not None and not (isinstance(item, str) and _VARIABLE.fullmatch(item)):
                    problems.append(locate(child))
                continue
            _credential_problems(item, child, problems, locate)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _credential_problems(item, (*path, index), problems, locate)


def _schema_location(loc: tuple[object, ...], declared: frozenset[str]) -> str:
    """A pydantic ``loc`` with only the schema's own vocabulary printed.

    ``loc`` is not a trusted source of text: an ``invalid_key`` error carries
    the rejected key itself, and that key is operator-typed content. A field the
    schema declares is the schema's word, not the operator's, so it stays;
    anything else becomes ``(key)`` and ends the location.
    """

    rendered: list[str] = []
    for component in loc:
        if isinstance(component, int):
            rendered.append(f"[{component}]")
        elif isinstance(component, str) and component in declared:
            rendered.append(f".{component}" if rendered else component)
        else:
            rendered.append(".(key)" if rendered else "(key)")
            break
    return "".join(rendered) or "(entry)"


def _schema_problem(error: Mapping[str, Any], declared: frozenset[str]) -> str:
    """One pydantic error as location plus rule, with the input left behind."""

    location = _schema_location(tuple(error.get("loc") or ()), declared)
    detail = str(error.get("msg") or "").strip()
    rejected = error.get("input")
    category = str(error.get("type") or "invalid")
    if category in {"value_error", "assertion_error"}:
        # A custom validator may quote any value of what it rejected, raw, as
        # its repr or inside a mapping, and the whole entry when it is a
        # model-level rule. No pattern of what was typed can find every form,
        # so a custom message is printed only as one of the schema's known
        # rules, rebuilt from fixed words; any other is dropped and the
        # location and category stand alone.
        detail = _known_rule(detail)
    else:
        # Pydantic's own messages are generated from the rule and carry no
        # input; drop one anyway if it quotes what it rejected.
        for form in (rejected if isinstance(rejected, str) else None, repr(rejected)):
            if form and len(form) > 1 and form in detail:
                detail = ""
    return f"{location}: {category}" + (f" ({detail})" if detail else "")


_SOURCE = r"(when_thinking_enabled|when_thinking_disabled|thinking|profile-level)"
# ``ModelConfig``'s own rules (deerflow/config/model_config.py), each with only
# the schema's words kept. A rule added there prints no detail until it is
# added here.
_KNOWN_RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.S), rule)
    for pattern, rule in (
        (r"effort path .* would replace the whole .* mapping; .*", "the effort path must name a key inside a mapping"),
        (r"effort value .* is not a valid token", "an effort value is not a valid token"),
        (r"effort values must be unique", "effort values must be unique"),
        (r"effort default .* is not one of the declared values .*", "the effort default is not one of the declared values"),
        (r"effort alias .* is already a declared value; .*", "an effort alias is already a declared value"),
        (r"effort alias .* does not target a declared value", "an effort alias does not target a declared value"),
        (r"on_disable_request: reject is only meaningful when thinking is required", r"\g<0>"),
        (r"fallback model names must be non-empty strings", r"\g<0>"),
        (r"fallback model names must be unique", r"\g<0>"),
        (r"fallbacks must not include the model itself", r"\g<0>"),
        (r"(stream_chunk_timeout|context_window) must be a number, not a boolean", r"\g<0>"),
        (r"reasoning\.thinking: (required|unsupported) cannot be combined with (when_thinking_disabled|when_thinking_enabled|the thinking shortcut)", r"\g<0>"),
        (r"supports_thinking=(True|False) contradicts reasoning\.thinking: (unsupported|optional|required); .*", r"supports_thinking=\1 contradicts reasoning.thinking: \2; drop the legacy flag or fix the contract"),
        (r"supports_reasoning_effort=(True|False) contradicts the reasoning\.effort contract; .*", r"supports_reasoning_effort=\1 contradicts the reasoning.effort contract; drop the legacy flag or fix the contract"),
        (_SOURCE + r" reasoning_effort is set, but the reasoning contract declares no effort control", r"\g<0>"),
        (_SOURCE + r" reasoning_effort conflicts with reasoning\.effort\.path=.*", r"\1 reasoning_effort conflicts with reasoning.effort.path; remove the legacy key"),
        (_SOURCE + r" .* is set, but the reasoning contract declares no effort control", r"\1 sets the effort path, but the reasoning contract declares no effort control"),
        (_SOURCE + r" .* is not one of the contract's accepted values .*", r"\1 sets an effort that is not one of the contract's accepted values"),
    )
)


def _known_rule(message: str) -> str:
    message = message.removeprefix("Value error, ").removeprefix("Assertion failed, ")
    for pattern, rule in _KNOWN_RULES:
        if match := pattern.fullmatch(message):
            return match.expand(rule)
    return ""


def _validate_model_schema(entry: Mapping[str, Any], where: str) -> None:
    """Refuse a model the Gateway's own ``ModelConfig`` would reject.

    Reuses the backend's schema rather than restating it, because a second
    copy would drift and the whole point is that what renders is what loads.
    Deliberately not ``AppConfig.from_file``: that applies a dozen unrelated
    process-wide singletons (see tests/_config_singleton_guard.py), which a
    validation step has no business doing.
    """

    problems = _model_schema_problems(entry)
    if problems:
        raise RenderError(f"{where} is not a model the Gateway will load: {'; '.join(problems)}")


def _model_schema_problems(entry: Mapping[str, Any]) -> list[str]:
    """Each field ``ModelConfig`` refuses, with its rule and never its value."""

    from pydantic import ValidationError

    from deerflow.config.model_config import ModelConfig

    declared = frozenset(ModelConfig.model_fields)
    try:
        ModelConfig.model_validate(dict(entry))
    except ValidationError as exc:
        return sorted({_schema_problem(error, declared) for error in exc.errors()})
    except (TypeError, ValueError):
        return ["the entry is not a mapping of fields"]
    return []


def load_operator_models(environ: Mapping[str, str]) -> Mapping[str, Any] | None:
    """Read one customer document. Unversioned lists retain their original checks."""
    raw = environ.get(MODELS_ENV, "").strip()
    if not raw:
        return None
    try:
        text = Path(raw).read_text(encoding="utf-8")
    except OSError as exc:
        raise RenderError(
            f"{MODELS_ENV} names {raw}, which cannot be read ({exc.strerror}). The file must be readable by uid 1000 under {OPERATOR_DIRECTORY}, which the profile mounts read-only; unset {MODELS_ENV} for the bundled catalog"
        ) from exc
    except UnicodeDecodeError:
        # The error carries the file's bytes; break the chain, as below.
        raise RenderError(f"operator model file {raw} is not UTF-8 text") from None
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        # The parser's message quotes the line it choked on, which is exactly
        # the line an operator may have just pasted a credential into. Report
        # where it is, not what it says, and break the exception chain so no
        # traceback can put the excerpt back.
        started = getattr(exc, "context_mark", None)
        stopped = getattr(exc, "problem_mark", None)
        # The context mark is where the construct the parser could not finish
        # began, which is the line the operator has to look at; the problem
        # mark is often just the end of the file.
        where = started or stopped
        position = f" at line {where.line + 1}, column {where.column + 1}" if where is not None else ""
        if started is not None and stopped is not None and stopped.line != started.line:
            position += f" (the parser gave up at line {stopped.line + 1})"
        raise RenderError(f"operator model file {raw} is not valid YAML{position}; the parser's message is withheld because it quotes the source") from None
    if loaded is None:
        raise RenderError(f"operator model file {raw} is empty. Write `models: []` to configure no models, or unset {MODELS_ENV} to use the bundled catalog")
    document = _mapping(loaded, f"operator model file {raw}")
    if "format" in document:
        return document
    unknown = set(document) - {"models"}
    if unknown:
        # Counted rather than named: a key is as much operator-typed content as
        # a value, and a stray paste lands at the top level readily enough.
        raise RenderError(f"operator model file {raw} declares {len(unknown)} top-level key(s) other than `models:`. It is a model list, not a second copy of config.yaml; every other setting stays with the profile")
    if document.get("models") is None:
        # `models:` with nothing after it is YAML null, which is neither of the
        # two documented answers; an operator who means "no models" writes the
        # empty list, and one mid-edit gets told so rather than silently
        # emptying the tenant's model list.
        raise RenderError(f"operator model file {raw} declares no `models:` list. Write `models: []` to configure no models")
    return {"models": _entries(document["models"], f"operator model file {raw} models")}


def _present(environ: Mapping[str, str], name: str) -> bool:
    return bool(environ.get(name, "").strip())


def _references(value: object, found: set[str]) -> None:
    if isinstance(value, str):
        match = _VARIABLE.fullmatch(value)
        if match is not None:
            found.add(match.group(1))
    elif isinstance(value, Mapping):
        for item in value.values():
            _references(item, found)
    elif isinstance(value, list):
        for item in value:
            _references(item, found)


def _select_storage_integer(environ: Mapping[str, str], key: str, bounds: tuple[int, int], *, capacity: bool = False) -> int | None:
    raw = environ.get(key, "").strip()
    if not raw:
        return None
    low, high = bounds
    unit = " of GiB" if capacity else ""
    error = f"{key} must be a whole number{unit} from {low} to {high} (or absent)"
    if key == SYNTHS_ENV:
        error += "; on and off are not values of this key"
    if not _WHOLE_SECONDS.fullmatch(raw) or len(raw) > 6 or not low <= int(raw) <= high:
        raise RenderError(error)
    return int(raw)


def select_users(environ: Mapping[str, str]) -> int | None:
    return _select_storage_integer(environ, USERS_ENV, USERS_RANGE)


def select_user_storage_gib(environ: Mapping[str, str]) -> int | None:
    return _select_storage_integer(environ, USER_STORAGE_ENV, CAPACITY_RANGE, capacity=True)


def select_synths(environ: Mapping[str, str]) -> int | None:
    return _select_storage_integer(environ, SYNTHS_ENV, SYNTHS_RANGE)


def select_synths_per_user(environ: Mapping[str, str]) -> int | None:
    return _select_storage_integer(environ, SYNTHS_PER_USER_ENV, SYNTHS_PER_USER_RANGE)


def select_synth_storage_gib(environ: Mapping[str, str]) -> int | None:
    return _select_storage_integer(environ, SYNTH_STORAGE_ENV, CAPACITY_RANGE, capacity=True)


def removed_agent_keys(environ: Mapping[str, str]) -> list[str]:
    """The removed agent keys the tenant .env still holds, in the order they were documented."""
    return [key for key in REMOVED_AGENT_ENVS if key in environ]


def removed_keys_warning(environ: Mapping[str, str]) -> str | None:
    """One line naming the removed keys the .env still holds and what the synth keys are, or None when it holds none."""
    held = removed_agent_keys(environ)
    if not held:
        return None
    synths, per_user, capacity = select_synths(environ), select_synths_per_user(environ), select_synth_storage_gib(environ)
    effective = (DEFAULT_SYNTHS if synths is None else synths, DEFAULT_SYNTHS_PER_USER if per_user is None else per_user, 1 if capacity is None else capacity)
    env_file = Path(environ.get("HARTMESH_DATA_DIR", "/srv/hartmesh")) / ".env"
    one = len(held) == 1
    return (
        f"{', '.join(held)} {'is' if one else 'are'} no longer read and {'is' if one else 'are'} ignored; "
        f"synths follow {SYNTHS_ENV} ({effective[0]}), {SYNTHS_PER_USER_ENV} ({effective[1]}) and {SYNTH_STORAGE_ENV} ({effective[2]}); "
        f"remove the old {'key' if one else 'keys'} from {env_file}"
    )


def select_company_storage_gib(environ: Mapping[str, str]) -> int | None:
    return _select_storage_integer(environ, COMPANY_STORAGE_ENV, CAPACITY_RANGE, capacity=True)


def _storage_sections(document: dict[str, Any], environ: Mapping[str, str]) -> None:
    for section, keys in (("agents_api", "HARTMESH_SYNTHS and HARTMESH_SYNTHS_PER_USER"), ("storage_spaces", "HARTMESH_USERS and the capacity keys")):
        if section in document:
            raise RenderError(f"template `{section}` must be absent; {keys} select it")
    values = {
        "users": select_users(environ),
        "user_gib": select_user_storage_gib(environ),
        "synths": select_synths(environ),
        "synth_gib": select_synth_storage_gib(environ),
        "company_gib": select_company_storage_gib(environ),
    }
    per_user = select_synths_per_user(environ)
    enabled = values["users"] is not None or ABSENT_MEANS_DEFAULT
    defaults = {"users": 10, "user_gib": 1, "synths": DEFAULT_SYNTHS if ABSENT_MEANS_DEFAULT else 0, "synth_gib": 1, "company_gib": 1}
    # The keys call for at most 201 Spaces (100 users, 100 synths, the company), so no plan is too large for one VM.
    plan = {key: default if values[key] is None else values[key] for key, default in defaults.items()} if enabled else None
    inventory = str(Path(environ.get("HARTMESH_DATA_DIR", "/srv/hartmesh")) / "spaces" / "inventory.v2.json")
    document["storage_spaces"] = {"enabled": enabled, "inventory_path": inventory, "user_spaces": False, "plan": plan}
    document["agents_api"] = {
        "enabled": enabled,
        "synths": plan["synths"] if enabled and AGENT_COUNTS_ACTIVE else 0,
        "synths_per_user": (DEFAULT_SYNTHS_PER_USER if per_user is None else per_user) if enabled and AGENT_COUNTS_ACTIVE else 0,
    }


def storage_summary(document: Mapping[str, Any]) -> str:
    storage = document["storage_spaces"]
    if not storage["enabled"]:
        return "spaces=off; "
    plan, agents = storage["plan"], document["agents_api"]
    state = "on" if agents["synths"] else "none"
    return f"spaces: users {plan['users']} x {plan['user_gib']} GiB, synths {plan['synths']} x {plan['synth_gib']} GiB, {agents['synths_per_user']} per person, company {plan['company_gib']} GiB; agents={state}; "


def select_egress(environ: Mapping[str, str]) -> str:
    """Return the sandbox egress mode the contract selected."""

    raw = environ.get(EGRESS_ENV, "").strip()
    mode = raw or "allowlist"
    if mode not in EGRESS_MODES:
        raise RenderError(f"{EGRESS_ENV} must be one of {', '.join(EGRESS_MODES)} (or absent)")
    return mode


def select_telegram(environ: Mapping[str, str]) -> Literal["on", "off", "absent"]:
    raw = environ.get(TELEGRAM_ENV, "").strip()
    if not raw:
        return "on" if TELEGRAM_ABSENT_MEANS_ON else "absent"
    if raw not in {"on", "off"}:
        raise RenderError(f"{TELEGRAM_ENV} must be `on` or `off`")
    return raw


def select_telegram_voice(environ: Mapping[str, str]) -> str:
    raw = environ.get(TELEGRAM_VOICE_ENV, "").strip() or "auto"
    if raw not in {"auto", "openai", "gemini", "off"}:
        raise RenderError(f"{TELEGRAM_VOICE_ENV} must be one of auto, openai, gemini, off")
    return raw


def _select_bounded_count(environ: Mapping[str, str], key: str, maximum: int, default: int) -> int:
    raw = environ.get(key, "").strip()
    if not raw:
        return default
    digits = raw.lstrip("0") or "0"
    # Bound conversion too: an arbitrarily long environment value must still
    # give the fixed refusal rather than Python's integer conversion error.
    if not _WHOLE_SECONDS.fullmatch(raw) or len(digits) > len(str(maximum)) or not 1 <= int(digits) <= maximum:
        raise RenderError(f"{key} must be a whole number from 1 to {maximum}")
    return int(digits)


def select_telegram_max_bots(environ: Mapping[str, str]) -> int:
    return _select_bounded_count(environ, TELEGRAM_MAX_BOTS_ENV, 500, 100)


def select_telegram_max_bots_per_person(environ: Mapping[str, str]) -> int:
    return _select_bounded_count(environ, TELEGRAM_MAX_BOTS_PER_PERSON_ENV, 40, 10)


def _telegram_sections(document: dict[str, Any], environ: Mapping[str, str]) -> None:
    section = dict(_mapping(document.get("telegram_bots", {}), "template `telegram_bots`"))
    channels = _mapping(document.get("channels", {}), "template `channels`")
    if {"enabled", "public_base_url"} & section.keys() or "channel_connections" in document or "telegram" in channels:
        raise RenderError("template `telegram_bots.enabled`, `telegram_bots.public_base_url`, `channel_connections` and `channels.telegram` must be absent; HARTMESH_TELEGRAM and HARTMESH_PUBLIC_HOST select them")
    mode = select_telegram(environ)
    voice = {**_mapping(section.get("voice", {}), "template `telegram_bots.voice`"), "provider": select_telegram_voice(environ)}
    maximum, per_person = select_telegram_max_bots(environ), select_telegram_max_bots_per_person(environ)
    if mode == "absent":
        document.pop("telegram_bots", None)
        document.pop("channels", None)
        document["tools"] = [entry for entry in document["tools"] if entry["name"] != "show_web_page"]
        return
    host = environ.get(PUBLIC_HOST_ENV, "").strip()
    section.update(enabled=mode == "on", public_base_url=f"https://{host}" if _HOSTNAME.fullmatch(host) else None, max_bots=maximum, max_bots_per_person=per_person, voice=voice)
    document["telegram_bots"] = section
    document["channel_connections"] = {"enabled": True, "require_bound_identity": True, "telegram": {"enabled": False}}
    document["channels"] = {"max_concurrency": 8}


def _connection_sign_in_section(document: dict[str, Any], environ: Mapping[str, str]) -> None:
    if "connection_sign_in" in document:
        raise RenderError("template `connection_sign_in` must be absent; HARTMESH_PUBLIC_HOST and HARTMESH_CONNECTION_VERIFY select it")
    verification = environ.get("HARTMESH_CONNECTION_VERIFY", "")
    if verification not in {"", "on"}:
        raise RenderError("HARTMESH_CONNECTION_VERIFY must be `on` or absent")
    host = environ.get(PUBLIC_HOST_ENV, "").strip()
    public = _HOSTNAME.fullmatch(host) and "." in host and any(c.isalpha() for c in host)
    document["connection_sign_in"] = {"public_base_url": f"https://{host}" if public else None, "verification": verification == "on"}


def connection_summary(document: Mapping[str, Any], environ: Mapping[str, str]) -> str:
    secret = environ.get("HARTMESH_PROVIDER_KEYS_SECRET", "").strip()
    if not secret:
        return "connections=on, nothing can be connected (HARTMESH_PROVIDER_KEYS_SECRET not set); "
    if len(secret) < 32:
        return "connections=on, nothing can be connected (HARTMESH_PROVIDER_KEYS_SECRET is shorter than 32 characters); "
    if 0 < len(environ.get("HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS", "").strip()) < 32:
        return "connections=on, nothing can be connected (HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS is shorter than 32 characters); "
    if not document["connection_sign_in"]["public_base_url"]:
        return "connections=on, no sign-in (HARTMESH_PUBLIC_HOST is not a public host name); "
    return "connections=on; "


def sign_in_service_summary(environ: Mapping[str, str]) -> str:
    """Which of the two settings are there, never a value; nothing without either."""
    names = {"ID": "HARTMESH_SIGN_IN_SERVICE_ID", "secret": "HARTMESH_SIGN_IN_SERVICE_SECRET"}
    states = {label: "set" if environ.get(name, "").strip() else "missing" for label, name in names.items()}
    return f"sign-in service ID {states['ID']}, secret {states['secret']}; " if "set" in states.values() else ""


def telegram_summary(document: Mapping[str, Any], environ: Mapping[str, str]) -> str:
    if not document.get("telegram_bots", {}).get("enabled", False):
        return "telegram=off; "
    secret = environ.get("HARTMESH_PROVIDER_KEYS_SECRET", "").strip()
    if not secret:
        return "telegram=on, bots cannot be added (HARTMESH_PROVIDER_KEYS_SECRET not set); "
    if len(secret) < 32:
        return "telegram=on, bots cannot be read (HARTMESH_PROVIDER_KEYS_SECRET is shorter than 32 characters); "
    if 0 < len(environ.get("HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS", "").strip()) < 32:
        return "telegram=on, bots cannot be read (HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS is shorter than 32 characters); "
    if document["telegram_bots"]["public_base_url"] is None:
        return "telegram=on, no link buttons (HARTMESH_PUBLIC_HOST is not a hostname); "
    return "telegram=on; "


def select_ready_timeout(environ: Mapping[str, str]) -> int | None:
    """Return the operator's cold-start readiness budget override, or None when unset."""

    raw = environ.get(READY_TIMEOUT_ENV, "").strip()
    if not raw:
        return None
    low, high = READY_TIMEOUT_RANGE
    if not _WHOLE_SECONDS.match(raw) or not low <= int(raw) <= high:
        raise RenderError(f"{READY_TIMEOUT_ENV} must be a whole number of seconds from {low} to {high} (or absent)")
    return int(raw)


def select_capacity_wait_timeout(environ: Mapping[str, str]) -> int | None:
    """Return the operator's slot-wait override, or None when unset."""

    raw = environ.get(CAPACITY_WAIT_ENV, "").strip()
    if not raw:
        return None
    low, high = CAPACITY_WAIT_RANGE
    if not _WHOLE_SECONDS.match(raw) or not low <= int(raw) <= high:
        raise RenderError(f"{CAPACITY_WAIT_ENV} must be a whole number of seconds from {low} to {high} (or absent)")
    return int(raw)


def select_synth_runs(document, sandbox, environ: Mapping[str, str]) -> int:
    from deerflow.config.sandbox_config import DEFAULT_RUNS_PER_SYNTH_SANDBOX, required_shell_sessions, resident_shell_sessions
    from deerflow.config.subagent_runtime_config import SubagentRuntimeConfig

    limit = sandbox.get("max_runs_per_synth_sandbox", DEFAULT_RUNS_PER_SYNTH_SANDBOX)
    try:
        runtime = SubagentRuntimeConfig.model_validate(document.get("subagent_runtime") or {})
        per_run = required_shell_sessions(runtime.max_running)
        resident_shell_sessions(limit, per_run)
    except ValueError:
        raise RenderError("template sandbox.max_runs_per_synth_sandbox and subagent_runtime must allow a valid shell pool") from None
    if SYNTH_RUNS_ENV in environ:
        raw = environ[SYNTH_RUNS_ENV].strip()
        try:
            if not re.fullmatch(r"[0-9]+", raw):
                raise ValueError
            limit = int(raw)
            resident_shell_sessions(limit, per_run)
        except ValueError:
            raise RenderError(f"{SYNTH_RUNS_ENV} must be a positive whole number within the shell session limit (or absent)") from None
    return limit


def select_sign_on_clock_skew(environ: Mapping[str, str]) -> int:
    """The tolerance between this Gateway's clock and the provider's."""

    raw = environ.get(SIGN_ON_CLOCK_SKEW_ENV, "").strip()
    if not raw:
        return SIGN_ON_DEFAULT_CLOCK_SKEW
    low, high = SIGN_ON_CLOCK_SKEW_RANGE
    if not _WHOLE_SECONDS.match(raw) or not low <= int(raw) <= high:
        raise RenderError(f"{SIGN_ON_CLOCK_SKEW_ENV} must be a whole number of seconds from {low} to {high} (or absent)")
    return int(raw)


def open_runsc_resolver_mount(environ: Mapping[str, str]) -> dict[str, object]:
    """Validate the host resolver view before handing its source to Docker.

    Docker's custom-bridge DNS is on host loopback, outside runsc's netstack.
    This profile supplies the VM's upstream resolver file as a read-only bind.
    The Gateway sees that exact source at HOST_RESOLVER_VIEW; the sandbox bind
    source is interpreted by the VM's Docker daemon, not by the Gateway.
    """
    source = environ.get("HARTMESH_SANDBOX_RESOLV_CONF", "").strip() or HOST_RESOLVER_DEFAULT
    if not Path(source).is_absolute() or ".." in Path(source).parts or any(c in source for c in ("\0", "\n", ",")):
        raise RenderError("sandbox resolver source must be an absolute Docker host file path")
    try:
        contents = HOST_RESOLVER_VIEW.read_text(encoding="utf-8")
    except OSError as exc:
        raise RenderError("sandbox resolver file is absent or unreadable at the Gateway's read-only host mount") from exc
    nameservers = 0
    for line in contents.splitlines():
        fields = re.split(r"[#;]", line, maxsplit=1)[0].split()
        if not fields or fields[0] != "nameserver":
            continue
        if len(fields) != 2:
            raise RenderError("sandbox resolver has a malformed nameserver line")
        try:
            address = ipaddress.ip_address(fields[1])
        except ValueError as exc:
            raise RenderError("sandbox resolver nameservers must be IP addresses") from exc
        if address.is_loopback or address.is_unspecified or address.is_link_local or address.is_multicast or address.is_reserved:
            raise RenderError("sandbox resolver needs upstream nameservers reachable outside loopback")
        nameservers += 1
    if not nameservers:
        raise RenderError("sandbox resolver declares no upstream nameserver")
    return {"host_path": source, "container_path": "/etc/resolv.conf", "read_only": True}


def select_sign_in(environ: Mapping[str, str]) -> str:
    """Return the sign-in mode the contract selected, or refuse.

    Three outcomes and no fourth: every sign-on key present is
    ``sign_on_only``; ``HARTMESH_LOCAL_PASSWORDS=allowed`` alone is ``local``;
    neither, both, or a half-set sign-on group is a refusal that names every
    key involved. Nothing falls back to local passwords: a forgotten key is a
    tenant nobody can enter, which is noticed at once, where an open one on
    the internet is not.
    """

    present = [name for name in SIGN_ON_KEYS if _present(environ, name)]
    local = environ.get(LOCAL_PASSWORDS_ENV, "").strip()
    if local and local != LOCAL_PASSWORDS_VALUE:
        raise RenderError(f"{LOCAL_PASSWORDS_ENV} must be exactly `{LOCAL_PASSWORDS_VALUE}` (or absent)")
    if local and present:
        raise RenderError(f"{LOCAL_PASSWORDS_ENV} and the sign-on keys ({', '.join(present)}) are both set; a tenant signs in one way. Remove one side")
    if local:
        stray = [name for name in SIGN_ON_OPTIONAL_KEYS if _present(environ, name)]
        if stray:
            raise RenderError(f"{LOCAL_PASSWORDS_ENV}={LOCAL_PASSWORDS_VALUE} selects local passwords, but the sign-on options {', '.join(stray)} are set and would be ignored. Remove them, or select sign-on with the three sign-on keys")
        select_local_registration(environ)
        return "local"
    if not present:
        raise RenderError(f"no sign-in mode is selected: set the sign-on keys {', '.join(SIGN_ON_KEYS)} for the identity provider, or {LOCAL_PASSWORDS_ENV}={LOCAL_PASSWORDS_VALUE} for local passwords. Nothing is assumed")
    missing = [name for name in SIGN_ON_KEYS if name not in present]
    if missing:
        raise RenderError(f"the sign-on keys are incomplete: missing {', '.join(missing)} (present: {', '.join(present)}). Nothing falls back to local passwords")
    if _present(environ, LOCAL_REGISTRATION_ENV):
        raise RenderError(
            f"{LOCAL_REGISTRATION_ENV} is set, but the sign-on keys select sign-on only, where nobody creates a local account "
            f"and the identity provider decides who has one. Remove it, or select local passwords with {LOCAL_PASSWORDS_ENV}={LOCAL_PASSWORDS_VALUE}"
        )
    return "sign_on_only"


def select_local_registration(environ: Mapping[str, str]) -> str:
    """Whether a visitor may create their own local account: ``open`` or ``closed``, or refuse.

    Asked only of local-password mode, and never assumed: an open sign-up
    form on a tenant published on the internet is noticed by nobody, and a
    closed one is noticed by the first person who needs an account, who then
    gets one from an administrator.
    """

    raw = environ.get(LOCAL_REGISTRATION_ENV, "").strip()
    if not raw:
        raise RenderError(
            f"{LOCAL_PASSWORDS_ENV}={LOCAL_PASSWORDS_VALUE} selects local passwords, and {LOCAL_REGISTRATION_ENV} must then say whether visitors may create their own account: {' or '.join(LOCAL_REGISTRATION_VALUES)}. Nothing is assumed"
        )
    if raw not in LOCAL_REGISTRATION_VALUES:
        raise RenderError(f"{LOCAL_REGISTRATION_ENV} must be exactly `{'` or `'.join(LOCAL_REGISTRATION_VALUES)}`")
    return raw


def select_product_name(environ: Mapping[str, str]) -> str | None:
    """The product's name for ``ui.product_name``, or None for the Gateway's default.

    Checked here by the Gateway's own validator, so a name it would refuse
    stops the start naming the key rather than leaving every route a 503.
    """

    raw = environ.get(PRODUCT_NAME_ENV, "").strip()
    if not raw:
        return None
    if raw.startswith("$"):
        # The Gateway reads a config value beginning with `$` as the name of
        # an environment variable and serves what it finds before sign-in.
        raise RenderError(f"{PRODUCT_NAME_ENV} must not begin with `$`: the Gateway would read it as an environment variable and show that variable's value on the sign-in page")
    ui_config = import_module("deerflow.config.ui_config")
    try:
        return ui_config.UiConfig(product_name=raw).product_name
    except ValueError as exc:
        reasons = "; ".join(error["msg"] for error in exc.errors())
        raise RenderError(f"{PRODUCT_NAME_ENV} is not a usable product name: {reasons}. It is one line of at most {ui_config.MAX_PRODUCT_NAME_CHARS} characters; unset it for HartMesh") from None


def _technical_screens(ui: dict[str, Any], environ: Mapping[str, str]) -> None:
    """Set ``ui.profile``, which nothing but the operator's switch selects."""

    if environ.get(TECHNICAL_SCREENS_ENV, "on") != "on":
        raise RenderError(f"{TECHNICAL_SCREENS_ENV} must be `on` or absent")
    if "profile" in ui:
        # A template kept from an earlier release has it, and must not stop the start.
        print(f"ui.profile: ignored template setting; {TECHNICAL_SCREENS_ENV} selects it", file=sys.stderr)
    ui["profile"] = "developer" if TECHNICAL_SCREENS_ENV in environ else "business"


def select_token_expiry_days(environ: Mapping[str, str]) -> int | None:
    """Validate the optional session lifetime the Gateway reads from its environment."""

    raw = environ.get(TOKEN_EXPIRY_DAYS_ENV, "").strip()
    if not raw:
        return None
    low, high = TOKEN_EXPIRY_DAYS_RANGE
    if not _WHOLE_SECONDS.match(raw) or not low <= int(raw) <= high:
        raise RenderError(f"{TOKEN_EXPIRY_DAYS_ENV} must be a whole number of days from {low} to {high} (or absent)")
    return int(raw)


def _split_list(raw: str) -> list[str]:
    return [item for item in re.split(r"[,\s]+", raw.strip()) if item]


def _split_on_commas(raw: str) -> list[str]:
    """Comma-separated entries, each stripped; an entry may contain a space."""
    return [item.strip() for item in raw.split(",") if item.strip()]


def sign_on_access(environ: Mapping[str, str]) -> dict[str, Any]:
    """The provider's admission rule from the optional access keys, or ``{}``.

    ``HARTMESH_SIGN_ON_ACCESS_CLAIM`` names one claim literally (a URN with
    colons and dots is one name) and ``HARTMESH_SIGN_ON_ACCESS_VALUES`` the
    values of it that admit; ``HARTMESH_SIGN_ON_ROLES`` optionally maps each
    admitting value to ``admin`` or ``user``. A half-set pair, a mapping with
    no claim, a mapping beside the administrators' list, an admitting value
    with no role or a role for a value that does not admit each refuse and
    name the keys and positions involved, never the values.
    """

    claim = environ.get(SIGN_ON_ACCESS_CLAIM_ENV, "").strip()
    if any(character.isspace() for character in claim):
        raise RenderError(f"{SIGN_ON_ACCESS_CLAIM_ENV} must be one claim name without whitespace")
    # Commas only: a claim value may itself contain a space ("Project Admin").
    values = _split_on_commas(environ.get(SIGN_ON_ACCESS_VALUES_ENV, ""))
    roles_raw = environ.get(SIGN_ON_ROLES_ENV, "").strip()
    if claim and not values:
        raise RenderError(f"{SIGN_ON_ACCESS_CLAIM_ENV} is set but {SIGN_ON_ACCESS_VALUES_ENV} is empty: no value would admit anyone. Set the admitting values, or unset the claim")
    if values and not claim:
        raise RenderError(f"{SIGN_ON_ACCESS_VALUES_ENV} is set but {SIGN_ON_ACCESS_CLAIM_ENV} is not: there is no claim to look the values up in. Set the claim, or unset the values")
    if len(set(values)) != len(values):
        raise RenderError(f"{SIGN_ON_ACCESS_VALUES_ENV} repeats a value; each admitting value once, separated by commas")
    access: dict[str, Any] = {"access_claim": claim, "access_values": values} if claim else {}
    if not roles_raw:
        return access
    if not claim:
        raise RenderError(f"{SIGN_ON_ROLES_ENV} is set but {SIGN_ON_ACCESS_CLAIM_ENV} is not: a role mapping needs the admission claim it maps. Set {SIGN_ON_ACCESS_CLAIM_ENV} and {SIGN_ON_ACCESS_VALUES_ENV}, or unset the mapping")
    if _present(environ, SIGN_ON_ADMINS_ENV):
        raise RenderError(f"{SIGN_ON_ROLES_ENV} and {SIGN_ON_ADMINS_ENV} are both set: roles come from the claim or from the email list, not both. Unset one")
    mapping: dict[str, str] = {}
    for index, entry in enumerate(_split_on_commas(roles_raw)):
        value, separator, role = entry.rpartition("=")
        value, role = value.strip(), role.strip()
        if not separator or not value or role not in SIGN_ON_ROLE_NAMES:
            raise RenderError(f"{SIGN_ON_ROLES_ENV} must be entries of the form <value>=admin or <value>=user separated by commas; the entry at position {index} is not")
        if value in mapping:
            raise RenderError(f"{SIGN_ON_ROLES_ENV} maps the value at position {index} twice")
        mapping[value] = role
    unmapped = [str(index) for index, value in enumerate(values) if value not in mapping]
    if unmapped:
        raise RenderError(f"{SIGN_ON_ROLES_ENV} gives no role to the admitting value(s) at position {', '.join(unmapped)} of {SIGN_ON_ACCESS_VALUES_ENV}: every value that admits must carry a role")
    stray = [str(index) for index, value in enumerate(mapping) if value not in values]
    if stray:
        raise RenderError(f"{SIGN_ON_ROLES_ENV} maps value(s) at position {', '.join(stray)} that are not in {SIGN_ON_ACCESS_VALUES_ENV}: a role can only follow a value that admits")
    access["access_roles"] = mapping
    return access


def sign_on_auth(template_auth: Mapping[str, Any], environ: Mapping[str, str]) -> dict[str, Any]:
    """The rendered ``auth`` block for sign-on-only mode.

    Diagnostics name the key and the rule, never the value: the issuer,
    the client id and every optional value are operator-typed, and a paste
    can put the secret in any of them.
    """

    host = environ.get(PUBLIC_HOST_ENV, "").strip()
    if not host or _HOSTNAME.fullmatch(host) is None:
        raise RenderError(f"{PUBLIC_HOST_ENV} must be a hostname (letters, digits, dots, hyphens): the sign-on callback is derived from it")
    issuer = environ[SIGN_ON_ISSUER_ENV].strip()
    if not issuer.startswith("https://") or any(character.isspace() for character in issuer) or len(issuer) <= len("https://"):
        raise RenderError(f"{SIGN_ON_ISSUER_ENV} must be the provider's issuer URL, starting with https:// (the tenant is published on the internet, and the ID token's `iss` must equal it)")
    client_id = environ[SIGN_ON_CLIENT_ID_ENV].strip()
    if any(character.isspace() for character in client_id):
        raise RenderError(f"{SIGN_ON_CLIENT_ID_ENV} must not contain whitespace")

    admins = _split_list(environ.get(SIGN_ON_ADMINS_ENV, ""))
    bad = [str(index) for index, email in enumerate(admins) if _EMAIL.fullmatch(email) is None]
    if bad:
        raise RenderError(f"{SIGN_ON_ADMINS_ENV} must be a comma-separated list of email addresses; entries at position {', '.join(bad)} are not")

    scopes = list(SIGN_ON_DEFAULT_SCOPES)
    for scope in _split_list(environ.get(SIGN_ON_SCOPES_ENV, "")):
        if _SCOPE.fullmatch(scope) is None:
            raise RenderError(f"{SIGN_ON_SCOPES_ENV} must be a list of scope tokens separated by spaces or commas")
        if scope not in scopes:
            scopes.append(scope)

    method = environ.get(SIGN_ON_CLIENT_AUTH_ENV, "").strip() or SIGN_ON_CLIENT_AUTH_METHODS[0]
    if method not in SIGN_ON_CLIENT_AUTH_METHODS:
        raise RenderError(f"{SIGN_ON_CLIENT_AUTH_ENV} must be one of {', '.join(SIGN_ON_CLIENT_AUTH_METHODS)} (or absent)")

    name = environ.get(SIGN_ON_NAME_ENV, "").strip() or SIGN_ON_DEFAULT_NAME
    if len(name) > 64 or not name.isprintable():
        raise RenderError(f"{SIGN_ON_NAME_ENV} must be printable text of at most 64 characters")
    access = sign_on_access(environ)

    local = dict(_mapping(template_auth.get("local", {}), "template `auth.local`"))
    if "enabled" in local or "allow_registration" in local:
        raise RenderError("template `auth.local.enabled` and `auth.local.allow_registration` must be absent; the sign-in keys select them")
    if "oidc" in template_auth:
        raise RenderError("template `auth.oidc` must be absent; the sign-on keys render it")
    local.update({"enabled": False, "allow_registration": False})
    return {
        **template_auth,
        "local": local,
        "oidc": {
            "enabled": True,
            "frontend_base_url": f"https://{host}",
            "clock_skew_leeway_seconds": select_sign_on_clock_skew(environ),
            "providers": {
                SIGN_ON_PROVIDER_ID: {
                    "display_name": name,
                    "issuer": issuer,
                    "client_id": client_id,
                    # The reference, never the value: the Gateway expands it.
                    "client_secret": f"${SIGN_ON_CLIENT_SECRET_ENV}",
                    "redirect_uri": f"https://{host}/api/v1/auth/callback/{SIGN_ON_PROVIDER_ID}",
                    "scopes": scopes,
                    "token_endpoint_auth_method": method,
                    "admin_emails": admins,
                    **access,
                }
            },
        },
    }


def model_inputs(template, environ):
    from deerflow.config.model_lists import ListFault, read_lists

    root = (template.get("product_pack") or {}).get("path")
    try:
        return read_lists(root, load_operator_models(environ))
    except ListFault as exc:
        raise RenderError(str(exc)) from None


def validate_model_entry(entry):
    """Check one model for both startup and the offline catalogue report."""
    from deerflow.config.model_lists import ListFault

    # The same field and rule a file of the earlier form is told.
    problems = _model_schema_problems(entry)
    if problems:
        raise ListFault("; ".join(problems))
    issues = []
    # A row's own keys are typed by the operator: only the schema's fields
    # and the key fields a row may give are named, anything else is (key).
    from deerflow.config.model_config import ModelConfig
    from deerflow.config.model_lists import PASS_THROUGH

    vocabulary = frozenset(ModelConfig.model_fields) | PASS_THROUGH
    _credential_problems(entry, (), issues, lambda path: _schema_location(path, vocabulary))
    if issues:
        raise ListFault(f"{', '.join(sorted(set(issues)))}: a credential is given only as the row's api_key")
    if _client_problem(entry["use"]):
        raise ListFault("use: not an installed client class")


def render(
    template: Mapping[str, Any],
    fragments: tuple[Fragment, ...],
    environ: Mapping[str, str],
    *,
    inputs=None,
) -> tuple[dict[str, Any], tuple[Fragment, ...]]:
    """Return the rendered document and the fragments it included."""

    document: dict[str, Any] = dict(template)
    meaning = environ.get("HARTMESH_MEMORY_BY_MEANING", "on")
    if meaning not in ("on", "off"):
        raise RenderError("HARTMESH_MEMORY_BY_MEANING must be on or off")
    if meaning == "off" and "memory" in document:
        memory = dict(_mapping(document["memory"], "memory"))
        settings = dict(_mapping(memory.get("backend_config", {}), "memory.backend_config"))
        settings.pop("embedding", None)
        document["memory"] = {**memory, "backend_config": settings}
    if "tenant_bundle" in document:
        from deerflow.config.tenant_bundle import (
            TenantBundleCompatibilityError,
            check_tenant_bundle_compatibility,
        )

        try:
            check_tenant_bundle_compatibility(document["tenant_bundle"])
        except TenantBundleCompatibilityError as exc:
            raise RenderError(str(exc)) from None

    template_models = document.get("models") or []
    if not isinstance(template_models, list):
        raise RenderError("template `models` must be a list")
    template_tools = _entries(document.get("tools"), "template tools")

    included = tuple(fragment for fragment in fragments if _present(environ, fragment.env))

    from deerflow.config.model_lists import ListFault, resolve_lists

    try:
        active, policy = resolve_lists(inputs or model_inputs(document, environ), fragments, environ, validate_model_entry)
    except ListFault as exc:
        raise RenderError(str(exc)) from None
    document["model_policy"] = policy
    operator_models = None if policy["mode"] == "bundle" else active
    sourced: list[tuple[dict[str, Any], str, int, bool]] = [(dict(model), "template", index, False) for index, model in enumerate(template_models)]
    if operator_models is None:
        for fragment in included:
            sourced.extend((dict(model), f"catalog fragment {fragment.source}", index, False) for index, model in enumerate(fragment.models))
    else:
        legacy = policy["mode"] == "earlier form"
        source = f"operator model file {environ.get(MODELS_ENV, '').strip()}" if legacy else "resolved list"
        sourced.extend((dict(model), source, index, legacy) for index, model in enumerate(active))

    for entry, source, index, check_client in sourced:
        where = f"{source} models[{index}]"
        _validate_model_schema(entry, where)
        if check_client:
            problem = _client_problem(str(entry["use"]))
            if problem is not None:
                raise RenderError(f"{where} field `use` {problem}")

    collisions: dict[str, list[tuple[str, int]]] = {}
    for entry, source, index, _ in sourced:
        collisions.setdefault(str(entry.get("name")), []).append((source, index))
    shared = sorted(places for places in collisions.values() if len(places) > 1)
    if shared:
        # By position, never by the name itself: `name` is a field an operator
        # types, and what these entries have in common is precisely its value.
        groups = "; ".join(_positions(places) for places in shared)
        raise RenderError(f"rendered models must carry distinct names, and these entries share one: {groups}")

    document["models"] = [entry for entry, _, _, _ in sourced]

    from deerflow.config.tool_config import builtin_search_settings

    tools: dict[str, Mapping[str, Any]] = {str(tool["name"]): dict(tool) for tool in template_tools}
    document["builtin_search_tools"] = [settings for tool in tools.values() if (settings := builtin_search_settings(tool))]
    replaced: set[str] = set()
    for fragment in included:
        for tool in fragment.tools:
            name = str(tool["name"])
            if name in replaced:
                continue
            tools[name] = dict(tool)
            replaced.add(name)
    document["tools"] = list(tools.values())

    sandbox = dict(_mapping(document.get("sandbox"), "template `sandbox`"))
    if sandbox.get("provisioner_url"):
        raise RenderError("template `sandbox.provisioner_url` must be absent: the profile uses the local Docker backend")
    network = dict(_mapping(sandbox.get("network"), "template `sandbox.network`"))
    if network.get("mode") != "allowlist":
        raise RenderError("template `sandbox.network.mode` must be allowlist; SANDBOX_EGRESS selects open at render time")
    mode = select_egress(environ)
    sandbox["network"] = {"mode": "open"} if mode == "open" else network
    low, high = READY_TIMEOUT_RANGE
    budget = sandbox.get("ready_timeout")
    if isinstance(budget, bool) or not isinstance(budget, int) or not low <= budget <= high:
        raise RenderError(f"template `sandbox.ready_timeout` must be a whole number of seconds from {low} to {high}")
    override = select_ready_timeout(environ)
    if override is not None:
        sandbox["ready_timeout"] = override
    low, high = CAPACITY_WAIT_RANGE
    wait = sandbox.get("capacity_wait_timeout")
    if isinstance(wait, bool) or not isinstance(wait, int) or not low <= wait <= high:
        raise RenderError(f"template `sandbox.capacity_wait_timeout` must be a whole number of seconds from {low} to {high}")
    wait_override = select_capacity_wait_timeout(environ)
    if wait_override is not None:
        sandbox["capacity_wait_timeout"] = wait_override
    sandbox["max_runs_per_synth_sandbox"] = select_synth_runs(document, sandbox, environ)
    if mode == "open" and environ.get("DEER_FLOW_SANDBOX_RUNTIME") == "runsc":
        mounts = list(sandbox.get("mounts") or [])
        if any(mount.get("container_path") == "/etc/resolv.conf" for mount in mounts):
            raise RenderError("the profile owns the open-runsc resolver mount; remove the conflicting template mount")
        sandbox["mounts"] = [*mounts, open_runsc_resolver_mount(environ)]
    document["sandbox"] = sandbox

    template_auth = _mapping(document.get("auth", {}), "template `auth`")
    template_local = _mapping(template_auth.get("local", {}), "template `auth.local`")
    if "oidc" in template_auth or "enabled" in template_local or "allow_registration" in template_local:
        # One owner in both modes: a template that carried either key would
        # be an edit one mode needs and the other refuses.
        raise RenderError("template `auth.oidc`, `auth.local.enabled` and `auth.local.allow_registration` must be absent; the sign-in keys select them")
    select_token_expiry_days(environ)
    if select_sign_in(environ) == "sign_on_only":
        document["auth"] = sign_on_auth(template_auth, environ)
    else:
        document["auth"] = {**template_auth, "local": {**template_local, "enabled": True, "allow_registration": select_local_registration(environ) == "open"}}

    ui = dict(_mapping(document.get("ui", {}), "template `ui`"))
    from deerflow.config.identity_pack import plain, read_identity

    def configured_path(key):
        section = document.get(key)
        path = section.get("path") if isinstance(section, Mapping) else None
        return environ.get(path[1:]) if isinstance(path, str) and path.startswith("$") else path

    identity = read_identity(configured_path("product_pack"))
    if identity.present:
        if "product_name" in ui:
            ui.pop("product_name")
            print("ui.product_name: ignored template setting", file=sys.stderr)
        old = environ.get(PRODUCT_NAME_ENV, "").strip()
        if old and (not plain(old) or old.startswith("$")):
            environ = {**environ, PRODUCT_NAME_ENV: ""}
            old = ""
            print("HARTMESH_PRODUCT_NAME: invalid setting ignored", file=sys.stderr)
        for line in identity.report(tenant=configured_path("tenant_bundle"), environ=environ, startup=True)[0]:
            print(line, file=sys.stderr)
    if "product_name" in ui:
        raise RenderError(f"template `ui.product_name` must be absent; {PRODUCT_NAME_ENV} names the product")
    name = select_product_name(environ)
    if name is not None:
        ui["product_name"] = name
    if "about_markdown" in ui:
        from pydantic import ValidationError

        from deerflow.config.ui_config import MAX_ABOUT_MARKDOWN_CHARS, UiConfig

        try:
            UiConfig.model_validate({"about_markdown": ui["about_markdown"]})
        except ValidationError:
            if identity.present:
                ui.pop("about_markdown")
                print("ui.about_markdown: invalid setting ignored", file=sys.stderr)
            else:
                raise RenderError(f"template `ui.about_markdown` must be null or a Markdown string of at most {MAX_ABOUT_MARKDOWN_CHARS} characters") from None
    _technical_screens(ui, environ)
    document["ui"] = ui
    batch_mode = environ.get("HARTMESH_BATCHES", "off")
    if batch_mode not in {"on", "off"}:
        raise RenderError("HARTMESH_BATCHES must be `on` or `off`")
    batches = _mapping(document.get("subagent_batches", {}), "template `subagent_batches`")
    if "enabled" in batches:
        raise RenderError("template `subagent_batches.enabled` must be absent; use HARTMESH_BATCHES")
    document["subagent_batches"] = {**batches, "enabled": batch_mode == "on"}
    connection_mode = environ.get(AGENT_CONNECTIONS_ENV, "on")
    if connection_mode not in {"on", "off"}:
        raise RenderError(f"{AGENT_CONNECTIONS_ENV} must be `on` or `off`")
    connections = _mapping(document.get("agent_connections", {}), "template `agent_connections`")
    document["agent_connections"] = {"packages": [], **connections, "enabled": connection_mode == "on"}
    _storage_sections(document, environ)
    _telegram_sections(document, environ)
    channel_verify = environ.get("HARTMESH_CHANNEL_VERIFY", "")
    if channel_verify not in ("", "on"):
        raise RenderError("HARTMESH_CHANNEL_VERIFY must be on or absent")
    if channel_verify:
        document.setdefault("product_pack", {})["channel_verification"] = True
    if "HARTMESH_MODEL_VERIFY" in environ:
        if environ["HARTMESH_MODEL_VERIFY"] != "on":
            raise RenderError("HARTMESH_MODEL_VERIFY must be on or absent")
        pack = document.setdefault("product_pack", {})
        pack["model_verification"] = True
    _connection_sign_in_section(document, environ)
    scheduler = _mapping(document.get("scheduler", {}), "template `scheduler`")
    document["scheduler"] = {**scheduler, "max_active_tasks_per_user": _select_bounded_count(environ, "HARTMESH_ACTIVE_SCHEDULED_TASKS_PER_USER", 100, 20)}

    problems: list[str] = []
    _credential_problems(document, (), problems)
    if problems:
        counted = ", ".join(f"{anchor}: {problems.count(anchor)}" for anchor in sorted(set(problems)))
        raise RenderError(
            f"credential fields must be environment references of the whole-string form $NAME, which the Gateway expands at start; a literal would be written into the generated config.yaml instead. Offending fields by entry: {counted}"
        )

    referenced: set[str] = set()
    # About is literal text even if its Markdown begins with a dollar sign.
    _references({**document, "ui": {key: value for key, value in ui.items() if key != "about_markdown"}}, referenced)
    if operator_models is not None:
        names = {model["name"] for model in operator_models}
        # A typo can repeat a credential. Check literals first (above), then
        # avoid including referenced values or key-like strings in the log.
        protected = {value for key, value in environ.items() if value and (key in referenced or _is_credential_field(key))}
        for index, model in enumerate(operator_models):
            for position, raw_name in enumerate(model.get("fallbacks", [])):
                name = raw_name.strip()
                if name not in names:
                    message = f"operator models[{index}].fallbacks[{position}] names an unknown model"
                    if policy["mode"] == "earlier form" and name.isprintable() and not name.lower().startswith(("sk-", "bearer ", "$")) and not any(value in name for value in protected):
                        message += f" {name!r}"
                    raise RenderError(message)
    missing = sorted(name for name in referenced if not _present(environ, name))
    if missing:
        raise RenderError(f"rendered config references unset environment variables: {missing}")
    return document, included


def bundle_report(document: Mapping[str, Any]) -> tuple[str, tuple[str, ...]]:
    """One summary line for the tenant bundle the rendered config names, and the problems the loader found.

    Counts and states only: what the operator wrote is theirs, and this line is
    journalled at every start.
    """

    section = document.get("tenant_bundle")
    path = section.get("path") if isinstance(section, Mapping) else None
    if not path:
        return "tenant bundle: none configured", ()
    # The Gateway's own loader, so what --check reports is what the Gateway reads.
    bundle = import_module("deerflow.config.tenant_bundle").load_tenant_bundle(path)
    if not bundle.present:
        return f"tenant bundle at {path}: unusable", bundle.problems
    starters = import_module("deerflow.config.starter_catalog").read_file(path, "customer")
    count = "none" if starters is None or starters.unreadable else len(starters.rows)
    summary = f"tenant bundle at {path}: company_name {'set' if bundle.company_name else 'unset'}; logo {'present' if bundle.logo else 'absent'}; starters {count}"
    faults = starters.problems if starters is not None else ()
    return summary, (*bundle.problems, *faults)


def pack_report(document: Mapping[str, Any]) -> tuple[str, str, list[str], tuple[str, ...]]:
    section = document.get("product_pack")
    path = section.get("path") if isinstance(section, Mapping) else None
    verification = document.get("connection_sign_in", {}).get("verification", False)
    catalogue = import_module("deerflow.mcp.service_catalog").load_service_pack(path, verification=verification)
    summary = import_module("deerflow.mcp.service_pack").pack_summary(catalogue)
    themes = import_module("deerflow.mcp.theme_pack").load_themes(path)
    apps = import_module("deerflow.config.channel_catalog").load_channels(path, bool(section and section.get("channel_verification")))
    prompt_root = os.environ.get(path[1:]) if isinstance(path, str) and path.startswith("$") else path
    prompts = import_module("deerflow.config.prompt_pack").read_prompts(prompt_root)
    lines = [*apps.lines(), *prompts.lines()]
    starters = import_module("deerflow.config.starter_catalog").read_file(path, "pack")
    if starters is not None and not starters.unreadable:
        lines = [*lines, f"starters in the pack: {len(starters.rows)}"]
    faults = starters.problems if starters is not None else ()
    if import_module("deerflow.config.synth_start").SYNTH_START_READY:
        tenant = document.get("tenant_bundle")
        lines = [*lines, *import_module("deerflow.config.job_catalog").report_lines(path, tenant.get("path") if isinstance(tenant, Mapping) else None, catalogue)]
    return summary, themes.summary(), lines, (*catalogue.report.problems, *themes.problems, *faults)


def render_text(template_text: str, fragments: tuple[Fragment, ...], environ: Mapping[str, str], *, inputs=None) -> tuple[str, tuple[Fragment, ...]]:
    """Render from template text to YAML text."""

    template = _mapping(yaml.safe_load(template_text), "template")
    document, included = render(template, fragments, environ, inputs=inputs)
    header = "# Rendered by the HartMesh compose profile at Gateway start. Do not edit:\n# the source is /opt/hartmesh/config.yaml plus /opt/hartmesh/providers.\n"
    return header + yaml.safe_dump(document, sort_keys=False, allow_unicode=True, width=200), included


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true", help="validate and write nothing")
    args = parser.parse_args(argv)
    if args.output is None and not args.check:
        parser.error("--output is required unless --check is given")
    try:
        fragments = load_catalog(args.catalog)
        rendered, included = render_text(args.template.read_text(encoding="utf-8"), fragments, os.environ)
    except (RenderError, OSError, yaml.YAMLError) as exc:
        print(f"render_config: refusing to render: {exc}", file=sys.stderr)
        return 1
    providers = ", ".join(sorted({fragment.env for fragment in included})) or "none"
    document = yaml.safe_load(rendered)
    policy = document["model_policy"]
    if policy["mode"] == "bundle":
        source = "bundled catalog"
    elif policy["mode"] == "earlier form":
        source = f"operator file {os.environ[MODELS_ENV].strip()}"
    else:
        source = "layered lists" if policy["customer"] else "shared list"
    budget = document["sandbox"]["ready_timeout"]
    slot_wait = document["sandbox"]["capacity_wait_timeout"]
    bundle_line, bundle_problems = bundle_report(document)
    for problem in bundle_problems:
        print(f"render_config: warning: tenant bundle: {problem}", file=sys.stderr)
    pack_line, theme_line, app_lines, pack_problems = pack_report(document)
    for line in app_lines:
        print(line)
    for problem in pack_problems:
        print(f"render_config: warning: {problem}", file=sys.stderr)
    removed = removed_keys_warning(os.environ)
    if removed is not None:
        print(f"render_config: warning: {removed}", file=sys.stderr)
    sign_in = select_sign_in(os.environ)
    sign_in_line = f"sign-in={sign_in}"
    if sign_in == "sign_on_only":
        access = sign_on_access(os.environ)
        membership = (", admission by claim" if access.get("access_claim") else "") + (", roles from claim" if access.get("access_roles") else "")
        sign_in_line += f" (provider {SIGN_ON_PROVIDER_ID}, callback https://{os.environ[PUBLIC_HOST_ENV].strip()}/api/v1/auth/callback/{SIGN_ON_PROVIDER_ID}{membership})"
    else:
        sign_in_line += f" (registration {select_local_registration(os.environ)})"
    summary = (
        f"models from {source}; egress={select_egress(os.environ)}; {storage_summary(document)}{telegram_summary(document, os.environ)}"
        f"{connection_summary(document, os.environ)}{sign_in_service_summary(os.environ)}{sign_in_line}; provider keys found: {providers}; "
        f"sandbox ready_timeout={budget}s, capacity_wait_timeout={slot_wait}s; {bundle_line}; {pack_line}"
    )
    if args.check:
        print(f"render_config: {args.template} renders ({summary})")
        print(theme_line)
        # Told here, before a start, and not at every start: the field changes nothing.
        unread = import_module("deerflow.config.model_lists").unread_fallbacks
        for name in policy.get("unread_fallbacks", ()):
            print(f"render_config: note: {unread(name)}")
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, prefix=".config.yaml.", delete=False)
    with handle:
        handle.write(rendered)
    os.chmod(handle.name, 0o640)
    os.replace(handle.name, args.output)
    print(f"render_config: wrote {args.output} ({summary})")
    print(theme_line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

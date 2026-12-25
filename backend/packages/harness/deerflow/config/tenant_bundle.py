"""The tenant bundle: what a deployment says about the company it serves.

One directory on the deployment's own disk, written by the operator and read
by independent consumers: sandboxes can mount it read-only for skills,
and the Gateway reads its generic branding and starters for legacy About
content and Home's starter grid. There is no second place a brand is written and nothing that copies
one into the other; the config carries one optional path and nothing else.

The generic layout is:

* ``brand.json`` -- ``company_name``, ``logo`` (a PNG or JPEG next to it),
  ``colors.primary`` and ``colors.secondary`` as ``#rrggbb``;
* ``provider.json`` -- optional service provider ``display_name`` and HTTPS
  ``support_url`` for provider support, separate from the customer brand;
* ``starters.json`` -- Home's starter list, the same shape ``ui.starters``
  takes in ``config.yaml`` and validated by the same rules, because it is the
  same list arriving from a different file;
* ``roles.json`` -- optional agent briefs, validated as ``ui.roles``;

Skills own additional resources and validation; this loader never enumerates them.

Every file is optional and a missing one is not a problem. A malformed one is
a *named* problem -- the file, the field and the rule, never the value, since
an operator's paste can put anything in any field and the problem line is
journalled -- and it degrades that field alone: a bad logo still leaves the
name, a bad starter list leaves the grid the config would have shown. Nothing
here can take a deployment down; ``render_config.py --check`` is where an
operator sees the problems before a start.

"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from deerflow.config.ui_config import RoleConfig, StarterConfig, UiConfig, first_control_or_reordering_character

logger = logging.getLogger(__name__)

#: The bundle accepts local raster logos only.
LOGO_SUFFIXES = frozenset({".png", ".jpg", ".jpeg"})

MAX_COMPANY_NAME_CHARS = 80
MAX_SUPPORT_URL_CHARS = 2048


class TenantBundleCompatibilityError(RuntimeError):
    """A retired setting that must be reported without echoing its input."""


def check_tenant_bundle_compatibility(settings: object) -> None:
    if not isinstance(settings, Mapping):
        return
    migration = (
        "Remove tenant_bundle.presentation and tenant_bundle.presentation_sha256. Remove report tenant projection mounts and unset "
        "HARTMESH_REPORT_TENANT_PRESENTATION and HARTMESH_REPORT_TENANT_SHA256. Supply brand.json and a PNG or JPEG logo, then restart every Gateway worker."
    )
    if "presentation_sha256" in settings:
        raise TenantBundleCompatibilityError(f"tenant_bundle.presentation_sha256 is no longer accepted. {migration}")
    if settings.get("presentation", "legacy") != "legacy":
        raise TenantBundleCompatibilityError(f"tenant_bundle.presentation only accepts legacy or may be omitted. {migration}")


class TenantBundleConfig(BaseModel):
    """Mounted resources for the workspace and reports."""

    model_config = ConfigDict(extra="forbid")

    path: str | None = Field(
        default=None,
        description="Directory for brand.json, provider.json, starters.json and roles.json. Sandboxes may mount it read-only at /mnt/tenant. Unset means no bundle.",
    )

    @model_validator(mode="before")
    @classmethod
    def accept_legacy_alias(cls, settings: object) -> object:
        # An incompatible deployment is reported directly. Pydantic otherwise
        # appends the supplied mapping to its validation diagnostic.
        check_tenant_bundle_compatibility(settings)
        if isinstance(settings, Mapping) and "presentation" in settings:
            return {key: value for key, value in settings.items() if key != "presentation"}
        return settings


@dataclass(frozen=True)
class TenantBundle:
    """What the bundle directory said, field by field, with every problem named."""

    path: Path | None
    #: Whether the directory is there and readable; False is one named problem and nothing else.
    present: bool
    company_name: str | None
    primary: str | None
    secondary: str | None
    #: Absolute path of a PNG or JPEG inside the bundle; None when there is no usable logo.
    logo: Path | None
    #: None when there is no usable starters.json; an empty tuple is a deliberate empty grid.
    starters: tuple[StarterConfig, ...] | None
    problems: tuple[str, ...]
    provider_name: str | None = None
    support_url: str | None = None
    roles: tuple[RoleConfig, ...] | None = None


EMPTY_BUNDLE = TenantBundle(path=None, present=False, company_name=None, primary=None, secondary=None, logo=None, starters=None, problems=())


def _unusable(root: Path, problem: str) -> TenantBundle:
    return TenantBundle(path=root, present=False, company_name=None, primary=None, secondary=None, logo=None, starters=None, problems=(problem,))


def load_tenant_bundle(path: str | Path | None) -> TenantBundle:
    """Read the bundle at ``path``; every field degrades on its own and every problem is named."""

    if path is None:
        return EMPTY_BUNDLE
    root = Path(path)
    problems: list[str] = []
    # Every stat, glob and read below is inside this guard: a directory the
    # Gateway's user cannot traverse (created as root without `-o 1000`) is a
    # named problem, not a traceback that takes the Gateway down at start.
    try:
        if not root.is_dir():
            return _unusable(root, "tenant bundle directory does not exist")
        company_name, primary, secondary, logo = _read_brand(root, problems)
        provider_name, support_url = _read_provider(root, problems)
        starters = _read_starters(root, problems)
        roles = _read_roles(root, problems)
    except OSError:
        return _unusable(root, "tenant bundle directory cannot be read")
    return TenantBundle(
        path=root,
        present=True,
        company_name=company_name,
        primary=primary,
        secondary=secondary,
        logo=logo,
        starters=starters,
        problems=tuple(problems),
        provider_name=provider_name,
        support_url=support_url,
        roles=roles,
    )


def _read_json(path: Path, problems: list[str]) -> object | None:
    """The parsed file, or None with the failure named; a file that is not there is silently None."""
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        problems.append(f"{path.name}: cannot be read")
        return None
    except (ValueError, UnicodeDecodeError, RecursionError):
        return _MALFORMED


_MALFORMED = object()


def _read_provider(root: Path, problems: list[str]) -> tuple[str | None, str | None]:
    data = _read_json(root / "provider.json", problems)
    if data is None:
        return None, None
    if data is _MALFORMED or not isinstance(data, dict):
        problems.append("provider.json: not a JSON object")
        return None, None
    name = data.get("display_name")
    if name is not None:
        if not isinstance(name, str) or any(0xD800 <= ord(c) <= 0xDFFF for c in name) or not name.strip() or len(name.strip()) > MAX_COMPANY_NAME_CHARS or first_control_or_reordering_character(name, allow_newlines=False) is not None:
            problems.append("provider.json: display_name must be one plain line of at most 80 characters")
            name = None
        else:
            name = name.strip()
    url = data.get("support_url")
    if url is not None and not _valid_support_url(url):
        problems.append("provider.json: support_url must be an HTTPS URL without credentials, whitespace or backslashes (at most 2048 characters)")
        url = None
    return name, url


def _valid_support_url(value: object) -> bool:
    if not isinstance(value, str) or any(0xD800 <= ord(c) <= 0xDFFF for c in value) or len(value) > MAX_SUPPORT_URL_CHARS or "\\" in value or any(char.isspace() for char in value):
        return False
    if first_control_or_reordering_character(value, allow_newlines=False) is not None:
        return False
    try:
        url = urlsplit(value)
        return url.scheme == "https" and bool(url.hostname) and url.username is None and url.password is None and "%" not in url.netloc and (url.port is None or 0 < url.port <= 65535)
    except ValueError:
        return False


def _read_brand(root: Path, problems: list[str]) -> tuple[str | None, str | None, str | None, Path | None]:
    data = _read_json(root / "brand.json", problems)
    if data is None:
        return None, None, None, None
    if data is _MALFORMED or not isinstance(data, dict):
        problems.append("brand.json: not a JSON object")
        return None, None, None, None

    company_name = _company_name(data.get("company_name"), problems)
    colors = data.get("colors")
    colors = colors if isinstance(colors, dict) else {}
    primary = _color("primary", colors.get("primary"), problems)
    secondary = _color("secondary", colors.get("secondary"), problems)
    logo = _logo(root, data.get("logo"), problems)
    return company_name, primary, secondary, logo


def _company_name(value: object, problems: list[str]) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        problems.append("brand.json: company_name must be text")
        return None
    name = value.strip()
    if not name:
        problems.append("brand.json: company_name is blank")
        return None
    if len(name) > MAX_COMPANY_NAME_CHARS:
        problems.append(f"brand.json: company_name is longer than {MAX_COMPANY_NAME_CHARS} characters")
        return None
    if first_control_or_reordering_character(name, allow_newlines=False) is not None:
        problems.append("brand.json: company_name must be one line without control or reordering characters")
        return None
    return name


def _color(field: str, value: object, problems: list[str]) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and len(value) == 7 and value[0] == "#" and all(char in "0123456789abcdefABCDEF" for char in value[1:]):
        return value
    problems.append(f"brand.json: colors.{field} is not a #rrggbb colour")
    return None


def _logo(root: Path, value: object, problems: list[str]) -> Path | None:
    if value is None or value == "":
        return None
    if isinstance(value, str):
        candidate = (root / value).resolve()
        if _inside(candidate, root.resolve()) and candidate.is_file() and candidate.suffix.lower() in LOGO_SUFFIXES:
            if os.access(candidate, os.R_OK):
                return candidate
            problems.append("brand.json: logo cannot be read")
            return None
    problems.append("brand.json: logo is not a PNG or JPEG file inside the bundle")
    return None


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _read_starters(root: Path, problems: list[str]) -> tuple[StarterConfig, ...] | None:
    data = _read_json(root / "starters.json", problems)
    # A document with a ``format`` is the newer list, which ``starter_catalog`` reads.
    if data is None or (isinstance(data, dict) and "format" in data):
        return None
    if data is _MALFORMED or not isinstance(data, list):
        problems.append("starters.json: not a JSON list")
        return None
    try:
        # The config's own rules -- ids, lengths, plain text, the cap, distinct
        # ids -- applied to the same list from a different file.
        resolved = UiConfig.model_validate({"starters": data}).starters
    except ValidationError as error:
        # Entry index, field and rule type only. Pydantic's `input` is the
        # operator's text, and so is an unknown key's name in `loc`, which is
        # why the location keeps only the index and a field the schema knows.
        problems.append(f"starters.json: {_starter_rules(error)}")
        return None
    return tuple(resolved)


def _starter_rules(error: ValidationError) -> str:
    """``<index>.<field>: <rule>`` per error, or ``<rule>`` for the list as a whole."""
    known = set(StarterConfig.model_fields)
    rules = []
    for item in error.errors(include_input=False, include_url=False):
        loc = ".".join(str(part) for part in item["loc"] if isinstance(part, int) or part in known)
        rules.append(f"{loc}: {item['type']}" if loc else item["type"])
    return "; ".join(rules)


def _read_roles(root: Path, problems: list[str]) -> tuple[RoleConfig, ...] | None:
    data = _read_json(root / "roles.json", problems)
    if data is None:
        return None
    if data is _MALFORMED or not isinstance(data, list):
        problems.append("roles.json: not a JSON list")
        return None
    try:
        resolved = UiConfig.model_validate({"roles": data}).roles
    except ValidationError as error:
        known = set(RoleConfig.model_fields)
        rules = []
        for item in error.errors(include_input=False, include_url=False):
            loc = ".".join(str(part) for part in item["loc"] if isinstance(part, int) or part in known)
            rules.append(f"{loc}: {item['type']}" if loc else item["type"])
        problems.append("roles.json: " + "; ".join(rules))
        return None
    return tuple(resolved)


_last_reported_problems: tuple[str, ...] | None = None


def configured_tenant_bundle(path: str | None) -> TenantBundle:
    """The bundle ``tenant_bundle.path`` names, its problems journalled once per change rather than per request.

    Both readers on the Gateway -- the features report and the logo route --
    go through here, so an operator's edit is read the same way by both.
    """
    global _last_reported_problems
    bundle = load_tenant_bundle(path)
    if bundle.problems != _last_reported_problems:
        _last_reported_problems = bundle.problems
        for problem in bundle.problems:
            logger.warning("tenant bundle: %s", problem)
    return bundle

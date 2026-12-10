"""Service definitions used by the Gateway to connect outside accounts."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator, model_validator
from pydantic_core import PydanticCustomError

logger = logging.getLogger("deerflow.mcp.service_connections")
_PACKAGED = Path(__file__).with_name("service_catalog.json")
_ID = r"^[a-z0-9][a-z0-9-]{0,39}$"
_DNS_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
_PROTECTED_PARAMS = {"response_type", "client_id", "redirect_uri", "scope", "state", "code_challenge", "code_challenge_method", "resource", "response_mode"}
_REGISTRATION_FIELDS = ("client", "authorization_endpoint", "token_endpoint", "registration_endpoint", "revocation_endpoint", "token_endpoint_auth_method")
Identifier = Annotated[str, Field(pattern=_ID)]
ShortText = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[^\r\n]+$")]
ToolName = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+$")]
ToolList = Annotated[tuple[ToolName, ...], Field(min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class LocalizedText(_Model):
    en: str
    zh: str


class LocalizedLine(LocalizedText):
    en: ShortText
    zh: ShortText


class AccountLabel(_Model):
    source: Literal["id-token"] = Field(alias="from")
    claim: Annotated[str, Field(min_length=1)]


class ConnectionKinds(_Model):
    personal: Literal["sign-in"] | None
    company: Literal["sign-in", "key"] | None


class ConnectionTools(_Model):
    personal: ToolList | None
    company: ToolList | None
    shared_synth: ToolList | None


class KeyField(_Model):
    name: Annotated[str, Field(pattern=r"^[a-z_]{1,32}$")]
    label: LocalizedLine
    header: Annotated[str, Field(pattern=r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")]
    prefix: Annotated[str, Field(pattern=r"^[ -~]*$")]
    secret: Annotated[bool, Field(strict=True)]


def _inconsistent(field: str) -> PydanticCustomError:
    return PydanticCustomError("inconsistent_field", "Inconsistent catalogue field", {"field": field})


class ServiceDisplay(_Model):
    category: Identifier | None = None
    picture: str | None = None
    glyph: str | None = None
    note: LocalizedText | None = None
    limit_notes: dict[str, LocalizedText] = Field(default_factory=dict)
    key_help: dict[str, LocalizedText] = Field(default_factory=dict)


class SetupStep(_Model):
    text: LocalizedText
    return_address: bool
    link: str | None


class SetupGuide(_Model):
    steps: tuple[SetupStep, ...]
    note: LocalizedText | None = None


class ServiceClientDisplay(_Model):
    vendor: str | None = None
    guide: SetupGuide | None = None
    disconnect_note: dict[str, LocalizedText] = Field(default_factory=dict)


class ServiceCategory(_Model):
    id: Identifier
    name: LocalizedText


@dataclass(frozen=True)
class PackReport:
    source: str | None
    state: Literal["none", "unreadable", "ready"] = "none"
    revision: str | None = None
    digest: str | None = None
    left_out: tuple[tuple[str, str], ...] = ()
    problems: tuple[str, ...] = ()
    pictures: tuple[str, ...] = ()


@dataclass(frozen=True)
class ServicePicture:
    path: Path
    media_type: str
    digest: bytes
    size: int
    modified_ns: int
    device: int
    inode: int

    @property
    def token(self) -> str:
        return self.digest.hex()[:8]


class ServiceEntry(_Model):
    id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=60)]
    description: LocalizedLine
    category: Identifier | None = None
    icon: Identifier | None = None
    display: ServiceDisplay = Field(default_factory=ServiceDisplay)
    mcp_url: str
    transport: Literal["http"] = "http"
    client_key: Identifier
    client: Literal["registered", "provided"] | None = None
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None
    registration_endpoint: str | None = None
    revocation_endpoint: str | None = None
    token_endpoint_auth_method: Literal["none", "client_secret_post"] | None = None
    scopes: tuple[Annotated[str, Field(min_length=1, max_length=200, pattern=r"^\S+$")], ...] = ()
    authorize_params: dict[str, str] = Field(default_factory=dict)
    resource: str | None = None
    issuer: str | None = None
    account_label: AccountLabel | None = None
    kinds: ConnectionKinds
    key_fields: tuple[KeyField, ...] | None = None
    tools: ConnectionTools
    setup_guide: Identifier | None = None
    verified: str | None = None

    @field_validator("mcp_url", "authorization_endpoint", "token_endpoint", "registration_endpoint", "revocation_endpoint", "resource", "issuer")
    @classmethod
    def fixed_https_address(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        host = parts.hostname or ""
        if parts.scheme != "https" or parts.username is not None or "#" in value or "\\" in value or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError("Expected a fixed HTTPS address")
        if "." not in host or len(host) > 253 or not all(_DNS_LABEL.fullmatch(label) for label in host.split(".")):
            raise ValueError("Expected a DNS name")
        try:
            ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("Expected a DNS name")
        if re.fullmatch(r"[0-9]+|0[xX][0-9a-fA-F]*", host.rsplit(".", 1)[-1]) or parts.port == 0:
            raise ValueError("Invalid host or port")
        if info.field_name in {"mcp_url", "token_endpoint", "registration_endpoint", "revocation_endpoint"} and "?" in value:
            raise ValueError("Unexpected query")
        return value

    @field_validator("verified")
    @classmethod
    def verified_day(cls, value: str | None) -> str | None:
        if value is not None and date.fromisoformat(value).isoformat() != value:
            raise ValueError("Expected a calendar date")
        return value

    @model_validator(mode="after")
    def validate_connection_kinds(self) -> ServiceEntry:
        if not (self.kinds.personal or self.kinds.company):
            raise _inconsistent("kinds")
        sign_in = "sign-in" in (self.kinds.personal, self.kinds.company)
        for field in ("client", "authorization_endpoint", "token_endpoint", "token_endpoint_auth_method"):
            if (getattr(self, field) is not None) != sign_in:
                raise _inconsistent(field)
        if (self.client == "registered") != (self.registration_endpoint is not None):
            raise _inconsistent("registration_endpoint")
        if (self.client == "registered") != (self.token_endpoint_auth_method == "none"):
            raise _inconsistent("token_endpoint_auth_method")
        if self.icon is not None and (self.client == "provided") != (self.setup_guide is not None):
            raise _inconsistent("setup_guide")
        if self.authorize_params.keys() & _PROTECTED_PARAMS:
            raise _inconsistent("authorize_params")
        if self.account_label is not None and "openid" not in self.scopes:
            raise _inconsistent("account_label")
        if self.kinds.company == "key":
            if not self.key_fields or len({f.name for f in self.key_fields}) != len(self.key_fields) or len({f.header.lower() for f in self.key_fields}) != len(self.key_fields):
                raise _inconsistent("key_fields")
        elif self.key_fields is not None:
            raise _inconsistent("key_fields")
        if self.kinds.personal is None and (self.tools.personal is not None or self.tools.shared_synth is not None):
            raise _inconsistent("tools")
        if self.kinds.company is None and self.tools.company is not None:
            raise _inconsistent("tools")
        return self


class ServiceCatalog:
    def __init__(self, valid: list[ServiceEntry], invalid_ids: tuple[str, ...], *, verification: bool):
        self._valid = {entry.id: entry for entry in valid}
        self._offered = {key: entry for key, entry in self._valid.items() if entry.verified or verification}
        self.invalid_ids = invalid_ids
        self.report = PackReport(None)
        self.categories: tuple[ServiceCategory, ...] = ()
        self._clients: dict[str, ServiceClientDisplay] = {}
        self._pictures: dict[str, ServicePicture] = {}
        self.packaged = False

    def picture(self, service_id: str) -> ServicePicture | None:
        return self._pictures.get(service_id)

    def picture_url(self, service_id: str) -> str | None:
        picture = self.picture(service_id)
        return f"/api/connections/{service_id}/picture?v={picture.token}" if picture else None

    def client_display(self, client_key: str) -> ServiceClientDisplay:
        return self._clients.get(client_key, ServiceClientDisplay()).model_copy(deep=True)

    @property
    def catalogue_state(self) -> str:
        return "ready" if self.packaged else self.report.state

    def entry(self, service_id: str) -> ServiceEntry | None:
        entry = self._offered.get(service_id)
        return entry.model_copy(deep=True) if entry is not None else None

    def entries(self) -> tuple[ServiceEntry, ...]:
        return tuple(entry.model_copy(deep=True) for entry in self._offered.values())

    def valid_entries(self) -> tuple[ServiceEntry, ...]:
        """All structurally valid definitions, including entries awaiting verification."""
        return tuple(entry.model_copy(deep=True) for entry in self._valid.values())


def _entry_id(raw: object) -> str:
    identifier = raw.get("id") if isinstance(raw, dict) else None
    return identifier if isinstance(identifier, str) and re.fullmatch(_ID, identifier) else "<unknown>"


@lru_cache(maxsize=8)
def load_service_catalog(*, verification: bool = False, path: Path = _PACKAGED) -> ServiceCatalog:
    """Load the packaged catalogue. Tests can supply their own fixture path."""
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("services"), list):
        raise ValueError("Unsupported service catalogue format")
    definitions = document["services"]
    counts = Counter(_entry_id(raw) for raw in definitions)
    valid = []
    invalid = {}
    groups = defaultdict(list)
    for raw in definitions:
        identifier = _entry_id(raw)
        if isinstance(raw, dict) and isinstance(raw.get("client_key"), str) and re.fullmatch(_ID, raw["client_key"]):
            groups[raw["client_key"]].append(raw)
        try:
            entry = ServiceEntry.model_validate(raw)
        except ValidationError as exc:
            error = exc.errors(include_input=False, include_url=False)[0]
            location = error["loc"]
            field = location[0] if location and location[0] in ServiceEntry.model_fields else error.get("ctx", {}).get("field", "entry")
            invalid[identifier] = field
            continue
        if counts[identifier] > 1:
            invalid[identifier] = "id"
            continue
        valid.append(entry)
    for siblings in groups.values():
        for field in _REGISTRATION_FIELDS:
            if any(sibling.get(field) != siblings[0].get(field) for sibling in siblings[1:]):
                invalid.update((_entry_id(sibling), field) for sibling in siblings)
                break
    for identifier, field in invalid.items():
        logger.warning("connections: catalogue entry %s left out: %s is invalid", identifier, field)
    return ServiceCatalog([entry for entry in valid if entry.id not in invalid], tuple(invalid), verification=verification)


def load_service_pack(path: str | Path | None, *, verification: bool = False) -> ServiceCatalog:
    """Read a directory without enabling the legacy packaged fallback."""
    from deerflow.mcp.service_pack import read_service_pack

    return read_service_pack(path, verification=verification)


_configured: ServiceCatalog | None = None
_empty = ServiceCatalog([], (), verification=False)
_current: ServiceCatalog | None = None
_catalogue_lock = Lock()


def configured_service_catalog(config, *, verification: bool, packaged_loader) -> ServiceCatalog:
    path = getattr(getattr(config, "product_pack", None), "path", None)
    # Utility and test configurations without a pack can still select either
    # verification view. The Gateway publishes the one it actually uses.
    if path is None:
        return catalogue_with_fallback(None, verification=verification, packaged_loader=packaged_loader)
    global _configured
    with _catalogue_lock:
        if _configured is None:
            _configured = catalogue_with_fallback(path, verification=verification, packaged_loader=packaged_loader)
        return _configured


def current_service_catalog() -> ServiceCatalog:
    return _current if _current is not None else _empty


def reserved_catalogue() -> ServiceCatalog:
    # Standalone configuration writers retain the shipped reservations. The
    # running Gateway always uses its registered startup snapshot.
    return _current if _current is not None else load_service_catalog()


def set_current_service_catalog(catalogue: ServiceCatalog | None) -> ServiceCatalog | None:
    global _current
    previous, _current = _current, catalogue
    return previous


def reset_configured_service_catalog() -> None:
    global _configured
    with _catalogue_lock:
        _configured = None


def catalogue_with_fallback(path: str | Path | None, *, verification: bool, packaged_loader=load_service_catalog) -> ServiceCatalog:
    catalogue = load_service_pack(path, verification=verification)
    if catalogue.report.state != "none":
        return catalogue
    legacy = packaged_loader(verification=verification)
    catalogue = ServiceCatalog(list(legacy.valid_entries()), legacy.invalid_ids, verification=verification)
    catalogue.report = PackReport(str(path) if path else None)
    catalogue.packaged = True
    catalogue.categories = tuple(
        ServiceCategory(id=identifier, name=LocalizedText(en=en, zh=zh))
        for identifier, en, zh in (
            ("mail-and-calendar", "Mail and calendar", "邮件和日历"),
            ("crm", "Customers and sales", "客户和销售"),
            ("documents", "Documents and notes", "文档和笔记"),
            ("projects", "Projects and tasks", "项目和任务"),
            ("design", "Design", "设计"),
            ("payments", "Payments", "付款"),
            ("marketing", "Marketing", "营销"),
        )
    )
    return catalogue

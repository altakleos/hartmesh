"""Service definitions used by the Gateway to connect outside accounts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from ipaddress import ip_address
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator
from pydantic_core import PydanticCustomError

_ID = r"^[a-z0-9][a-z0-9-]{0,39}$"
_DNS_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
_PROTECTED_PARAMS = {"response_type", "client_id", "redirect_uri", "scope", "state", "code_challenge", "code_challenge_method", "resource", "response_mode"}
_REGISTRATION_FIELDS = ("client", "authorization_endpoint", "token_endpoint", "registration_endpoint", "revocation_endpoint", "token_endpoint_auth_method")
Identifier = Annotated[str, Field(pattern=_ID)]
ShortText = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[^\r\n]+$")]
TOOL_NAME = re.compile(r"[A-Za-z0-9_-]+")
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


class ServiceActions(_Model):
    """The service's tools as the provider sorted them on that day. Treat one that neither names as critical."""

    critical: ToolList
    ordinary: ToolList
    sorted: str


class ChoiceWords(_Model):
    name: LocalizedText
    text: LocalizedText


class ServiceChoices(_Model):
    """How the two ways to use a service with critical tools are called."""

    model_config = ConfigDict(populate_by_name=True)

    without: ChoiceWords
    with_: ChoiceWords = Field(alias="with")
    note: LocalizedText | None = None


GENERAL_CHOICES = ServiceChoices(
    without=ChoiceWords(
        name=LocalizedText(en="Limited", zh="受限"),
        text=LocalizedText(en="{product} holds some actions back, such as those that reach other people.", zh="{product} 会阻止部分操作，例如会影响到其他人的操作。"),
    ),
    with_=ChoiceWords(
        name=LocalizedText(en="Everything", zh="全部"),
        text=LocalizedText(en="It can do everything {service} offers.", zh="它可以使用 {service} 提供的所有功能。"),
    ),
)


class ServiceDisplay(_Model):
    category: Identifier | None = None
    picture: str | None = None
    glyph: str | None = None
    note: LocalizedText | None = None
    limit_notes: dict[str, LocalizedText] = Field(default_factory=dict)
    key_help: dict[str, LocalizedText] = Field(default_factory=dict)
    # Always there for a service with ``actions``, never without.
    choices: ServiceChoices | None = None


class SetupStep(_Model):
    text: LocalizedText
    return_address: bool
    link: str | None


class SetupGuide(_Model):
    steps: tuple[SetupStep, ...]
    note: LocalizedText | None = None


class CountedText(_Model):
    """A sentence about ``{n}`` things, with an optional form for exactly one."""

    one: LocalizedText | None = None
    other: LocalizedText

    def for_count(self, n: int) -> LocalizedText:
        return self.one if n == 1 and self.one is not None else self.other


class ServiceOmitted(_Model):
    """The list in an answer that counts held-back items, and the sentences for it."""

    field: str
    reason: str
    count: str
    reasons: dict[str, CountedText] = Field(default_factory=dict)
    other: CountedText
    admin: LocalizedText | None = None


class BlockedMatch(_Model):
    text_starts: tuple[str, ...] = ()
    codes: tuple[int, ...] = ()


class ServiceBlockRule(_Model):
    """How the service marks an action its administrator blocked."""

    match: BlockedMatch
    admin: LocalizedText


class SharedApp(_Model):
    """The provider's own app at a vendor, used through the provider's sign-in service."""

    verified: str | None = None
    trouble: LocalizedText | None = None
    # Present in a work account's ``id_token`` only.
    work_account_claim: str | None = None


class ServiceClientDisplay(_Model):
    shared: SharedApp | None = None
    vendor: str | None = None
    guide: SetupGuide | None = None
    disconnect_note: dict[str, LocalizedText] = Field(default_factory=dict)
    blocked: ServiceBlockRule | None = None
    approvals_address: str | None = None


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
    # Read from a pack only once ``synth_start`` is open.
    actions: ServiceActions | None = None
    verified: str | None = None
    omitted: ServiceOmitted | None = None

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
        self.verification = verification
        self.sign_in_address: str | None = None
        self.report = PackReport(None)
        self.categories: tuple[ServiceCategory, ...] = ()
        self._clients: dict[str, ServiceClientDisplay] = {}
        self._pictures: dict[str, ServicePicture] = {}
        self.descriptions = {}
        self.description_faults: set[str] = set()
        self.item_versions = {}
        self.reviews = {}
        self.review_faults: set[str] = set()

    def review_changes(self, previous) -> list[str]:
        from deerflow.mcp.tool_reviews import review_changes

        return review_changes(self.reviews, previous.reviews)

    def picture(self, service_id: str) -> ServicePicture | None:
        return self._pictures.get(service_id)

    def picture_url(self, service_id: str) -> str | None:
        picture = self.picture(service_id)
        return f"/api/connections/{service_id}/picture?v={picture.token}" if picture else None

    def client_display(self, client_key: str) -> ServiceClientDisplay:
        return self._clients.get(client_key, ServiceClientDisplay()).model_copy(deep=True)

    def shared_apps(self) -> dict[str, SharedApp]:
        """The provider's apps the pack holds, by client key, offered or not."""
        return {key: client.shared for key, client in sorted(self._clients.items()) if client.shared is not None}

    @property
    def catalogue_state(self) -> str:
        return self.report.state

    def with_origin(self, entry: ServiceEntry, origin: str) -> ServiceEntry | None:
        """The entry as the ``own`` or the ``provider``'s app uses it, or None where that app is not there.

        With the provider's app the sign-in service stands in the vendor's
        place. It cancels nothing and knows the vendor's extra parameters.
        """
        if origin == "own":
            return entry
        app = self._clients.get(entry.client_key, ServiceClientDisplay()).shared
        if entry.client != "provided" or self.sign_in_address is None or app is None or not (app.verified or self.verification):
            return None
        address = f"{self.sign_in_address}/{entry.client_key}"
        return entry.model_copy(
            update={"authorization_endpoint": f"{address}/authorize", "token_endpoint": f"{address}/token", "issuer": self.sign_in_address, "revocation_endpoint": None, "authorize_params": {}, "resource": None},
            deep=True,
        )

    def entry(self, service_id: str, origin: str = "own") -> ServiceEntry | None:
        """A reader of a connection or a pending sign-in passes its ``client_origin``."""
        entry = self._offered.get(service_id)
        return self.with_origin(entry.model_copy(deep=True), origin) if entry is not None else None

    def description_changes(self, previous) -> list[str]:
        changes = []
        for name in sorted(self.descriptions.keys() | previous.descriptions.keys()):
            current = self.descriptions.get(name)
            old = previous.descriptions.get(name)
            if current is None or old is None:
                action = "removed" if current is None else "added"
                changes.append(f"{name}: tool descriptions {action}")
            else:
                if old.coverage != current.coverage:
                    changes.append(f"{name}: tool coverage changed")
                if old.trust != current.trust:
                    changes.append(f"{name}: tool trust changed")
        for name in sorted(self.item_versions.keys() | previous.item_versions.keys()):
            if self.item_versions.get(name) != previous.item_versions.get(name):
                action = "removed" if name not in self.item_versions else "added" if name not in previous.item_versions else "changed"
                changes.append(f"{name}: item conditions {action}")
        return changes[:100] + ([f"{len(changes) - 100} more changes"] if len(changes) > 100 else [])

    def entries(self) -> tuple[ServiceEntry, ...]:
        return tuple(entry.model_copy(deep=True) for entry in self._offered.values())

    def valid_entries(self) -> tuple[ServiceEntry, ...]:
        """All structurally valid definitions, including entries awaiting verification."""
        return tuple(entry.model_copy(deep=True) for entry in self._valid.values())


def load_service_pack(path: str | Path | None, *, verification: bool = False) -> ServiceCatalog:
    """Read the installation's service pack."""
    from deerflow.mcp.service_pack import read_service_pack

    return read_service_pack(path, verification=verification)


_configured: ServiceCatalog | None = None
_empty = ServiceCatalog([], (), verification=False)
_current: ServiceCatalog | None = None
_catalogue_lock = Lock()


def configured_service_catalog(config, *, verification: bool) -> ServiceCatalog:
    path = getattr(getattr(config, "product_pack", None), "path", None)
    if path is None:
        return _empty
    global _configured
    with _catalogue_lock:
        if _configured is None:
            _configured = load_service_pack(path, verification=verification)
        return _configured


def current_service_catalog() -> ServiceCatalog:
    return _current if _current is not None else _empty


def reserved_catalogue() -> ServiceCatalog:
    return current_service_catalog()


def set_current_service_catalog(catalogue: ServiceCatalog | None) -> ServiceCatalog | None:
    global _current
    previous, _current = _current, catalogue
    return previous


def reset_configured_service_catalog() -> None:
    global _configured
    with _catalogue_lock:
        _configured = None

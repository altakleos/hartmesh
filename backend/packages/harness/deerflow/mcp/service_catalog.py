"""Packaged service definitions used by the Gateway to connect outside accounts."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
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
    label: LocalizedText
    header: Annotated[str, Field(pattern=r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")]
    prefix: Annotated[str, Field(pattern=r"^[ -~]*$")]
    secret: Annotated[bool, Field(strict=True)]


def _inconsistent(field: str) -> PydanticCustomError:
    return PydanticCustomError("inconsistent_field", "Inconsistent catalogue field", {"field": field})


class ServiceEntry(_Model):
    id: Identifier
    name: Annotated[str, Field(min_length=1, max_length=60)]
    description: LocalizedText
    category: Literal["mail-and-calendar", "crm", "documents", "projects", "design", "payments", "marketing"]
    icon: Annotated[str, Field(pattern=r"^[a-z0-9-]{1,40}$")]
    mcp_url: str
    transport: Literal["http"]
    client_key: Identifier
    client: Literal["registered", "provided"] | None
    authorization_endpoint: str | None
    token_endpoint: str | None
    registration_endpoint: str | None
    revocation_endpoint: str | None
    token_endpoint_auth_method: Literal["none", "client_secret_post"] | None
    scopes: tuple[Annotated[str, Field(min_length=1, max_length=200, pattern=r"^\S+$")], ...]
    authorize_params: dict[str, str]
    resource: str | None
    issuer: str | None
    account_label: AccountLabel | None
    kinds: ConnectionKinds
    key_fields: tuple[KeyField, ...] | None
    tools: ConnectionTools
    setup_guide: Identifier | None
    verified: str | None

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
        if (self.client == "provided") != (self.setup_guide is not None):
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

"""Public fields and fixed errors for the administrator's search settings."""

from contextlib import contextmanager
from typing import Literal, Never

from fastapi import HTTPException
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from app.gateway.provider_keys import company
from app.gateway.provider_keys.service import KEY_MAX_LENGTH
from deerflow.mcp.service_catalog import Identifier

_SLUG = TypeAdapter(Identifier)
_ERRORS = {"key_refused": 422, "at_limit": 422, "not_answering": 422, "slow": 422, "invalid_key": 422, "stale": 409, "too_many": 429, "not_administrator": 403}


class _Found(BaseModel):
    en: str
    zh: str


class _Entry(BaseModel):
    id: str
    name: str
    picture: str | None


class _Row(_Entry):
    source: Literal["builtin", "provider", "company"]
    state: Literal["working", "at_limit", "refused", "not_answering", "needs_replacing"]
    since: str | None
    last_four: str | None = Field(default=None, min_length=4, max_length=4)
    added_by: str | None = None
    added_at: str | None = None
    found: _Found | None = None
    page: str | None = None
    web_fetch: bool = False


class _Offer(_Entry):
    verified: str | None
    found: _Found | None
    page: str | None
    web_fetch: bool


class _View(BaseModel):
    version: int
    chosen: str
    provider_keeps_keys: bool
    problem: str | None
    by: str | None
    at: str | None
    after_removal: str
    rows: list[_Row]
    offers: list[_Offer]


def public_view(data):
    """Allow only display fields, including within each row and offer."""
    return _View.model_validate(data).model_dump(exclude_unset=True)


def reject(code: str, status: int = 422) -> Never:
    raise HTTPException(status, detail={"code": code}) from None


@contextmanager
def service(request):
    active = getattr(request.app.state, "search_service", None)
    if active is None:
        reject("unavailable", 503)
    try:
        yield active
    except company.Conflict as exc:
        # A service error may carry private facts or diagnostics.
        code = str(exc)
        if code in _ERRORS:
            reject(code, _ERRORS[code])
        reject("invalid")
    except Exception:
        reject("unavailable", 503)


def valid_slug(value: str) -> bool:
    try:
        _SLUG.validate_python(value)
    except ValidationError:
        return False
    return True


def change_fields(data):
    action, identifier, version = data["action"], data["id"], data["version"]
    if type(version) is not int or version < 0 or not isinstance(identifier, str):
        reject("invalid")
    if action not in ("choose", "check", "add", "replace", "remove"):
        reject("invalid")
    if action == "add":
        if not valid_slug(identifier):
            reject("invalid")
    elif identifier == "builtin":
        if action not in ("choose", "check"):
            reject("invalid")
    else:
        source, _, slug = identifier.partition(":")
        allowed = ("company", "provider") if action in ("choose", "check") else ("company",)
        if source not in allowed or not valid_slug(slug):
            reject("invalid")
    key = data.get("key")
    if action in ("add", "replace"):
        if not isinstance(key, str) or not key.isascii() or not key.isprintable() or " " in key or not 1 <= len(key) <= KEY_MAX_LENGTH:
            reject("invalid_key")
    elif "key" in data:
        reject("invalid")
    return action, identifier, version, key

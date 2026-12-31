"""Bounded server discovery. Continuations are private to one search and credential view."""

import base64
import hashlib
import hmac
import json
import re
from datetime import UTC
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from babel.dates import get_month_names
from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.gateway.auth.config import existing_signing_key

Group = Literal["recent", "chats", "tasks", "files", "people"]


def words(value):
    return tuple(dict.fromkeys(item.casefold() for item in re.split(r"[\s._-]+", value) if item))


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: str = Field(default="", max_length=256)
    locale: Literal["en-US", "zh-CN"]
    time_zone: str = Field(min_length=1, max_length=100)
    group: Group | None = None
    cursor: str | None = Field(default=None, max_length=16384)
    limit: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def scope(self):
        if self.cursor is not None and self.group is None:
            raise ValueError("Choose a group for this position")
        if self.group is not None and (self.group == "recent") == bool(words(self.query)):
            raise ValueError("Choose a group for this query")
        return self


def _cipher():
    key = existing_signing_key()
    if not key:
        raise HTTPException(503, "Search positions are unavailable")
    return Fernet(base64.urlsafe_b64encode(hmac.digest(key.encode(), b"discovery-v1", hashlib.sha256)))


class View:
    def __init__(self, request, body, seconds=900):
        self.seconds = seconds
        self.terms = words(body.query)
        try:
            self.zone = ZoneInfo(body.time_zone)
        except (ValueError, ZoneInfoNotFoundError):
            raise HTTPException(422, "Unknown time zone") from None
        self.months = get_month_names(locale=body.locale.replace("-", "_"))
        state = request.state
        fields = [str(state.auth.user.id), getattr(state, "auth_source", None), state.auth.user.system_role, sorted(state.auth.permissions), body.query, body.locale, body.time_zone]
        self.scope = hashlib.sha256(json.dumps(fields).encode()).hexdigest()

    def date(self, value):
        local = (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(self.zone)
        return self.months[local.month].casefold(), str(local.year)

    def seal(self, group, position):
        raw = json.dumps([self.scope, group, position], separators=(",", ":"), allow_nan=False)
        encrypted = _cipher().encrypt(raw.encode()).decode()
        if len(encrypted) > 16384:
            raise HTTPException(503, "Search position exceeds the available space")
        return encrypted

    def open(self, group, token):
        try:
            if base64.urlsafe_b64encode(base64.urlsafe_b64decode(token)).decode() != token:
                raise ValueError
            view, kind, value = json.loads(_cipher().decrypt(token.encode(), ttl=self.seconds))
            if view != self.scope or kind != group:
                raise ValueError
            return value
        except (InvalidToken, ValueError):
            raise HTTPException(409, "Start the search again") from None

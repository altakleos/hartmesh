"""What a sign-in needs of this installation, and how it identifies itself to the provider's sign-in service."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .credentials_key import CREDENTIALS_KEY_ENV_VAR, credentials_key_is_unreadable

ID_ENV = "HARTMESH_SIGN_IN_SERVICE_ID"
SECRET_ENV = "HARTMESH_SIGN_IN_SERVICE_SECRET"
WRAPPING_KEY_ENV = "HARTMESH_PROVIDER_KEYS_SECRET"
PREVIOUS_WRAPPING_KEY_ENV = "HARTMESH_PROVIDER_KEYS_SECRET_PREVIOUS"
# A secret short enough to type is short enough to guess; `openssl rand -base64 32` gives 44.
WRAPPING_KEY_MIN_LENGTH = 32
# Both travel in an Authorization header, where a colon ends the ID.
_ID = re.compile(r"[!-9;-~]{1,255}")
_SECRET = re.compile(r"[!-~]{1,1000}")
_WRAPPING_KEY = re.compile(rf".{{{WRAPPING_KEY_MIN_LENGTH},}}", re.DOTALL)


def _read(environ, name, shape):
    value = environ.get(name, "").strip()
    if not value:
        return None, "missing"
    return (value, "set") if shape.fullmatch(value) else (None, "unreadable")


@dataclass(frozen=True)
class SignInServiceSettings:
    client_id: str | None = field(default=None, repr=False)
    client_secret: str | None = field(default=None, repr=False)
    id_state: str = "missing"
    secret_state: str = "missing"

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> SignInServiceSettings:
        client_id, id_state = _read(environ, ID_ENV, _ID)
        client_secret, secret_state = _read(environ, SECRET_ENV, _SECRET)
        return cls(client_id, client_secret, id_state, secret_state)

    @property
    def missing(self) -> tuple[str, ...]:
        return tuple(f"{name} {state}" for name, state in (("ID", self.id_state), ("secret", self.secret_state)) if state != "set")


def return_address(base) -> str | None:
    """Where a browser comes back to from a sign-in, or None without a public host name."""
    if not isinstance(base, str):
        return None
    try:
        parts = urlsplit(base)
        host = parts.hostname or ""
    except ValueError:
        return None
    if (
        parts.scheme != "https"
        or parts.netloc.lower() != host
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or len(host) > 253
        or "." not in host
        or not re.search("[a-z]", host)
        or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in host.split("."))
    ):
        return None
    return f"https://{host}/api/connections/callback"


def missing_for_chat_app(config, environ: Mapping[str, str]) -> tuple[str, ...]:
    """What this installation lacks to add the provider's app for a chat service, in the operator's words.

    The rest is the pack's: the address, the test day and the permissions.
    """
    missing = [*SignInServiceSettings.from_environ(environ).missing]
    for name in (WRAPPING_KEY_ENV, PREVIOUS_WRAPPING_KEY_ENV):
        _, state = _read(environ, name, _WRAPPING_KEY)
        if state == "unreadable" or (state == "missing" and name == WRAPPING_KEY_ENV):
            missing.append(f"{name} {state}")
    if credentials_key_is_unreadable(environ):
        missing.append(f"{CREDENTIALS_KEY_ENV_VAR} unreadable")
    if return_address(getattr(getattr(config, "connection_sign_in", None), "public_base_url", None)) is None:
        missing.append("HARTMESH_PUBLIC_HOST is not a public host name")
    if getattr(getattr(config, "database", None), "backend", None) not in ("sqlite", "postgres"):
        missing.append("the database is neither PostgreSQL nor SQLite")
    return tuple(missing)

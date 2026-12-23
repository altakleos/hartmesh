"""How this installation identifies itself to the provider's sign-in service, and what the operator reads about it."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from deerflow.mcp import service_catalog
from deerflow.mcp.service_catalog import ServiceCatalog, SharedApp

ID_ENV = "HARTMESH_SIGN_IN_SERVICE_ID"
SECRET_ENV = "HARTMESH_SIGN_IN_SERVICE_SECRET"
# Both travel in an Authorization header, where a colon ends the ID.
_ID = re.compile(r"[!-9;-~]{1,255}")
_SECRET = re.compile(r"[!-~]{1,1000}")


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


def _app(key: str, app: SharedApp, catalogue: ServiceCatalog, faults: str, word: tuple[str, str] | None, in_use: str | None):
    tested = f"tested {app.verified}" if app.verified else "not tested yet"
    offered = False
    if not service_catalog.PROVIDER_APPS_READY:
        line = f"{key}: the pack has the provider's app ({tested}); this release does not offer it"
    elif faults:
        line = f"{key}: the provider's app ({tested}) is not offered: {faults}"
    elif not app.verified and not catalogue.verification:
        line = f"{key}: the provider's app is not offered until tested"
    else:
        offered = True
        line = f"{key}: the provider's app is offered ({tested})" + (f"; the sign-in service last said {word[0]} at {word[1]}" if word else "")
        line += {None: "", "own": "; new sign-ins use the company's own app", "provider": "; new sign-ins use it"}[in_use]
    known = {**({"state": word[0], "state_at": word[1]} if word else {}), **({"in_use": in_use} if in_use else {})} if offered else {}
    return {"client_key": key, "verified": app.verified, "offered": offered, **known}, line


def sign_in_service_report(catalogue: ServiceCatalog, settings: SignInServiceSettings, words: Mapping[str, tuple[str, str]] | None = None, in_use: Mapping[str, str] | None = None) -> dict | None:
    """Which of address, ID, secret and apps are there; nothing where there is none of them.

    ``words``: the last one for each app, and when. ``in_use``: whose app new sign-ins use, ``own`` or ``provider``.
    """
    apps = catalogue.shared_apps()
    states = {"address": "set" if catalogue.sign_in_address else "missing", "ID": settings.id_state, "secret": settings.secret_state}
    if not apps and set(states.values()) == {"missing"}:
        return None
    faults = ", ".join(f"{name} {state}" for name, state in states.items() if state != "set")
    rows = [_app(key, app, catalogue, faults, (words or {}).get(key), (in_use or {}).get(key)) for key, app in apps.items()]
    lines = [f"sign-in service: address {catalogue.sign_in_address or 'missing'}, ID {settings.id_state}, secret {settings.secret_state}"]
    lines += [line for _, line in rows] or ["sign-in service: the pack has no app of the provider"]
    return {"address": catalogue.sign_in_address, "id": settings.id_state, "secret": settings.secret_state, "apps": [row for row, _ in rows], "lines": lines}

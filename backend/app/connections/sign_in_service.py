"""How this installation identifies itself to the provider's sign-in service, and what the operator reads about it."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from deerflow.config import channel_catalog
from deerflow.config.channel_catalog import ChannelCatalog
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


def _chat_app(name: str, channels: ChannelCatalog, faults: str):
    """A chat service's app. It is not a client of a service, so it is named apart from those."""
    app = channels.shared[name]
    tested = f"tested {app.verified}" if app.verified else "not tested yet"
    faults = ", ".join(filter(None, (faults, "" if app.permissions else "no usable list of permissions")))
    offered = not faults and channels.shared_offered(name)
    if not channel_catalog.SLACK_APP_READY:
        line = f"chat app {name}: the pack has the provider's app ({tested}); this release does not offer it" + (f"; not ready: {faults}" if faults else "")
    elif faults:
        line = f"chat app {name}: the provider's app ({tested}) is not offered: {faults}"
    elif not offered:
        line = f"chat app {name}: the provider's app is not offered until tested"
    else:
        line = f"chat app {name}: the provider's app is offered ({tested})"
    return {"app": name, "verified": app.verified, "offered": offered}, line


def left_out_line(name: str) -> str:
    return f"chat app {name}: the pack has the provider's app, left out for a fault that cn pack names"


def sign_in_service_report(catalogue: ServiceCatalog, settings: SignInServiceSettings, words: Mapping[str, tuple[str, str]] | None = None, in_use: Mapping[str, str] | None = None, *, channels: ChannelCatalog | None = None) -> dict | None:
    """Which of address, ID, secret and apps are there; nothing where there is none of them.

    ``words``: the last one for each app, and when. ``in_use``: whose app new sign-ins use, ``own`` or ``provider``.
    ``channels``: the same pack's chat apps.
    """
    apps = catalogue.shared_apps()
    states = {"address": "set" if catalogue.sign_in_address else "missing", "ID": settings.id_state, "secret": settings.secret_state}
    chat_names = sorted(channels.shared) if channels else []
    unusable = [left_out_line(name) for name in sorted(channels.left_out)] if channels else []
    if not apps and not chat_names and not unusable and set(states.values()) == {"missing"}:
        return None
    faults = ", ".join(f"{name} {state}" for name, state in states.items() if state != "set")
    rows = [_app(key, app, catalogue, faults, (words or {}).get(key), (in_use or {}).get(key)) for key, app in apps.items()]
    chats = [_chat_app(name, channels, faults) for name in chat_names]
    lines = [f"sign-in service: address {catalogue.sign_in_address or 'missing'}, ID {settings.id_state}, secret {settings.secret_state}"]
    lines += [line for _, line in rows + chats] + unusable or ["sign-in service: the pack has no app of the provider"]
    report = {"address": catalogue.sign_in_address, "id": settings.id_state, "secret": settings.secret_state, "apps": [row for row, _ in rows], "lines": lines}
    return report | ({"chat_apps": [row for row, _ in chats]} if chats else {})

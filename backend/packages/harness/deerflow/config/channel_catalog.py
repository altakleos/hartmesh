"""Startup snapshot of operator-selected shared chat applications."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field, replace
from datetime import date
from functools import cache
from pathlib import Path

from .product_identity import _read, _unique
from .sign_in_service import missing_for_chat_app

SUPPORTED = ("slack", "discord", "feishu", "dingtalk", "wecom", "wechat", "qq")
SHARED = (*SUPPORTED, "buzz")
logger = logging.getLogger(__name__)

_NOT_SHARED = "the provider's app is not offered"
_PERMISSION = re.compile(r"[A-Za-z0-9_.:-]{1,100}")


@dataclass(frozen=True)
class SharedChatApp:
    """The provider's own app for a chat service, one for all its customers."""

    verified: str | None = None
    # From the settings in the app's guide; without them there is nothing to ask for.
    permissions: tuple[str, ...] = ()


@dataclass
class ChannelCatalog:
    state: str = "none"
    verification: bool = False
    days: dict[str, str | None] = field(default_factory=dict)
    pictures: dict[str, tuple[str, bytes]] = field(default_factory=dict)
    guides: dict = field(default_factory=dict)  # app -> channel_guide.AppGuide
    problems: list[str] = field(default_factory=list)
    shared: dict[str, SharedChatApp] = field(default_factory=dict)  # app -> the provider's app
    left_out: set[str] = field(default_factory=set)  # apps whose provider's app the pack gives and nothing can use
    missing: tuple[str, ...] = ()  # what the installation lacks to add a provider's app, in the operator's words

    @property
    def offered(self):
        """The apps that can be set up in one way or the other."""
        return [key for key in self.days if self.own_offered(key) or self.shared_offered(key)]

    def own_offered(self, app):
        """Whether the company may set up an app of its own."""
        return app != "telegram" and app in self.days and bool(self.days[app] or self.verification)

    def shared_offered(self, app):
        """Whether the provider's app can be used on this installation. Nothing else decides it."""
        return bool(self._shared_allowed(app) and self.shared[app].permissions)

    def _shared_allowed(self, app):
        shared = self.shared.get(app)
        return bool(shared and (shared.verified or self.verification) and not self.missing)

    @property
    def urls(self):
        return {key: f"/api/channels/{key}/picture?v={hashlib.sha256(data).hexdigest()[:8]}" for key, (_, data) in self.pictures.items()}

    def open_link(self, app, learned):
        return self.guides[app].open_link(learned) if app in self.guides else None

    def find_text(self, app, values):
        return self.guides[app].find_text(values) if app in self.guides else None

    def lines(self):
        lines = [f"chat apps: {self.state}, {len(self.offered)} offered, {len(self.pictures)} picture{'' if len(self.pictures) == 1 else 's'}"]
        waiting = []
        for key, day in self.days.items():
            if key == "telegram":
                continue
            guide = "with a guide" if key in self.guides else "no guide"
            if day:
                lines.append(f"offered: {key}: {day}, {guide}")
            elif self.shared_offered(key) and not self.own_offered(key):
                lines.append(f"offered: {key}: the provider's app only, {guide}")
            else:
                lines.append(f"awaiting test: {key}, {guide}")
                waiting.append(key)
        if self.verification:
            lines.append("HARTMESH_CHANNEL_VERIFY=on, untested apps offered: " + (", ".join(waiting) or "none"))
        return lines + self.problems[:200] + ([f"chat apps: {len(self.problems) - 200} more problems"] if len(self.problems) > 200 else [])

    def read(self, fd):
        from deerflow.mcp.service_pack import _PICTURE_NAME, _picture_dimensions

        document = json.loads(_read(fd, "channels.json", 65536).decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid)
        if not isinstance(document, dict) or type(document.get("format")) is not int or document["format"] != 1 or not isinstance(document.get("apps"), list):
            raise ValueError
        if document.keys() - {"format", "apps"}:
            self.problems.append("channels.json: unknown fields ignored")
        for index, app in enumerate(document["apps"], 1):
            prefix = f"channels.json: apps[{index}]."
            key = app.get("id") if isinstance(app, dict) else None
            if key not in (*SUPPORTED, "telegram") or key in self.days:
                self.problems.append(prefix + "id: unsupported or repeated app omitted")
                continue
            day = app.get("verified") if key != "telegram" else None
            if day is not None and not _is_day(day):
                self.problems.append(prefix + "verified: invalid date, app omitted")
                if key == "slack" and "shared" in app:
                    self.left_out.add(key)
                continue
            self.days[key] = day
            known = {"id", "verified", "picture"}
            if key == "slack":
                known.add("shared")
                if "shared" in app:
                    self._read_shared(key, app["shared"], prefix)
            if app.keys() - known:
                self.problems.append(prefix + "unknown fields ignored")
            if "picture" not in app:
                continue
            try:
                name = app["picture"]
                if not isinstance(name, str) or not _PICTURE_NAME.fullmatch(name):
                    raise ValueError
                data = _read(fd, name, 1024 * 1024)
                media, size = _picture_dimensions(data, Path(name).suffix)
                if min(size) < 64 or max(size) > 4096:
                    raise ValueError
                # The permissions are read later, with the guides.
                if key == "telegram" or key in self.offered or self._shared_allowed(key):
                    self.pictures[key] = media, data
            except Exception:
                self.problems.append(prefix + "picture: unusable image ignored")
        from .channel_guide import read_guides

        self.guides = read_guides(fd, self.days, self.problems)
        for key, shared in self.shared.items():
            if permissions := _permissions(self.guides.get(key)):
                self.shared[key] = replace(shared, permissions=permissions)
            else:
                self.problems.append(f"channels/{key}.json: settings.oauth_config.scopes.bot: no usable list of permissions, {_NOT_SHARED}")

    def _read_shared(self, key, raw, prefix):
        """One mistake leaves out the provider's app. The company's own app stays."""
        verified = raw.get("verified") if isinstance(raw, dict) else None
        fault = "shared: not a JSON object" if not isinstance(raw, dict) else "shared.verified: invalid date" if verified is not None and not _is_day(verified) else None
        if fault:
            self.problems.append(f"{prefix}{fault}, {_NOT_SHARED}")
            self.left_out.add(key)
            return
        if raw.keys() - {"verified"}:
            self.problems.append(prefix + "shared: unknown fields ignored")
        self.shared[key] = SharedChatApp(verified)


def _is_day(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _permissions(guide) -> tuple[str, ...]:
    node = guide.settings if guide else None
    for name in ("oauth_config", "scopes", "bot"):
        node = node.get(name) if isinstance(node, dict) else None
    if not isinstance(node, list) or not all(isinstance(item, str) and _PERMISSION.fullmatch(item) for item in node):
        return ()
    return tuple(dict.fromkeys(node))


def _invalid(_):
    raise ValueError


def load_channels(root, verification=False, missing=()):
    """``missing``: see ``missing_for_chat_app``; nothing where a pack is only looked at."""
    if not root:
        return ChannelCatalog()
    try:
        fd = os.open(Path(root) / "channels", os.O_RDONLY | os.O_NONBLOCK | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return ChannelCatalog()
    except Exception:
        return ChannelCatalog("unreadable", problems=["channels: folder cannot be read"])
    try:
        if not os.fstat(fd).st_mode & 0o444:
            raise PermissionError
        from deerflow.mcp.service_pack import read_sign_in_address

        result = ChannelCatalog("ready", verification, missing=(() if read_sign_in_address(root) else ("address missing",)) + missing)
        result.read(fd)
        return result
    except Exception:
        return ChannelCatalog("unreadable", problems=["channels.json: expected a readable format 1 file listing apps"])
    finally:
        os.close(fd)


@cache
def installed(root, verification, missing):
    result = load_channels(root, verification, missing)
    for line in result.lines():
        logger.info("%s", line)
    return result


def configure(config):
    pack = config.product_pack
    catalog = installed(pack.path, pack.channel_verification, missing_for_chat_app(config, os.environ) if pack.path else ())
    if catalog.state == "none":
        return
    connections = config.channel_connections.model_copy(deep=True)
    connections._catalog = catalog
    if config.channel_connections._catalog is None:
        connections._fallback_apps = frozenset(name for name in SHARED if connections.enabled and getattr(connections, name).enabled)
        if not connections.enabled:
            connections.telegram.enabled = False
            connections.require_bound_identity = False
    connections.enabled = True
    extra = config.model_extra
    channels = dict(extra.get("channels") or {})
    for name in SHARED:
        switch = getattr(connections, name)
        if name not in catalog.offered:
            if switch.enabled or (isinstance(channels.get(name), dict) and channels[name].get("enabled")):
                logger.warning("Ignoring unoffered chat app: %s", name)
            channels.pop(name, None)
        elif isinstance(channels.get(name), dict):
            channels[name] = dict(channels[name], enabled=True)
        switch.enabled = name in catalog.offered
    extra["channels"] = channels
    config.channel_connections = connections

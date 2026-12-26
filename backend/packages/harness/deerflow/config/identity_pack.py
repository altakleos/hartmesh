"""Bounded, value-free diagnostics for an optional installed identity."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import stat
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

from .hidden_characters import without_unseen
from .product_identity import MAX_ASSET, _raster, _read, _unique, mounted_identity
from .tenant_bundle import _valid_support_url
from .ui_config import DEFAULT_PRODUCT_NAME, MAX_ABOUT_MARKDOWN_CHARS, first_control_or_reordering_character


def plain(value, limit=40):
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and value.strip() == value
        and first_control_or_reordering_character(value, allow_newlines=False) is None
        and not any(0x80 <= ord(c) <= 0x9F or 0xD800 <= ord(c) <= 0xDFFF or c in "\u2028\u2029" for c in value)
    )


def _shown(value, where, limit):
    """``value`` as the name people are shown, or None where it is no plain line."""
    return (without_unseen(value, where=where, stand_in="") or None) if plain(value, limit) else None


@dataclass
class Identity:
    present: bool = False
    name: str | None = None
    pictures: dict = field(default_factory=dict)
    provider: dict | None = None
    owns_provider: bool = False
    about: str | None = None
    owns_about: bool = False
    digest: str = ""
    problems: list[str] = field(default_factory=list)

    def problem(self, key, rule):
        self.problems.append(f"identity.json: {key}: {rule}")

    def unknown(self, data, allowed, prefix=""):
        for _ in data.keys() - set(allowed):
            self.problem(prefix + "field", "unknown field")

    def decode(self, fd):
        raw = _read(fd, "identity.json", 65536)
        self.digest = hashlib.sha256(raw).hexdigest()
        doc = json.loads(raw.decode(), object_pairs_hook=_unique, parse_constant=_reject_constant)
        if not isinstance(doc, dict) or type(doc.get("format")) is not int or doc["format"] != 1:
            self.problem("format", "expected version 1")
            return
        self.unknown(doc, ("format", "product", "provider"))
        product = doc.get("product")
        name = _shown(product.get("name"), "identity.json: product.name", 40) if isinstance(product, dict) else None
        if not name:
            self.problem("product.name", "expected a plain line of 1 to 40 characters")
            return
        self.name = name
        keys = ("logo", "logo_on_dark", "browser_icon")
        self.unknown(product, ("name", *keys), "product.")
        names = set(os.listdir(fd))
        unused = {n for n in names if not n.startswith(".")} - {"identity.json", "about.md"}
        sizes = {}
        for key in keys:
            if key not in product:
                continue
            file = product[key]
            try:
                if not isinstance(file, str) or not file.endswith(".png") or file.startswith(".") or "/" in file or "\\" in file:
                    raise ValueError
                unused.discard(file)
                if key == "logo_on_dark" and "logo" not in self.pictures:
                    self.problem("product.logo_on_dark", "requires a usable logo")
                    continue
                data = _read(fd, file, MAX_ASSET)
                image = _raster(data, icon=key == "browser_icon")
                sizes[key] = (len(data), len(base64.b64decode(image.split(",")[1])))
                self.pictures[key] = image
            except Exception:
                self.problem("product." + key, "expected a regular, complete static PNG within size limits")
        for key in ("logo_on_dark", "logo", "browser_icon"):
            if sizes and max(map(sum, zip(*sizes.values(), strict=True))) > 2 * MAX_ASSET and key in sizes:
                del sizes[key], self.pictures[key]
                self.problem("product." + key, "pictures exceed 512 KiB")
        self.owns_provider = "provider" in doc
        if self.owns_provider:
            provider = doc["provider"]
            if isinstance(provider, dict):
                self.unknown(provider, ("name", "support_url"), "provider.")
            named = _shown(provider.get("name"), "identity.json: provider.name", 80) if isinstance(provider, dict) else None
            if not named:
                self.problem("provider.name", "expected a plain line of 1 to 80 characters")
            else:
                url = provider.get("support_url")
                if "support_url" in provider and (not plain(url, 2048) or not _valid_support_url(url)):
                    self.problem("provider.support_url", "expected an HTTPS support address")
                    url = None
                self.provider = dict(name=named, support_url=url)
        self.owns_about = "about.md" in names
        if self.owns_about:
            try:
                about = _read(fd, "about.md", 65536).decode()
                if len(about) > MAX_ABOUT_MARKDOWN_CHARS:
                    raise ValueError
                self.about = about
            except (OSError, ValueError):
                self.problems.append("about.md: expected a regular UTF-8 file within size limits")
        self.problems.extend("identity/: unused file" for _ in unused)

    def report(self, today=None, tenant=None, *, new_name=False, environ=None, startup=False):
        if not self.present:
            return ["identity: absent"], False
        if not self.name:
            return ["identity: unusable", *self.problems], True
        items = ["name", *(key.replace("logo_on_dark", "logo for dark grounds").replace("_", " ") for key in self.pictures)]
        support = "no provider" if not self.provider else ("provider with link" if self.provider["support_url"] else "provider")
        about = '"About"' if self.about is not None else 'no "About"'
        lines = [f"identity: format 1, sha256 {self.digest}; {', '.join(items)}; {support}; {about}; {len(self.problems)} problems", *self.problems, f"the product will be called: {self.name}"]
        if startup:
            lines.pop()  # Only the operator check prints names.
        elif not plain(today):
            lines.append("the name people see today was not given")
        elif (today := _shown(today, "the name seen today", 40)) != self.name:
            seen = f'"{today}"' if today else "nothing readable"
            lines.append(f"the name changes: people see {seen} today")
        if self.owns_provider and tenant and os.path.lexists(Path(tenant) / "provider.json"):
            lines.append("provider.json: will not be used")
        if environ is not None:
            if "HARTMESH_PRODUCT_PAYLOAD" in environ:
                lines.append("HARTMESH_PRODUCT_PAYLOAD: will not be used")
            old = environ.get("HARTMESH_PRODUCT_NAME", "").strip()
            if old and _shown(old, "HARTMESH_PRODUCT_NAME", 40) != self.name:
                lines.append("HARTMESH_PRODUCT_NAME: will not be used")
        return lines, not plain(today) or (today != self.name and not new_name)


def _reject_constant(_):
    raise ValueError


def read_identity(root):
    if not root:
        return Identity()
    result = Identity(present=True)
    try:
        if not Path(root).is_dir():
            return Identity()
        path = Path(root) / "identity"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return Identity()
        try:
            if not stat.S_IMODE(os.fstat(fd).st_mode) & 0o444:
                raise PermissionError
            result.decode(fd)
        finally:
            os.close(fd)
        return result
    except Exception:
        return Identity(present=True, problems=["identity.json: expected an accessible folder and unique UTF-8 JSON fields within 64 KiB"])


@cache
def installed(path):
    record = read_identity(path)
    payload = None
    if record.present:
        log = logging.getLogger(__name__)
        for line in record.problems:
            log.warning("%s", line)
        if not record.name:
            try:
                payload = mounted_identity()
            except Exception:
                log.warning("HARTMESH_PRODUCT_PAYLOAD: unavailable")
    return record, payload


def selected(config):
    return installed(getattr(getattr(config, "product_pack", None), "path", None))


def prepare(data):
    if not isinstance(data, dict):
        return data
    section = data.get("product_pack")
    path = section.get("path") if isinstance(section, dict) else getattr(section, "path", None)
    if not isinstance(path, str):
        return data
    record, payload = installed(path)
    if not record.present:
        return data
    ui = data.get("ui") or {}
    if hasattr(ui, "model_dump"):
        ui = ui.model_dump()
    if not isinstance(ui, dict):
        return data
    ui = dict(ui)
    old = os.getenv("HARTMESH_PRODUCT_NAME", "").strip()
    if not plain(old) or old.startswith("$"):
        old = ui.get("product_name")
    if "product_name" in ui and not plain(ui["product_name"]):
        logging.getLogger(__name__).warning("ui.product_name: invalid setting ignored")
    ui["product_name"] = record.name or (payload and payload["name"]) or (old if plain(old) else DEFAULT_PRODUCT_NAME)
    if record.owns_about:
        ui["about_markdown"] = record.about
    elif ui.get("about_markdown") is not None:
        text = ui["about_markdown"]
        if not isinstance(text, str) or len(text) > MAX_ABOUT_MARKDOWN_CHARS or any(0xD800 <= ord(c) <= 0xDFFF for c in text):
            logging.getLogger(__name__).warning("ui.about_markdown: invalid text ignored")
            ui.pop("about_markdown")
    return {**data, "ui": ui}

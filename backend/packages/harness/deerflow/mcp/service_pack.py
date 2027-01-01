"""Read and report a startup snapshot of an operator's service pack."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import struct
from collections import defaultdict
from contextlib import ExitStack
from dataclasses import replace
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import ValidationError

from deerflow.config import synth_start
from deerflow.mcp.service_catalog import (
    _ID,
    _REGISTRATION_FIELDS,
    GENERAL_CHOICES,
    TOOL_NAME,
    BlockedMatch,
    ChoiceWords,
    CountedText,
    LocalizedText,
    PackReport,
    ServiceActions,
    ServiceBlockRule,
    ServiceCatalog,
    ServiceCategory,
    ServiceChoices,
    ServiceClientDisplay,
    ServiceDisplay,
    ServiceEntry,
    ServiceOmitted,
    ServicePicture,
    SetupGuide,
    SetupStep,
    SharedApp,
)

SERVICE_GLYPHS = frozenset("mail calendar contacts document checklist board palette card megaphone chat folder table chart phone cart code".split())
_ID_PATTERN = re.compile(_ID)
_PICTURE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\.(?:png|jpg|jpeg)")
_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f\x85\u200b\u200e\u200f\u2028-\u202e\u2066-\u2069\ufeff\ud800-\udfff]")
_PLACEHOLDER = re.compile(r"\{([a-z_]{1,20})\}")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_SERVICE_VALUES = frozenset({"service", "product"})
_GUIDE_VALUES = frozenset({"product", "vendor", "services"})
_KINDS = ("company", "personal", "shared_synth")
_KNOWN_SERVICE_FIELDS = ServiceEntry.model_fields.keys()
_LEFT_OUT = "service left out"
_GENERAL_WORDS = "general words are shown for both"
_GUIDE_HIDDEN = "the guide is not shown"
_NOTE_HIDDEN = "the note is not shown"
_GENERIC_LIMIT = "a general sentence is shown"
_LEGACY = {"services", "clients", "pictures"}
_INDEX = "connections/connections.json"
_TOP_LEVEL = {"pack.json", "connections", "identity", "channels", "models", "starters", "prompts", "access"}
_PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,7}")
_REASON = re.compile(r"[A-Z0-9_]{1,64}")
_COUNT_VALUES = frozenset({"n", "vendor"})
_VENDOR_VALUE = frozenset({"vendor"})
_CLIENT_FIELDS = {"client_key", "vendor", "guide", "disconnect_note", "blocked", "approvals_address", "shared"}
_CLAIM = re.compile(r"[!-~]{1,200}")
_NO_APP = "the provider's app is not offered"


def _sentence(value, field, allowed):
    """A pack sentence the product shows as plain text: one line, known placeholders, no markup."""
    text, ignored = _localized(value, 300, field, allowed=allowed)
    if any(mark in getattr(text, lang) for lang in ("en", "zh") for mark in "<>"):
        raise _Problem("markup is not shown", field)
    return text, ignored


def _counted(value, field):
    """``{en, zh}``, or ``{one: {en, zh}, other: {en, zh}}`` when one thing reads differently."""
    if isinstance(value, dict) and ("one" in value or "other" in value):
        other, ignored = _sentence(value.get("other"), f"{field}.other", _COUNT_VALUES)
        one = None
        if "one" in value:
            one, extra = _sentence(value["one"], f"{field}.one", _COUNT_VALUES)
            ignored += extra
        return CountedText(one=one, other=other), ignored + len(value.keys() - {"one", "other"})
    text, ignored = _sentence(value, field, _COUNT_VALUES)
    return CountedText(other=text), ignored


class _Problem(ValueError):
    """One diagnostic with a fixed rule and a validated field path."""

    def __init__(self, rule: str, field: str = ""):
        super().__init__(rule)
        self.rule = rule
        self.field = field


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _Problem("a key is written twice")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise _Problem("not valid JSON")


def _count(amount, noun):
    return f"{amount} {noun}{'' if amount == 1 else 's'}"


def _text(value, limit, field, *, allowed=frozenset(), bold=False):
    if not isinstance(value, str):
        raise _Problem("not text", field)
    value = value.strip()
    if not value:
        raise _Problem("empty", field)
    if len(value) > limit:
        raise _Problem(f"longer than {limit} characters", field)
    if _FORBIDDEN.search(value):
        raise _Problem("more than one line, or a control or reordering character", field)
    without_known = _PLACEHOLDER.sub(lambda match: "" if match[1] in allowed else match[0], value)
    if "{" in without_known or "}" in without_known:
        raise _Problem("unknown placeholder or stray brace", field)
    if bold and "**" in _BOLD.sub(lambda match: "" if match[1].strip() else match[0], value):
        raise _Problem("unbalanced bold mark", field)
    return value


def _localized(value, limit, field, *, allowed=frozenset(), bold=False):
    if not isinstance(value, dict) or not all(lang in value for lang in ("en", "zh")):
        raise _Problem("both en and zh are needed", field)
    text = {lang: _text(value[lang], limit, f"{field}.{lang}", allowed=allowed, bold=bold) for lang in ("en", "zh")}
    return LocalizedText(**text), len(value) - 2


def _actions(raw):
    """As strict as ``tools``: whoever guesses here gives a synth more than somebody chose."""
    if not isinstance(raw, dict):
        raise _Problem("not a JSON object", "actions")
    if raw.keys() - ServiceActions.model_fields.keys():
        raise _Problem("a field this release does not know", "actions")
    for field in ServiceActions.model_fields:
        if field not in raw:
            raise _Problem("missing", f"actions.{field}")
    for field in ("critical", "ordinary"):
        names = raw[field]
        if not isinstance(names, list):
            raise _Problem("not a list", f"actions.{field}")
        if not names:
            raise _Problem("empty", f"actions.{field}")
        for position, name in enumerate(names, 1):
            if not isinstance(name, str) or not TOOL_NAME.fullmatch(name):
                raise _Problem("not a tool's name", f"actions.{field}.{position}")
        if len(set(names)) != len(names):
            raise _Problem("a tool is named twice", f"actions.{field}")
    if set(raw["critical"]) & set(raw["ordinary"]):
        raise _Problem("a tool is in both lists", "actions")
    try:
        real = date.fromisoformat(raw["sorted"]).isoformat() == raw["sorted"]
    except (TypeError, ValueError):
        real = False
    if not real:
        raise _Problem("not a calendar date", "actions.sorted")
    return ServiceActions(**raw)


def _picture_dimensions(data, suffix):
    if suffix == ".png":
        if len(data) >= 24 and data[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
            return "image/png", struct.unpack_from(">II", data, 16)
    elif data.startswith(b"\xff\xd8"):
        offset = 2
        while offset + 4 <= len(data) and data[offset] == 0xFF:
            marker = data[offset + 1]
            if marker == 0xFF:
                offset += 1
                continue
            size = int.from_bytes(data[offset + 2 : offset + 4], "big")
            if size < 2 or offset + size + 2 > len(data):
                break
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF} and size >= 8:
                return "image/jpeg", struct.unpack_from(">HH", data, offset + 5)
            if marker in {0xD9, 0xDA}:
                break
            offset += size + 2
    raise _Problem("not a PNG or JPEG picture")


def _open_pack_file(path: Path) -> int:
    """Open a resolved regular file without following replaced path components."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        return os.open(path, flags)
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as opened:
        directory = os.open(path.anchor, directory_flags)
        opened.callback(os.close, directory)
        for part in path.parts[1:-1]:
            directory = os.open(part, directory_flags, dir_fd=directory)
            opened.callback(os.close, directory)
        return os.open(path.name, flags, dir_fd=directory)


def read_pack_picture(picture: ServicePicture) -> bytes | None:
    """Return the picture only while it matches the startup snapshot."""
    try:
        with os.fdopen(_open_pack_file(picture.path), "rb") as handle:
            before = os.fstat(handle.fileno())
            expected = (picture.size, picture.modified_ns, picture.device, picture.inode)
            if not stat.S_ISREG(before.st_mode) or (before.st_size, before.st_mtime_ns, before.st_dev, before.st_ino) != expected:
                return None
            data = handle.read(picture.size + 1)
            after = os.fstat(handle.fileno())
            if after.st_size == len(data) == picture.size and after.st_mtime_ns == picture.modified_ns and hashlib.sha256(data).digest() == picture.digest:
                return data
    except OSError:
        pass
    return None


class _PackReader:
    def __init__(self, root, verification):
        self.root = root
        self.real_root = root.resolve()
        self.verification = verification
        self.hashes = {}
        self.problems = []
        self.left_out = []
        self.stray = 0
        self.categories = {}
        self.clients = {}
        self.pictures = {}
        self.sign_in_address = None

    def problem(self, file, field, rule, effect=None):
        prefix = ": ".join(part for part in ("product pack", file, field) if part)
        text = f"{prefix}: {rule}"
        self.problems.append((file, text if effect is None else f"{text}; {effect}"))

    def unknown(self, file, field, amount):
        if amount:
            phrase = "1 field this release does not know was ignored" if amount == 1 else f"{amount} fields this release does not know were ignored"
            self.problem(file, field, phrase)

    def read(self, relative, limit, too_big):
        try:
            path = (self.root / relative).resolve(strict=True)
            if not path.is_relative_to(self.real_root):
                raise _Problem("resolves outside the pack")
            with os.fdopen(_open_pack_file(path), "rb") as handle:
                before = os.fstat(handle.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise _Problem("cannot be read")
                data = handle.read(limit + 1)
                after = os.fstat(handle.fileno())
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise _Problem("cannot be read")
        except FileNotFoundError as exc:
            raise _Problem("missing") from exc
        except (OSError, RuntimeError) as exc:
            raise _Problem("cannot be read") from exc
        if len(data) > limit:
            raise _Problem(too_big)
        self.hashes[relative] = hashlib.sha256(data).digest()
        return data, path, after

    def read_json(self, relative, *, kib=64, parse_float=float):
        data, _, _ = self.read(relative, kib * 1024, f"larger than {kib} KiB")
        try:
            value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant, parse_float=parse_float)
        except _Problem:
            raise
        except (ValueError, RecursionError) as exc:
            raise _Problem("not valid JSON") from exc
        if not isinstance(value, dict):
            raise _Problem("not a JSON object")
        return value

    def files(self, folder, *, companion=False):
        location = self.root / folder
        try:
            if not location.resolve().is_relative_to(self.real_root):
                raise _Problem("resolves outside the pack")
            files = sorted(location.iterdir())
        except FileNotFoundError:
            return []
        except _Problem as exc:
            self.problem(folder, "", exc.rule)
            return []
        except (OSError, RuntimeError):
            self.problem(folder, "", "cannot be read")
            return []
        selected = []
        for path in files:
            if path.name.startswith("."):
                continue
            if path.suffix == ".json" and _ID_PATTERN.fullmatch(path.stem) and (companion or path.is_symlink() or path.is_file()):
                selected.append(path.stem)
            elif companion:
                if not any(file == folder for file, _ in self.problems):
                    self.problem(folder, "", "expected a service id with a .json extension")
            else:
                self.stray += 1
        if len(selected) > 200:
            self.problem(folder, "", "more than 200 files; the rest are not read")
            if folder == "connections/services":
                self.left_out.extend((f"connections/services/{stem}.json", "file") for stem in selected[200:])
        return selected[:200]

    def read_reviews(self, catalogue):
        from deerflow.mcp.tool_reviews import MAX_BYTES, parse_reviews, review_number

        folder = "connections/tool-reviews"
        before = len(self.problems)
        services = self.files(folder, companion=True)
        if len(self.problems) != before:
            catalogue.review_faults.add("*")
        known = {entry.id: entry for entry in catalogue.valid_entries()}
        for service in services:
            relative = f"{folder}/{service}.json"
            try:
                data = self.read_json(relative, kib=MAX_BYTES // 1024, parse_float=review_number)
                if service not in known:
                    raise _Problem("service not found")
                reviews, faults = parse_reviews(data, known[service])
            except ValueError as exc:
                catalogue.review_faults.add(service)
                self.problem(relative, "", exc.rule if isinstance(exc, _Problem) else "invalid reviews or changed service identity", "no reviews loaded")
                continue
            catalogue.reviews[service] = reviews
            if faults:
                catalogue.review_faults.add(service)
                for position in faults[:10]:
                    self.problem(relative, f"tools.{position}", "invalid review", "tool review ignored")
                if len(faults) > 10:
                    self.problem(relative, "", f"{len(faults) - 10} further invalid reviews")

    def read_conditions(self, catalogue):
        folder = "connections/item-versions"
        before = len(self.problems)
        services = self.files(folder, companion=True)
        if len(self.problems) != before:
            catalogue.description_faults.add("*")
        if not services:
            return
        from deerflow.mcp.item_conditions import parse_conditions

        entries = {entry.id: entry for entry in catalogue.valid_entries()}
        for service in services:
            relative = f"{folder}/{service}.json"
            try:
                data = self.read_json(relative)
                items, faults = parse_conditions(data, entries.get(service), catalogue.descriptions.get(service))
            except ValueError as exc:
                catalogue.description_faults.add(service)
                self.problem(relative, "", exc.rule if isinstance(exc, _Problem) else "invalid item conditions", "no conditions loaded")
                continue
            if items:
                catalogue.item_versions[service] = items
            if faults:
                catalogue.description_faults.add(service)
                for index in faults[:10]:
                    self.problem(relative, f"tools[{index}]", "invalid item condition", "condition ignored")

    def read_descriptions(self, catalogue):
        folder = "connections/tool-descriptions"
        before = len(self.problems)
        services = self.files(folder, companion=True)
        if len(self.problems) != before:
            catalogue.description_faults.add("*")
        if not services:
            return
        from deerflow.mcp.tool_descriptions import DescriptionError, parse_descriptions

        known = {entry.id for entry in catalogue.valid_entries()}
        for service_id in services:
            relative = f"{folder}/{service_id}.json"
            try:
                data = self.read_json(relative, kib=256)
                if service_id not in known:
                    raise _Problem("service not found", "service_id")
                descriptions = parse_descriptions(data, service_id)
            except (_Problem, DescriptionError) as exc:
                catalogue.description_faults.add(service_id)
                self.problem(relative, exc.field, exc.rule if isinstance(exc, _Problem) else exc.reason, "no tool descriptions loaded")
                continue
            catalogue.descriptions[service_id] = descriptions
            if descriptions.faults:
                catalogue.description_faults.add(service_id)
                for issue in descriptions.faults[:10]:
                    self.problem(relative, f"{issue.tool}.{issue.field}", issue.reason, "tool description ignored")
                if len(descriptions.faults) > 10:
                    self.problem(relative, "", f"{len(descriptions.faults) - 10} further tool problems")

    def optional_text(self, file, field, value, limit, effect, **rules):
        try:
            return _text(value, limit, field, **rules)
        except _Problem as exc:
            self.problem(file, exc.field, exc.rule, effect)
            return None

    def optional_localized(self, file, field, value, effect, *, limit=600, **rules):
        try:
            text, ignored = _localized(value, limit, field, **rules)
        except _Problem as exc:
            self.problem(file, exc.field, exc.rule, effect)
            return None
        self.unknown(file, field, ignored)
        return text

    def revision(self):
        doc = self.read_json("pack.json")
        if type(doc.get("format")) is not int or doc["format"] != 2:
            raise _Problem("format is not one this release reads")
        revision = doc.get("revision")
        if "revision" in doc and (not isinstance(revision, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", revision)):
            self.problem("pack.json", "revision", "not a revision label", "the revision is unset")
            revision = None
        self.unknown("pack.json", "", len(doc.keys() - {"format", "revision", "sign_in_service"}))
        if "sign_in_service" in doc:
            self.read_sign_in_service(doc["sign_in_service"])
        return revision

    def read_sign_in_service(self, raw):
        """The address is an origin: a client's own addresses are made by adding to it."""
        try:
            if not isinstance(raw, dict):
                raise _Problem("not a JSON object", "sign_in_service")
            address = raw.get("address")
            try:
                if not isinstance(address, str) or len(address) > 200:
                    raise ValueError
                ServiceEntry.fixed_https_address(address, _LinkField())
                parts = urlsplit(address)
                if address != f"https://{parts.hostname}" + (f":{parts.port}" if parts.port else ""):
                    raise ValueError
            except ValueError:
                raise _Problem("not an HTTPS address without a path", "sign_in_service.address") from None
        except _Problem as exc:
            self.problem("pack.json", exc.field, exc.rule, "no app of the provider is offered")
            return
        self.unknown("pack.json", "sign_in_service", len(raw.keys() - {"address"}))
        self.sign_in_address = address

    def read_index(self):
        doc = self.read_json(_INDEX)
        if type(doc.get("format")) is not int or doc["format"] != 1:
            raise _Problem("format is not one this release reads")
        self.unknown(_INDEX, "", len(doc.keys() - {"format", "categories"}))
        categories = doc.get("categories", [])
        if not isinstance(categories, list):
            self.problem(_INDEX, "categories", "not a list", "every service is uncategorised")
            return
        if len(categories) > 24:
            self.problem(_INDEX, "categories", "more than 24 categories", "the rest are not read")
        for position, raw in enumerate(categories[:24], 1):
            field = f"categories.{position}"
            try:
                identifier = raw.get("id") if isinstance(raw, dict) else None
                if not isinstance(identifier, str) or not _ID_PATTERN.fullmatch(identifier):
                    raise _Problem("not an identifier", f"{field}.id")
                if identifier in self.categories:
                    raise _Problem("used more than once", f"{field}.id")
                name, ignored = _localized(raw.get("name"), 60, f"{field}.name")
            except _Problem as exc:
                self.problem(_INDEX, exc.field, exc.rule, "the category is dropped")
                continue
            self.unknown(_INDEX, field, ignored + len(raw.keys() - {"id", "name"}))
            self.categories[identifier] = ServiceCategory(id=identifier, name=name)

    def entry_model(self, raw, stem):
        if raw.keys() - _KNOWN_SERVICE_FIELDS or ("actions" in raw and not synth_start.SYNTH_START_READY):
            raise _Problem("a field this release does not know")
        if raw.get("id") != stem:
            raise _Problem("does not match the file's name", "id")
        if stem in {"callback", "services", "clients"}:
            raise _Problem("a name the routes use", "id")
        body = {key: value for key, value in raw.items() if key not in ("display", "omitted", "actions")}
        body["name"] = _text(body.get("name"), 60, "name")
        description, ignored = _localized(body.get("description"), 160, "description")
        body["description"] = description.model_dump()
        fields = body.get("key_fields")
        if isinstance(fields, list):
            for position, field in enumerate(fields, 1):
                if isinstance(field, dict) and "label" in field:
                    label, extra = _localized(field["label"], 160, f"key_fields.{position}.label")
                    fields[position - 1] = {**field, "label": label.model_dump()}
                    ignored += extra
        try:
            entry = ServiceEntry.model_validate(body)
        except ValidationError as exc:
            error = exc.errors(include_input=False, include_url=False)[0]
            location = error["loc"]
            field = ".".join(str(part if isinstance(part, str) else part + 1) for part in location)
            code = error["type"]
            if code == "extra_forbidden":
                raise _Problem("a field this release does not know", str(location[0]) if len(location) > 1 else "") from exc
            if code == "inconsistent_field":
                field = error["ctx"]["field"]
                sign_in = "sign-in" in body["kinds"].values()
                if field in {"client", "authorization_endpoint", "token_endpoint", "token_endpoint_auth_method"} and not sign_in:
                    raise _Problem("must be null for a service without sign-in", field) from exc
                if field == "authorize_params":
                    raise _Problem("names a protected parameter", field) from exc
                raise _Problem("does not agree with the connection kinds", field) from exc
            message = error["msg"]
            rule = {
                "Expected a fixed HTTPS address": "not a fixed HTTPS address",
                "Expected a DNS name": "not a DNS name",
                "Invalid host or port": "not a DNS name",
                "Unexpected query": "has a query",
            }.get(message.removeprefix("Value error, "))
            if field == "verified":
                rule = "not a calendar date"
            raise _Problem(rule or {"missing": "missing", "too_short": "empty"}.get(code, "is invalid"), field) from exc
        return entry.model_copy(update={"actions": _actions(raw["actions"])}) if "actions" in raw else entry, ignored

    def read_entries(self):
        entries = {}
        siblings = defaultdict(list)
        for stem in self.files("connections/services"):
            file = f"connections/services/{stem}.json"
            try:
                raw = self.read_json(file)
                entry, ignored = self.entry_model(raw, stem)
            except _Problem as exc:
                effect = _LEFT_OUT
                if exc.rule == "a field this release does not know":
                    effect += " (the pack may be written for a newer release)"
                self.problem(file, exc.field, exc.rule, effect)
                self.left_out.append((file, exc.field or "entry"))
                continue
            entries[stem] = entry, raw.get("display", {}), ignored, raw.get("omitted")
            siblings[entry.client_key].append(entry)
        for group in siblings.values():
            for field in _REGISTRATION_FIELDS:
                if any(getattr(entry, field) != getattr(group[0], field) for entry in group[1:]):
                    for entry in group:
                        file = f"connections/services/{entry.id}.json"
                        self.problem(file, field, "differs among the services of one client_key", _LEFT_OUT)
                        self.left_out.append((file, field))
                        del entries[entry.id]
                    break
        return [self.read_display(entry, raw, ignored).model_copy(update={"omitted": self.read_omitted(entry, omitted)}) for entry, raw, ignored, omitted in entries.values()]

    def read_omitted(self, entry, raw):
        """Lenient like ``display``: a mistake drops the rule with a problem line, never the service."""
        if raw is None:
            return None
        file = f"connections/services/{entry.id}.json"
        try:
            if not isinstance(raw, dict):
                raise _Problem("not a JSON object", "omitted")
            for key in ("field", "reason", "count"):
                if not isinstance(raw.get(key), str) or not _PATH.fullmatch(raw[key]):
                    raise _Problem("not a path of plain names", f"omitted.{key}")
            reasons = raw.get("reasons", {})
            if not isinstance(reasons, dict):
                raise _Problem("not a JSON object", "omitted.reasons")
            if len(reasons) > 32:
                raise _Problem("more than 32 reasons", "omitted.reasons")
            sentences, ignored = {}, 0
            for name, value in reasons.items():
                if not _REASON.fullmatch(name):
                    raise _Problem("a reason name is not capital letters, digits and _", "omitted.reasons")
                sentences[name], extra = _counted(value, f"omitted.reasons.{name}")
                ignored += extra
            if "other" not in raw:
                raise _Problem("missing", "omitted.other")
            other, extra = _counted(raw["other"], "omitted.other")
            admin = None
            if "admin" in raw:
                admin, more = _sentence(raw["admin"], "omitted.admin", _VENDOR_VALUE)
                extra += more
        except _Problem as exc:
            self.problem(file, exc.field, exc.rule, "nothing is said about what it leaves out")
            return None
        self.unknown(file, "omitted", ignored + extra + len(raw.keys() - {"field", "reason", "count", "reasons", "other", "admin"}))
        return ServiceOmitted(field=raw["field"], reason=raw["reason"], count=raw["count"], reasons=sentences, other=other, admin=admin)

    def read_display(self, entry, raw, ignored):
        file = f"connections/services/{entry.id}.json"
        self.unknown(file, "", ignored)
        if not isinstance(raw, dict):
            self.problem(file, "display", "not a JSON object", "the block is dropped")
            raw = {}
        known = ServiceDisplay.model_fields.keys() - (set() if synth_start.SYNTH_START_READY else {"choices"})
        self.unknown(file, "display", len(raw.keys() - known))
        category = raw.get("category")
        if "category" in raw and (not isinstance(category, str) or category not in self.categories):
            self.problem(file, "display.category", "is not a category of connections.json", "the service is uncategorised")
            category = None
        glyph = raw.get("glyph")
        if "glyph" in raw and (not isinstance(glyph, str) or glyph not in SERVICE_GLYPHS):
            self.problem(file, "display.glyph", "is not a glyph this release draws", "not drawn")
            glyph = None
        note = self.optional_localized(file, "display.note", raw["note"], _NOTE_HIDDEN, allowed=_SERVICE_VALUES) if "note" in raw else None
        limit_notes = self.limit_notes(entry, file, raw.get("limit_notes", {}))
        key_help = self.key_help(entry, file, raw.get("key_help", {}))
        picture = self.read_picture(file, raw["picture"]) if "picture" in raw else None
        choices = self.choices(entry, file, raw) if synth_start.SYNTH_START_READY else None
        display = ServiceDisplay(category=category, glyph=glyph, note=note, limit_notes=limit_notes, key_help=key_help, picture=picture, choices=choices)
        return entry.model_copy(update={"display": display})

    def choices(self, entry, file, display):
        """The words of both choices, or the general ones for both: half of each would not fit together."""
        field = "display.choices"
        if entry.actions is None:
            if "choices" in display:
                self.problem(file, field, "the entry has no actions", "the words are dropped")
            return None
        raw = display.get("choices")
        if not isinstance(raw, dict):
            self.problem(file, field, "not a JSON object" if "choices" in display else "missing", _GENERAL_WORDS)
            return GENERAL_CHOICES
        ignored = len(raw.keys() - {"without", "with", "note"})
        sides = {}
        for side in ("without", "with"):
            words = raw.get(side)
            if not isinstance(words, dict):
                self.problem(file, f"{field}.{side}", "not a JSON object" if side in raw else "missing", _GENERAL_WORDS)
                continue
            ignored += len(words.keys() - {"name", "text"})
            texts = {}
            for part, limit in (("name", 40), ("text", 160)):
                try:
                    texts[part], extra = _localized(words.get(part), limit, f"{field}.{side}.{part}", allowed=_SERVICE_VALUES)
                    ignored += extra
                except _Problem as exc:
                    self.problem(file, exc.field, exc.rule, _GENERAL_WORDS)
            if len(texts) == 2:
                sides[side] = ChoiceWords(**texts)
        self.unknown(file, field, ignored)
        note = self.optional_localized(file, f"{field}.note", raw["note"], _NOTE_HIDDEN, limit=300, allowed=_SERVICE_VALUES) if "note" in raw else None
        return ServiceChoices(**sides, note=note) if len(sides) == 2 else GENERAL_CHOICES.model_copy(update={"note": note})

    def limit_notes(self, entry, file, raw):
        if not isinstance(raw, dict):
            self.problem(file, "display.limit_notes", "not a JSON object", _GENERIC_LIMIT)
            raw = {}
        self.unknown(file, "display.limit_notes", len(raw.keys() - set(_KINDS)))
        notes = {}
        for kind in _KINDS:
            field = f"display.limit_notes.{kind}"
            limited = getattr(entry.tools, kind) is not None
            if kind not in raw:
                if limited:
                    self.problem(file, field, "missing for a limited connection", _GENERIC_LIMIT)
                continue
            if not limited:
                self.problem(file, field, "no such limit in tools", "the note is dropped")
                continue
            allowed = _SERVICE_VALUES | {"name"} if kind == "shared_synth" else _SERVICE_VALUES
            if text := self.optional_localized(file, field, raw[kind], _GENERIC_LIMIT, allowed=allowed):
                notes[kind] = text
        return notes

    def key_help(self, entry, file, raw):
        if not isinstance(raw, dict):
            self.problem(file, "display.key_help", "not a JSON object", "the fields have their labels only")
            return {}
        names = {field.name for field in entry.key_fields or ()}
        for _ in raw.keys() - names:
            self.problem(file, "display.key_help", "names no key field", "that help is dropped")
        helps = {}
        for name in sorted(raw.keys() & names):
            if note := self.optional_localized(file, f"display.key_help.{name}", raw[name], "the field has its label only", allowed=_SERVICE_VALUES):
                helps[name] = note
        return helps

    def read_picture(self, service_file, value):
        fallback = "the glyph or the first letter is shown"
        if not isinstance(value, str) or not _PICTURE_NAME.fullmatch(value):
            self.problem(service_file, "display.picture", "names no usable file in connections/pictures/", fallback)
            return None
        if value not in self.pictures:
            relative = f"connections/pictures/{value}"
            try:
                data, path, stats = self.read(relative, 1024 * 1024, "larger than 1 MiB")
                media, dimensions = _picture_dimensions(data, path.suffix)
                if min(dimensions) < 64:
                    raise _Problem("smaller than 64 px")
                if max(dimensions) > 4096:
                    raise _Problem("larger than 4096 px")
            except _Problem as exc:
                if exc.rule == "missing":
                    self.problem(service_file, "display.picture", "names no usable file in connections/pictures/", fallback)
                else:
                    self.problem(relative, "", exc.rule, "not used")
                return None
            self.pictures[value] = ServicePicture(path, media, self.hashes[relative], stats.st_size, stats.st_mtime_ns, stats.st_dev, stats.st_ino)
        return value

    def read_clients(self, entries):
        clients = {entry.client_key: entry.client for entry in entries}
        files = self.files("connections/clients")
        for key in files:
            file = f"connections/clients/{key}.json"
            try:
                raw = self.read_json(file)
                if raw.get("client_key") != key:
                    raise _Problem("does not match the file's name", "client_key")
            except _Problem as exc:
                self.problem(file, exc.field, exc.rule, "the file is not used")
                continue
            if key not in clients:
                self.problem(file, "", "names no service of the pack")
                continue
            self.unknown(file, "", len(raw.keys() - _CLIENT_FIELDS))
            vendor = self.optional_text(file, "vendor", raw["vendor"], 60, "the service name is used") if "vendor" in raw else None
            guide = None
            if "guide" in raw:
                if clients[key] == "provided":
                    guide = self.read_guide(file, raw["guide"])
                else:
                    self.problem(file, "guide", "given for a client that is not set up by hand", _GUIDE_HIDDEN)
            elif clients[key] == "provided":
                self.problem(file, "guide", "missing for a client set up by hand")
            disconnect = self.disconnect_notes(file, raw.get("disconnect_note", {}))
            blocked = self.read_blocked(file, raw["blocked"]) if "blocked" in raw else None
            approvals = self.read_approvals_address(file, raw["approvals_address"]) if "approvals_address" in raw else None
            shared = self.read_shared(file, raw["shared"], [entry for entry in entries if entry.client_key == key]) if "shared" in raw else None
            self.clients[key] = ServiceClientDisplay(vendor=vendor, guide=guide, disconnect_note=disconnect, blocked=blocked, approvals_address=approvals, shared=shared)
        for key, kind in clients.items():
            if kind == "provided" and key not in files:
                self.problem(f"connections/clients/{key}.json", "guide", "missing for a client set up by hand")

    def read_shared(self, file, raw, entries):
        """One mistake drops the provider's app. The services and the company's own app stay."""
        try:
            if entries[0].client != "provided":
                raise _Problem("given for a client that is not set up by hand", "shared")
            if not isinstance(raw, dict):
                raise _Problem("not a JSON object", "shared")
            verified = raw.get("verified")
            try:
                if verified is not None and (not isinstance(verified, str) or not ServiceEntry.verified_day(verified)):
                    raise ValueError
            except ValueError:
                raise _Problem("not a calendar date", "shared.verified") from None
            trouble, ignored = _localized(raw["trouble"], 600, "shared.trouble", allowed=_GUIDE_VALUES, bold=True) if "trouble" in raw else (None, 0)
            claim = raw.get("work_account_claim")
            if "work_account_claim" in raw:
                if not isinstance(claim, str) or not _CLAIM.fullmatch(claim):
                    raise _Problem("not the name of a claim", "shared.work_account_claim")
                # Without an id_token every account looks private and nobody could connect.
                if any("openid" not in entry.scopes for entry in entries):
                    raise _Problem("needs the scope openid in every service of the client", "shared.work_account_claim")
        except _Problem as exc:
            self.problem(file, exc.field, exc.rule, _NO_APP)
            return None
        self.unknown(file, "shared", ignored + len(raw.keys() - SharedApp.model_fields.keys()))
        return SharedApp(verified=verified, trouble=trouble, work_account_claim=claim)

    def read_blocked(self, file, raw):
        try:
            match = raw.get("match") if isinstance(raw, dict) else None
            if not isinstance(match, dict):
                raise _Problem("not a JSON object", "blocked.match")
            starts = match.get("text_starts", [])
            if not isinstance(starts, list) or len(starts) > 4:
                raise _Problem("not a list of at most 4 texts", "blocked.match.text_starts")
            texts = tuple(_text(start, 200, f"blocked.match.text_starts.{position}") for position, start in enumerate(starts, 1))
            if any(len(text) < 8 for text in texts):
                raise _Problem("shorter than 8 characters", "blocked.match.text_starts")
            codes = match.get("codes", [])
            if not isinstance(codes, list) or len(codes) > 8 or any(type(code) is not int or abs(code) >= 2**31 for code in codes):
                raise _Problem("not a list of at most 8 whole numbers", "blocked.match.codes")
            if not texts and not codes:
                raise _Problem("needs text_starts or codes", "blocked.match")
            admin, ignored = _sentence(raw.get("admin"), "blocked.admin", _VENDOR_VALUE)
        except _Problem as exc:
            self.problem(file, exc.field, exc.rule, "the service's own text is passed on as it is")
            return None
        self.unknown(file, "blocked", ignored + len(raw.keys() - {"match", "admin"}) + len(match.keys() - {"text_starts", "codes"}))
        return ServiceBlockRule(match=BlockedMatch(text_starts=texts, codes=tuple(codes)), admin=admin)

    def read_approvals_address(self, file, value):
        """A host and an optional path; displayed verbatim, linked with an ``https://`` prefix."""
        try:
            if not isinstance(value, str) or not 1 <= len(value) <= 200 or "://" in value or value.startswith("/") or any(mark in value for mark in "?#@\\{}"):
                raise ValueError
            ServiceEntry.fixed_https_address("https://" + value, _LinkField())
        except ValueError:
            self.problem(file, "approvals_address", "not a host and path this release accepts", "its sentences are not shown")
            return None
        return value

    def disconnect_notes(self, file, raw):
        if not isinstance(raw, dict):
            self.problem(file, "disconnect_note", "not a JSON object", _NOTE_HIDDEN)
            return {}
        self.unknown(file, "disconnect_note", len(raw.keys() - {"personal", "company"}))
        result = {}
        for scope in ("personal", "company"):
            if scope in raw:
                if note := self.optional_localized(file, f"disconnect_note.{scope}", raw[scope], _NOTE_HIDDEN, allowed=_GUIDE_VALUES | {"service"}):
                    result[scope] = note
        return result

    def read_guide(self, file, raw):
        steps = []
        marked = False
        try:
            raw_steps = raw.get("steps") if isinstance(raw, dict) else None
            if not isinstance(raw_steps, list) or not raw_steps:
                raise _Problem("needs at least one step", "guide.steps")
            if len(raw_steps) > 12:
                raise _Problem("more than 12 steps", "guide.steps")
            for position, item in enumerate(raw_steps, 1):
                field = f"guide.steps.{position}"
                if not isinstance(item, dict):
                    raise _Problem("not a JSON object", field)
                text, ignored = _localized(item.get("text"), 600, f"{field}.text", allowed=_GUIDE_VALUES | {"scopes"}, bold=True)
                address = item.get("return_address", False)
                if type(address) is not bool:
                    raise _Problem("not a boolean", f"{field}.return_address")
                if address and marked:
                    raise _Problem("marked on more than one step", f"{field}.return_address")
                marked |= address
                self.unknown(file, field, ignored + len(item.keys() - {"text", "return_address", "link"}))
                link = item.get("link")
                if "link" in item:
                    try:
                        if not isinstance(link, str) or len(link) > 200 or "{" in link or "}" in link:
                            raise ValueError
                        ServiceEntry.fixed_https_address(link, _LinkField())
                    except ValueError:
                        self.problem(file, f"{field}.link", "not an HTTPS address this release accepts", "the link is not shown")
                        link = None
                steps.append(SetupStep(text=text, return_address=address, link=link))
        except _Problem as exc:
            self.problem(file, exc.field, exc.rule, _GUIDE_HIDDEN)
            return None
        self.unknown(file, "guide", len(raw.keys() - {"steps", "note"}))
        note = self.optional_localized(file, "guide.note", raw["note"], _NOTE_HIDDEN, allowed=_GUIDE_VALUES) if "note" in raw else None
        return SetupGuide(steps=steps, note=note)

    def load(self):
        try:
            revision = self.revision()
        except _Problem as exc:
            self.problem("pack.json", exc.field, exc.rule, "the revision is unset")
            revision = None
        self.hashes.clear()
        paths = sorted(self.root.iterdir())
        names = {path.name for path in paths}
        old = sorted(names & _LEGACY)
        if "connections" in names:
            for name in old:
                self.problem(name, "", "ignored in favour of connections/")
            try:
                self.read_index()
            except _Problem as exc:
                self.problem(_INDEX, exc.field, exc.rule, "no service is offered")
                return self.empty_catalogue("unreadable", revision)
        elif old:
            self.problem("", "", "move the service catalogue to connections/")
            return self.empty_catalogue("unreadable", revision)
        for path in paths:
            if path.name in _LEGACY:
                continue
            if path.name.startswith(".") or path.name in _TOP_LEVEL or (path.name == "themes" and path.is_dir()) or (path.name == "roles" and synth_start.SYNTH_START_READY):
                continue
            if _ID_PATTERN.fullmatch(path.name) and not path.is_symlink() and path.is_dir():
                self.problem(path.name, "", "not a folder this release reads")
            else:
                self.stray += 1
        if "connections" not in names:
            return self.empty_catalogue("ready", revision)
        entries = self.read_entries()
        self.read_clients(entries)
        if self.stray:
            self.problem("", "", "1 file is not part of the pack" if self.stray == 1 else f"{self.stray} files are not part of the pack")
        catalogue = ServiceCatalog(entries, tuple(Path(file).stem for file, _ in self.left_out), verification=self.verification)
        self.read_descriptions(catalogue)
        self.read_conditions(catalogue)
        self.read_reviews(catalogue)
        catalogue.categories = tuple(self.categories.values())
        catalogue._clients = self.clients
        catalogue.sign_in_address = self.sign_in_address
        catalogue._pictures = {entry.id: self.pictures[entry.display.picture] for entry in catalogue.entries() if entry.display.picture}
        digest = hashlib.sha256()
        for name, hashed in sorted(self.hashes.items()):
            digest.update(name.encode("utf-8") + b"\x00" + hashed)
        catalogue.report = PackReport(str(self.root), "ready", revision, digest.hexdigest()[:12], tuple(sorted(self.left_out)), self.problem_lines(), tuple(catalogue._pictures))
        return catalogue

    def empty_catalogue(self, state, revision):
        catalogue = ServiceCatalog([], (), verification=self.verification)
        catalogue.sign_in_address = self.sign_in_address
        catalogue.report = PackReport(str(self.root), state, revision, problems=self.problem_lines())
        return catalogue

    def problem_lines(self):
        order = {"": 0, "pack.json": 1, "connections.json": 2, "services": 3, "clients": 4, "pictures": 5}
        return tuple(text for _, text in sorted(self.problems, key=lambda entry: (order.get(entry[0].removeprefix("connections/").split("/", 1)[0], 0), entry[0])))


class _LinkField:
    field_name = "link"


def read_service_pack(path, *, verification):
    catalogue = ServiceCatalog([], (), verification=verification)
    if path is None:
        return catalogue
    try:
        root = Path(path)
        catalogue.report = PackReport(str(root))
        try:
            root.stat()
        except FileNotFoundError:
            return catalogue
        return _PackReader(root, verification).load()
    except (OSError, RuntimeError, ValueError, RecursionError, OverflowError):
        catalogue.report = replace(catalogue.report, state="unreadable", problems=("product pack: cannot be read",))
        return catalogue


def read_sign_in_address(path) -> str | None:
    """Only the sign-in service's address; faults are told where the whole pack is read."""
    try:
        reader = _PackReader(Path(path), False)
        reader.revision()
    except (OSError, RuntimeError, ValueError, RecursionError, OverflowError):
        return None
    return reader.sign_in_address


def pack_summary(catalogue):
    report = catalogue.report
    if report.state == "none":
        reason = f"no directory at {report.source}" if report.source else "product_pack.path is not set"
        return f"product pack: none ({reason})"
    prefix = f"product pack at {report.source}: "
    problem_count = _count(len(report.problems), "problem")
    if report.state == "unreadable":
        return f"{prefix}unreadable; {problem_count}"
    if report.digest is None:
        return f"{prefix}no services, revision {report.revision or 'unset'}; {problem_count}"
    entries = catalogue.valid_entries()
    awaiting = sum(not entry.verified for entry in entries)
    offered = len(catalogue.entries())
    offered_summary = f"{offered} offered, {awaiting} awaiting test"
    if awaiting and offered == len(entries):
        offered_summary = f"{offered} offered ({awaiting} untested, VERIFICATION MODE)"
    guides = sum(client.guide is not None for client in catalogue._clients.values())
    picture_count = _count(len(report.pictures), "picture")
    return (
        f"{prefix}connections.json format 1, revision {report.revision or 'unset'}, sha256 {report.digest}; "
        f"{_count(len(entries) + len(report.left_out), 'service')}: {offered_summary}, {len(report.left_out)} left out; "
        f"{_count(guides, 'guide')}; {picture_count}; {problem_count}"
    )

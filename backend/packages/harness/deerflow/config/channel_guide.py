"""What setting up and opening a chat app needs, from the pack's ``channels/<id>.json``.

What a chat service calls things, and where, is data of the pack. A mistake
drops the smallest part that can go, at worst this file; the app stays. Texts
and links go through the checks of the guides for services (``deerflow.mcp.service_pack``).
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from pydantic import BaseModel

from deerflow.mcp.service_catalog import LocalizedText, ServiceEntry
from deerflow.mcp.service_pack import _FORBIDDEN, _PLACEHOLDER, _invalid_constant, _LinkField, _localized, _Problem, _unique_object

from .product_identity import _read

# The key fields of each app's form; the channel routes own their labels.
FIELDS = {
    "slack": ("bot_token", "app_token"),
    "discord": ("bot_token",),
    "feishu": ("app_id", "app_secret"),
    "dingtalk": ("client_id", "client_secret"),
    "wecom": ("bot_id", "bot_secret"),
    "wechat": ("bot_token",),
    "qq": ("app_id", "client_secret"),
}
# Besides ``https``, ``open`` may address the installed client of these apps.
OPEN_SCHEMES = {"slack": "slack"}
REASONS = ("bot-token-refused", "app-token-refused", "app-token-scope", "no-connection", "link-disabled")
_TEXT_VALUES = frozenset({"product", "app", "provider", "bot"})
_OPEN_VALUES = frozenset({"team", "bot_user", "app_id"})
_FILE_VALUES = frozenset({"settings"})
_TOP = {"format", "intro", "steps", "settings", "keys", "refusals", "open", "find", "channel"}
_MAX_DEPTH = 20
# What browsers and services still take in one address.
_MAX_LINK = 8000
# The longest each name can be; a longer one is cut, so a link checked here stays within the limit.
_NAME_LIMITS = {"product": 40, "app": 80, "provider": 80, "bot": 80}


class GuideLink(BaseModel):
    label: LocalizedText
    url: str


class GuidePaste(BaseModel):
    label: LocalizedText
    text: LocalizedText
    settings: str = ""


class GuideStep(BaseModel):
    title: LocalizedText
    text: LocalizedText | None = None
    link: GuideLink | None = None
    do: tuple[LocalizedText, ...] = ()
    note: LocalizedText | None = None
    paste: GuidePaste | None = None
    key: str | None = None


class GuideKey(BaseModel):
    begins: str | None = None
    again: LocalizedText | None = None


class GuideSection(BaseModel):
    title: LocalizedText
    text: LocalizedText


class ChannelGuide(BaseModel):
    """What an administrator reads while setting an app up."""

    intro: LocalizedText | None = None
    steps: tuple[GuideStep, ...]
    keys: dict[str, GuideKey] = {}
    refusals: dict[str, LocalizedText] = {}
    channel: GuideSection | None = None


def _fill(text, values):
    # One pass: a name that itself holds braces is not filled again.
    return _PLACEHOLDER.sub(lambda match: values.get(match[1], match[0]), text)


def _filled(node, values):
    """``node`` with the placeholders of every text in two languages filled."""
    if isinstance(node, LocalizedText):
        return LocalizedText(en=_fill(node.en, values), zh=_fill(node.zh, values))
    if isinstance(node, BaseModel):
        return node.model_copy(update={name: _filled(getattr(node, name), values) for name in type(node).model_fields})
    if isinstance(node, dict):
        return {key: _filled(value, values) for key, value in node.items()}
    if isinstance(node, tuple):
        return tuple(_filled(value, values) for value in node)
    return node


def _filled_json(node, values):
    if isinstance(node, str):
        return _fill(node, values)
    if isinstance(node, dict):
        return {key: _filled_json(value, values) for key, value in node.items()}
    if isinstance(node, list):
        return [_filled_json(value, values) for value in node]
    return node


def _cut(values):
    return {name: value[: _NAME_LIMITS[name]] for name, value in values.items()}


def _shown(values):
    # Names are filled before the page reads the bold marks, so theirs must not count.
    return {name: value.replace("*", "\u2217") for name, value in _cut(values).items()}


def _encoded(settings):
    return quote(json.dumps(settings, ensure_ascii=False, separators=(",", ":")), safe="")


@dataclass(frozen=True)
class AppGuide:
    """One app's file as read, its placeholders not yet filled."""

    page: ChannelGuide
    settings: dict | None = None
    open: str | None = None
    find: LocalizedText | None = None

    def render(self, values: dict[str, str]) -> ChannelGuide:
        page = _filled(self.page, _shown(values))
        if self.settings is None:
            return page
        settings = _filled_json(self.settings, _cut(values))
        compact = _encoded(settings)
        readable = json.dumps(settings, ensure_ascii=False, indent=2)
        steps = tuple(
            step.model_copy(
                update={
                    "link": step.link and step.link.model_copy(update={"url": step.link.url.replace("{settings}", compact)}),
                    "paste": step.paste and step.paste.model_copy(update={"settings": readable}),
                }
            )
            for step in page.steps
        )
        return page.model_copy(update={"steps": steps})

    def open_link(self, learned: dict) -> str | None:
        """``open`` with what the adapter learned, or ``None`` while something it needs is unknown."""
        if self.open is None or any(not learned.get(name) for name in _PLACEHOLDER.findall(self.open)):
            return None
        return _PLACEHOLDER.sub(lambda match: quote(str(learned[match[1]]), safe=""), self.open)

    def find_text(self, values: dict[str, str]) -> LocalizedText | None:
        return _filled(self.find, _shown(values))


def _address(value, allowed, scheme=None):
    """An ``https`` address, or one of the app's own ``scheme``, with placeholders outside the host."""
    if not isinstance(value, str) or not 0 < len(value) <= 600 or _FORBIDDEN.search(value):
        return False
    probe = _PLACEHOLDER.sub(lambda match: "x" if match[1] in allowed else match[0], value)
    if "{" in probe or "}" in probe:
        return False
    try:
        parts = urlsplit(value)
        if "{" in parts.netloc:
            return False
        if scheme and parts.scheme == scheme:
            return bool(parts.netloc) and "\\" not in value and not any(c.isspace() for c in value)
        ServiceEntry.fixed_https_address(probe, _LinkField())
    except ValueError:
        return False
    return True


class _Reader:
    def __init__(self, app, problems):
        self.app = app
        self.file = f"channels/{app}.json"
        self.problems = problems
        self.unknown = 0

    def problem(self, field, rule, effect):
        self.problems.append(f"{self.file}: {field + ': ' if field else ''}{rule}, {effect}")

    def text(self, value, field, limit=600):
        text, extra = _localized(value, limit, field, allowed=_TEXT_VALUES, bold=True)
        if any(mark in line for line in (text.en, text.zh) for mark in "<>"):
            raise _Problem("markup is not shown", field)
        self.unknown += extra
        return text

    def fields(self, value, field, known):
        if not isinstance(value, dict):
            raise _Problem("not a JSON object", field)
        self.unknown += len(value.keys() - known)
        return value

    def optional(self, holder, name, field, read):
        """``read(holder[name])``, or nothing and a line when it is wrong."""
        if name not in holder:
            return None
        try:
            return read(holder[name], field)
        except _Problem as exc:
            self.problem(exc.field, exc.rule, "not shown")
            return None

    def settings(self, value, field):
        if not isinstance(value, dict):
            raise _Problem("not a JSON object", field)
        nodes = [(value, 0)]
        while nodes:
            node, depth = nodes.pop()
            if depth > _MAX_DEPTH:
                raise _Problem(f"nested more than {_MAX_DEPTH} deep", field)
            if isinstance(node, dict):
                # A name is not a text, so nothing in it is filled.
                if any(_PLACEHOLDER.search(name) for name in node):
                    raise _Problem("unknown placeholder", field)
                nodes.extend((name, depth) for name in node)
                nodes.extend((item, depth + 1) for item in node.values())
            elif isinstance(node, list):
                nodes.extend((item, depth + 1) for item in node)
            elif isinstance(node, str):
                if re.search("[\ud800-\udfff]", node):
                    raise _Problem("a text that cannot be encoded", field)
                if set(_PLACEHOLDER.findall(node)) - _TEXT_VALUES:
                    raise _Problem("unknown placeholder", field)
            elif isinstance(node, float) and not math.isfinite(node):
                raise _Problem("a number that is not finite", field)
        return value

    def lettered(self, value, field):
        if not isinstance(value, list) or not 1 <= len(value) <= 8:
            raise _Problem("needs one to eight texts", field)
        return tuple(self.text(item, f"{field}[{position}]") for position, item in enumerate(value, 1))

    def link(self, value, field):
        value = self.fields(value, field, {"label", "url"})
        label = self.text(value.get("label"), f"{field}.label", 160)
        if not _address(value.get("url"), _FILE_VALUES):
            raise _Problem("not an address this release accepts", f"{field}.url")
        if value["url"].count("{settings}") > 1:
            raise _Problem("{settings} more than once", f"{field}.url")
        return GuideLink(label=label, url=value["url"])

    def paste(self, value, field):
        value = self.fields(value, field, {"label", "text"})
        return GuidePaste(label=self.text(value.get("label"), f"{field}.label", 160), text=self.text(value.get("text"), f"{field}.text"))

    def section(self, value, field):
        value = self.fields(value, field, {"title", "text"})
        return GuideSection(title=self.text(value.get("title"), f"{field}.title", 160), text=self.text(value.get("text"), f"{field}.text"))

    def step(self, raw, field, settings, settings_given, keys):
        raw = self.fields(raw, field, {"title", "text", "link", "do", "note", "paste", "key"})
        title = self.text(raw.get("title"), f"{field}.title", 160)
        text = self.optional(raw, "text", f"{field}.text", self.text)
        link = self.optional(raw, "link", f"{field}.link", self.link)
        filled = link is not None and "{settings}" in link.url
        if filled and settings is None:
            if not settings_given:
                self.problem(f"{field}.link.url", "{settings} without settings", "not shown")
            link = None
        do = self.optional(raw, "do", f"{field}.do", self.lettered) or ()
        paste = None
        if "paste" in raw:
            if link is not None and filled:
                paste = self.optional(raw, "paste", f"{field}.paste", self.paste)
            elif link is not None or "link" not in raw:  # A dropped link has its own line.
                self.problem(f"{field}.paste", "only a link with {settings} has it", "not shown")
        if link is not None and filled and settings is not None:
            longest = {name: "\U0010ffff" * limit for name, limit in _NAME_LIMITS.items()}
            if len(link.url.replace("{settings}", _encoded(_filled_json(settings, longest)))) > _MAX_LINK:
                self.problem(f"{field}.link.url", f"longer than {_MAX_LINK} characters once filled", "not shown")
                link = None  # What is there to copy stays.
        if not (text or link or do or paste):
            raise _Problem("needs text, do or link", field)
        key = None
        if "key" in raw:
            if raw["key"] not in FIELDS[self.app]:
                self.problem(f"{field}.key", "names no field of this app", "not shown")
            elif raw["key"] in keys:
                self.problem(f"{field}.key", "already in an earlier step", "not shown")
            else:
                key = raw["key"]
                keys.add(key)
        return GuideStep(title=title, text=text, link=link, do=do, note=self.optional(raw, "note", f"{field}.note", self.text), paste=paste, key=key)

    def keys(self, raw):
        result = {}
        if not isinstance(raw, dict):
            self.problem("keys", "not a JSON object", "not shown")
            return result
        if count := len(raw.keys() - set(FIELDS[self.app])):
            self.problem("keys", "names no field of this app" if count == 1 else f"{count} names are no field of this app", "not used")
        for name in FIELDS[self.app]:
            if name not in raw:
                continue
            try:
                value = self.fields(raw[name], f"keys.{name}", {"begins", "again"})
            except _Problem as exc:
                self.problem(exc.field, exc.rule, "not used")
                continue
            begins = value.get("begins")
            if "begins" in value and not (isinstance(begins, str) and re.fullmatch(r"[!-~]{1,20}", begins)):
                self.problem(f"keys.{name}.begins", "not the start of a key", "not used")
                begins = None
            result[name] = GuideKey(begins=begins, again=self.optional(value, "again", f"keys.{name}.again", self.text))
        return result

    def refusals(self, raw):
        if not isinstance(raw, dict):
            self.problem("refusals", "not a JSON object", "not shown")
            return {}
        if count := len(raw.keys() - set(REASONS)):
            self.problem("refusals", "a reason this release does not know" if count == 1 else f"{count} reasons this release does not know", "not used")
        texts = {reason: self.optional(raw, reason, f"refusals.{reason}", self.text) for reason in REASONS}
        return {reason: text for reason, text in texts.items() if text}

    def opening(self, value, field):
        if not _address(value, _OPEN_VALUES, OPEN_SCHEMES.get(self.app)):
            raise _Problem("not an address this release accepts", field)
        return value

    def read(self, raw):
        if not isinstance(raw, dict):
            raise _Problem("not a JSON object")
        if type(raw.get("format")) is not int or raw["format"] != 1:
            raise _Problem("format is not one this release reads", "format")
        self.unknown += len(raw.keys() - _TOP)
        steps = raw.get("steps")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
            raise _Problem("needs one to twelve steps", "steps")
        intro = self.optional(raw, "intro", "intro", self.text)
        settings = self.optional(raw, "settings", "settings", self.settings)
        named = set()
        steps = tuple(self.step(step, f"steps[{position}]", settings, "settings" in raw, named) for position, step in enumerate(steps, 1))
        page = ChannelGuide(
            intro=intro,
            steps=steps,
            keys=self.keys(raw.get("keys", {})),
            refusals=self.refusals(raw.get("refusals", {})),
            channel=self.optional(raw, "channel", "channel", self.section),
        )
        result = AppGuide(page=page, settings=settings, open=self.optional(raw, "open", "open", self.opening), find=self.optional(raw, "find", "find", self.text))
        if self.unknown:
            count = "1 field this release does not know was" if self.unknown == 1 else f"{self.unknown} fields this release does not know were"
            self.problems.append(f"{self.file}: {count} ignored")
        return result


def read_guides(fd: int, listed, problems: list[str]) -> dict[str, AppGuide]:
    """The guides of the apps ``channels.json`` lists, from the open ``channels`` directory."""
    guides = {}
    unnamed = 0
    files = []
    for name in sorted(os.listdir(fd)):
        if name.startswith(".") or not name.endswith(".json") or name == "channels.json":
            continue
        if re.fullmatch(r"[a-z0-9_-]{1,40}\.json", name):
            files.append(name.removesuffix(".json"))
        else:
            unnamed += 1
    if unnamed:
        problems.append(f"channels/: {unnamed} file{'' if unnamed == 1 else 's'} named like no app, not used")
    for app in files:
        if app not in listed:
            problems.append(f"channels/{app}.json: app not listed by channels.json, not used")
            continue
        if app not in FIELDS:
            problems.append(f"channels/{app}.json: this app takes no guide, not used")
            continue
        reader = _Reader(app, problems)
        try:
            try:
                data = _read(fd, f"{app}.json", 65536)
            except (OSError, ValueError):
                raise _Problem("not a regular file of at most 64 KiB") from None
            try:
                raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
            except _Problem:
                raise
            except (ValueError, RecursionError):
                raise _Problem("not valid JSON") from None
            guides[app] = reader.read(raw)
        except _Problem as exc:
            reader.problem(exc.field, exc.rule, "the file is not used")
        except Exception:
            reader.problem("", "cannot be read", "the file is not used")
    return guides

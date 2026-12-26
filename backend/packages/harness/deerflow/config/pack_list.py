"""A short list the customer or the product pack writes, read entry by entry.

``<key>.json`` in the customer's folder, ``<key>/<key>.json`` in the pack:
``{"format": 1, "<key>": [...]}``. The customer's may also be a bare list, the
form ``config.yaml`` takes. A bad entry is left out and the others are kept.
Problems are returned, never raised, and say where and which rule, never what
was written there.
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from deerflow.mcp.service_pack import SERVICE_GLYPHS

from .hidden_characters import can_be_seen, first_hidden_character, without_unseen
from .product_identity import _read
from .ui_config import first_control_or_reordering_character

LANGUAGES = ("en", "zh")

Texts = dict[str, str]
Source = Literal["customer", "pack"]
#: The entry that is being read, for what the log says about one of its texts.
_entry: ContextVar[str] = ContextVar("pack_list_entry", default="")


class Fault(Exception):
    """``field: rule``, holding nothing the file said."""


class Entry(Protocol):
    id: str


class _Twice(dict):
    """A JSON object that wrote one of its keys twice."""


def _pairs(pairs: list) -> dict:
    result = dict(pairs)
    return result if len(result) == len(pairs) else _Twice(result)


def _twice(value: object) -> bool:
    if isinstance(value, dict):
        return isinstance(value, _Twice) or any(map(_twice, value.values()))
    return isinstance(value, list) and any(map(_twice, value))


def both(en: str, zh: str) -> Texts:
    return {"en": en, "zh": zh}


def read_text(value: object, name: str, limit: int, *, lines: bool = False, open_end: bool = False, hidden_is_fault: bool = False) -> str:
    """``lines``: it may break lines. ``open_end``: what it ends with is kept.

    ``hidden_is_fault``: a job's text, which was left out for a control or a
    hidden character before and still is. What else nobody sees is taken out.
    """
    if not isinstance(value, str):
        raise Fault(f"{name}: not text")
    value = value.lstrip() if open_end else value.strip()
    if not value:
        raise Fault(f"{name}: empty")
    if len(value) > limit:
        raise Fault(f"{name}: longer than {limit} characters")
    if first_control_or_reordering_character(value, allow_newlines=lines) is not None or any(0xD800 <= ord(char) <= 0xDFFF or (hidden_is_fault and 0x80 <= ord(char) <= 0x9F) for char in value):
        raise Fault(f"{name}: a control or reordering character")
    if "\u2028" in value or "\u2029" in value:
        raise Fault(f"{name}: a line or paragraph separator")
    if not any(map(can_be_seen, value)):
        raise Fault(f"{name}: nothing that can be seen")
    if hidden_is_fault and first_hidden_character(value) is not None:
        raise Fault(f"{name}: an invisible character")
    value = without_unseen(value, where=_entry.get() + name, stand_in="", allow_newlines=lines)
    if not value:
        raise Fault(f"{name}: nothing that can be seen")
    return value


def read_texts(value: object, name: str, limit: int, *, lines: bool = False, open_end: bool = False, hidden_is_fault: bool = False) -> Texts:
    if not isinstance(value, dict) or set(value) != set(LANGUAGES):
        raise Fault(f"{name}: both en and zh are needed, and no other")
    return {language: read_text(value[language], f"{name}.{language}", limit, lines=lines, open_end=open_end, hidden_is_fault=hidden_is_fault) for language in LANGUAGES}


def read_icon(entry: dict) -> str | None:
    icon = entry.get("icon")
    if "icon" in entry and (not isinstance(icon, str) or icon not in SERVICE_GLYPHS):
        raise Fault("icon: not a pictogram this release has")
    return icon


@dataclass(frozen=True)
class Found[T: Entry]:
    entries: tuple[T, ...] = ()
    problems: tuple[str, ...] = ()
    #: There is a file, and it gives no list.
    unreadable: bool = False
    #: The file wrote entries, though perhaps none that can be used.
    written: bool = False
    #: What entries that gave nothing wrote as their id, each once and in any form.
    left_out: tuple[str, ...] = ()


def _pack_bytes(root: Path, path: str, limit: int) -> bytes:
    """A regular file of the pack itself: no link, no pipe."""
    fd = os.open(root, os.O_RDONLY | os.O_NONBLOCK | os.O_DIRECTORY)
    try:
        return _read(fd, path, limit)
    finally:
        os.close(fd)


def _customer_bytes(root: Path, path: str, limit: int) -> bytes:
    file = root / path
    try:
        fd = os.open(file, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        if file.is_symlink():
            raise ValueError("a link that leads nowhere") from None
        raise
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError("too large")
    return data


@dataclass(frozen=True)
class PackList[T: Entry]:
    key: str
    #: What one entry is called in the report.
    noun: str
    most: int
    max_bytes: int
    #: Gets a JSON object and raises ``Fault``. ``old_form=``: the form
    #: ``config.yaml`` takes is allowed. ``as_list=``: the document is a bare list.
    read_entry: Callable[..., T]
    #: Whether a list with nothing but bad entries is passed over like a broken one.
    needs_one: bool = False
    #: Whether the report says what is wrong with a file as a whole. The rows of a new chat were released without.
    explains: bool = False

    def read_file(self, root: str | Path | None, source: Source) -> Found[T] | None:
        """One place's list, or None where it has no file."""
        if not root:
            return None
        path, name, read = (f"{self.key}.json", f"customer's {self.key}.json", _customer_bytes) if source == "customer" else (f"{self.key}/{self.key}.json", f"{self.key}/{self.key}.json", _pack_bytes)
        try:
            document = json.loads(read(Path(root), path, self.max_bytes).decode("utf-8-sig"), object_pairs_hook=_pairs)
            return self._kept(document, name, old_form=source == "customer")
        except FileNotFoundError:
            return None
        except Fault as fault:
            rule = str(fault)
        except (json.JSONDecodeError, UnicodeDecodeError):
            rule = "not valid JSON"
        except (OSError, ValueError, RecursionError):
            # The last one also from an entry: the parser goes deeper than a walk through what it gives.
            rule = "cannot be read"
        return Found(problems=(f"{name}: {rule if self.explains else 'cannot be read'}",), unreadable=True)

    def _kept(self, document: object, name: str, *, old_form: bool) -> Found[T]:
        entries, extra = self._entries(document, old_form=old_form)
        kept: dict[str, T] = {}
        problems = [f"{name}: unknown fields ignored"] if extra else []
        for position, raw in enumerate(entries, 1):
            prefix = f"{name}: {self.key}[{position}]"
            if position > self.most:
                problems.append(f"{prefix} and later: more than {self.most} entries")
                break
            try:
                if not isinstance(raw, dict):
                    raise Fault("not a JSON object")
                if _twice(raw):
                    raise Fault("a key written twice")
                reading = _entry.set(f"{prefix}.")
                try:
                    entry = self.read_entry(raw, as_list=isinstance(document, list), old_form=old_form)
                finally:
                    _entry.reset(reading)
                if entry.id in kept:
                    raise Fault("id: repeated")
            except Fault as fault:
                problems.append(f"{prefix}{'.' if ':' in str(fault) else ': '}{fault}")
            else:
                kept[entry.id] = entry
        named = dict.fromkeys(raw["id"] for raw in entries if isinstance(raw, dict) and isinstance(raw.get("id"), str))
        return Found(tuple(kept.values()), tuple(problems), written=bool(entries), left_out=tuple(name for name in named if name not in kept))

    def _entries(self, document: object, *, old_form: bool) -> tuple[list, bool]:
        """The file's list, and whether the document had fields of its own that are not read."""
        if old_form and isinstance(document, list):
            return document, False
        if not isinstance(document, dict):
            raise Fault(f'{"a bare list, " if isinstance(document, list) else ""}not {{"format": 1, "{self.key}": [...]}}')
        if isinstance(document, _Twice):
            raise Fault("a key written twice")
        if type(document.get("format")) is not int or document["format"] != 1:
            raise Fault("format: missing or not 1")
        if not isinstance(document.get(self.key), list):
            raise Fault(f"{self.key}: missing or not a list")
        return document[self.key], bool(document.keys() - {"format", self.key})

    def that_holds(self, pack: str | Path | None, customer: str | Path | None) -> tuple[Source | None, Found[T]]:
        """The customer's list, else the pack's, with every problem met on the way; no source where neither gives one."""
        problems: list[str] = []
        unreadable = False
        for root, source in ((customer, "customer"), (pack, "pack")):
            found = self.read_file(root, source)
            if found is None:
                continue
            problems.extend(found.problems)
            unreadable = unreadable or found.unreadable
            if not found.unreadable and (found.entries or not found.written or not self.needs_one):
                return source, Found(found.entries, tuple(problems), unreadable, left_out=found.left_out)
        return None, Found((), tuple(problems), unreadable)

    def report_lines(self, pack: str | Path | None, customer: str | Path | None) -> list[str]:
        """What each file that is there gives. Nothing where there is none."""
        lines = []
        for root, source in ((pack, "pack"), (customer, "customer")):
            found = self.read_file(root, source)
            if found is None:
                continue
            if not found.unreadable:
                owner = self.key if source == "pack" else f"customer's {self.key}"
                lines.append(f"{owner}: {len(found.entries)} {self.noun}{'' if len(found.entries) == 1 else 's'}")
            lines.extend(found.problems)
        return lines

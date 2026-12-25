"""The rows a new chat may offer somebody who has not typed anything yet.

The list is read from the customer's ``starters.json``, else from the product pack's
``starters/starters.json``, else it is the one built in here. A bad entry is left
out and the others are kept; a broken file is passed over for the next list.
Problems are returned, never raised, and say where and which rule, never what
was written there.

A file is ``{"format": 1, "starters": [...]}``. The customer's may also be the
list ``ui.starters`` takes, whose entries write their prompt into the box.
"""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal
from unicodedata import category

from deerflow.config.ui_config import DEFAULT_PRODUCT_NAME, MAX_STARTER_PROMPT_CHARS, MAX_STARTER_TITLE_CHARS, MAX_STARTERS, first_control_or_reordering_character
from deerflow.mcp.service_pack import SERVICE_GLYPHS

from .product_identity import _read

PACK_FILE = "starters/starters.json"
DEFAULT_DAYS, MAX_DAYS = 3, 30
_MAX_BYTES = 65536
_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
_CUSTOMER_NAME = "customer's starters.json"

#: Each kind: the fields it must have, and those it may have, beside id, does and days.
_KINDS = {
    "ask": (("title", "question"), ("text", "help", "icon")),
    "attach": (("title",), ("text", "icon")),
    "speak": (("title",), ("text", "icon")),
    "write": (("title", "message"), ("text", "icon")),
    "chat_app": ((), ()),
}
_LIMITS = {"title": MAX_STARTER_TITLE_CHARS, "text": 120, "question": 120, "help": 240, "message": MAX_STARTER_PROMPT_CHARS}
_LANGUAGES = ("en", "zh")
#: Letters and symbols by their category, yet blank on screen.
_BLANK = frozenset("\u115f\u1160\u3164\uffa0\u2800")

Texts = dict[str, str]


@dataclass(frozen=True)
class StarterRow:
    id: str
    does: Literal["ask", "attach", "speak", "write", "chat_app"]
    days: int = DEFAULT_DAYS
    icon: str | None = None
    # None on ``chat_app``: the screen words that row itself.
    title: Texts | None = None
    text: Texts | None = None
    question: Texts | None = None
    help: Texts | None = None
    message: Texts | None = None


@dataclass(frozen=True)
class StarterList:
    source: Literal["customer", "pack", "product"]
    rows: tuple[StarterRow, ...]
    problems: tuple[str, ...] = ()
    #: A file that should have held the list, or may have, could not be read.
    unreadable: bool = False
    #: The ids of entries that gave no row, where the id itself could be read.
    left_out: tuple[str, ...] = ()


def _both(en: str, zh: str) -> Texts:
    return {"en": en, "zh": zh}


_PRODUCT_ROWS = (
    StarterRow(
        "your-work",
        "ask",
        title=_both("Tell it about your work", "说说你的工作"),
        text=_both("It says what it could do for you", "看看它能帮你做什么"),
        question=_both("What do you do, and what takes too much of your time?", "你做什么工作？哪些事占用了你太多时间？"),
        help=_both("Two or three sentences are enough. You get back what {product} could do for you.", "写两三句话就够了。{product} 会告诉你它能帮上什么忙。"),
    ),
    StarterRow("file", "attach", title=_both("Attach a file and ask about it", "添加文件并提问"), text=_both("A spreadsheet, a PDF, a document or a photo", "电子表格、PDF、文档或照片")),
    StarterRow("voice", "speak", title=_both("Say it out loud", "把问题说出来"), text=_both("Your words are typed into the box for you to check", "你的话会转成文字显示在输入框中，供你检查")),
    StarterRow("chat-app", "chat_app"),
)


class _Fault(Exception):
    """``field: rule``, holding nothing the file said."""


class _Twice(dict):
    """A JSON object that wrote one of its keys twice."""


def _pairs(pairs: list) -> dict:
    result = dict(pairs)
    return result if len(result) == len(pairs) else _Twice(result)


def _twice(value: object) -> bool:
    if isinstance(value, dict):
        return isinstance(value, _Twice) or any(map(_twice, value.values()))
    return isinstance(value, list) and any(map(_twice, value))


def _visible(letter: str) -> bool:
    kind = category(letter)
    return kind[0] not in "MZ" and kind not in {"Cc", "Cf", "Cn"} and letter not in _BLANK


def _text(value: object, field: str, name: str) -> str:
    if not isinstance(value, str):
        raise _Fault(f"{name}: not text")
    value = value.strip()
    if not value:
        raise _Fault(f"{name}: empty")
    if len(value) > _LIMITS[field]:
        raise _Fault(f"{name}: longer than {_LIMITS[field]} characters")
    if first_control_or_reordering_character(value, allow_newlines=field == "message") is not None or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise _Fault(f"{name}: a control or reordering character")
    if "\u2028" in value or "\u2029" in value:
        raise _Fault(f"{name}: a line or paragraph separator")
    if not any(map(_visible, value)):
        raise _Fault(f"{name}: nothing that can be seen")
    return value


def _texts(value: object, field: str) -> Texts:
    if not isinstance(value, dict) or set(value) != set(_LANGUAGES):
        raise _Fault(f"{field}: both en and zh are needed, and no other")
    return {language: _text(value[language], field, f"{field}.{language}") for language in _LANGUAGES}


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise _Fault("id: not a lower-case name of at most 64 characters")
    return value


def _old_row(entry: dict) -> StarterRow:
    """An entry as ``ui.starters`` writes it."""
    if entry.keys() - {"id", "title", "prompt"}:
        raise _Fault("unknown field")
    for field in ("title", "prompt"):
        if field not in entry:
            raise _Fault(f"{field}: missing")
    identifier = _identifier(entry.get("id"))
    title, message = (_text(entry.get(key), field, key) for key, field in (("title", "title"), ("prompt", "message")))
    return StarterRow(identifier, "write", title=_both(title, title), message=_both(message, message))


def _row(entry: object, *, as_list: bool, old_form: bool) -> StarterRow:
    if not isinstance(entry, dict):
        raise _Fault("not a JSON object")
    if _twice(entry):
        raise _Fault("a key written twice")
    if old_form and "does" not in entry and (as_list or "prompt" in entry):
        return _old_row(entry)
    identifier = _identifier(entry.get("id"))
    if "does" not in entry:
        raise _Fault("does: missing")
    does = entry["does"]
    if not isinstance(does, str) or does not in _KINDS:
        raise _Fault("does: not a kind of row")
    needed, optional = _KINDS[does]
    for field in entry.keys() - {"id", "does", "days", *needed, *optional}:
        raise _Fault(f"{field}: not for this kind" if field in (*_LIMITS, "icon") else "unknown field")
    for field in needed:
        if field not in entry:
            raise _Fault(f"{field}: missing")
    days = entry.get("days", DEFAULT_DAYS)
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise _Fault(f"days: not a whole number from 1 to {MAX_DAYS}")
    icon = entry.get("icon")
    if "icon" in entry and (not isinstance(icon, str) or icon not in SERVICE_GLYPHS):
        raise _Fault("icon: not a pictogram this release has")
    return StarterRow(identifier, does, days, icon, **{field: _texts(entry[field], field) for field in _LIMITS if field in entry})


def _entries(document: object, *, old_form: bool) -> tuple[list, bool]:
    """The file's list, and whether the document had fields of its own that are not read."""
    if old_form and isinstance(document, list):
        return document, False
    if isinstance(document, _Twice) or not isinstance(document, dict) or type(document.get("format")) is not int or document["format"] != 1 or not isinstance(document.get("starters"), list):
        raise ValueError("not a list of starters")
    return document["starters"], bool(document.keys() - {"format", "starters"})


def _left_out(entries: list, rows: dict) -> tuple[str, ...]:
    """Ids written in the file for which there is no row: a few lists' worth at most."""
    found: dict[str, None] = {}
    for entry in entries:
        try:
            identifier = _identifier(entry.get("id")) if isinstance(entry, dict) else None
        except _Fault:
            continue
        if identifier is not None and identifier not in rows:
            found[identifier] = None
    return tuple(found)[: 4 * MAX_STARTERS]


def _rows(data: bytes, name: str, *, old_form: bool) -> tuple[tuple[StarterRow, ...], list[str], tuple[str, ...]]:
    document = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_pairs)
    entries, extra = _entries(document, old_form=old_form)
    rows: dict[str, StarterRow] = {}
    problems = [f"{name}: unknown fields ignored"] if extra else []
    for position, entry in enumerate(entries, 1):
        prefix = f"{name}: starters[{position}]"
        if position > MAX_STARTERS:
            problems.append(f"{prefix} and later: more than {MAX_STARTERS} entries")
            break
        try:
            row = _row(entry, as_list=isinstance(document, list), old_form=old_form)
            if row.id in rows:
                raise _Fault("id: repeated")
        except _Fault as fault:
            problems.append(f"{prefix}{'.' if ':' in str(fault) else ': '}{fault}")
        else:
            rows[row.id] = row
    return tuple(rows.values()), problems, _left_out(entries, rows)


def _pack_bytes(root: Path) -> bytes:
    """A regular file of the pack itself: no link, no pipe."""
    fd = os.open(root, os.O_RDONLY | os.O_NONBLOCK | os.O_DIRECTORY)
    try:
        return _read(fd, PACK_FILE, _MAX_BYTES)
    finally:
        os.close(fd)


def _customer_bytes(root: Path) -> bytes:
    path = root / "starters.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        if path.is_symlink():
            raise ValueError("a link that leads nowhere") from None
        raise
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        data = source.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("too large")
    return data


def read_file(root: str | Path | None, source: Literal["customer", "pack"]) -> StarterList | None:
    """One place's list: None where it has no file, ``unreadable`` where it has one that gives none."""
    if not root:
        return None
    read, name = (_customer_bytes, _CUSTOMER_NAME) if source == "customer" else (_pack_bytes, PACK_FILE)
    try:
        rows, problems, left_out = _rows(read(Path(root)), name, old_form=source == "customer")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        return StarterList(source, (), (f"{name}: cannot be read",), unreadable=True)
    return StarterList(source, rows, tuple(problems), left_out=left_out)


def _named(row: StarterRow, product: str) -> StarterRow:
    return replace(
        row,
        **{field: {language: value.replace("{product}", product) for language, value in texts.items()} for field in _LIMITS if (texts := getattr(row, field)) is not None},
    )


def load_starters(pack: str | Path | None, customer: str | Path | None, *, product: str = DEFAULT_PRODUCT_NAME) -> StarterList:
    """The list that holds, with ``{product}`` filled in and every problem met on the way to it."""
    problems: list[str] = []
    unreadable = False
    for root, source in ((customer, "customer"), (pack, "pack")):
        found = read_file(root, source)
        if found is None:
            continue
        problems.extend(found.problems)
        unreadable = unreadable or found.unreadable
        if not found.unreadable:
            break
    else:
        found = StarterList("product", _PRODUCT_ROWS)
    return StarterList(found.source, tuple(_named(row, product) for row in found.rows), tuple(problems), unreadable, found.left_out)


def report_lines(pack: str | Path | None, customer: str | Path | None = None) -> list[str]:
    """For the pack check: what each file that is there gives. Nothing where there is none."""
    lines = []
    for root, source in ((pack, "pack"), (customer, "customer")):
        found = read_file(root, source)
        if found is None:
            continue
        if not found.unreadable:
            owner = "starters" if source == "pack" else "customer's starters"
            lines.append(f"{owner}: {len(found.rows)} row{'' if len(found.rows) == 1 else 's'}")
        lines.extend(found.problems)
    return lines

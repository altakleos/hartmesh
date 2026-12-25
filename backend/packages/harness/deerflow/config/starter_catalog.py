"""The rows a new chat may offer somebody who has not typed anything yet.

The customer's ``starters.json`` holds them; without it the product pack's
``starters/starters.json``; without that the product's own. A bad entry is left
out and the others are kept; a broken file is passed over for the next list.
Problems are returned, never raised, and say where and which rule, never what
was written there.

A file is ``{"format": 1, "starters": [...]}``. The customer's may also be the
list ``ui.starters`` takes, whose entries write their prompt into the box.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from deerflow.config.ui_config import DEFAULT_PRODUCT_NAME, MAX_STARTER_PROMPT_CHARS, MAX_STARTER_TITLE_CHARS, MAX_STARTERS

from .pack_list import Fault, Found, PackList, Source, Texts, both, read_icon, read_text, read_texts

DEFAULT_DAYS, MAX_DAYS = 3, 30
_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")

#: Each kind: the fields it must have, and those it may have, beside id, does and days.
_KINDS = {
    "ask": (("title", "question"), ("text", "help", "icon")),
    "attach": (("title",), ("text", "icon")),
    "speak": (("title",), ("text", "icon")),
    "write": (("title", "message"), ("text", "icon")),
    "chat_app": ((), ()),
}
_LIMITS = {"title": MAX_STARTER_TITLE_CHARS, "text": 120, "question": 120, "help": 240, "message": MAX_STARTER_PROMPT_CHARS}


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


_PRODUCT_ROWS = (
    StarterRow(
        "your-work",
        "ask",
        title=both("Tell it about your work", "说说你的工作"),
        text=both("It says what it could do for you", "看看它能帮你做什么"),
        question=both("What do you do, and what takes too much of your time?", "你做什么工作？哪些事占用了你太多时间？"),
        help=both("Two or three sentences are enough. You get back what {product} could do for you.", "写两三句话就够了。{product} 会告诉你它能帮上什么忙。"),
    ),
    StarterRow("file", "attach", title=both("Attach a file and ask about it", "添加文件并提问"), text=both("A spreadsheet, a PDF, a document or a photo", "电子表格、PDF、文档或照片")),
    StarterRow("voice", "speak", title=both("Say it out loud", "把问题说出来"), text=both("Your words are typed into the box for you to check", "你的话会转成文字显示在输入框中，供你检查")),
    StarterRow("chat-app", "chat_app"),
)


def _words(value: object, field: str, name: str) -> str:
    return read_text(value, name, _LIMITS[field], lines=field == "message")


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise Fault("id: not a lower-case name of at most 64 characters")
    return value


def _old_row(entry: dict) -> StarterRow:
    """An entry as ``ui.starters`` writes it."""
    if entry.keys() - {"id", "title", "prompt"}:
        raise Fault("unknown field")
    for field in ("title", "prompt"):
        if field not in entry:
            raise Fault(f"{field}: missing")
    identifier = _identifier(entry.get("id"))
    title, message = (_words(entry.get(key), field, key) for key, field in (("title", "title"), ("prompt", "message")))
    return StarterRow(identifier, "write", title=both(title, title), message=both(message, message))


def _row(entry: dict, *, as_list: bool, old_form: bool) -> StarterRow:
    if old_form and "does" not in entry and (as_list or "prompt" in entry):
        return _old_row(entry)
    identifier = _identifier(entry.get("id"))
    if "does" not in entry:
        raise Fault("does: missing")
    does = entry["does"]
    if not isinstance(does, str) or does not in _KINDS:
        raise Fault("does: not a kind of row")
    needed, optional = _KINDS[does]
    for field in entry.keys() - {"id", "does", "days", *needed, *optional}:
        raise Fault(f"{field}: not for this kind" if field in (*_LIMITS, "icon") else "unknown field")
    for field in needed:
        if field not in entry:
            raise Fault(f"{field}: missing")
    days = entry.get("days", DEFAULT_DAYS)
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise Fault(f"days: not a whole number from 1 to {MAX_DAYS}")
    return StarterRow(identifier, does, days, read_icon(entry), **{field: read_texts(entry[field], field, limit, lines=field == "message") for field, limit in _LIMITS.items() if field in entry})


_LIST = PackList("starters", noun="row", most=MAX_STARTERS, max_bytes=65536, read_entry=_row)


def read_file(root: str | Path | None, source: Source) -> Found[StarterRow] | None:
    """One place's list as the render reports it, or None where it has no file."""
    return _LIST.read_file(root, source)


def _named(row: StarterRow, product: str) -> StarterRow:
    return replace(
        row,
        **{field: {language: value.replace("{product}", product) for language, value in texts.items()} for field in _LIMITS if (texts := getattr(row, field)) is not None},
    )


def _ids(found) -> tuple[str, ...]:
    return tuple(identifier for identifier in found.left_out if _ID.fullmatch(identifier))[: 4 * MAX_STARTERS]


def read_file(root: str | Path | None, source: Literal["customer", "pack"]) -> StarterList | None:
    """One place's list as it is written there, or None where it has no file."""
    found = _LIST.read_file(root, source)
    return None if found is None else StarterList(source, found.entries, found.problems, found.unreadable, _ids(found))


def load_starters(pack: str | Path | None, customer: str | Path | None, *, product: str = DEFAULT_PRODUCT_NAME) -> StarterList:
    """The list that holds, with ``{product}`` filled in and every problem met on the way to it."""
    source, found = _LIST.that_holds(pack, customer)
    rows = found.entries if source else _PRODUCT_ROWS
    return StarterList(source or "product", tuple(_named(row, product) for row in rows), found.problems, found.unreadable, _ids(found))


def report_lines(pack: str | Path | None, customer: str | Path | None = None) -> list[str]:
    """For the pack check: what each file that is there gives. Nothing where there is none."""
    return _LIST.report_lines(pack, customer)

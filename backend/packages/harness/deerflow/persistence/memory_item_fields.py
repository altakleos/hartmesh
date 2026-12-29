"""What an item of a memory holds beside its text, and who gets to see which field.

The host alone says where an item comes from. ``HOST_FIELDS`` are therefore not part of
an item as the memory contract gives it: ``memory_items.read_items(..., whole=True)``
gives them to host code, and whatever a client, a backend or a file sends under these
names counts for nothing, except the old texts in a file its owner imports.

``for_run``, ``for_owner`` and ``for_person`` are lists of allowed fields. A new field is
seen by nobody until it is added to one of them.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

#: A person's message, a synth's reply, a page, a file, or not known.
PERSON, REPLY, HAND, IMPORT, UNKNOWN = "person", "reply", "hand", "import", "unknown"
KINDS = frozenset({PERSON, REPLY, HAND, IMPORT, UNKNOWN})
HOST_FIELDS = frozenset({"origin", "origins", "earlier", "heldSince"})
# The field that says that a person typed the item; absent when nobody did.
BY_HAND = "byHand"
# When a short-lived item of a person's ends; absent in a lasting one.
EXPIRES_AT = "expiresAt"
#: So many short-lived items a memory holds, for so long at most.
SHORT_LIVED_AT_MOST, SHORT_LIVED_DAYS = 20, 30
#: So many old texts an item keeps, the one replaced last at the end.
OLD_TEXTS = 5
#: So many other origins an item made of several keeps.
OTHER_ORIGINS = 20
MAX_THREAD_CHARS, MAX_MESSAGE_CHARS = 255, 1024


@dataclass(frozen=True, slots=True)
class Origin:
    """Where a text comes from, or who changed it. ``at``: when it was said or done, as ISO text with a zone."""

    kind: str
    at: str
    by_id: str | None = None
    by_name: str | None = None
    thread: str | None = None
    message: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError("Not a kind of origin")

    def to_json(self) -> dict[str, Any]:
        found: dict[str, Any] = {"kind": self.kind, "at": self.at}
        if self.by_id:
            found["by"] = {"id": self.by_id, "name": self.by_name}
        # An id is of use only whole, and a message's is the sender's choice.
        if self.thread and len(self.thread) <= MAX_THREAD_CHARS:
            found["thread"] = self.thread
        if self.message and len(self.message) <= MAX_MESSAGE_CHARS:
            found["message"] = self.message
        return found

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> Origin:
        by = value.get("by") or {}
        return cls(value["kind"], value["at"], by.get("id"), by.get("name"), value.get("thread"), value.get("message"))


def same_text(content: str) -> str:
    """Equal for two texts that the default backend takes for the same (``_manual_fact_content_key``)."""
    return hashlib.sha256("\n".join(content.strip().casefold().splitlines()).encode("utf-8")).hexdigest()


def known_origin(item: Mapping[str, Any]) -> dict[str, Any]:
    """What an item without a stored origin says of it: how it came, not who."""
    source = item.get("source")
    kind, thread = (source.get("type"), _text(source.get("threadId"))) if isinstance(source, dict) else (source, None)
    made = _text(item.get("createdAt")) or ""
    if kind in ("manual", "import"):
        return Origin(HAND if kind == "manual" else IMPORT, _text(item.get("updatedAt")) or made).to_json()
    return Origin(UNKNOWN, made, thread=thread).to_json()


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def stored_origin(value: Any) -> dict[str, Any] | None:
    """An origin as it is stored, ``None`` for anything else: one odd item must not make a whole memory unreadable."""
    if not isinstance(value, dict) or _text(value.get("kind")) not in KINDS or _text(value.get("at")) is None:
        return None
    by = value.get("by") if isinstance(value.get("by"), dict) else {}
    return Origin(value["kind"], value["at"], _text(by.get("id")), _text(by.get("name")), _text(value.get("thread")), _text(value.get("message"))).to_json()


def without_person(value: Any, person_id: str) -> Any:
    """*value* without the id and the name of this person wherever an origin in it names them; the same object if none does."""
    if isinstance(value, dict):
        by = value.get("by")
        named = isinstance(by, dict) and by.get("id") == person_id
        found = {key: without_person(part, person_id) for key, part in value.items() if not (named and key == "by")}
        return found if named or any(found[key] is not value[key] for key in found) else value
    if isinstance(value, list):
        parts = [without_person(part, person_id) for part in value]
        return parts if any(new is not old for new, old in zip(parts, value, strict=True)) else value
    return value


def texts_of_file(value: Any) -> list[dict[str, Any]]:
    """The old texts an imported item brings, without an origin: when each ended is all that is taken of it."""
    found, now = [], datetime.now(UTC)
    # From the end, and no further than needed: a file can hold any number of them.
    for entry in reversed(value) if isinstance(value, list) else ():
        if len(found) == OLD_TEXTS:
            break
        if isinstance(entry, dict) and isinstance(text := entry.get("content"), str) and (text := text.replace("\0", "").strip()):
            try:
                until = datetime.fromisoformat(entry.get("until"))
                # One to come would outlast every text that is replaced before then.
                until = min(until if until.tzinfo else until.replace(tzinfo=UTC), now).isoformat()
            except (TypeError, ValueError, OverflowError):
                until = ""
            found.append({"text": text, "same": same_text(text), "changed": {"kind": UNKNOWN, "at": until}})
    return found[::-1]


def end_of_file_item(value: Any) -> str | None:
    """When a short-lived item of a file ends, no later than one made now would. ``None``: it says no time, so the item is lasting."""
    try:
        until = datetime.fromisoformat(value)
        until = until if until.tzinfo else until.replace(tzinfo=UTC)
        return min(until.astimezone(UTC), datetime.now(UTC) + timedelta(days=SHORT_LIVED_DAYS)).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None


# --- who sees what --------------------------------------------------------------------------

_FOR_RUN = ("id", "content", "category", "categoryExtension", "confidence", "createdAt", "sourceError")
_FOR_OWNER = (
    "id",
    "content",
    "category",
    "categoryExtension",
    "confidence",
    "revision",
    "schemaVersion",
    "status",
    "title",
    "topics",
    "createdAt",
    "updatedAt",
    "sourceError",
    "expected_valid_days",
    "lastConfirmedAt",
    "confirmationCount",
    "consolidatedFrom",
    "consolidatedAt",
    BY_HAND,
)


def _only(item: Mapping[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {field: item[field] for field in fields if field in item}


def _source(origin: Mapping[str, Any] | None) -> str:
    """The contract's word for an origin, or the conversation, whose id the route of a synth's owner takes out."""
    if origin is None or origin["kind"] == IMPORT:
        return "import"
    return "manual" if origin["kind"] == HAND else origin.get("thread") or "unknown"


def for_run(item: Mapping[str, Any]) -> dict[str, Any]:
    """What a run may read of an item: never where it comes from, nor what it said before."""
    return _only(item, _FOR_RUN)


def for_owner(whole: Mapping[str, Any]) -> dict[str, Any]:
    """What the owner of a synth reads of an item: nobody's name and no message. ``source`` can still be a conversation's id."""
    found = {**_only(whole, _FOR_OWNER), "source": _source(whole["origin"])}
    if whole.get("earlier"):
        found["earlier"] = [{"content": old["text"], "until": old["changed"]["at"], "source": _source(old.get("origin"))} for old in whole["earlier"]]
    return found


def for_person(whole: Mapping[str, Any]) -> dict[str, Any]:
    """What a person reads of an item of their own memory: everything that is known of it."""
    found = {**for_owner(whole), **_only(whole, ("origin", "origins", EXPIRES_AT))}
    if whole.get("earlier"):
        found["earlier"] = [{"content": old["text"], "until": old["changed"]["at"], **_only(old, ("origin", "origins", "changed"))} for old in whole["earlier"]]
    return found

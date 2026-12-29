"""Move each synth's memory from its document into rows of ``memory_items``.

`0105_synth_memories_in_rows` follows `0104_memory_items`. Every fact becomes a
row with all its fields, in the order it had. The memory's row takes over the
document's revision and time, and the column ``document`` goes, and with it the
summaries and the notes of what was dropped. A fact counts as last used when a
search last found it, otherwise when it last changed. No fact is marked as typed
by hand. A document or a fact that cannot be read is left out, and the log names
the synth and never a text.

Nothing writes a document any more: a process of the release before that still
runs fails to read or store a synth's memory from here on. It does not know the
rows: when it deletes a synth or an account, the facts stay in the database. So
stop every older Gateway before the upgrade.

Downgrade refuses while a synth's fact is stored, and otherwise makes the column
anew with an empty document for each memory.
"""

import hashlib
import json
import logging
import math
import re
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from deerflow.persistence.migrations._helpers import lock_tables

revision = "0105_synth_memories_in_rows"
down_revision = "0104_memory_items"
branch_labels = None
depends_on = None

logger = logging.getLogger("deerflow.persistence.migrations")

_MOMENT = sa.DateTime(timezone=True)
_MEMORY = sa.table("agent_instance_memory", sa.column("instance_id"), sa.column("document", sa.JSON()), sa.column("revision"), sa.column("changed_at", _MOMENT))
_ITEMS = sa.table(
    "memory_items",
    *(sa.column(name) for name in ("instance_id", "user_id", "agent_name", "id", "text", "same", "category", "confidence", "revision")),
    sa.column("made_at", _MOMENT),
    sa.column("used_at", _MOMENT),
    sa.column("data", sa.JSON()),
)
_MOST = 2**31 - 1
_ID = re.compile(r"[A-Za-z0-9_-]{1,255}")
_COLUMNS = ("id", "content", "category", "confidence", "revision")
_HOST_FIELDS = ("byHand", "origin", "origins", "earlier", "heldSince")
_NOTHING = {"summary": "", "updatedAt": ""}


def _writer():
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        # A write that changes nothing keeps the reads and the DDL in one transaction.
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = version_num WHERE 0")
    return connection


def _moment(value, now):
    """A stored time, never one to come; ``None`` if it is none."""
    try:
        moment = datetime.fromisoformat(value)
        return min((moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(UTC), now)
    except (TypeError, ValueError, OverflowError):
        return None


def _row(fact, synth, usage, changed_at, now):
    """One fact as the release that brought the rows stores it. Raises for one that it could not."""
    key, content, category, confidence, number = (fact[name] for name in _COLUMNS)
    if not _ID.fullmatch(key) or fact.get("scope", {"instanceId": synth}) != {"instanceId": synth}:
        raise ValueError("identity")
    if type(number) is not int or not 1 <= number <= _MOST or isinstance(confidence, bool) or not math.isfinite(confidence):
        raise ValueError("number")
    content, category = content.replace("\0", "").strip(), category.replace("\0", "")
    # An imported fact could bring fields of these names. They are the host's own word from now on.
    data = {name: value for name, value in fact.items() if name not in (*_COLUMNS, *_HOST_FIELDS)}
    json.dumps([content, category, data], ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not content or len(content.encode("utf-8")) > 64 * 1024:
        raise ValueError("text")
    changed = _moment(fact.get("updatedAt"), now)
    made = _moment(fact.get("createdAt"), now) or changed or changed_at or now
    used = usage.get(key)
    return {
        "instance_id": synth,
        "user_id": "",
        "agent_name": "",
        "id": key,
        "text": content,
        "same": hashlib.sha256("\n".join(content.casefold().splitlines()).encode("utf-8")).hexdigest(),
        "category": category,
        "confidence": float(confidence),
        "revision": number,
        "made_at": made,
        "used_at": (_moment(used.get("lastAccessedAt"), now) if isinstance(used, dict) else None) or changed or made,
        "data": data,
    }


def _move(connection, synth, stored, now):
    """How many facts of this synth's document are rows now."""
    try:
        document = json.loads(stored)
        facts = document["facts"]
        if not isinstance(facts, list):
            raise TypeError
    except (KeyError, TypeError, ValueError, RecursionError):
        logger.warning("The memory of synth %s could not be read and was left out", synth)
        return 0
    metadata = document.get("_meta")
    usage = metadata.get("usage") if isinstance(metadata, dict) else None
    changed_at, rows = _moment(document.get("lastUpdated"), now), {}
    for fact in facts:
        try:
            row = _row(fact, synth, usage if isinstance(usage, dict) else {}, changed_at, now)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
            continue
        rows.setdefault(row["id"], row)
    if len(rows) < len(facts):
        logger.warning("%d of the %d facts of synth %s could not be read and were left out", len(facts) - len(rows), len(facts), synth)
    if rows:
        connection.execute(sa.insert(_ITEMS), list(rows.values()))
    number = document.get("revision")
    number = number if type(number) is int and 0 <= number <= _MOST else 0
    connection.execute(sa.update(_MEMORY).where(_MEMORY.c.instance_id == synth).values(revision=number, changed_at=changed_at))
    return len(rows)


def _has_document(connection):
    return any(column["name"] == "document" for column in sa.inspect(connection).get_columns(_MEMORY.name))


def upgrade() -> None:
    connection = _writer()
    # Before the first read, so that no save of a process that still runs falls between the reading and the end of the column.
    lock_tables(connection, revision, [_MEMORY.name])
    if not _has_document(connection):
        return
    # As it is stored, so that one that is no JSON is only left out.
    stored = "document::text" if connection.dialect.name == "postgresql" else "CAST(document AS BLOB)"
    one = sa.text(f"SELECT {stored} FROM {_MEMORY.name} WHERE instance_id = :synth")
    synths = connection.scalars(sa.select(_MEMORY.c.instance_id).order_by(_MEMORY.c.instance_id)).all()
    now = datetime.now(UTC)
    moved = sum(_move(connection, synth, connection.scalar(one, {"synth": synth}), now) for synth in synths)
    op.drop_column(_MEMORY.name, "document")
    if synths:
        logger.info("Moved %d facts of %d synths into rows", moved, len(synths))


def _empty(number, changed_at):
    if changed_at is not None:
        changed_at = (changed_at if changed_at.tzinfo else changed_at.replace(tzinfo=UTC)).astimezone(UTC).isoformat().removesuffix("+00:00") + "Z"
    return {
        "version": "1.0",
        "revision": number,
        "lastUpdated": changed_at or "",
        "user": {name: _NOTHING for name in ("workContext", "personalContext", "topOfMind", "cognitiveStyle")},
        "history": {name: _NOTHING for name in ("recentMonths", "earlierContext", "longTermBackground")},
        "facts": [],
    }


def downgrade() -> None:
    connection = _writer()
    lock_tables(connection, revision, [_MEMORY.name, _ITEMS.name])
    if _has_document(connection):
        return
    if connection.scalar(sa.text(f"SELECT 1 FROM {_ITEMS.name} WHERE user_id = '' LIMIT 1")):
        raise RuntimeError("Cannot downgrade: synths' memories are stored fact by fact, and the release before would show them empty. Stay on this release, or restore the copy made before the upgrade.")
    op.add_column(_MEMORY.name, sa.Column("document", sa.JSON(), nullable=False, server_default=json.dumps(_empty(0, None))))
    for synth, number, changed_at in connection.execute(sa.select(_MEMORY.c.instance_id, _MEMORY.c.revision, _MEMORY.c.changed_at)).all():
        connection.execute(sa.update(_MEMORY).where(_MEMORY.c.instance_id == synth).values(document=_empty(number, changed_at), revision=0, changed_at=None))
    if connection.dialect.name == "postgresql":
        op.alter_column(_MEMORY.name, "document", server_default=None)

"""Ownership and checkpoint scope shared by terminal reads and title writes."""

from dataclasses import dataclass

from sqlalchemy import bindparam, column, table

from deerflow.access import conversations as conversations_access
from deerflow.runtime.context_keys import CHECKPOINT_AGENT_NAME_METADATA_KEY, DEFAULT_AGENT_NAME_METADATA_VALUE


@dataclass(frozen=True)
class TerminalRoot:
    thread_id: str
    incarnation: str | None
    created_at: object
    latest: str | None

    def same_conversation(self, other: "TerminalRoot") -> bool:
        # Pre-incarnation terminal records have only their creation timestamp.
        return (self.thread_id, self.incarnation, self.created_at) == (other.thread_id, other.incarnation, other.created_at)


def terminal_roots(*, sqlite: bool, include_pending: bool = False) -> str:
    """Scope the newest root before decoding, ordering or limiting results.

    Both savers use JSON metadata. SQLite stores the UTF-8 bytes as a BLOB.
    Check the binding of the latest checkpoint, never an older eligible one.
    Only the writer may include a verified insert awaiting its first checkpoint.
    """
    owner = conversations_access.owned_by(table("t", column("user_id")).c, bindparam("owner"))
    join = "LEFT JOIN" if include_pending else "JOIN"
    key = CHECKPOINT_AGENT_NAME_METADATA_KEY
    if sqlite:
        # SQLite 3.35–3.37 support JSON1 but lack the arrow operators.
        source = "json_extract(t.metadata_json, '$.source')"
        agent = "json_extract(t.metadata_json, '$.agent_name')"
        binding = f"json_extract(CAST(c.metadata AS TEXT), '$.{key}')"
        missing = f"json_type(CAST(c.metadata AS TEXT), '$.{key}') IS NULL"
    else:
        source = "t.metadata_json ->> 'source'"
        agent = "t.metadata_json ->> 'agent_name'"
        binding = f"c.metadata ->> '{key}'"
        missing = f"c.metadata -> '{key}' IS NULL"
    return f"""
        SELECT t.thread_id, t.incarnation, t.created_at, c.checkpoint_id AS latest
        FROM threads_meta AS t {join} checkpoints AS c ON c.thread_id = t.thread_id AND c.checkpoint_ns = ''
          AND c.checkpoint_id = (SELECT MAX(r.checkpoint_id) FROM checkpoints AS r
                                 WHERE r.thread_id = t.thread_id AND r.checkpoint_ns = '')
        WHERE {owner}
          AND t.assistant_id IN ('lead_agent', 'lead-agent') AND t.project_id IS NULL
          AND {source} = 'tui'
          AND {agent} IS NULL
          AND NOT EXISTS (SELECT 1 FROM agent_conversations AS a WHERE a.thread_id = t.thread_id)
          AND ({missing} OR {binding} = '{DEFAULT_AGENT_NAME_METADATA_VALUE}')
    """

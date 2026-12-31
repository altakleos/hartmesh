"""Control command for existing resident relays, independent of proxy deployment."""

# Use only the relay's existing schema and stdlib. The decision is the receipt,
# even after a grant has expired. Retirement is a distinct terminal value so
# proxy deduplication skips this event and its normal history cap still applies.
DECISION_COMMAND = """
import os, sqlite3, sys, time
from pathlib import Path

request, choice, ttl, action = sys.argv[1:]
path = Path(os.environ.get("DEERFLOW_POLICY_DB", "/tmp/deerflow-network-policy.sqlite3"))
mode = "ro" if action == "inspect" else "rw"
with sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True) as db:
    if action != "inspect":
        db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT host, port, decision FROM events WHERE request_id = ? AND surfaced = 1", (request,)).fetchone()
    retired = "retired:" + choice
    if row is None:
        outcome = "missing"
    elif row[2] == choice:
        outcome = "confirmed"
    elif row[2] == retired:
        outcome = "retired"
    elif row[2] is not None:
        outcome = "conflict"
    elif action == "inspect":
        outcome = "pending"
    else:
        now = time.time()
        value = retired if action == "retire" else choice
        db.execute("UPDATE events SET decision = ?, decided_at = ? WHERE request_id = ?", (value, now, request))
        if value == "allow_temporary":
            db.execute(
                "INSERT INTO grants(host, port, expires_at) VALUES (?, ?, ?) "
                "ON CONFLICT(host, port) DO UPDATE SET expires_at = excluded.expires_at",
                (row[0], row[1], now + int(ttl)),
            )
        outcome = "retired" if action == "retire" else "applied"
print(outcome)
"""

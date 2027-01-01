"""Repeated private exchanges, compaction, restart and replay on both databases."""

import time
from contextlib import contextmanager
from statistics import median

import pytest
import sqlalchemy as sa
from support.action_receiver import review_case as review_case
from test_action_store import action_engine as action_engine

from deerflow.mcp.action_questions import Reply
from deerflow.mcp.action_store import StoreUnavailable


@contextmanager
def _interrupt_flush(engine, error):
    def fault(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE mcp_action_history"):
            raise error

    sa.event.listen(engine, "after_cursor_execute", fault)
    try:
        yield
    finally:
        sa.event.remove(engine, "after_cursor_execute", fault)


def test_failed_reservation_prevents_handoff(review_case):
    case = review_case
    key = case.create()
    with _interrupt_flush(case.engine, OSError()), pytest.raises(StoreUnavailable):
        case.reviews.send(key)
    assert case.counts() == (0, 0, 0)
    with case.store.write() as rows:
        assert not rows["attempts"]


def test_interrupted_cleanup_preserves_the_old_decision(review_case):
    case = review_case
    reviews = case.reviews
    key = case.create()
    assert reviews.send(key) == "success"
    with case.store.write() as before:
        pass
    with _interrupt_flush(case.engine, InterruptedError()), pytest.raises(StoreUnavailable):
        reviews.cleanup()
    reviews = case.reopen()
    with case.store.write() as after:
        assert after == before
    with pytest.raises(ValueError):
        reviews.send(key)
    assert case.counts() == (1, 0, 1)


def _bytes(engine):
    with engine.connect() as conn:
        live = conn.exec_driver_sql("SELECT length(payload) FROM mcp_action_history").scalar_one()
        if engine.dialect.name == "sqlite":
            allocated = conn.exec_driver_sql("PRAGMA page_count").scalar_one() * conn.exec_driver_sql("PRAGMA page_size").scalar_one()
        else:
            allocated = conn.exec_driver_sql("SELECT pg_total_relation_size('mcp_action_head') + pg_total_relation_size('mcp_action_history')").scalar_one()
    return live, allocated


def test_compaction_preserves_uncertainty_and_rejects_old_commands(review_case):
    case = review_case
    uncertain = case.change()
    reviews = case.reviews
    case.receiver.responses = [Reply("unknown")]
    first = case.create(uncertain)
    assert reviews.send(first) == "unknown"
    start = _bytes(case.engine)
    peak = start[0]

    # Repeatedly complete entirely separate work while the first outcome is missing.
    until = time.time() + 900
    separate = uncertain | {"event": "rehearsal"}
    original = reviews.issue()
    retired = reviews.create(original, separate, until)
    assert reviews.send(retired) == "success"
    for n in range(1024):
        assert reviews.send(case.create(uncertain | {"event": f"later-{n}"})) == "success"
        if (n + 1) % 8 == 0:
            peak = max(peak, _bytes(case.engine)[0])
            reviews.cleanup()
    end = _bytes(case.engine)
    assert end[0] < peak
    case.engine.dispose()
    reviews = case.reopen()
    with case.store.write() as rows:
        assert retired not in rows["actions"]
        # The latest success can remain at the comparison floor.
        assert 1 <= len(rows["attempts"]) <= 2
        assert sum(row["state"] == "unknown" for row in rows["attempts"].values()) == 1
    with pytest.raises(ValueError):
        reviews.create(original, separate, until)
    with pytest.raises(ValueError):
        reviews.send(retired)
    assert case.counts() == (1026, 0, 1025)

    # A fresh intent for the same separate work remains eligible.
    assert reviews.send(case.create(separate)) == "success"
    again = case.create(uncertain)
    elapsed = []
    for _ in range(11):
        now = time.perf_counter_ns()
        warning = reviews.view(again)
        elapsed.append(time.perf_counter_ns() - now)
        assert warning["risk"] == "possible" and warning["state"] == "review"
    with pytest.raises(ValueError):
        reviews.send(again)
    assert case.counts() == (1027, 0, 1026)
    print(f"{case.engine.dialect.name} live/allocated bytes {start} -> {end}, sampled peak live {peak}, median repeat view {median(elapsed) / 1e6:.3f} ms")

"""Offline, private SQL history. Each worker opens its own engine."""

import multiprocessing
import os
from uuid import uuid4

import pytest
import sqlalchemy as sa

from deerflow.mcp.action_store import MAX_BYTES, ActionStore, StoreUnavailable
from deerflow.persistence.base import Base
from deerflow.persistence.postgres_schema import dsn_with_search_path
from deerflow.persistence.tool_approvals.model import ToolApprovalRow

_INSTALLATION = "synthetic-installation"
_KEY = b"z" * 32
_PRIVATE = "sensitive-lantern-grove"
_EMPTY = {"serial": 0, "floor": 0, "actions": {}, "attempts": {}}


@pytest.fixture(params=["sqlite", "postgres"])
def action_engine(request, tmp_path):
    if request.param == "sqlite":
        engine = sa.create_engine(f"sqlite:///{tmp_path / 'actions.db'}")
        try:
            yield engine
        finally:
            engine.dispose()
        return

    uri = os.getenv("TEST_POSTGRES_URI")
    if not uri:
        pytest.skip("requires TEST_POSTGRES_URI")
    schema = "action_test_" + uuid4().hex
    admin = sa.create_engine(sa.make_url(uri).set(drivername="postgresql+psycopg"))
    with admin.begin() as conn:
        conn.execute(sa.schema.CreateSchema(schema))
    engine = sa.create_engine(sa.make_url(dsn_with_search_path(uri, schema)).set(drivername="postgresql+psycopg"))
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(sa.schema.DropSchema(schema, cascade=True))
        admin.dispose()


def _open(engine):
    return ActionStore(engine, _INSTALLATION, _KEY)


def _seed(engine):
    store = ActionStore.create(engine, _INSTALLATION, _KEY)
    assert store.installation == _INSTALLATION
    with store.write() as rows:
        assert rows == _EMPTY
        rows["serial"] = 2
        rows["floor"] = 1
        rows["actions"]["pending"] = {"form": [False, 1, _PRIVATE]}
        rows["attempts"]["known"] = {"state": "uncertain"}
    rows.clear()
    return store


def test_private_explicit_provisioning_and_reopen(action_engine, caplog):
    with pytest.raises(StoreUnavailable):
        _open(action_engine)
    assert not sa.inspect(action_engine).get_table_names()
    store = _seed(action_engine)
    with pytest.raises(StoreUnavailable):
        ActionStore.create(action_engine, _INSTALLATION, _KEY)
    with pytest.raises(StoreUnavailable):
        ActionStore(action_engine, "elsewhere", _KEY)
    with pytest.raises(StoreUnavailable):
        ActionStore(action_engine, _INSTALLATION, b"y" * 32)
    action_engine.dispose()
    fresh = _open(action_engine)
    with fresh.write() as rows:
        assert rows["actions"]["pending"]["form"] == [False, 1, _PRIVATE]
    digest = store.seal({"n": 1, "v": _PRIVATE})
    assert fresh.seal({"v": _PRIVATE, "n": 1}) == digest
    assert fresh.seal({"v": _PRIVATE, "n": True}) != digest
    with pytest.raises(AttributeError):
        store.installation = "other"
    with action_engine.connect() as conn:
        raw = conn.exec_driver_sql("SELECT payload FROM mcp_action_history").scalar_one()
    assert all(value not in bytes(raw) for value in (_PRIVATE.encode(), _KEY, _INSTALLATION.encode(), b"uncertain"))
    assert _PRIVATE not in caplog.text + repr(store) + digest


def test_wrong_setup_and_rollback(action_engine):
    for label, key in (("", _KEY), (_INSTALLATION, b"weak")):
        with pytest.raises(StoreUnavailable):
            ActionStore.create(action_engine, label, key)
    store = _seed(action_engine)
    with pytest.raises(RuntimeError):
        with store.write() as rows:
            rows["attempts"].clear()
            raise RuntimeError
    updates = [
        {"actions": {"x": {"body": _PRIVATE * (MAX_BYTES // len(_PRIVATE) + 1)}}},
        {"actions": {"x": {"w": float("nan")}}},
        {"actions": {"x": {"v": (1,)}}},
        {"floor": 0},
        {"serial": 1},
        {"floor": 3},
        {"attempts": []},
    ]
    for update in updates:
        with pytest.raises(StoreUnavailable) as error:
            with store.write() as rows:
                rows.update(update)
        assert _PRIVATE not in repr(error.value)
    with _open(action_engine).write() as rows:
        assert rows["attempts"]["known"]["state"] == "uncertain"
        assert rows["floor"] == 1 and rows["serial"] == 2


@pytest.mark.parametrize("damage", ["missing", "short", "bit", "revision", "stale"])
def test_loss_does_not_admit_any_work(action_engine, damage):
    store = _seed(action_engine)
    with action_engine.begin() as conn:
        body = bytes(conn.exec_driver_sql("SELECT payload FROM mcp_action_history").scalar_one())
    if damage == "stale":
        with store.write() as rows:
            rows["serial"] += 1
    with action_engine.begin() as conn:
        if damage == "missing":
            conn.exec_driver_sql("DELETE FROM mcp_action_history")
        elif damage == "revision":
            conn.exec_driver_sql("UPDATE mcp_action_head SET revision=revision+1")
        else:
            if damage == "short":
                body = b"x"
            elif damage == "bit":
                body = bytes([body[0] ^ 1]) + body[1:]
            conn.execute(sa.text("UPDATE mcp_action_history SET payload=:body"), {"body": body})
    for factory in (lambda: store, lambda: _open(action_engine), lambda: ActionStore.create(action_engine, _INSTALLATION, _KEY)):
        with pytest.raises(StoreUnavailable):
            with factory().write():
                pytest.fail("damaged storage accepted")


def test_observed_generation_cannot_move_backwards(action_engine):
    store = _seed(action_engine)
    with action_engine.begin() as conn:
        revision = conn.exec_driver_sql("SELECT revision FROM mcp_action_head").scalar_one()
        raw = conn.exec_driver_sql("SELECT payload FROM mcp_action_history").scalar_one()
    with store.write() as rows:
        rows["serial"] += 1
    with action_engine.begin() as conn:
        conn.execute(sa.text("UPDATE mcp_action_head SET revision=:revision"), {"revision": revision})
        conn.execute(sa.text("UPDATE mcp_action_history SET payload=:old"), {"old": raw})
    with pytest.raises(StoreUnavailable):
        with store.write():
            pytest.fail("worker accepted an old snapshot")


def _worker(url, barrier, crash):
    engine = sa.create_engine(url)
    store = _open(engine)
    if crash:

        def interrupt(conn, cursor, statement, parameters, context, executemany):
            if statement.startswith("UPDATE mcp_action_history"):
                os._exit(23)

        sa.event.listen(engine, "after_cursor_execute", interrupt)
    barrier.wait(timeout=45)
    with store.write() as rows:
        if "pending" in rows["actions"]:
            rows["actions"].clear()
            rows["serial"] += 1
            rows["attempts"][str(os.getpid())] = {"state": "reserved"}
    engine.dispose()


def test_process_race_after_interrupted_transaction(action_engine):
    _seed(action_engine)
    context = multiprocessing.get_context("spawn")
    for crash in (True, False):
        barrier = context.Barrier(1 if crash else 2)
        jobs = [context.Process(target=_worker, args=(action_engine.url, barrier, crash)) for _ in range(barrier.parties)]
        for job in jobs:
            job.start()
        try:
            for job in jobs:
                job.join(60)
                assert job.exitcode == (23 if crash else 0)
        finally:
            for job in jobs:
                if job.is_alive():
                    job.kill()
                    job.join(10)
        with _open(action_engine).write() as rows:
            assert "known" in rows["attempts"]
            assert ("pending" in rows["actions"]) == crash
            assert rows["serial"] == (2 if crash else 3)
            assert len(rows["attempts"]) == (1 if crash else 2)
            if not crash:
                assert len({str(job.pid) for job in jobs}.intersection(rows["attempts"])) == 1


def test_write_failure_rolls_back_both_tables(action_engine):
    store = _seed(action_engine)

    def fault(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE mcp_action_history"):
            raise OSError(_PRIVATE)

    sa.event.listen(action_engine, "after_cursor_execute", fault)
    try:
        with pytest.raises(StoreUnavailable) as error:
            with store.write() as rows:
                rows["attempts"].clear()
        assert _PRIVATE not in repr(error.value)
    finally:
        sa.event.remove(action_engine, "after_cursor_execute", fault)
    with _open(action_engine).write() as rows:
        assert rows["attempts"] == {"known": {"state": "uncertain"}}


def test_populated_legacy_approvals_ignore_new_store_in_both_directions(action_engine):
    approvals = ToolApprovalRow.__table__
    approvals.create(action_engine)
    with action_engine.begin() as conn:
        conn.execute(approvals.insert().values(request_id="old", user_id="u", thread_id="t", run_id="r", incarnation="c", fingerprint="f", status="pending", kind="tool", payload={}, created_at=1))
        before = conn.execute(approvals.select()).one()
    store = _seed(action_engine)
    assert not {"mcp_action_head", "mcp_action_history"}.intersection(Base.metadata.tables)
    action_engine.dispose()
    with action_engine.begin() as conn:
        assert conn.execute(approvals.select()).one() == before
        conn.execute(approvals.update().values(decision="allowed"))
    with store.write() as rows:
        assert set(rows["attempts"]) == {"known"}
        assert set(rows["actions"]) == {"pending"}


def test_sqlite_rejects_ephemeral_and_replaced_files(tmp_path):
    with pytest.raises(StoreUnavailable):
        ActionStore.create(sa.create_engine("sqlite://"), _INSTALLATION, _KEY)
    path = tmp_path / "state.db"
    engine = sa.create_engine(f"sqlite:///{path}")
    store = _seed(engine)
    try:
        if os.name != "posix":
            engine.dispose()
        path.rename(tmp_path / "old.db")
        with pytest.raises(StoreUnavailable):
            with store.write():
                pytest.fail("lost database accepted")
    finally:
        engine.dispose()

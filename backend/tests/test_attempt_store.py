"""Exercise durable attempt decisions independently of the connected tool."""

import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from deerflow.mcp.attempt_store import Store

ID = "1" * 32
OTHER = "2" * 32


def seed(path):
    store = Store.create(path)
    with store.write() as rows:
        rows[ID] = {"state": "uncertain", "facts": [False, None, 2.5, "£"]}
    return store


def test_explicit_provisioning_restart_and_deliberate_deletion(tmp_path):
    directory = tmp_path / "private"
    with pytest.raises(ValueError):
        Store(directory)
    assert not directory.exists()
    store = seed(directory)
    assert not directory.stat().st_mode & 0o077
    assert all(not item.stat().st_mode & 0o077 for item in directory.iterdir())
    with pytest.raises(ValueError):
        Store.create(directory)
    with Store(directory).write() as rows:
        assert rows[ID]["facts"] == [False, None, 2.5, "£"]
        rows[OTHER] = {"state": "reserved"}
        del rows[ID]
    rows.clear()
    with store.write() as current:
        assert current == {OTHER: {"state": "reserved"}}


def test_interrupted_and_rejected_updates_leave_previous_decision(tmp_path):
    store = seed(tmp_path)
    with pytest.raises(RuntimeError):
        with store.write() as rows:
            rows.clear()
            raise RuntimeError
    program = """
import os,sys
from pathlib import Path
from deerflow.mcp.attempt_store import Store
with Store(Path(sys.argv[1])).write() as rows:
    rows.clear()
    os._exit(11)
"""
    result = subprocess.run([sys.executable, "-c", program, str(tmp_path)], check=False, timeout=60)
    assert result.returncode == 11
    with Store(tmp_path).write() as rows:
        assert rows[ID]["state"] == "uncertain"


def test_writers_share_a_single_winner(tmp_path):
    seed(tmp_path)
    barrier = Barrier(8)

    def submit(n):
        worker = Store(tmp_path)
        barrier.wait(timeout=20)
        with worker.write() as rows:
            if OTHER in rows:
                return False
            rows[OTHER] = {"winner": n}
            return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        submissions = list(pool.map(submit, range(8)))
    assert submissions.count(True) == 1
    with Store(tmp_path).write() as rows:
        assert rows[OTHER]["winner"] == submissions.index(True)


def test_interrupted_page_flush_recovers_whole_history(tmp_path):
    seed(tmp_path)
    (db,) = tmp_path.glob("*.sqlite3")
    program = """
import os,sqlite3,sys
db=sqlite3.connect(sys.argv[1])
db.execute("PRAGMA cache_size=1")
db.execute("UPDATE attempts SET body=zeroblob(1000000)")
os._exit(11)
"""
    assert subprocess.run([sys.executable, "-c", program, str(db)], check=False, timeout=30).returncode == 11
    assert (tmp_path / (db.name + "-journal")).exists()
    with Store(tmp_path).write() as rows:
        assert rows[ID]["state"] == "uncertain"


def test_loss_during_decision_cannot_report_success(tmp_path):
    store = seed(tmp_path)
    (marker,) = tmp_path.glob("*.key")
    with pytest.raises(ValueError):
        with store.write() as rows:
            rows[OTHER] = {"state": "reserved"}
            marker.unlink()


def test_process_observes_only_committed_reservation(tmp_path):
    store = seed(tmp_path)
    program = """
import sys
from pathlib import Path
from deerflow.mcp.attempt_store import Store
with Store(Path(sys.argv[1])).write() as rows:
    rows['2'*32]={'state':'reserved'}
    print('held',flush=True)
    sys.stdin.readline()
"""
    with subprocess.Popen([sys.executable, "-c", program, str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as worker:
        assert worker.stdout.readline().strip() == "held"

        def competing():
            with store.write() as rows:
                return OTHER in rows

        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(competing)
            try:
                assert not result.done()
            finally:
                worker.stdin.write("commit\n")
                worker.stdin.flush()
            assert result.result(timeout=15)
        assert worker.wait(timeout=60) == 0


@pytest.mark.parametrize("damage", ["missing", "truncate", "delete", "body", "version", "trigger", "key", "swap"])
def test_partial_loss_never_becomes_empty_history(tmp_path, damage, caplog):
    store = seed(tmp_path)
    (db,) = tmp_path.glob("*.sqlite3")
    if damage == "missing":
        db.unlink()
    elif damage == "truncate":
        db.write_bytes(b"")
    elif damage == "key":
        (key,) = (p for p in tmp_path.iterdir() if p != db)
        key.unlink()
    elif damage == "swap":
        other = tmp_path / "second"
        Store.create(other)
        db.write_bytes(next(other.glob("*.sqlite3")).read_bytes())
    else:
        with closing(sqlite3.connect(db)) as connection, connection:
            connection.execute(
                {"delete": "DELETE FROM attempts", "body": "UPDATE attempts SET body=x'7b7d'", "version": "PRAGMA user_version=2", "trigger": "CREATE TRIGGER wipe AFTER UPDATE ON attempts BEGIN DELETE FROM attempts; END"}[damage]
            )
    for factory in (lambda: store, lambda: Store(tmp_path), lambda: Store.create(tmp_path)):
        with pytest.raises(ValueError) as error:
            with factory().write():
                pytest.fail("lost evidence admitted")
        assert str(tmp_path) not in str(error.value) and ID not in str(error.value)
    assert ID not in caplog.text


@pytest.mark.parametrize("key,value", [("bad", {}), (OTHER, []), (OTHER, {"x": float("nan")}), (OTHER, {"x": b"raw"}), (OTHER, {"x": (1,)}), (OTHER, {0: False})])
def test_invalid_rows_abort_the_entire_update(tmp_path, key, value):
    store = seed(tmp_path)
    with pytest.raises(ValueError):
        with store.write() as rows:
            rows[ID].clear()
            rows[key] = value
    with store.write() as rows:
        assert rows[ID]["state"] == "uncertain" and OTHER not in rows


def test_limits_do_not_evict_or_commit_partially(tmp_path):
    store = seed(tmp_path)
    with store.write() as rows:
        rows.update({f"{n:032x}": {} for n in range(1023)})
    for key, value in [(OTHER, {}), (ID, {"field": "x" * (8 * 1024 * 1024)})]:
        with pytest.raises(ValueError):
            with store.write() as rows:
                rows[key] = value
    with Store(tmp_path).write() as rows:
        assert len(rows) == 1024
        assert rows[ID]["state"] == "uncertain" and OTHER not in rows


def test_no_link_or_shared_storage(tmp_path):
    private = tmp_path / "safe"
    seed(private)
    link = tmp_path / "link"
    link.symlink_to(private)
    with pytest.raises(ValueError):
        Store(link)
    (db,) = private.glob("*.sqlite3")
    os.link(db, tmp_path / "copy")
    with pytest.raises(ValueError):
        Store(private)
    with pytest.raises(ValueError):
        Store.create(tmp_path / "copy")

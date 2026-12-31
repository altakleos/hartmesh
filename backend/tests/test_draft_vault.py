"""Private preparation storage exercised across independent handles."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import time

import pytest

from deerflow.mcp import draft_vault as drafts

BINDING = "a" * 64
SECRET = b"private payload\x00\xff" * 200


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "owner"


def test_private_restart_replace_cancel_and_owner_deletion(folder, caplog):
    vault = drafts.Vault(folder)
    deadline = time() + 600
    handle = vault.create(BINDING, deadline, SECRET)
    other = vault.create(BINDING, deadline, SECRET)
    assert handle != other
    assert folder.stat().st_mode & 0o077 == 0
    assert all(not f.stat().st_mode & 0o077 for f in folder.iterdir())
    restarted = drafts.Vault(folder)
    assert restarted.read(BINDING, handle) == SECRET
    for binding, key in [("b" * 64, handle), (BINDING, "../other"), (BINDING, "0" * 64)]:
        for operation in (restarted.read, restarted.retire, restarted.revise):
            with pytest.raises(ValueError) as error:
                operation(binding, key)
            assert not any(part in str(error.value) for part in (key, binding, "private payload"))
    restarted.replace(BINDING, handle, b"new")
    with pytest.raises(ValueError):
        vault.take(BINDING, handle, SECRET)
    assert vault.read(BINDING, handle) == b"new"
    vault.retire(BINDING, handle)
    with pytest.raises(ValueError):
        restarted.replace(BINDING, handle, SECRET)
    assert vault.read(BINDING, other) == SECRET
    vault.erase()
    vault.erase()
    assert not list(folder.iterdir())
    with pytest.raises(ValueError):
        restarted.read(BINDING, other)
    assert not any(part in caplog.text for part in (handle, BINDING, "private payload"))


def test_expiry_purges_only_expired_and_revision_keeps_deadline(folder, monkeypatch):
    monkeypatch.setattr(drafts, "time", lambda: 5.0)
    vault = drafts.Vault(folder)
    first = vault.create(BINDING, 7, SECRET)
    live = vault.create(BINDING, 10, b"keep")
    deadline = vault.revise(BINDING, first)
    assert deadline == 7
    with pytest.raises(ValueError):
        vault.read(BINDING, first)
    revised = vault.create(BINDING, deadline, SECRET)
    monkeypatch.setattr(drafts, "time", lambda: 7.0)
    vault.purge()
    assert all(SECRET[:80] not in f.read_bytes() for f in folder.iterdir())
    assert vault.read(BINDING, live) == b"keep"
    with pytest.raises(ValueError):
        vault.take(BINDING, revised, SECRET)
    monkeypatch.setattr(drafts, "time", lambda: 10.0)
    with pytest.raises(ValueError):
        vault.read(BINDING, live)
    for invalid in (10, float("nan"), float("inf"), "future", True):
        with pytest.raises(ValueError):
            vault.create(BINDING, invalid, b"")


def test_only_one_consumer_or_editor_wins(folder):
    vault = drafts.Vault(folder)
    deadline = time() + 300
    handle = vault.create(BINDING, deadline, SECRET)
    barrier = Barrier(8)

    def compete(n):
        store = drafts.Vault(folder)
        barrier.wait(timeout=10)
        try:
            if n % 2:
                assert store.revise(BINDING, handle) == deadline
            else:
                store.take(BINDING, handle, SECRET)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(compete, range(8))) == 1
    with pytest.raises(ValueError):
        vault.read(BINDING, handle)


def test_limits_and_reclamation(folder, monkeypatch):
    vault = drafts.Vault(folder)
    deadline = time() + 300
    monkeypatch.setattr(drafts, "MAX_BYTES", 8)
    monkeypatch.setattr(drafts, "MAX_TOTAL", 10)
    monkeypatch.setattr(drafts, "MAX_RECORDS", 2)
    first = vault.create(BINDING, deadline, b"12345678")
    for bad in (b"123", b"x" * 9, "text"):
        with pytest.raises(ValueError):
            vault.create(BINDING, deadline, bad)
    second = vault.create(BINDING, deadline, b"12")
    with pytest.raises(ValueError):
        vault.create(BINDING, deadline, b"")
    with pytest.raises(ValueError):
        vault.replace(BINDING, second, b"123")
    vault.retire(BINDING, first)
    assert vault.read(BINDING, second) == b"12"
    with pytest.raises(ValueError):
        vault.replace(BINDING, second, b"x" * 9)
    vault.replace(BINDING, second, b"12345678")
    assert vault.read(BINDING, second) == b"12345678"


def test_damage_and_upgrade_fail_closed_but_deletion_still_works(folder):
    vault = drafts.Vault(folder)
    handle = vault.create(BINDING, time() + 60, SECRET)
    (db,) = folder.iterdir()
    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE drafts SET body=?", (b"altered",))
    connection.close()
    for operation in (vault.read, vault.revise):
        with pytest.raises(ValueError):
            operation(BINDING, handle)
    with pytest.raises(ValueError):
        vault.replace(BINDING, handle, b"new")
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA user_version=99")
    connection.close()
    with pytest.raises(ValueError):
        vault.create(BINDING, time() + 60, b"new")
    db.write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        vault.read(BINDING, handle)
    vault.erase()
    assert not db.exists()


def test_sqlite_rolls_back_interrupted_replacement(folder):
    import subprocess
    import sys

    vault = drafts.Vault(folder)
    handle = vault.create(BINDING, time() + 60, SECRET)
    (db,) = folder.iterdir()
    program = """
import os, sqlite3, sys
db=sqlite3.connect(sys.argv[1])
db.execute("PRAGMA cache_size=1")
db.execute("UPDATE drafts SET body=zeroblob(1000000)")
os._exit(9)
"""
    assert subprocess.run([sys.executable, "-c", program, str(db)], check=False, timeout=20).returncode == 9
    assert drafts.Vault(folder).read(BINDING, handle) == SECRET


def test_symlink_rejected(folder, tmp_path):
    outside = tmp_path / "other"
    outside.mkdir(mode=0o700)
    folder.symlink_to(outside)
    with pytest.raises(ValueError):
        drafts.Vault(folder).create(BINDING, time() + 60, SECRET)
    assert not list(outside.iterdir())


def test_actual_body_ceiling_and_corrupt_deadline(folder):
    vault = drafts.Vault(folder)
    deadline = time() + 600
    payload = b"x" * (8 * 1024 * 1024)
    handle = vault.create(BINDING, deadline, payload)
    with pytest.raises(ValueError):
        vault.replace(BINDING, handle, payload + b"x")
    assert vault.read(BINDING, handle) == payload
    (db,) = folder.iterdir()
    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE drafts SET deadline = deadline + 60")
    connection.close()
    with pytest.raises(ValueError):
        vault.take(BINDING, handle, payload)


def test_deletion_isolates_other_owners_and_refuses_linked_database(folder, tmp_path):
    vault = drafts.Vault(folder)
    handle = vault.create(BINDING, time() + 600, SECRET)
    (db,) = folder.iterdir()
    peer = tmp_path / "peer"
    peer.mkdir(mode=0o700)
    (peer / db.name).symlink_to(db)
    with pytest.raises(ValueError):
        drafts.Vault(peer).read(BINDING, handle)
    drafts.Vault(peer).erase()
    assert vault.read(BINDING, handle) == SECRET


def test_replace_and_take_never_both_succeed(folder):
    vault = drafts.Vault(folder)
    handle = vault.create(BINDING, time() + 600, SECRET)
    ready = Barrier(2)

    def attempt(change):
        ready.wait(timeout=10)
        try:
            if change:
                drafts.Vault(folder).replace(BINDING, handle, b"new")
            else:
                drafts.Vault(folder).take(BINDING, handle, SECRET)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        changed, taken = pool.map(attempt, (True, False))
    assert changed != taken
    if changed:
        assert vault.read(BINDING, handle) == b"new"
    else:
        with pytest.raises(ValueError):
            vault.read(BINDING, handle)


def test_expiry_during_commit_wait_never_returns_a_verified_action(folder, monkeypatch):
    vault = drafts.Vault(folder)
    handle = vault.create(BINDING, time() + 300, SECRET)
    connect = sqlite3.connect
    clock = time()
    monkeypatch.setattr(drafts, "time", lambda: clock)

    class DelayedCommit(sqlite3.Connection):
        def __exit__(self, *args):
            nonlocal clock
            result = super().__exit__(*args)
            if self.total_changes:
                clock += 600
            return result

    monkeypatch.setattr(drafts.sqlite3, "connect", lambda *args: connect(*args, factory=DelayedCommit))
    with pytest.raises(ValueError):
        vault.take(BINDING, handle, SECRET)
    with pytest.raises(ValueError):
        vault.read(BINDING, handle)

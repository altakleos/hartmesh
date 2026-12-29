"""Processes that open one SQLite file at the same moment take the schema step in turn."""

from __future__ import annotations

import asyncio
import logging
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from deerflow.persistence import bootstrap as bootstrap_mod
from deerflow.persistence.bootstrap import _get_head_revision, bootstrap_schema

_BACKEND = Path(__file__).resolve().parents[1]
_WAIT = 90.0

# One start of the product's engine. "hold-stamp" stops between creating the tables
# and recording their revision, "hold-create" before creating them, until the test
# writes a line.
_CHILD = """
import asyncio, logging, sys
from deerflow.config.database_config import DatabaseConfig
from deerflow.persistence import bootstrap, engine

logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(message)s")

if sys.argv[2] != "run":
    name = {"hold-stamp": "_stamp", "hold-create": "_run_create_all_sync"}[sys.argv[2]]
    real = getattr(bootstrap, name)

    def held(*args):
        print("HELD", flush=True)
        sys.stdin.readline()
        real(*args)

    setattr(bootstrap, name, held)


async def main():
    await engine.init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=sys.argv[1]))
    await engine.close_engine()
    print("STARTED", flush=True)


asyncio.run(main())
"""


class _Start:
    def __init__(self, folder: Path, mode: str = "run") -> None:
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(p) for p in (_BACKEND, _BACKEND / "packages/harness", _BACKEND / "packages/extension-api"))}
        self.process = subprocess.Popen([sys.executable, "-c", _CHILD, str(folder), mode], cwd=_BACKEND, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.output: list[str] = []
        self._lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.process.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def until(self, text: str) -> None:
        deadline = time.monotonic() + _WAIT
        while True:
            line = self._lines.get(timeout=max(0.0, deadline - time.monotonic()))
            assert line is not None, f"ended without {text!r}:\n{''.join(self.output)}"
            self.output.append(line)
            if text in line:
                return

    def release(self) -> None:
        self.process.stdin.write("\n")
        self.process.stdin.flush()

    def finish(self) -> str:
        self.until("STARTED")
        assert self.process.wait(_WAIT) == 0, "".join(self.output)
        return "".join(self.output)


@pytest.fixture
def start(tmp_path: Path):
    starts: list[_Start] = []

    def _new(mode: str = "run") -> _Start:
        starts.append(_Start(tmp_path, mode))
        return starts[-1]

    yield _new
    for one in starts:
        if one.process.poll() is None:
            one.process.kill()
            one.process.wait(10)


def _revisions(folder: Path) -> list[str]:
    with closing(sqlite3.connect(folder / "deerflow.db")) as database:
        return [row[0] for row in database.execute("SELECT version_num FROM alembic_version")]


@pytest.mark.parametrize("processes", [2, 4])
def test_processes_starting_on_an_empty_folder_take_turns(start, tmp_path: Path, processes: int) -> None:
    first = start("hold-stamp")
    first.until("HELD")
    others = [start() for _ in range(processes - 1)]
    for other in others:
        # A start that goes on beside the held one finishes instead, and fails here.
        other.until("waiting for another process")
    first.release()

    assert "branch=empty" in first.finish()
    for other in others:
        output = other.finish()
        assert "branch=versioned" in output
        assert "branch=legacy" not in output
    assert _revisions(tmp_path) == [_get_head_revision()]
    start().finish()


def test_a_killed_process_leaves_no_lock_behind(start, tmp_path: Path) -> None:
    first = start("hold-create")
    first.until("HELD")
    second = start()
    second.until("waiting for another process")

    first.process.kill()

    second.finish()
    assert _revisions(tmp_path) == [_get_head_revision()]


def _engine(tmp_path: Path):
    return create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'one.db').as_posix()}")


@pytest.mark.asyncio
async def test_waiting_leaves_the_loop_free_and_ends_with_a_clear_error(monkeypatch, tmp_path: Path) -> None:
    fcntl = pytest.importorskip("fcntl")
    monkeypatch.setattr(bootstrap_mod, "_SQLITE_FILE_LOCK_TIMEOUT_SECONDS", 0.5)
    engine = _engine(tmp_path)
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0.01)

    ticking = asyncio.create_task(tick())
    try:
        with open(tmp_path / "one.db.schema-lock", "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with pytest.raises(RuntimeError, match="another process has held .*one.db.schema-lock"):
                await asyncio.wait_for(bootstrap_schema(engine, backend="sqlite"), 30)
        assert ticks > 5
        assert not (tmp_path / "one.db").exists()
        await bootstrap_schema(engine, backend="sqlite")
    finally:
        ticking.cancel()
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("refused", ["open", "lock"])
async def test_a_folder_that_takes_no_lock_starts_as_before(monkeypatch, caplog, tmp_path: Path, refused: str) -> None:
    pytest.importorskip("fcntl")
    if refused == "open":
        # A folder stands where the lock file would: it cannot be opened for writing.
        (tmp_path / "one.db.schema-lock").mkdir()
    else:

        def no_locks(_descriptor: int) -> bool:
            raise OSError(37, "No locks available")

        monkeypatch.setattr(bootstrap_mod, "_try_lock_file", no_locks)
    engine = _engine(tmp_path)
    try:
        with caplog.at_level(logging.WARNING, logger=bootstrap_mod.__name__):
            await bootstrap_schema(engine, backend="sqlite")
        assert [record.levelname for record in caplog.records if "without a lock" in record.message] == ["WARNING"]
        assert (tmp_path / "one.db").exists()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_database_in_memory_makes_no_lock_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with bootstrap_mod._sqlite_lock(engine):
            pass
    finally:
        await engine.dispose()
    assert list(tmp_path.iterdir()) == []

"""A fresh abandoned capture can age out while the restarted Gateway stays up."""

import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.gateway import run_input_cleanup as cleanup
from app.gateway import run_input_files as files
from deerflow.config.paths import Paths
from deerflow.runtime.runs.store.memory import MemoryRunStore
from deerflow.utils.task_end import end_tasks


@pytest.mark.asyncio
async def test_recent_orphan_expires_after_restart_without_a_second_restart(tmp_path, monkeypatch):
    paths = Paths(base_dir=tmp_path)
    monkeypatch.setattr(files, "get_paths", lambda: paths)
    stage = uuid4().hex
    manifest = {"thread_id": "thread", "user_id": "owner", "run_id": "finished", "backing": None}
    files._remember(stage, manifest)
    marker = files._marker(stage)
    directory = paths.thread_dir("thread", user_id="owner") / ".queued-uploads"
    directory.mkdir(mode=0o700, parents=True)
    payload = directory / ("queued-input-" + stage)
    payload.write_bytes(b"abandoned receipt")
    app = SimpleNamespace(state=SimpleNamespace(run_store=MemoryRunStore()))
    swept = asyncio.Queue()
    sweep = cleanup.cleanup_abandoned_queued_uploads

    async def observe(store, app):
        await swept.put(await sweep(store, app))

    monkeypatch.setattr(cleanup, "cleanup_abandoned_queued_uploads", observe)
    task = cleanup.begin_queued_upload_cleanup(app, interval_seconds=0.03)
    try:
        assert await asyncio.wait_for(swept.get(), timeout=5) == 0
        assert payload.is_file() and marker.is_file()
        os.utime(marker, (1, 1))
        assert await asyncio.wait_for(swept.get(), timeout=5) == 1
        assert not payload.exists() and not marker.exists()
    finally:
        await end_tasks([task])

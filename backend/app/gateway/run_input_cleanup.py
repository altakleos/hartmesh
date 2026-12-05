"""Reclaim abandoned private queue captures, including across Gateway restarts."""

import asyncio
import json
import logging
import re
import stat
import time
from contextlib import asynccontextmanager, suppress

from app.gateway import run_input_files
from deerflow.uploads.manager import UPLOAD_STAGING_MIN_AGE
from deerflow.utils.file_io import run_file_io

logger = logging.getLogger(__name__)


@asynccontextmanager
async def queued_upload_cleanup_lifetime(app, *, interval_seconds=3600):
    """Revisit private captures that were too recent to reclaim at startup."""

    async def sweep():
        while True:
            try:
                await cleanup_abandoned_queued_uploads(app.state.run_store, app)
            except Exception:
                logger.warning("Queued upload stage cleanup deferred", exc_info=True)
            await asyncio.sleep(interval_seconds)

    task = asyncio.create_task(sweep(), name="queued-upload-cleanup")
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def _stage_candidates():
    directory = run_input_files.get_paths().base_dir / "queued-inputs"
    candidates = []
    for marker in directory.glob("*.json"):
        if re.fullmatch(r"[a-f0-9]{32}", marker.stem):
            try:
                info = marker.lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode):
                candidates.append((marker, info.st_mtime))
    return candidates


async def cleanup_abandoned_queued_uploads(store, app):
    removed = 0
    cutoff = time.time() - UPLOAD_STAGING_MIN_AGE.total_seconds()
    for marker, modified in await run_file_io(_stage_candidates):
        try:
            manifest = json.loads(await run_file_io(marker.read_text, encoding="utf-8"))
            row = await store.get(manifest["run_id"], user_id=manifest["user_id"])
            item = None
            if row is not None:
                if row["thread_id"] != manifest["thread_id"]:
                    continue
                items = (row.get("run_inputs") or {}).get("items", [])
                item = next((item for item in items if (item.get("attachment_stage") or {}).get("id") == marker.stem), None)
                if item is None and row["status"] in ("pending", "running"):
                    # Another Gateway may be between capture and committing its input.
                    continue
                if item is not None and item["status"] != "cancelled" and item["attachment_stage"].get("published") is not True:
                    continue
            if item is None and modified >= cutoff:
                continue
            await run_input_files.discard_input_files(manifest["thread_id"], manifest["user_id"], marker.stem, app=app)
            removed += 1
        except FileNotFoundError:
            pass
        except Exception:
            logger.warning("Deferred reconciliation of a queued file stage", exc_info=True)
    return removed

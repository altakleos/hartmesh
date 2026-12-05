"""Coordinate legacy upload writers, deduplication and delivery receipts on the directory inode."""

import asyncio
import errno
import os
from contextlib import asynccontextmanager

from fastapi import HTTPException

from deerflow.files.store import open_directory_source, supports_descriptor_reads
from deerflow.utils.file_io import await_drained, run_file_io

try:
    import fcntl
except ImportError:
    fcntl = None


@asynccontextmanager
async def locked_upload_directory(directory, *, shared=False, required=True):
    # Plain upload/delete also run on hosts where queued publication and imports
    # cannot acquire this lock. Preserve their existing file operations there.
    if getattr(fcntl, "flock", None) is None or not supports_descriptor_reads():
        if required:
            raise HTTPException(501, "Safe concurrent attachment import is unavailable")
        yield None
        return

    fd = None

    def open_dir():
        nonlocal fd
        # Plain operations keep their existing trusted directory resolution.
        # The descriptor is used only for flock; all reference reads pin safe paths.
        fd = open_directory_source(directory) if required else os.open(directory, os.O_RDONLY | os.O_DIRECTORY)

    try:
        await await_drained(run_file_io(open_dir))
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        while True:
            try:
                await await_drained(run_file_io(fcntl.flock, fd, mode | fcntl.LOCK_NB))
                break
            except BlockingIOError:
                await asyncio.sleep(0.02)
            except OSError as exc:
                if exc.errno not in (errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP):
                    raise
                if required:
                    raise HTTPException(501, "Safe concurrent attachment import is unavailable") from None
                break
        yield fd
    finally:
        if fd is not None:
            await await_drained(run_file_io(os.close, fd))

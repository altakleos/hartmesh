"""Observed output metadata from the exact admitted Home, never container paths."""

import asyncio
import os
import stat

from deerflow_extension_api.storage import StorageAccessDenied, StorageConflict, StorageUnavailable

from deerflow.agent_instances.contract import AgentConflict, AgentDenied
from deerflow.agent_instances.runtime import InstanceSandboxProvider, current_environment
from deerflow.spaces.contract import Permission
from deerflow.spaces.filesystem import _openat2, _path
from deerflow.utils.file_io import await_drained, refuse_file_worker, run_file_io

HOME_ROOT = "/mnt/spaces/home"


def _home_relative(path):
    return path.removeprefix(HOME_ROOT + "/")


def _in_folder(execution, path):
    """``(folder, relative)`` of a real path in the run's own folder or the library, both relative to the Home."""
    paths = execution.thread_paths
    for key in ("workspace_path", "library_path"):
        root = paths[key]
        if isinstance(path, str) and path.startswith(root + "/") and len(path) > len(root) + 1:
            return _home_relative(root), path[len(root) + 1 :]
    raise ValueError("Only a file of the run's own folder or of the library is observed")


def _metadata(filesystem, relative, directory, *, follow=True):
    folder = filesystem._open(directory, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        descriptor = _openat2(folder, _path(relative), os.O_PATH, follow_symlinks=follow)
        try:
            return os.fstat(descriptor)
        finally:
            os.close(descriptor)
    finally:
        os.close(folder)


def _observed_metadata(execution, relative, directory, *, follow=True):
    """Run in a tool worker, outside the authority loop and file-I/O pool.

    SQL remains on its owning loop; backing verification and descriptor reads
    use the separate file-I/O pool, so callers must not occupy that pool.
    """
    refuse_file_worker()
    environment = current_environment()
    if environment is None or environment.execution is not execution or not isinstance(environment.provider, InstanceSandboxProvider) or environment.provider.execution is not execution:
        raise ValueError("The exact prepared Home is unavailable")

    async def read():
        files = execution.authority.instances.files
        async with files.registry.admitted(actor=execution.instance.principal, requests={execution.instance.home_id: (Permission.READ, execution.home_generation)}) as (session, rows):
            volume = await files._volume(session, rows[execution.instance.home_id][0])
            return await run_file_io(files._io, volume, lambda fs: _metadata(fs, relative, directory, follow=follow))

    try:
        # Reject inspection/expired authority and blocking our owner loop.
        # No ambient provider or requester-directory fallback is possible.
        execution.validate_sync()
        return asyncio.run_coroutine_threadsafe(await_drained(read()), execution.owner_loop).result()
    except (AgentDenied, AgentConflict, StorageAccessDenied, StorageConflict, StorageUnavailable) as exc:
        raise ValueError("The admitted Home metadata is unavailable") from exc


def output_metadata(execution, path):
    """A presented file, named by its real path: in the run's own folder or the library, and nowhere else."""
    directory, relative = _in_folder(execution, path)
    return _observed_metadata(execution, relative, directory)


def upload_metadata(execution, filename):
    """Observe a regular upload of the run's own folder only; never open its content or a link."""
    from deerflow.spaces.filesystem import UnsafeSpacePath

    if not isinstance(filename, str) or "/" in filename or "\\" in filename:
        return None
    try:
        result = _observed_metadata(execution, _path(filename), _home_relative(execution.thread_paths["uploads_path"]), follow=False)
    except (FileNotFoundError, UnsafeSpacePath):
        return None
    return result if stat.S_ISREG(result.st_mode) else None


async def prepare_outputs(execution):
    """Create only the admitted conversation's output root before its baseline scan."""
    from deerflow.spaces.trees import ensure_directories

    files = execution.authority.instances.files
    home = execution.instance.home_id
    await execution.validate()
    async with files.registry.admitted(actor=execution.instance.principal, requests={home: (Permission.WRITE, execution.home_generation)}) as (session, rows):
        await execution.authority.context_admission_in_session(session, execution)
        volume = await files._volume(session, rows[home][0])
        folder = _home_relative(execution.thread_paths["outputs_path"])
        await await_drained(run_file_io(files._io, volume, lambda filesystem: ensure_directories(filesystem, folder)))


async def capture_instance_outputs(execution, *, limits=None, extra_excluded_dir_names=None, observe_roots=False):
    """Observe complete output roots, never borrowing a requester's file routing."""
    from deerflow.spaces.chat_snapshots import scan_confined_roots
    from deerflow.workspace_changes.types import WorkspaceRoot

    environment = current_environment()
    if environment is None or environment.execution is not execution or not isinstance(environment.provider, InstanceSandboxProvider) or environment.provider.execution is not execution:
        raise ValueError("The exact prepared Home is unavailable")
    provider = environment.provider
    await execution.validate()

    async def read():
        files = execution.authority.instances.files
        async with files.registry.admitted(actor=execution.instance.principal, requests={execution.instance.home_id: (Permission.READ, execution.home_generation)}) as (session, rows):
            volume = await files._volume(session, rows[execution.instance.home_id][0])
            # The run's own outputs, named by their real paths, as they are presented.
            outputs = execution.thread_paths["outputs_path"]
            roots = [WorkspaceRoot("outputs", volume.data_path / _home_relative(outputs), outputs)]
            return await run_file_io(scan_confined_roots, volume, roots, limits=limits, include_text=False, extra_excluded_dir_names=extra_excluded_dir_names, observe_roots=observe_roots)

    # Qualification also uses file workers. Own the entire admitted read until
    # every worker and descriptor has closed, even if the caller is cancelled.
    result = await await_drained(read())
    await execution.validate()
    if current_environment() is not environment or environment.provider is not provider:
        raise ValueError("The prepared Home changed during observation")
    return result

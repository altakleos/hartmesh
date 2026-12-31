"""Bounded metadata reads under an already admitted file browser root."""

import os
import stat
from contextlib import ExitStack

from app.gateway.chat_files import prepare_chat_files
from app.gateway.native_file_sources import NativeFileSources, native_feature_input
from app.gateway.routers._file_http import acting_user_id
from app.gateway.routers.spaces import _actor
from app.gateway.storage_features import storage_feature
from deerflow.agent_instances.areas import READ
from deerflow.config.paths import _validate_thread_id, get_paths
from deerflow.files import folders
from deerflow.files.store import MAX_LISTED_FILES, MAX_PATH_DEPTH, StoreError, normalize_relative_path, open_directory_source, open_regular_source, selected_revision
from deerflow.spaces.facade import storage_actor_scope
from deerflow.spaces.filesystem import UnsafeSpacePath, _openat2, _path
from deerflow.uploads.manager import is_upload_staging_file
from deerflow.utils.file_io import await_drained, run_file_io


def matches_name(path, terms):
    name = path.rsplit("/", 1)[-1]
    folded = name.casefold()
    return not is_upload_staging_file(name) and all(word in folded for word in terms)


def _scan(fd, managed, terms, visit, *, shelf=False, home=None):
    """Visit regular files only. The 500-row browser display limit is not a scan limit."""
    remaining = folders.MAX_FOLDER_SCAN if shelf else MAX_LISTED_FILES
    complete = True

    def walk(parent, prefix, depth):
        nonlocal remaining, complete
        with os.scandir(parent) as children:
            for index, child in enumerate(children):
                # ConfinedFilesystem.list_directory's no-follow native scan ceiling.
                if not remaining or (home and index >= 1000):
                    complete = False
                    break
                remaining -= 1
                path = prefix + child.name
                try:
                    if shelf:
                        if normalize_relative_path(path) != path:
                            continue
                    else:
                        _path(f"{home}/{path}" if home else path)
                    directory = child.is_dir(follow_symlinks=False)
                    if directory:
                        if not (shelf or home):
                            continue
                        if depth >= MAX_PATH_DEPTH:
                            if home:
                                complete = False
                            continue
                    elif not child.is_file(follow_symlinks=False) or not matches_name(path, terms):
                        continue
                    if managed:
                        entry = _openat2(parent, child.name, folders.DIRECTORY if directory else os.O_PATH, follow_symlinks=False)
                    else:
                        entry = os.open(child.name, (folders.DIRECTORY if directory else os.O_RDONLY | os.O_NONBLOCK) | os.O_NOFOLLOW, dir_fd=parent)
                    try:
                        if directory:
                            walk(entry, path + "/", depth + 1)
                        else:
                            metadata = os.fstat(entry)
                            if stat.S_ISREG(metadata.st_mode):
                                visit(path, metadata.st_mtime, selected_revision(path, metadata))
                    finally:
                        os.close(entry)
                except (UnicodeError, UnsafeSpacePath, StoreError, FileNotFoundError):
                    continue
                except OSError:
                    complete = False

    walk(fd, "", 1)
    return complete


def _shelf(owner, terms, visit):
    try:
        with folders._folder_descriptor(get_paths(), owner, "") as (fd, managed):
            return _scan(fd, managed, terms, visit, shelf=True)
    except FileNotFoundError:
        return True


@storage_feature("hm.my-files")
async def personal(request, terms, visit):
    return await await_drained(run_file_io(_shelf, acting_user_id(request), terms, visit))


@storage_feature("hm.shared")
async def shared(request, terms, visit):
    return await await_drained(run_file_io(_shelf, None, terms, visit))


async def home_files(area, terms, visit):
    def browse(filesystem):
        try:
            fd = filesystem._open(area.root, folders.DIRECTORY, follow_symlinks=False)
        except FileNotFoundError:
            return True
        try:
            return _scan(fd, True, terms, visit, home=area.root)
        finally:
            os.close(fd)

    return await area.files._read(actor=area.reader, space_id=area.instance.home_id, permission=READ, call=browse, controller_admission=area.admission())


async def uploads(request, thread_id, terms, visit):
    access = await prepare_chat_files(request, thread_id)
    result = await _chat_folder(request, thread_id, "uploads", access.prepared.mounts.user if access else None, terms, visit)
    if access:
        await access.refresh(request)
    return result


async def output_stat(request, thread, relative):
    """The same confined output as a delivery read, including its replacement identity."""
    _validate_thread_id(thread)
    if getattr(request.app.state, "storage_spaces_enabled", False):
        actor = await _actor(request)
        with storage_actor_scope(actor):
            sources = await NativeFileSources.prepare(request, actor)
            async with sources.open_file(f"conversations/{thread}/user-data/outputs/{relative}") as source:
                metadata = await await_drained(run_file_io(os.fstat, source.descriptor))
            await sources.refresh()
            return metadata
    owner = acting_user_id(request)

    def observe():
        fd = open_regular_source(get_paths().sandbox_outputs_dir(thread, user_id=owner) / relative)
        try:
            return os.fstat(fd)
        finally:
            os.close(fd)

    return await await_drained(run_file_io(observe))


@storage_feature("hm.projects", workflow_name="list_project_thread_files")
async def outputs(request, thread_id, terms, visit):
    native = native_feature_input()
    return await _chat_folder(request, thread_id, "outputs", native.sources.user if native else None, terms, visit)


async def _chat_folder(request, thread_id, leaf, volume, terms, visit):
    _validate_thread_id(thread_id)
    owner = acting_user_id(request)

    def browse():
        with ExitStack() as stack:
            try:
                if volume:
                    fs = stack.enter_context(volume.filesystem())
                    fd = fs._open(f"conversations/{thread_id}/user-data/{leaf}", folders.DIRECTORY, follow_symlinks=False)
                else:
                    root = get_paths().sandbox_uploads_dir if leaf == "uploads" else get_paths().sandbox_outputs_dir
                    fd = open_directory_source(root(thread_id, user_id=owner))
            except FileNotFoundError:
                return True
            stack.callback(os.close, fd)
            return _scan(fd, volume is not None, terms, visit)

    return await await_drained(run_file_io(browse))

"""Real admitted space operations with synthetic storage and private source records."""

import os

import pytest
from _storage_spaces_test_support import ALICE, home, operation
from test_storage_spaces_service import space_file_storage as space_file_storage

from deerflow.persistence.spaces.files import SpaceBackingRow
from deerflow.runtime.result_history import Contribution, History, Read, bind
from deerflow.sandbox import file_material as files
from deerflow.spaces import directory_creation
from deerflow.spaces.filesystem import ConfinedFilesystem
from deerflow.spaces.incarnations import BoundVolume

OUTSIDE = Contribution(frozenset({Read("earlier", "call", "service", "private")}), True)
LOCAL = Contribution(frozenset(), False)


def save(volume, name, origin):
    h = History("writing")
    h.reads.update(origin.reads)
    h.unknown = origin.unknown
    path = volume.data_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with bind("thread", h), files.writing(files.on_volume(volume, name), b"same"):
        path.write_bytes(b"same")
    assert read(volume, name) == origin


def read(volume, name):
    location = files.on_volume(volume, name)
    return files.lookup(location, files.before(location), b"same")


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["rename", "directory", "copy"])
@pytest.mark.parametrize("replace", [False, True])
async def test_admitted_transfer_tracks_the_published_file(space_file_storage, monkeypatch, action, replace):
    service, sf, catalog = space_file_storage
    space = await home(service)
    async with sf() as session:
        binding = await session.get(SpaceBackingRow, space.backing_handle)
        volume = BoundVolume(catalog.verified[binding.slot_id], space.backing_handle)
    root = volume.data_path
    save(volume, "old/sub/first", OUTSIDE)
    save(volume, "old/sub/other", LOCAL)
    save(volume, "old/sub/stale", OUTSIDE)
    (root / "old/sub/stale").write_bytes(b"same")
    (root / "old/sub/link").symlink_to("first")
    args = dict(actor=ALICE, space_id=space.id, expected_generation=1, operation_id=operation())
    target = "new" if action == "rename" else "new/sub/first"
    parent, method = (directory_creation, "publish") if action == "copy" else (ConfinedFilesystem, "rename")
    original = getattr(parent, method)

    def install(*args, **kwargs):
        original(*args, **kwargs)
        if replace:
            (root / target).write_bytes(b"same")

    async def transfer():
        if action == "copy":
            return await service.copy_tree(**args, source_path="old", path="new", on_behalf_of="alice")
        return await service.rename(**args, path="old/sub/first" if action == "rename" else "old", destination="new")

    reads = []
    original_read = os.read
    original_pread = os.pread

    def measure(call):
        def observed(fd, *args):
            data = call(fd, *args)
            if data and os.readlink(f"/proc/self/fd/{fd}").startswith(str(root) + "/"):
                reads.append(len(data))
            return data

        return observed

    with monkeypatch.context() as patch:
        patch.setattr(parent, method, install)
        patch.setattr(os, "read", measure(original_read))
        patch.setattr(os, "pread", measure(original_pread))
        receipt = await transfer()
    assert sum(reads) == (12 if action == "copy" else 0)
    assert read(volume, target) == (files.GAP if replace else OUTSIDE)
    assert "private" not in str(receipt)
    if action != "rename":
        assert read(volume, "new/sub/other") == LOCAL
        assert read(volume, "new/sub/stale") == files.GAP
        assert read(volume, "new/sub/link") == files.GAP
    (root / target).write_bytes(b"same")
    assert await transfer() == receipt
    assert read(volume, target) == files.GAP


@pytest.mark.parametrize("interruption", ["rewrite", "replace", "unsupported"])
def test_equal_bytes_do_not_prove_an_unobserved_move(tmp_path, monkeypatch, interruption):
    from _storage_spaces_test_support import FixtureCatalog

    from deerflow.sandbox import file_transfers

    volume = next(iter(FixtureCatalog(tmp_path).verified.values()))
    volume.backing_handle = operation()
    save(volume, "old", LOCAL)
    path = volume.data_path / "new"
    with volume.filesystem() as fs:
        original = fs.rename

        def race(*args):
            original(*args)
            before = path.stat()
            if interruption == "rewrite":
                path.write_bytes(b"same")
            elif interruption == "replace":
                replacement = path.with_name("replacement")
                replacement.write_bytes(b"same")
                replacement.replace(path)
            else:
                return
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

        if interruption == "unsupported":
            monkeypatch.setattr(file_transfers, "_watch_move", lambda *_: None)
        monkeypatch.setattr(fs, "rename", race)
        file_transfers.rename(fs, volume, "old", "new")
    assert path.read_bytes() == b"same"
    assert read(volume, "new") == files.GAP

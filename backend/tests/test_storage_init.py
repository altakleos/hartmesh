"""Offline operator behavior; syscall doubles do not qualify native enforcement."""

import errno
import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.gateway import storage_init as si
from deerflow.spaces.provision import plan_counts

PREFLIGHT = si.StorageInitializer.preflight
MOUNT_FACTS = si.StorageInitializer.mounted_image_facts
MOUNT_ROOT_FACTS = si.StorageInitializer._mounted_root_facts
REAL_FALLOCATE = os.posix_fallocate
REAL_EXTENTS = si.verify_image_extents
REAL_FSTAT = os.fstat


def kernel_extents(fd, size):
    """FIEMAP where the filesystem has it; tmpfs has none, and some runners mount /tmp on it.

    SEEK_HOLE cannot stand in, because it reports fallocated, unwritten ranges as holes.
    """
    try:
        REAL_EXTENTS(fd, size)
    except si.BackingUnavailable as exc:
        if not isinstance(exc.__cause__, OSError) or exc.__cause__.errno != errno.EOPNOTSUPP:
            raise
        if REAL_FSTAT(fd).st_blocks * 512 < size:
            raise si.BackingUnavailable("Backing image has holes") from exc


@pytest.mark.parametrize("argv", [[], ["unknown"], ["resize"], ["forget"]])
def test_malformed_command_line_prints_the_document_and_exits_one(argv, capsys):
    assert si.main(argv) == 1
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    doc = json.loads(lines[0])
    assert doc["returncode"] == 1 and doc["error"] and doc["note"] == "refused; nothing was changed"
    assert lines[0] == json.dumps(doc, sort_keys=True)


def test_absent_keys_use_ten_seats_ten_synths_and_one_gib_each():
    default = si.parse_plan({})
    assert default is not None and default.users == 10
    assert default.synths == 10 and default.synth_gib == 1
    assert plan_counts(default) == {"user": 10, "synth": 10, "company": 1}
    assert all(value == 1 << 30 for value in si.plan_capacities(default).values())
    assert sum(plan_counts(default).values()) == 21
    p = si.parse_plan({"HARTMESH_USERS": " 2 "})
    assert p.users == 2 and p.user_gib == p.company_gib == 1
    assert p.synths == 10 and p.synth_gib == 1


def test_the_keys_set_the_synth_count_and_capacity_and_the_old_agent_keys_are_never_read():
    plan = si.parse_plan({"HARTMESH_USERS": "3", "HARTMESH_SYNTHS": "7", "HARTMESH_SYNTH_STORAGE_GIB": " 4 "})
    assert (plan.users, plan.synths, plan.synth_gib) == (3, 7, 4)
    # The old keys set nothing, and a value that was invalid for one of them refuses nothing.
    old = {"HARTMESH_AI_ASSISTANTS_PER_USER": "10", "HARTMESH_AI_EMPLOYEES": "on", "HARTMESH_AI_ASSISTANT_STORAGE_GIB": "0", "HARTMESH_AI_EMPLOYEE_STORAGE_GIB": "5000"}
    assert si.parse_plan({"HARTMESH_USERS": "3", **old}) == si.parse_plan({"HARTMESH_USERS": "3"})
    assert set(si.KEYS) == {"HARTMESH_USERS", "HARTMESH_USER_STORAGE_GIB", "HARTMESH_SYNTHS", "HARTMESH_SYNTH_STORAGE_GIB", "HARTMESH_COMPANY_STORAGE_GIB"}


@pytest.mark.parametrize("raw,low,high", [("HARTMESH_SYNTHS", 0, 100), ("HARTMESH_SYNTH_STORAGE_GIB", 1, 1024)])
def test_each_synth_key_is_checked_against_its_bounds(raw, low, high):
    for value in (low, high):
        assert si.parse_plan({"HARTMESH_USERS": "2", raw: str(value)}) is not None
    for value in (str(low - 1), str(high + 1), "1.5", "on", "off", "x"):
        with pytest.raises(si.Refused, match=f"{raw} must be a whole number"):
            si.parse_plan({"HARTMESH_USERS": "2", raw: value})


def test_the_synth_count_refusal_says_on_and_off_are_not_values():
    with pytest.raises(si.Refused, match=r"HARTMESH_SYNTHS must be a whole number from 0 to 100 \(or absent\); on and off are not values of this key"):
        si.parse_plan({"HARTMESH_SYNTHS": "on"})
    with pytest.raises(si.Refused, match=r"HARTMESH_SYNTH_STORAGE_GIB must be a whole number of GiB from 1 to 1024 \(or absent\)$"):
        si.parse_plan({"HARTMESH_SYNTH_STORAGE_GIB": "0"})


@pytest.mark.parametrize("key", list(si.KEYS))
@pytest.mark.parametrize("value", ["-1", "1.5", "on", "١", "10000"])
def test_invalid_key_values_are_refused_with_the_renderer_texts(key, value):
    with pytest.raises(si.Refused, match=key):
        si.parse_plan({"HARTMESH_USERS": "2", key: value})


def test_the_largest_keys_call_for_201_spaces_and_are_never_refused_for_their_count():
    plan = si.parse_plan({"HARTMESH_USERS": "100", "HARTMESH_SYNTHS": "100"})
    assert sum(plan_counts(plan).values()) == 201 <= si.MAX_SPACES


def test_fstab_sync_rewrites_only_between_the_markers(tmp_path):
    original = "# untouched\n/dev/root / ext4 defaults 0 1\n# hartmesh-storage begin\nold line\n# hartmesh-storage end\n# tail\n"
    replacement, added, removed = si.fstab_text(original, ["new line"])
    assert replacement == original.replace("old line", "new line") and (added, removed) == (1, 1)
    assert si.fstab_text(replacement, ["new line"])[0] == replacement


def test_managed_fstab_entries_disable_discard_and_exclude_scheduled_trim(tmp_path):
    spec = SimpleNamespace(image_path=tmp_path / "pool with spaces" / "slot.img", mount_path=tmp_path / "pool with spaces" / "slot.volume")
    line = si.StorageInitializer.fstab_line(spec)
    options = set(line.split()[3].split(","))
    assert {"loop", "nodev", "nosuid", "nodiscard", "X-fstrim.notrim"} <= options
    assert "discard" not in options
    assert "\\040" in line


def test_fstab_sync_upgrades_existing_entries_without_touching_backings(operator):
    tool, _, commands = operator
    tool.prepare()
    inventory = tool.manifest.read_bytes()
    spec = next(iter(tool.load().volumes.values()))
    retained = spec.mount_path / "data/retained.txt"
    retained.write_bytes(b"retained across trim policy update")
    current = tool.fstab_path.read_text(encoding="utf-8")
    legacy = current.replace(",nodiscard", "").replace(",X-fstrim.notrim", "")
    prefix, suffix = "/dev/root / ext4 defaults 0 1\n# unrelated\n", "# unrelated tail\n"
    tool.fstab_path.write_text(prefix + legacy + suffix, encoding="utf-8")
    before = tool.fstab_path.read_bytes()
    commands.clear()
    tool.mount_all()
    assert tool.fstab_path.read_bytes() == before
    assert tool.fstab_sync()["changed"] is True
    assert tool.fstab_path.read_text(encoding="utf-8") == prefix + current + suffix
    assert tool.fstab_sync()["changed"] is False
    assert tool.manifest.read_bytes() == inventory
    assert retained.read_bytes() == b"retained across trim policy update"
    assert not [command for command in commands if command[0] in {"mkfs.ext4", "mount", "umount"}]


def test_new_mount_explicitly_disables_online_discard(operator):
    tool, _, commands = operator
    spec = SimpleNamespace(image_path=tool.pool / "test.img", mount_path=tool.pool / "test.volume")
    tool.mount(spec)
    options = next(command[2] for command in commands if command[0] == "mount").split(",")
    assert {"loop", "nodev", "nosuid", "nodiscard"} <= set(options)
    assert "discard" not in options


def test_new_image_formatting_uses_direct_io_and_retains_eager_initialization(operator):
    tool, _, commands = operator
    tool.prepare()
    formats = [args for args in commands if args[0] == "mkfs.ext4"]
    assert formats
    for args in formats:
        assert "-D" in args
        assert args[args.index("-O") + 1] == "^casefold"
        assert args[args.index("-E") + 1] == "nodiscard,lazy_itable_init=0,lazy_journal_init=0"
        spec = next(spec for spec in tool.load().volumes.values() if str(spec.image_path) == args[-1])
        assert args[args.index("-U") + 1] == spec.filesystem_uuid
        assert args[args.index("-N") + 1] == str(spec.max_inodes)
        assert spec.image_path.stat().st_size == spec.max_bytes


@pytest.mark.parametrize("unsupported", [False, True])
def test_new_image_cache_release_follows_its_fsync_and_is_advisory(operator, monkeypatch, unsupported):
    tool = operator[0]
    synced, advised = set(), []
    fsync = os.fsync

    def durable(fd):
        fsync(fd)
        facts = os.fstat(fd)
        synced.add((facts.st_dev, facts.st_ino))

    def discard_clean_cache(fd, offset, length, advice):
        facts = os.fstat(fd)
        token = facts.st_dev, facts.st_ino
        assert token in synced
        assert (offset, length, advice) == (0, 0, os.POSIX_FADV_DONTNEED)
        advised.append(token)
        if unsupported:
            raise OSError(errno.EOPNOTSUPP, "advisory cache release unsupported")

    monkeypatch.setattr(os, "fsync", durable)
    monkeypatch.setattr(os, "posix_fadvise", discard_clean_cache)
    doc = tool.prepare()
    inventory = tool.load()
    expected = {(spec.image_path.stat().st_dev, spec.image_path.stat().st_ino) for spec in inventory.volumes.values()}
    assert doc["returncode"] == 0
    assert set(advised) == expected and len(advised) == len(expected)


@pytest.mark.parametrize("text", ["# hartmesh-storage begin\n", "# hartmesh-storage end\n", "# hartmesh-storage begin\n# hartmesh-storage end\n# hartmesh-storage begin\n# hartmesh-storage end\n"])
def test_fstab_sync_refuses_malformed_markers(text):
    with pytest.raises(si.Refused, match="fstab"):
        si.fstab_text(text, [])


@pytest.mark.parametrize("form", ["0::/system.slice/docker-{id}.scope", "1:devices:/docker/{id}"])
def test_quiesce_refuses_while_a_process_of_a_container_has_a_slot(tmp_path, form):
    own, other = "1" * 64, "2" * 64
    for pid, group in (("self", form.format(id=own)), ("42", form.format(id=other)), ("43", "0::/system.slice/systemd-logind.service")):
        proc = tmp_path / pid
        proc.mkdir()
        (proc / "cgroup").write_text(group, encoding="utf-8")
        (proc / "mountinfo").write_text("8 2 7:1 / /data rw - ext4 /dev/loop1 rw\n", encoding="utf-8")
    assert si.container_holders({"a" * 32: "/dev/loop1"}, proc_root=tmp_path) == [{"pid": 42, "container_id": other[:12], "slot_id": "a" * 32}]


def test_holder_scan_does_not_infer_absence_from_unreadable_process(tmp_path):
    (tmp_path / "self").mkdir()
    (tmp_path / "self/cgroup").write_text("0::/\n", encoding="utf-8")
    (tmp_path / "42").mkdir()
    with pytest.raises(si.Refused):
        si.container_holders({"a" * 32: "/dev/loop1"}, proc_root=tmp_path)


@pytest.mark.parametrize("read_errno", [errno.ENOENT, errno.ESRCH, errno.EACCES], ids=["missing", "exited", "denied"])
@pytest.mark.parametrize("member", ["cgroup", "mountinfo"])
@pytest.mark.parametrize("vanished", [False, True], ids=["still-visible", "gone"])
def test_holder_scan_confirms_process_disappearance_before_ignoring_read_error(tmp_path, monkeypatch, read_errno, member, vanished):
    (tmp_path / "self").mkdir()
    (tmp_path / "self/cgroup").write_text("0::/\n", encoding="utf-8")
    proc = tmp_path / "42"
    proc.mkdir()
    (proc / "cgroup").write_text("0::/docker/" + "2" * 64, encoding="utf-8")
    (proc / "mountinfo").write_text("8 2 7:1 / /data rw - ext4 /dev/loop1 rw\n", encoding="utf-8")
    read_text = Path.read_text

    def interrupted_read(path, *args, **kwargs):
        if path == proc / member:
            if vanished:
                for child in proc.iterdir():
                    child.unlink()
                proc.rmdir()
            raise OSError(read_errno, os.strerror(read_errno))
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", interrupted_read)
    if vanished and read_errno in {errno.ENOENT, errno.ESRCH}:
        assert si.container_holders({"a" * 32: "/dev/loop1"}, proc_root=tmp_path) == []
    else:
        with pytest.raises(si.Refused, match="cannot read container mount facts"):
            si.container_holders({"a" * 32: "/dev/loop1"}, proc_root=tmp_path)


@pytest.fixture
def operator(tmp_path, monkeypatch):
    """Small allocated files and explicit mount facts, with no privileged action."""
    mounted, commands, trees = set(), [], {}
    monkeypatch.setattr(si.os, "geteuid", lambda: 0)
    monkeypatch.setattr(si.os, "chown", lambda *args, **kwargs: None)
    original_fstat, original_stat = os.fstat, os.stat
    owners = {}

    def projected(metadata):
        key = metadata.st_dev, metadata.st_ino
        if key not in owners:
            return metadata
        values = list(metadata)
        values[4], values[5] = owners[key]
        extras = {name: getattr(metadata, name) for name in dir(metadata) if name.startswith("st_") and name not in ("st_uid", "st_gid")}
        return os.stat_result(values, extras)

    def chown(descriptor, uid, gid):
        metadata = original_fstat(descriptor)
        owners[metadata.st_dev, metadata.st_ino] = uid, gid

    monkeypatch.setattr(si.os, "fchown", chown)
    monkeypatch.setattr(si.os, "fstat", lambda fd: projected(original_fstat(fd)))
    monkeypatch.setattr(si.os, "stat", lambda *args, **kwargs: projected(original_stat(*args, **kwargs)))
    monkeypatch.setattr(si.os, "posix_fallocate", lambda fd, offset, length: si.os.ftruncate(fd, offset + length))
    monkeypatch.setattr(si.os.path, "ismount", lambda p: Path(p) in mounted)
    monkeypatch.setattr(si.StorageInitializer, "preflight", lambda self: None)
    monkeypatch.setattr(si.StorageInitializer, "mounted_image_facts", lambda self, spec, **kwargs: {"type": "ext4", "root": "/", "path": str(spec.mount_path), "options": {"rw", "nodev", "nosuid"}})
    monkeypatch.setattr(si.StorageInitializer, "_mounted_root_facts", lambda self, spec, root, **kwargs: {"type": "ext4", "root": "/", "path": str(spec.mount_path), "options": {"rw", "nodev", "nosuid"}})
    # Ordinary-directory syscall fixture; the separate loop guard suite checks
    # raw identity and effects, and native CI qualifies actual device queues.
    monkeypatch.setattr(si.StorageInitializer, "_protect_loop", lambda *args: None)
    monkeypatch.setattr(si, "verify_image_extents", lambda *_args: None)
    monkeypatch.setattr(si, "mounted_ext4_identity", lambda fd: si.read_ext4_identity(Path(os.readlink(f"/proc/self/fd/{fd}")).with_suffix(".img")))
    monkeypatch.setattr(si, "container_holders", lambda *args, **kwargs: [])
    monkeypatch.setattr(si.PreparedVolumeCatalog, "verify", lambda self, slot: None)

    def host_run(self, *args, **kwargs):
        commands.append(args)
        if args[0] == "mkfs.ext4":
            header = bytearray(1024)
            header[56:58] = b"\x53\xef"
            from uuid import UUID

            header[104:120] = UUID(args[args.index("-U") + 1]).bytes
            with Path(args[-1]).open("r+b") as stream:
                stream.seek(1024)
                stream.write(header)
        if args[0] == "mount":
            mount = Path(args[-1])
            mounted.add(mount)
            for path in trees.pop(mount, []):
                path.rename(mount / path.name)
        if args[0] == "umount":
            mount = Path(args[-1])
            mounted.discard(mount)
            saved = tmp_path / (mount.name + ".saved")
            saved.mkdir(exist_ok=True)
            trees[mount] = []
            for path in mount.iterdir():
                destination = saved / path.name
                path.rename(destination)
                trees[mount].append(destination)
        if args[0] == "findmnt":
            return "ext4\n" if "FSTYPE" in args else "shared\n"
        if args[0] == "cat":
            p = Path(args[1])
            return p.read_text(encoding="utf-8") if p.exists() else ""
        if args[0] == "readlink":
            return os.path.realpath(args[-1]) + "\n"
        return ""

    monkeypatch.setattr(si.Host, "run", host_run)
    monkeypatch.setattr(si, "HOST_ROOT", Path("/"))
    (tmp_path / "fstab").touch()
    original_statvfs = si.os.statvfs
    monkeypatch.setattr(si.os, "statvfs", lambda p: SimpleNamespace(f_blocks=50 << 30, f_frsize=1, f_bavail=48 << 30, f_favail=1_000_000) if Path(p) == tmp_path / "spaces" else original_statvfs(p))
    tool = si.StorageInitializer(tmp_path, si.parse_plan({"HARTMESH_USERS": "2", "HARTMESH_SYNTHS": "3"}), capacities=dict.fromkeys(si.KINDS, 32 << 20), fstab_path=tmp_path / "fstab")
    tool.setup()
    return tool, mounted, commands


def test_prepare_prepares_every_space_the_five_keys_call_for_typed_by_kind(operator):
    tool, mounted, commands = operator
    doc = tool.prepare()
    assert doc["returncode"] == 0 and doc["verdict"] == "complete"
    assert doc["prepared_now"] == dict(company=1, user=2, synth=3)
    entries = json.loads(tool.manifest.read_text(encoding="utf-8"))["volumes"]
    assert [e["kind"] for e in entries] == ["company", "user", "user", "synth", "synth", "synth"]
    assert all(e["max_inodes"] == (32 << 20) // 8192 and "host_image_path" not in e for e in entries)
    assert len(mounted) == 6 and len([c for c in commands if c[0] == "mkfs.ext4"]) == 6


def test_prepare_is_idempotent_and_prepares_only_the_missing_slots(operator):
    tool, _, commands = operator
    tool.prepare()
    before = tool.manifest.read_bytes()
    assert tool.prepare()["verdict"] == "nothing-to-do"
    assert tool.manifest.read_bytes() == before
    tool.plan = tool.plan.model_copy(update={"synths": 4})
    assert tool.prepare()["prepared_now"] == dict(company=0, user=0, synth=1)
    assert len([c for c in commands if c[0] == "mkfs.ext4"]) == 7


def test_prepare_writes_one_progress_line_per_space_to_stderr(operator, capsys):
    operator[0].prepare()
    captured = capsys.readouterr()
    assert not captured.out and len(captured.err.splitlines()) == 6
    assert all(line.startswith("storage-init: prepared ") and line.endswith(" s") for line in captured.err.splitlines())


def test_inventory_is_republished_after_each_slot_by_replace_and_fsync(operator, monkeypatch):
    tool = operator[0]
    original, counts = si.os.replace, []

    def replace(source, destination, **kwargs):
        if Path(destination) == tool.manifest:
            counts.append(len(json.loads(Path(source).read_text(encoding="utf-8"))["volumes"]))
        return original(source, destination, **kwargs)

    monkeypatch.setattr(si.os, "replace", replace)
    tool.prepare()
    assert counts == list(range(7))


def test_fit_is_computed_once_for_whole_missing_set_and_refuses_before_images(operator, monkeypatch):
    tool, _, commands = operator
    original = si.storage_fit

    def no_fit(*args, **kwargs):
        from dataclasses import replace

        return replace(original(*args, **kwargs), fits=False, free_bytes=1 << 30)

    monkeypatch.setattr(si, "storage_fit", no_fit)
    doc = tool.prepare()
    assert doc["verdict"] == "disk" and doc["returncode"] == 2
    assert tool.manifest.exists() and not list(tool.pool.glob("*.img"))
    assert not [c for c in commands if c[0] == "mkfs.ext4"]
    assert "Grow the data disk" in doc["note"]


def test_prepare_with_every_key_absent_prepares_the_default_plan(operator):
    # The fixture intercepts every host command and uses sparse files: this is
    # a planning test, not native filesystem or tenant-class qualification.
    tool, mounted, commands = operator
    tool.plan = si.parse_plan({})
    assert tool.plan is not None
    tool.capacities = si.plan_capacities(tool.plan)
    doc = tool.prepare()
    counts = dict(company=1, user=10, synth=10)
    assert doc["returncode"] == 0 and doc["verdict"] == "complete"
    assert doc["prepared_now"] == doc["prepared"] == counts
    assert doc["missing"] == dict.fromkeys(si.KINDS, 0)
    assert doc["fits"] is True
    # Ten user slots, ten synth slots and the company slot: 21 GiB.
    assert doc["required_bytes"] == doc["reserved_bytes"] == 21 << 30
    assert doc["headroom_bytes"] == 5 << 30
    assert doc["fstab"]["entries"] == len(mounted) == 21
    assert len([command for command in commands if command[0] == "mkfs.ext4"]) == 21
    entries = json.loads(tool.manifest.read_text(encoding="utf-8"))["volumes"]
    assert [entry["kind"] for entry in entries] == ["company"] + ["user"] * 10 + ["synth"] * 10
    assert all(entry["max_bytes"] == 1 << 30 and entry["max_inodes"] == 131_072 for entry in entries)


@pytest.mark.parametrize("change", ["disk", "image", "mount", "schema", "kind"])
def test_an_inventory_that_names_a_path_outside_pool_or_schema_one_is_refused(operator, change):
    tool = operator[0]
    tool.prepare()
    doc = json.loads(tool.manifest.read_text(encoding="utf-8"))
    if change == "disk":
        doc["data_disk"] = "/other"
    elif change in ("image", "mount"):
        doc["volumes"][0][change + "_path"] = "/other"
    elif change == "schema":
        doc["schema_version"] = 1
    else:
        del doc["volumes"][0]["kind"]
    tool.manifest.chmod(0o600)
    tool.manifest.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(si.Refused):
        tool.load()


def test_symlink_image_is_refused_before_host_actions(operator):
    tool, _, commands = operator
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    spec.image_path.unlink()
    spec.image_path.symlink_to("/etc/passwd")
    commands.clear()
    with pytest.raises(si.Refused):
        tool.load()
    assert not commands


def test_mount_all_mounts_missing_images_and_leaves_mounted_ones(operator):
    tool, mounted, commands = operator
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    mounted.remove(spec.mount_path)
    commands.clear()
    doc = tool.mount_all()
    assert doc["mounted"] == [spec.slot_id] and doc["already"] == 5 and not doc["failed"]


def test_forget_refuses_files_without_discard_and_keeps_other_kinds(operator):
    tool, _, _ = operator
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    (spec.mount_path / "data/input").write_bytes(b"keep")
    with pytest.raises(si.Refused, match="holds files"):
        tool.forget(spec.slot_id, discard=False)
    assert spec.image_path.exists()
    doc = tool.forget(spec.slot_id, discard=True)
    assert doc["had_data"] and doc["image_deleted"] and not spec.image_path.exists()
    assert tool.prepare()["prepared_now"]["company"] == 1


def test_quiesce_unmounts_unlisted_image_and_reports_busy(operator, monkeypatch):
    tool, mounted, commands = operator
    tool.prepare()
    slot = uuid4().hex
    (tool.pool / f"{slot}.img").write_bytes(b"fixture")
    orphan = tool.pool / f"{slot}.volume"
    orphan.mkdir()
    mounted.add(orphan)
    doc = tool.quiesce()
    assert slot in doc["unmounted"] and not mounted and doc["returncode"] == 0
    assert (tool.pool / f"{slot}.img").exists()


def test_status_without_inventory_computes_fit_and_does_not_prepare(operator):
    tool = operator[0]
    doc = tool.status()
    assert doc["returncode"] == 0 and not doc["inventory"] and doc["fits"]
    assert not tool.manifest.exists() and not list(tool.pool.glob("*.img"))


def test_forget_refuses_unrelated_mount_before_deleting_populated_image(operator, monkeypatch):
    tool, _, commands = operator
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    original = spec.image_path.read_bytes()

    def wrong_mount(self, value):
        raise si.Refused("slot is mounted from another image")

    monkeypatch.setattr(si.StorageInitializer, "mounted_image_facts", wrong_mount)
    commands.clear()
    with pytest.raises(si.Refused, match="another image"):
        tool.forget(spec.slot_id)
    assert spec.image_path.read_bytes() == original
    assert not [c for c in commands if c[0] == "umount"]


def test_forget_discard_can_reclaim_an_unmounted_unformatted_image(operator):
    tool, _, commands = operator
    slot = uuid4().hex
    image = tool.pool / f"{slot}.img"
    image.write_bytes(b"interrupted mkfs")
    assert tool.forget(slot, discard=True)["image_deleted"]
    assert not image.exists() and not [c for c in commands if c[0] == "mount"]


def test_prepare_refuses_retained_plus_missing_slots_above_limit(operator, monkeypatch):
    tool, _, commands = operator
    tool.prepare()
    before = tool.manifest.read_bytes()
    monkeypatch.setattr(si, "MAX_SPACES", 6)
    tool.plan = tool.plan.model_copy(update={"synths": 4})
    commands.clear()
    with pytest.raises(si.Refused, match="existing pool plus missing slots"):
        tool.prepare()
    assert tool.manifest.read_bytes() == before
    assert not [c for c in commands if c[0] == "mkfs.ext4"]


@pytest.mark.parametrize("verb", ["forget", "resize"])
def test_resize_and_forget_report_busy_when_loop_device_stays(operator, monkeypatch, verb):
    tool, _, commands = operator
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    monkeypatch.setattr(tool, "loop", lambda image: "/dev/loop1")
    monkeypatch.setattr(si, "read_ext4_identity", lambda path: spec.filesystem_uuid)
    commands.clear()
    doc = tool.forget(spec.slot_id, discard=True) if verb == "forget" else tool.resize("1", slot=spec.slot_id)
    assert doc["returncode"] == 2 and doc["busy"] == [spec.slot_id]
    assert spec.image_path.exists()
    assert not [c for c in commands if c[0] in ("resize2fs", "e2fsck")]


def test_resize_refuses_smaller_than_interrupted_image_and_keeps_it(operator, monkeypatch):
    tool = operator[0]
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    with spec.image_path.open("r+b") as stream:
        stream.truncate(2 << 30)
    with pytest.raises(si.Refused, match="image.*already 2 GiB"):
        tool.resize("1", slot=spec.slot_id)
    assert spec.image_path.stat().st_size == 2 << 30


@pytest.mark.parametrize("leader_exits", [False, True])
def test_at_start_ends_descendants_even_if_leader_exits_or_descendant_ignores_term(tmp_path, monkeypatch, leader_exits):
    pidfile = tmp_path / "descendant.pid"
    program = tmp_path / "owned-group.py"
    grandchild = f"import os,signal,time; from pathlib import Path; signal.signal(signal.SIGTERM,signal.SIG_IGN); Path({str(pidfile)!r}).write_text(str(os.getpid())); time.sleep(120)"
    program.write_text(
        f"import subprocess,sys,time,json\nfrom pathlib import Path\n"
        f"subprocess.Popen([sys.executable,'-c',{grandchild!r}],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
        f"while not Path({str(pidfile)!r}).exists(): time.sleep(.005)\n" + ("print(json.dumps(dict(command='prepare',returncode=0,note='done')),flush=True)\n" if leader_exits else "time.sleep(120)\n"),
        encoding="utf-8",
    )
    original = subprocess.Popen
    monkeypatch.setattr(si.subprocess, "Popen", lambda args, **kwargs: original([sys.executable, str(program)], **kwargs))
    from app import storage_init as startup

    monkeypatch.setattr(startup, "AT_START_LIMIT_SECONDS", 0.5)
    doc = si.at_start()
    assert doc["returncode"] == (0 if leader_exits else 2)
    assert pidfile.exists()
    pid = int(pidfile.read_text(encoding="utf-8"))
    try:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            proc = Path(f"/proc/{pid}/stat")
            if not proc.exists() or proc.read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0] == "Z":
                break
            time.sleep(0.01)
        else:
            pytest.fail("storage-init left a live mutating descendant")
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


@pytest.mark.parametrize("missing", si.HOST_TOOLS)
def test_missing_host_tool_is_refused_with_its_package(operator, monkeypatch, missing):
    tool = operator[0]

    def run(self, *args, **kwargs):
        if args[-1] == missing:
            raise si.Refused("not found")
        return "ext4"

    monkeypatch.setattr(si.Host, "run", run)
    with pytest.raises(si.Refused, match=missing):
        PREFLIGHT(tool)


def test_host_commands_run_through_nsenter_into_pid_one(monkeypatch):
    commands = []

    def run(args, **kwargs):
        commands.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(si.subprocess, "run", run)
    si.Host().run("mount", "-o", "loop,nodev,nosuid", "/pool/image.img", "/pool/image.volume")
    assert commands == [["nsenter", "-m", "-t", "1", "--", "mount", "-o", "loop,nodev,nosuid", "/pool/image.img", "/pool/image.volume"]]


def test_prepare_never_creates_data_or_control_when_mount_is_not_visible(operator, monkeypatch):
    tool = operator[0]
    monkeypatch.setattr(si.os.path, "ismount", lambda path: False)
    doc = tool.prepare()
    assert doc["returncode"] == 2 and doc["verdict"] == "incomplete"
    assert list(tool.pool.glob("*.img")) and not list(tool.pool.glob("*.volume/data"))
    assert not list(tool.pool.glob("*.volume/control"))


def test_resize_by_kind_preserves_other_kinds_and_updates_bound(operator, monkeypatch):
    tool, _, commands = operator
    tool.prepare()
    monkeypatch.setattr(si, "read_ext4_identity", lambda path: tool.load().volumes[path.stem].filesystem_uuid)
    before = tool.load()
    commands.clear()
    doc = tool.resize("1", kind="user", capacity_bytes=64 << 20)
    assert doc["returncode"] == 0 and len(doc["grown"]) == 2
    after = tool.load()
    for slot, spec in before.volumes.items():
        current = after.volumes[slot]
        assert current.filesystem_uuid == spec.filesystem_uuid and current.kind == spec.kind
        assert current.max_bytes == (64 << 20 if spec.kind == "user" else 32 << 20)
        assert current.max_inodes == current.max_bytes // 8192
    assert len([c for c in commands if c[0] == "resize2fs"]) == 2


def older_inventory(tool, kinds):
    """Make the synth slots of a prepared pool read as an earlier release recorded them, as `kinds` says in slot order."""
    inventory = tool.load()
    synths = [slot for slot, spec in inventory.volumes.items() if spec.kind == "synth"]
    assert len(synths) == len(kinds)
    for slot, kind in zip(synths, kinds, strict=True):
        inventory.volumes[slot] = replace(inventory.volumes[slot], kind=kind)
    tool.publish(inventory)
    return synths


def recorded_kinds(tool):
    return [entry["kind"] for entry in json.loads(tool.manifest.read_text(encoding="utf-8"))["volumes"]]


def test_prepare_relabels_every_assistant_and_employee_slot_as_synth_keeping_sizes_and_files(operator, capsys):
    tool, _, commands = operator
    tool.prepare()
    slots = older_inventory(tool, ["assistant", "assistant", "employee"])
    before = tool.load().volumes
    (before[slots[0]].mount_path / "data").mkdir(exist_ok=True)
    (before[slots[0]].mount_path / "data" / "kept.txt").write_bytes(b"files stay where they are")
    capsys.readouterr()
    commands.clear()
    doc = tool.prepare()
    assert doc["returncode"] == 0 and doc["verdict"] == "nothing-to-do"
    assert doc["relabelled"] == {"assistant": 2, "employee": 1}
    assert doc["prepared"] == {"company": 1, "user": 2, "synth": 3} and doc["prepared_now"] == dict(company=0, user=0, synth=0)
    assert recorded_kinds(tool) == ["company", "user", "user", "synth", "synth", "synth"]
    after = tool.load().volumes
    assert {slot: (spec.max_bytes, spec.max_inodes, spec.filesystem_uuid, spec.image_path, spec.mount_path) for slot, spec in after.items()} == {
        slot: (spec.max_bytes, spec.max_inodes, spec.filesystem_uuid, spec.image_path, spec.mount_path) for slot, spec in before.items()
    }
    assert (after[slots[0]].mount_path / "data" / "kept.txt").read_bytes() == b"files stay where they are"
    assert not [command for command in commands if command[0] in {"mkfs.ext4", "resize2fs", "umount"}]
    assert "storage-init: relabelled 3 spaces as synth (2 assistant, 1 employee)" in capsys.readouterr().err.splitlines()


def test_a_bound_slot_is_relabelled_too_and_the_relabel_touches_nothing_else(operator):
    tool = operator[0]
    tool.prepare()
    slots = older_inventory(tool, ["employee", "employee", "assistant"])
    bound = tool.load().volumes[slots[0]]
    (bound.mount_path / "data" / "agent-home.txt").write_bytes(b"a synth already lives here")
    assert tool.prepare()["relabelled"] == {"assistant": 1, "employee": 2}
    assert tool.load().volumes[slots[0]].kind == "synth"
    assert (bound.mount_path / "data" / "agent-home.txt").read_bytes() == b"a synth already lives here"


def test_the_relabel_comes_before_the_fit_check_and_is_one_publication(operator, monkeypatch):
    tool = operator[0]
    tool.prepare()
    older_inventory(tool, ["assistant", "assistant", "employee"])
    seen = []
    original = si.storage_fit

    def fit(pool, plan, inventory, **kwargs):
        # What the fit counts, and what the inventory on disk says, at the moment it is asked.
        seen.append(([spec.kind for spec in inventory.volumes.values()], recorded_kinds(tool)))
        return original(pool, plan, inventory, **kwargs)

    monkeypatch.setattr(si, "storage_fit", fit)
    replaced = []
    real_replace = si.os.replace
    monkeypatch.setattr(si.os, "replace", lambda *args, **kwargs: (replaced.append(args[1]), real_replace(*args, **kwargs))[1])
    tool.prepare()
    assert seen and all(set(counted) == {"company", "user", "synth"} and set(on_disk) == {"company", "user", "synth"} for counted, on_disk in seen)
    assert replaced == [tool.manifest]


@pytest.mark.parametrize("failure", ["no-room", "replace", "sync-after-replace"])
def test_a_relabel_that_cannot_be_published_is_a_problem_the_run_goes_on_past_and_the_next_run_finishes(operator, monkeypatch, failure):
    """Atomic: the file holds every old kind or every new one. And the pool is still mounted and put in fstab."""
    tool, mounted, commands = operator
    tool.prepare()
    older_inventory(tool, ["assistant", "employee", "assistant"])
    before = tool.manifest.read_bytes()
    mounted.clear()
    commands.clear()
    tool.fstab_path.write_text("# nothing of ours yet\n", encoding="utf-8")
    real_mkstemp, real_replace, real_sync = si.tempfile.mkstemp, si.os.replace, si.StorageInitializer.sync_directory

    def refuse(*args, **kwargs):
        raise OSError(errno.ENOSPC if failure == "no-room" else errno.EIO, "injected")

    if failure == "no-room":
        monkeypatch.setattr(si.tempfile, "mkstemp", refuse)
    elif failure == "replace":
        monkeypatch.setattr(si.os, "replace", lambda source, target, **kwargs: refuse() if target == tool.manifest else real_replace(source, target, **kwargs))
    else:
        monkeypatch.setattr(si.StorageInitializer, "sync_directory", refuse)
    doc = tool.prepare()
    assert doc["returncode"] == 2 and doc["verdict"] == "incomplete" and doc["relabelled"] == {"assistant": 0, "employee": 0}
    assert any("could not be relabelled as synth" in problem and "injected" in problem for problem in doc["problems"])
    if failure == "sync-after-replace":
        # The replacement landed before the directory sync failed: every slot is relabelled, never some.
        assert recorded_kinds(tool) == ["company", "user", "user", "synth", "synth", "synth"]
    else:
        assert tool.manifest.read_bytes() == before
        assert recorded_kinds(tool).count("synth") == 0 and {"assistant", "employee"} <= set(recorded_kinds(tool))
    # Past the failure the run mounted every slot and wrote its fstab block, and the plan counted the older slots as synth slots.
    assert len(mounted) == 6 and doc["fstab"]["entries"] == 6 and "hartmesh-storage begin" in tool.fstab_path.read_text(encoding="utf-8")
    assert doc["prepared"] == {"company": 1, "user": 2, "synth": 3} and doc["prepared_now"] == dict(company=0, user=0, synth=0)
    monkeypatch.setattr(si.tempfile, "mkstemp", real_mkstemp)
    monkeypatch.setattr(si.os, "replace", real_replace)
    monkeypatch.setattr(si.StorageInitializer, "sync_directory", real_sync)
    again = tool.prepare()
    assert again["returncode"] == 0 and again["verdict"] == "nothing-to-do" and not again["problems"]
    assert again["relabelled"] == ({"assistant": 0, "employee": 0} if failure == "sync-after-replace" else {"assistant": 2, "employee": 1})
    assert recorded_kinds(tool) == ["company", "user", "user", "synth", "synth", "synth"]


def test_a_repeated_prepare_relabels_nothing_and_publishes_nothing(operator, monkeypatch, capsys):
    tool = operator[0]
    tool.prepare()
    older_inventory(tool, ["assistant", "assistant", "assistant"])
    assert tool.prepare()["relabelled"] == {"assistant": 3, "employee": 0}
    settled = tool.manifest.read_bytes()
    capsys.readouterr()
    monkeypatch.setattr(si.os, "replace", lambda *args, **kwargs: pytest.fail("nothing is left to relabel, so nothing is published"))
    doc = tool.prepare()
    assert doc["relabelled"] == {"assistant": 0, "employee": 0} and doc["verdict"] == "nothing-to-do"
    assert tool.manifest.read_bytes() == settled
    assert "relabelled" not in capsys.readouterr().err


def test_relabelled_slots_count_toward_the_synth_key_and_only_the_missing_ones_are_prepared(operator):
    tool, _, commands = operator
    tool.prepare()
    older_inventory(tool, ["assistant", "employee", "employee"])
    tool.plan = tool.plan.model_copy(update={"synths": 5})
    commands.clear()
    doc = tool.prepare()
    assert doc["relabelled"] == {"assistant": 1, "employee": 2}
    assert doc["prepared_now"] == dict(company=0, user=0, synth=2) and doc["prepared"]["synth"] == 5
    assert len([command for command in commands if command[0] == "mkfs.ext4"]) == 2
    assert recorded_kinds(tool).count("synth") == 5 and not {"assistant", "employee"} & set(recorded_kinds(tool))


def test_slots_beyond_the_key_are_kept_as_surplus_when_the_old_counts_become_synth_slots(operator):
    """At the old defaults the ten assistant and ten employee slots become twenty synth slots; the key calls for ten, so nothing is prepared and nothing is removed."""
    tool, _, commands = operator
    tool.plan = tool.plan.model_copy(update={"synths": 20})
    tool.prepare()
    slots = older_inventory(tool, ["assistant"] * 10 + ["employee"] * 10)
    tool.plan = tool.plan.model_copy(update={"synths": 10})
    commands.clear()
    doc = tool.prepare()
    assert doc["relabelled"] == {"assistant": 10, "employee": 10}
    assert doc["prepared"]["synth"] == 20 and doc["missing"] == dict.fromkeys(si.KINDS, 0) and doc["prepared_now"]["synth"] == 0
    assert set(tool.load().volumes) >= set(slots) and recorded_kinds(tool).count("synth") == 20
    assert not [command for command in commands if command[0] in {"mkfs.ext4", "umount"}]


def test_the_relabel_happens_even_when_the_missing_slots_do_not_fit_the_disk(operator, monkeypatch):
    tool, _, commands = operator
    tool.prepare()
    older_inventory(tool, ["assistant", "assistant", "employee"])
    tool.plan = tool.plan.model_copy(update={"synths": 6})
    original = si.storage_fit
    monkeypatch.setattr(si, "storage_fit", lambda *args, **kwargs: replace(original(*args, **kwargs), fits=False, free_bytes=1 << 30))
    commands.clear()
    doc = tool.prepare()
    assert doc["verdict"] == "disk" and doc["relabelled"] == {"assistant": 2, "employee": 1}
    assert recorded_kinds(tool) == ["company", "user", "user", "synth", "synth", "synth"]
    assert not [command for command in commands if command[0] == "mkfs.ext4"]
    assert "3 synth spaces of" in doc["note"]


def test_status_counts_the_older_kinds_as_synth_so_the_check_before_an_upgrade_reports_the_new_plan(operator):
    tool = operator[0]
    tool.prepare()
    older_inventory(tool, ["assistant", "assistant", "employee"])
    before = tool.manifest.read_bytes()
    doc = tool.status()
    assert doc["prepared"] == {"company": 1, "user": 2, "synth": 3} and doc["missing"] == dict.fromkeys(si.KINDS, 0)
    assert doc["plan"]["synth"]["count"] == 3 and set(doc["plan"]) == {"company", "user", "synth"}
    assert [row["kind"] for row in doc["spaces"] if row["kind"] not in ("company", "user")] == ["assistant", "assistant", "employee"]
    assert tool.manifest.read_bytes() == before


def test_resize_by_synth_kind_grows_the_slots_not_yet_relabelled(operator, monkeypatch):
    tool, _, commands = operator
    tool.prepare()
    slots = older_inventory(tool, ["assistant", "employee", "synth"])
    monkeypatch.setattr(si, "read_ext4_identity", lambda path: tool.load().volumes[path.stem].filesystem_uuid)
    commands.clear()
    doc = tool.resize("1", kind="synth", capacity_bytes=64 << 20)
    assert doc["returncode"] == 0 and sorted(row["slot_id"] for row in doc["grown"]) == sorted(slots)
    after = tool.load().volumes
    assert [after[slot].kind for slot in slots] == ["assistant", "employee", "synth"]
    assert all(after[slot].max_bytes == 64 << 20 for slot in slots)
    with pytest.raises(si.Refused, match="--kind user, synth or company"):
        tool.resize("1", slot=None, kind=None)


def test_mount_identity_rejects_other_kernel_backing_file(operator, monkeypatch):
    from deerflow.spaces import backings

    tool = operator[0]
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    meta = spec.mount_path.stat()
    facts = dict(type="ext4", root="/", path=str(spec.mount_path), device=f"{os.major(meta.st_dev)}:{os.minor(meta.st_dev)}")
    monkeypatch.setattr(backings, "_mount_record", lambda fd: facts)
    monkeypatch.setattr(si.StorageInitializer, "_mounted_root_facts", MOUNT_ROOT_FACTS)
    original = Path.read_text
    monkeypatch.setattr(Path, "read_text", lambda path, *args, **kwargs: "/unrelated/image.img\n" if path.name == "backing_file" else original(path, *args, **kwargs))
    with pytest.raises(si.Refused, match="another image"):
        MOUNT_FACTS(tool, spec)


@pytest.fixture
def verified_operator(operator, monkeypatch):
    """Independent kernel/allocation facts with real mode changes on small files."""
    tool, mounted, commands = operator
    tool.prepare()
    inventory = tool.load()
    spec = next(iter(inventory.volumes.values()))
    owners = {tool.pool: (0, 1000), tool.manifest: (1000, 1000), spec.image_path: (0, 1000), spec.mount_path: (0, 1000), spec.mount_path / "data": (1000, 1000), spec.mount_path / "control": (1000, 1000)}
    original = Path.lstat

    def metadata(path, *args, **kwargs):
        value = original(path, *args, **kwargs)
        if path in owners:
            fields = list(value)
            fields[4], fields[5] = owners[path]
            return os.stat_result(fields)
        return value

    monkeypatch.setattr(Path, "lstat", metadata)
    monkeypatch.setattr(si, "read_ext4_identity", lambda path: inventory.volumes[path.stem].filesystem_uuid)
    monkeypatch.setattr(si, "verify_image_extents", lambda *args: None)
    return tool, spec, mounted, commands


def test_verify_repairs_control_permissions_after_kernel_identity_proof(verified_operator, monkeypatch):
    tool, spec, _, _ = verified_operator
    (spec.mount_path / "control").chmod(0o770)

    def verify(catalog, slot):
        if (spec.mount_path / "control").stat().st_mode & 0o077:
            raise si.BackingUnavailable("control remains host-private")

    monkeypatch.setattr(si.PreparedVolumeCatalog, "verify", verify)
    assert tool.slot_state(spec)["state"] == "wrong-modes"
    assert tool.slot_state(spec, repair=True)["state"] == "repaired"
    assert (spec.mount_path / "control").stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("state", ["read-only", "wrong-mount"])
def test_verify_never_repairs_or_checks_mounted_read_only_or_wrong_mount(verified_operator, monkeypatch, state):
    tool, spec, _, commands = verified_operator
    options = {"ro", "nodev", "nosuid"} if state == "read-only" else {"rw"}
    monkeypatch.setattr(si.StorageInitializer, "mounted_image_facts", lambda self, value, **kwargs: dict(type="ext4", root="/", path=str(value.mount_path), options=options))
    commands.clear()
    assert tool.slot_state(spec, repair=True)["state"] == state
    assert not [c for c in commands if c[0] in ("e2fsck", "mount", "sh")]


@pytest.mark.parametrize("state", ["image-missing", "wrong-size", "not-allocated", "uuid-mismatch", "not-mounted"])
def test_verify_reports_each_unusable_space_state(verified_operator, monkeypatch, state):
    tool, spec, mounted, _ = verified_operator
    if state == "image-missing":
        spec.image_path.unlink()
    elif state == "wrong-size":
        with spec.image_path.open("r+b") as stream:
            stream.truncate(123)
    elif state == "not-allocated":

        def holes(*args):
            raise si.BackingUnavailable("hole")

        monkeypatch.setattr(si, "verify_image_extents", holes)
    elif state == "uuid-mismatch":
        monkeypatch.setattr(si, "read_ext4_identity", lambda path: str(uuid4()))
    else:
        mounted.remove(spec.mount_path)
    row = tool.slot_state(spec)
    assert row["state"] == state and row["kind"] == spec.kind
    assert row["detail"] == ("hole" if state == "not-allocated" else None)


HOLE = 1 << 20


@pytest.fixture
def allocated(operator, monkeypatch):
    """Real allocation on real files: the kernel answers, and only the mount stays a double."""
    monkeypatch.setattr(si.os, "posix_fallocate", REAL_FALLOCATE)
    monkeypatch.setattr(si, "verify_image_extents", kernel_extents)
    return operator


def punch(spec):
    """Leave the hole a discard through the loop driver leaves in the backing image."""
    subprocess.run(["fallocate", "--punch-hole", "--offset", str(HOLE), "--length", str(HOLE), str(spec.image_path)], check=True, timeout=10)


def fully_allocated(spec):
    fd = os.open(spec.image_path, os.O_RDONLY)
    try:
        kernel_extents(fd, spec.max_bytes)
    finally:
        os.close(fd)


def digest(spec):
    return hashlib.sha256(spec.image_path.read_bytes()).hexdigest()


def about_one_hole(value):
    """st_blocks also counts the file's own extent blocks, so a sum can move by a block or two."""
    return abs(value - HOLE) <= 2 * 4096


def test_prepare_restores_what_a_trim_punched_and_keeps_the_content(allocated):
    tool = allocated[0]
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    fully_allocated(spec)
    with spec.image_path.open("r+b") as stream:
        stream.seek(4 * HOLE)
        stream.write(b"a person's file")
    before = digest(spec)
    punch(spec)
    with pytest.raises(si.BackingUnavailable):
        fully_allocated(spec)
    doc = tool.prepare()
    assert doc["restored"]["spaces"] == 1 and about_one_hole(doc["restored"]["bytes"])
    assert doc["returncode"] == 0 and "1 restored" in doc["note"]
    fully_allocated(spec)
    assert digest(spec) == before
    assert tool.prepare()["restored"] == {"spaces": 0, "bytes": 0}


def test_prepare_finds_a_small_hole_the_block_count_cannot_show(allocated, monkeypatch):
    tool = allocated[0]
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    punch(spec)
    original = os.fstat

    def counted(fd):
        metadata = original(fd)
        if not stat.S_ISREG(metadata.st_mode):
            return metadata
        fields = list(metadata)
        extras = {name: getattr(metadata, name) for name in dir(metadata) if name.startswith("st_")}
        extras["st_blocks"] = max(metadata.st_blocks, metadata.st_size // 512)
        return os.stat_result(fields, extras)

    monkeypatch.setattr(si.os, "fstat", counted)
    tool.restore_allocation(spec)
    monkeypatch.setattr(si.os, "fstat", original)
    fully_allocated(spec)


def test_a_restored_image_is_logged(allocated, capsys):
    tool = allocated[0]
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    punch(spec)
    capsys.readouterr()
    tool.prepare()
    assert f"restored space {spec.slot_id}" in capsys.readouterr().err
    punch(spec)
    tool.restore_allocation(spec)
    assert f"restored space {spec.slot_id}" in capsys.readouterr().err


def test_an_image_that_gained_nothing_is_not_logged_as_restored(allocated, monkeypatch, capsys):
    """Extents can fail for a reason allocation cannot fix, such as a shared extent."""
    tool = allocated[0]
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))

    def refused(*_args):
        raise si.BackingUnavailable("shared extent")

    monkeypatch.setattr(si, "verify_image_extents", refused)
    capsys.readouterr()
    assert tool.restore_allocation(spec) == 0
    assert "restored space" not in capsys.readouterr().err


def test_restore_leaves_an_image_of_another_size_for_verification_to_report(allocated):
    tool = allocated[0]
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    with spec.image_path.open("r+b") as stream:
        stream.truncate(spec.max_bytes // 2)
    punch(spec)
    assert tool.restore_allocation(spec) == 0
    assert spec.image_path.stat().st_size == spec.max_bytes // 2


def test_restore_keeps_the_data_disk_headroom_and_still_restores_the_rest(allocated, monkeypatch):
    tool = allocated[0]
    tool.prepare()
    first, second = list(tool.load().volumes.values())[:2]
    punch(first)
    punch(second)
    original, asked = si.storage_fit, []

    def fit(pool, plan, inventory, **kwargs):
        value = original(pool, plan, inventory, **kwargs)
        if kwargs.get("growth_bytes") is None:
            return value
        asked.append(kwargs["growth_bytes"])
        return replace(value, fits=len(asked) > 1)

    monkeypatch.setattr(si, "storage_fit", fit)
    blocks = first.image_path.stat().st_blocks
    doc = tool.prepare()
    assert len(asked) == 2 and all(about_one_hole(value) for value in asked)
    assert first.image_path.stat().st_blocks == blocks
    fully_allocated(second)
    assert doc["restored"]["spaces"] == 1 and about_one_hole(doc["restored"]["bytes"])
    assert doc["returncode"] == 2 and doc["verdict"] == "incomplete"
    assert any(first.slot_id in problem and "must stay free" in problem for problem in doc["problems"])


def test_prepare_restores_before_it_mounts_or_measures_the_disk(allocated, monkeypatch):
    tool = allocated[0]
    order = []
    for name in ("restore_allocations", "mount_all", "pool_plan"):
        original = getattr(si.StorageInitializer, name)
        monkeypatch.setattr(si.StorageInitializer, name, lambda self, *args, _name=name, _original=original, **kwargs: order.append(_name) or _original(self, *args, **kwargs))
    tool.prepare()
    assert order[:3] == ["restore_allocations", "mount_all", "pool_plan"]


def test_verify_repair_restores_and_plain_verify_only_reports(verified_operator, monkeypatch):
    tool, spec, _, _ = verified_operator
    monkeypatch.setattr(si.os, "posix_fallocate", REAL_FALLOCATE)
    monkeypatch.setattr(si, "verify_image_extents", kernel_extents)
    fd = os.open(spec.image_path, os.O_RDWR)
    try:
        REAL_FALLOCATE(fd, 0, spec.max_bytes)
    finally:
        os.close(fd)
    punch(spec)
    blocks = spec.image_path.stat().st_blocks
    assert tool.slot_state(spec)["state"] == "not-allocated"
    assert spec.image_path.stat().st_blocks == blocks
    row = tool.slot_state(spec, repair=True)
    assert row["state"] == "repaired" and about_one_hole(row["restored_bytes"])
    fully_allocated(spec)
    assert tool.slot_state(spec, repair=True)["state"] == "ok"


def test_verify_repair_reports_a_restore_the_disk_refuses(verified_operator, monkeypatch):
    tool, spec, _, _ = verified_operator
    monkeypatch.setattr(si.os, "posix_fallocate", REAL_FALLOCATE)
    monkeypatch.setattr(si, "verify_image_extents", kernel_extents)
    fd = os.open(spec.image_path, os.O_RDWR)
    try:
        REAL_FALLOCATE(fd, 0, spec.max_bytes)
    finally:
        os.close(fd)
    punch(spec)
    monkeypatch.setattr(si, "storage_fit", lambda *args, **kwargs: SimpleNamespace(fits=False, headroom_bytes=4 << 30, free_bytes=1 << 30))
    row = tool.slot_state(spec, repair=True)
    assert row["state"] == "not-allocated" and "must stay free" in row["detail"]
    with pytest.raises(si.BackingUnavailable):
        fully_allocated(spec)


def test_verify_document_counts_what_it_restored(verified_operator, monkeypatch):
    tool, spec, _, _ = verified_operator
    monkeypatch.setattr(si.os, "posix_fallocate", REAL_FALLOCATE)
    monkeypatch.setattr(si, "verify_image_extents", kernel_extents)
    fd = os.open(spec.image_path, os.O_RDWR)
    try:
        REAL_FALLOCATE(fd, 0, spec.max_bytes)
    finally:
        os.close(fd)
    punch(spec)
    doc = tool.verify([spec.slot_id], repair=True)
    assert doc["restored"]["spaces"] == 1 and about_one_hole(doc["restored"]["bytes"])


def test_second_run_refuses_on_lock_without_reading_inventory(operator, monkeypatch):
    tool = operator[0]
    monkeypatch.setattr(si, "LOCK_WAIT_SECONDS", 0.02)
    fd = os.open(tool.pool / ".storage-init.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        si.fcntl.flock(fd, si.fcntl.LOCK_EX)
        with pytest.raises(si.Refused, match="did not finish within 30 s"):
            with tool.locked():
                pytest.fail("second operator passed the pool lock")
    finally:
        os.close(fd)


def test_host_tool_keeps_pool_locked_after_python_leader_is_killed(operator, tmp_path, monkeypatch):
    tool = operator[0]
    monkeypatch.setattr(si, "LOCK_WAIT_SECONDS", 0.02)
    shim = tmp_path / "nsenter"
    shim.write_text(f"#!{sys.executable}\nimport os,sys\nassert sys.argv[1:6] == ['-m','-t','1','--',sys.executable]\nos.execvp(sys.argv[5],sys.argv[5:])\n", encoding="utf-8")
    shim.chmod(0o700)
    pidfile = tmp_path / "host-tool.pid"
    child_program = f"import os,time; from pathlib import Path; Path({str(pidfile)!r}).write_text(str(os.getpid())); time.sleep(120)"
    leader = tmp_path / "leader.py"
    leader.write_text(
        "import os,sys\nfrom pathlib import Path\nfrom app.gateway.storage_init import StorageInitializer\n"
        f"tool=StorageInitializer(Path({str(tool.data_dir)!r}),None)\n"
        "tool.setup=lambda **kwargs: None\nos.fchown=lambda *args: None\n"
        f"with tool.locked():\n    tool.host.run(sys.executable,'-c',{child_program!r},timeout=120)\n",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"],
        "PYTHONPATH": str(Path(si.__file__).resolve().parents[2]) + os.pathsep + os.environ.get("PYTHONPATH", ""),
    }
    process = subprocess.Popen([sys.executable, str(leader)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while not pidfile.exists():
            if process.poll() is not None:
                pytest.fail(f"leader failed: {process.stderr.read().decode()}")
            assert time.monotonic() < deadline, "host tool did not start"
            time.sleep(0.01)
        process.kill()
        process.wait(timeout=5)
        with pytest.raises(si.Refused, match="holds.*lock"):
            with tool.locked():
                pytest.fail("surviving host tool lost its serialization lock")
        os.killpg(process.pid, signal.SIGKILL)
        deadline = time.monotonic() + 2
        while True:
            try:
                with tool.locked():
                    break
            except si.Refused:
                assert time.monotonic() < deadline
                time.sleep(0.01)
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)
        process.stderr.close()


def test_fstab_sync_reports_unwritable_fstab_and_preserves_inventory(operator, monkeypatch):
    tool = operator[0]
    tool.prepare()
    before = tool.manifest.read_bytes()
    tool.fstab_path.write_text("# operator text\n", encoding="utf-8")

    def readonly(*args, **kwargs):
        raise OSError(errno.EROFS, "Read-only file system")

    monkeypatch.setattr(si.os, "replace", readonly)
    with pytest.raises(si.Refused, match="/etc/fstab cannot be written: .*Read-only file system"):
        tool.fstab_sync()
    assert tool.manifest.read_bytes() == before and tool.fstab_path.read_text(encoding="utf-8") == "# operator text\n"
    assert not list(tool.fstab_path.parent.glob("fstab.*")), "the unused copy stayed behind"


def test_fstab_sync_flushes_only_the_new_file_and_its_directory(operator, monkeypatch, tmp_path):
    """``sync`` in any form may flush the whole filesystem, gigabytes after an image pull."""
    tool, _, commands = operator
    tool.prepare()
    real = tmp_path / "real" / "fstab"
    real.parent.mkdir()
    real.write_text("# operator text\n", encoding="utf-8")
    real.chmod(0o604)
    tool.fstab_path.unlink()
    tool.fstab_path.symlink_to(real)
    steps, fsync, replace = [], os.fsync, os.replace

    def observed_fsync(fd):
        path = Path(os.readlink(f"/proc/self/fd/{fd}"))
        steps.append(("fsync", path.name.partition(".hartmesh.")[0], path.read_text(encoding="utf-8") if path.is_file() else None))
        fsync(fd)

    def observed_replace(*args, **kwargs):
        steps.append(("replace",))
        replace(*args, **kwargs)

    monkeypatch.setattr(si.os, "fsync", observed_fsync)
    monkeypatch.setattr(si.os, "replace", observed_replace)
    commands.clear()
    assert tool.fstab_sync()["changed"] is True

    assert {command[0] for command in commands} == {"cat", "readlink"}
    text = real.read_text(encoding="utf-8")
    assert text.startswith("# operator text\n") and si.BEGIN in text
    # Durable content before the rename, and a durable rename after it.
    assert steps == [("fsync", "fstab", text), ("replace",), ("fsync", "real", None)]
    assert tool.fstab_path.is_symlink() and stat.S_IMODE(real.stat().st_mode) == 0o604
    assert [path.name for path in real.parent.iterdir()] == ["fstab"]


def test_a_host_command_at_its_limit_is_refused_by_name_without_its_input(tmp_path, monkeypatch, capsys):
    shim = tmp_path / "nsenter"
    shim.write_text('#!/bin/sh\nshift 4\nexec "$@"\n', encoding="utf-8")
    shim.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    with pytest.raises(si.Refused) as refused:
        si.Host().run("sleep", "30", input="SECRET-INPUT", timeout=1)
    assert str(refused.value) == "sleep did not finish on the host within 1 s"

    # The verb may have done part of its work, so its document does not claim that nothing was changed.
    monkeypatch.setenv("HARTMESH_DATA_DIR", str(tmp_path / "pool"))
    monkeypatch.setattr(si.StorageInitializer, "setup", lambda self, **kwargs: self.pool.mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(si.os, "fchown", lambda *args: None)

    def slow(self):
        raise refused.value

    monkeypatch.setattr(si.StorageInitializer, "preflight", slow)
    assert si.main(["status"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["error"] == "sleep did not finish on the host within 1 s" and doc["note"] == "failed; run the verb again"


def _at_its_limit(monkeypatch, name):
    """Let every host command of that name run into its limit, and keep the rest as they are."""
    fake = si.Host.run

    def run(self, *args, **kwargs):
        if args[0] == name:
            raise si.Unfinished(f"{name} did not finish on the host within 30 s")
        return fake(self, *args, **kwargs)

    monkeypatch.setattr(si.Host, "run", run)


def test_prepare_reports_an_fstab_step_at_its_limit_and_keeps_its_result(operator, monkeypatch):
    tool = operator[0]
    _at_its_limit(monkeypatch, "readlink")
    doc = tool.prepare()
    assert doc["verdict"] == "incomplete" and len(doc["spaces"]) == 6
    assert [problem for problem in doc["problems"] if "/etc/fstab cannot be written: readlink did not finish on the host within 30 s" in problem]


def test_a_mount_at_its_limit_is_never_followed_by_a_filesystem_check(operator, monkeypatch):
    tool, mounted, commands = operator
    tool.prepare()
    spec = next(iter(tool.load().volumes.values()))
    monkeypatch.setattr(si, "read_ext4_identity", lambda path: spec.filesystem_uuid)
    mounted.discard(spec.mount_path)
    commands.clear()
    _at_its_limit(monkeypatch, "mount")
    row = tool.slot_state(spec, repair=True)
    assert row["state"] == "needs-fsck" and row["detail"] == "mount did not finish on the host within 30 s"
    assert "e2fsck" not in {command[0] for command in commands}


@pytest.mark.parametrize("name", ["sh", "test"])
def test_a_check_of_the_host_at_its_limit_is_not_read_as_something_missing(operator, monkeypatch, name):
    _at_its_limit(monkeypatch, name)
    with pytest.raises(si.Unfinished, match=f"{name} did not finish on the host"):
        PREFLIGHT(operator[0])


def test_prepare_at_start_exits_zero_and_reports_real_returncode(monkeypatch, capsys):
    monkeypatch.setattr(si, "at_start", lambda: si.refusal("prepare", "disk unavailable"))
    assert si.main(["prepare", "--at-start"]) == 0
    assert json.loads(capsys.readouterr().out)["returncode"] == 1


def test_at_start_incomplete_document_lists_persisted_slots_and_marks_unknown_facts(operator, monkeypatch):
    tool = operator[0]
    tool.prepare()
    monkeypatch.setenv("HARTMESH_DATA_DIR", str(tool.data_dir))
    for key in si.KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HARTMESH_USERS", "2")

    class Child:
        def communicate(self, **kwargs):
            raise subprocess.TimeoutExpired("owned fixture", 600)

    monkeypatch.setattr(si.subprocess, "Popen", lambda *args, **kwargs: Child())
    from app import storage_init as startup

    monkeypatch.setattr(startup, "end_owned_group", lambda child: True)
    doc = si.at_start()
    assert doc["returncode"] == 2 and len(doc["spaces"]) == 6
    assert all(row["mounted"] and row["mounted_now"] is None for row in doc["spaces"])
    assert doc["prepared"]["user"] == 2 and doc["prepared_now"] is None
    assert doc["fstab"]["entries"] is None and doc["fits"] is None


@pytest.mark.parametrize("argv", [["prepare"], ["mount-all"], ["fstab-sync"], ["verify"], ["status"], ["quiesce"], ["forget", "a" * 32], ["resize", "a" * 32, "1"]])
def test_every_verb_prints_one_sorted_document(operator, monkeypatch, capsys, argv):
    tool = operator[0]
    monkeypatch.setenv("HARTMESH_DATA_DIR", str(tool.data_dir))
    for key in si.KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HARTMESH_USERS", "1")
    name = argv[0].replace("-", "_")
    monkeypatch.setattr(si.StorageInitializer, name, lambda self, *args, **kwargs: dict(command=argv[0], returncode=0, note="done"))
    assert si.main(argv) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0] == json.dumps(dict(command=argv[0], returncode=0, note="done"), sort_keys=True)

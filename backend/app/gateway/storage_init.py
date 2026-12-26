"""Environment-only, privileged fixed-filesystem operations for Compose.

Run in the storage-init container, with the host PID namespace and a shared
pool bind. No Gateway configuration, database, or container lifecycle is read.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, replace
from pathlib import Path

from app.storage_init import at_start
from deerflow.config.storage_spaces_config import StoragePlan
from deerflow.spaces.backings import (
    LEGACY_SLOT_KINDS,
    RESERVE_BYTES,
    RESERVE_INODES,
    SLOT_KINDS,
    BackingUnavailable,
    FixedVolumeSpec,
    PreparedVolumeCatalog,
    _ext4_identity,
    canonical_kind,
    mounted_ext4_identity,
    read_ext4_identity,
    validate_loop_range,
    verify_image_extents,
)
from deerflow.spaces.provision import FIXED_VOLUME_MOUNT_OPTIONS, INODE_BYTES, KINDS, MAX_SPACES, plan_capacities, storage_fit

ABSENT_MEANS_DEFAULT = True
LOCK_WAIT_SECONDS = 30
USERS_RANGE = (1, 100)
SYNTHS_RANGE = (0, 100)
CAPACITY_RANGE = (1, 1024)
HOST_TOOLS = ("mkfs.ext4", "e2fsck", "resize2fs", "losetup", "mount", "umount", "findmnt", "fallocate")
# Storage preparation reads the slot counts and capacities only. How many synths
# one person may own (HARTMESH_SYNTHS_PER_USER) concerns the Gateway alone, and
# the keys of the older agent kinds are neither read nor validated.
KEYS = {
    "HARTMESH_USERS": ("users", USERS_RANGE, 10),
    "HARTMESH_USER_STORAGE_GIB": ("user_gib", CAPACITY_RANGE, 1),
    "HARTMESH_SYNTHS": ("synths", SYNTHS_RANGE, 10),
    "HARTMESH_SYNTH_STORAGE_GIB": ("synth_gib", CAPACITY_RANGE, 1),
    "HARTMESH_COMPANY_STORAGE_GIB": ("company_gib", CAPACITY_RANGE, 1),
}
BEGIN = "# hartmesh-storage begin"
END = "# hartmesh-storage end"
# The root of PID 1's mount namespace, for a durable write that names one file.
HOST_ROOT = Path("/proc/1/root")
SLOT = re.compile(r"[0-9a-f]{32}\Z")
CONTAINER = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")


class Refused(ValueError):
    def __init__(self, text: str, **fields):
        super().__init__(text)
        self.fields = fields


class Unfinished(Refused):
    """A host command was ended at its time limit, so it says nothing about the host and may have done part of its work."""

    def __init__(self, text: str):
        super().__init__(text, note="failed; run the verb again")


def refusal(command: str | None, error: str, **fields) -> dict:
    return {"command": command, "returncode": 1, "error": error, "note": "refused; nothing was changed", **fields}


def parse_plan(environ) -> StoragePlan | None:
    values = {}
    for key, (field, bounds, default) in KEYS.items():
        raw = environ.get(key, "").strip()
        unit = " of GiB" if field.endswith("gib") else ""
        error = f"{key} must be a whole number{unit} from {bounds[0]} to {bounds[1]} (or absent)"
        if key == "HARTMESH_SYNTHS":
            error += "; on and off are not values of this key"
        if raw and (not re.fullmatch(r"[0-9]+", raw) or len(raw) > 6 or not bounds[0] <= int(raw) <= bounds[1]):
            raise Refused(error)
        if not raw and not ABSENT_MEANS_DEFAULT and field == "synths":
            default = 0
        values[field] = int(raw) if raw else default
    if not environ.get("HARTMESH_USERS", "").strip() and not ABSENT_MEANS_DEFAULT:
        return None
    # The bounds of the keys allow at most 201 Spaces, so no plan of its own exceeds MAX_SPACES.
    return StoragePlan(**values)


def no_symlinks(path: Path) -> None:
    for part in (*reversed(path.parents), path):
        try:
            meta = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(meta.st_mode):
            raise Refused(f"refusing symbolic link in provider path {part}")


def fstab_text(current: str, entries: list[str]) -> tuple[str, int, int]:
    lines = current.splitlines(keepends=True)
    begins = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.rstrip("\r\n") == END]
    if len(begins) > 1 or len(ends) > 1:
        raise Refused("/etc/fstab has more than one hartmesh-storage block; nothing was written")
    if bool(begins) != bool(ends) or (begins and begins[0] >= ends[0]):
        raise Refused("/etc/fstab has a hartmesh-storage begin marker without its end marker; nothing was written")
    old = [line.rstrip("\r\n") for line in lines[begins[0] + 1 : ends[0]]] if begins else []
    block = BEGIN + "\n" + "".join(line + "\n" for line in entries) + END + "\n"
    if begins:
        result = "".join(lines[: begins[0]]) + block + "".join(lines[ends[0] + 1 :])
    else:
        result = current + ("\n" if current and not current.endswith("\n") else "") + block
    return result, len(set(entries) - set(old)), len(set(old) - set(entries))


def container_holders(loops: dict[str, str | None], *, proc_root: Path = Path("/proc")) -> list[dict]:
    own_match = CONTAINER.search((proc_root / "self/cgroup").read_text(encoding="utf-8"))
    own = own_match.group() if own_match else None
    holders = []
    for proc in sorted(proc_root.iterdir()):
        if not proc.name.isdigit():
            continue
        try:
            match = CONTAINER.search((proc / "cgroup").read_text(encoding="utf-8"))
            if not match or match.group() == own:
                continue
            sources = set()
            for line in (proc / "mountinfo").read_text(encoding="utf-8").splitlines():
                _, sep, after = line.partition(" - ")
                fields = after.split()
                if not sep or len(fields) < 3:
                    raise Refused(f"cannot read mount facts for process {proc.name}")
                sources.add(fields[1])
            for slot, loop in loops.items():
                if loop and loop in sources:
                    holders.append(dict(pid=int(proc.name), container_id=match.group()[:12], slot_id=slot))
        except (FileNotFoundError, ProcessLookupError):
            if proc.exists():
                raise Refused(f"cannot read container mount facts for process {proc.name}") from None
        except OSError as exc:
            raise Refused(f"cannot read container mount facts for process {proc.name}: {exc}") from exc
    return holders


class Host:
    def __init__(self):
        self.lock_fd: int | None = None

    def run(self, *args: str, input: str | None = None, timeout: int = 30, accepted=(0,), pass_fds: tuple[int, ...] = ()) -> str:
        inherited = tuple(dict.fromkeys((*pass_fds, *((self.lock_fd,) if self.lock_fd is not None else ()))))
        try:
            result = subprocess.run(["nsenter", "-m", "-t", "1", "--", *map(str, args)], input=input, capture_output=True, text=True, timeout=timeout, check=False, pass_fds=inherited)
        except OSError as exc:
            raise Refused(f"cannot enter the host mount namespace (nsenter -m -t 1: {exc}); the service needs privileged: true and pid: host") from exc
        except subprocess.TimeoutExpired:
            # nsenter becomes the command, so the command itself was ended. What
            # a shell had started may go on, and holds the pool's lock until then.
            raise Unfinished(f"{args[0]} did not finish on the host within {timeout} s") from None
        if result.returncode not in accepted:
            raise Refused((result.stderr or result.stdout or f"{args[0]} exited {result.returncode}").strip())
        return result.stdout


class StorageInitializer:
    def __init__(self, data_dir: Path, plan: StoragePlan | None, *, capacities: dict[str, int] | None = None, fstab_path: Path = Path("/etc/fstab")):
        if not data_dir.is_absolute() or data_dir == Path("/") or ".." in data_dir.parts:
            raise Refused("HARTMESH_DATA_DIR must be an absolute private data-disk directory")
        no_symlinks(data_dir)
        self.data_dir, self.pool, self.plan = data_dir, data_dir / "spaces", plan
        self.manifest = self.pool / "inventory.v2.json"
        self.capacities = capacities if capacities is not None else (plan_capacities(plan) if plan else dict.fromkeys(KINDS, 1 << 30))
        if set(self.capacities) != set(KINDS) or any(type(v) is not int or v < 32 << 20 or v % 4096 for v in self.capacities.values()):
            raise Refused("Invalid aligned capacities for provider preparation")
        self.fstab_path, self.host = fstab_path, Host()

    def setup(self, *, repair=False):
        if sys.platform != "linux" or os.geteuid() != 0:
            raise Refused("storage-init requires Linux root mount authority")
        no_symlinks(self.pool)
        existed = self.pool.exists()
        self.pool.mkdir(parents=True, exist_ok=True, mode=0o750)
        fd = os.open(self.pool, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            if repair or not existed:
                os.fchown(fd, 0, 1000)
                os.fchmod(fd, 0o750)
        finally:
            os.close(fd)

    @contextlib.contextmanager
    def locked(self, *, repair_pool=False):
        self.setup(repair=repair_pool)
        fd = os.open(self.pool / ".storage-init.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise Refused("storage-init lock must be an exclusive regular file")
            os.fchown(fd, 0, 0)
            os.fchmod(fd, 0o600)
            deadline = time.monotonic() + LOCK_WAIT_SECONDS
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise Refused(f"another storage-init holds {self.pool}/.storage-init.lock and did not finish within 30 s") from None
                    time.sleep(min(1, max(0, deadline - time.monotonic())))
            previous_fd = self.host.lock_fd
            self.host.lock_fd = fd
            try:
                yield
            finally:
                self.host.lock_fd = previous_fd
        finally:
            # Close rather than unlock: a surviving host tool must keep the
            # shared flock until its inherited descriptor is also closed.
            os.close(fd)

    def preflight(self):
        self.host.run("true")
        for tool in HOST_TOOLS:
            try:
                self.host.run("sh", "-c", 'command -v "$1" >/dev/null', "storage-init", tool)
            except Unfinished:
                raise
            except Refused:
                package = "e2fsprogs" if tool in ("mkfs.ext4", "e2fsck", "resize2fs") else "util-linux"
                raise Refused(f"{tool} is not installed on the host (package {package})") from None
        fs = self.host.run("findmnt", "-no", "FSTYPE", "--target", str(self.pool)).strip()
        if fs != "ext4":
            raise Refused(f"{self.data_dir} is not ext4 (found {fs}); Spaces need an ext4 data disk")
        try:
            self.host.run("test", "-e", "/dev/loop-control")
        except Unfinished:
            raise
        except Refused:
            raise Refused("loop devices are unavailable on this host (/dev/loop-control is missing)") from None

    def load(self, *, optional: bool = False) -> PreparedVolumeCatalog | None:
        if not self.manifest.exists() and not self.manifest.is_symlink():
            if optional:
                return None
            raise Refused(f"no inventory at {self.manifest}; run prepare")
        try:
            # One pinned read, followed by validation before any privileged effect.
            fd = os.open(self.manifest, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                metadata = os.fstat(fd)
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o022 or metadata.st_nlink != 1:
                    raise ValueError("inventory must be an exclusive operator-controlled regular file")
                raw = os.read(fd, 256 * 1024 + 1)
                if len(raw) > 256 * 1024:
                    raise ValueError("inventory exceeds its bound")
            finally:
                os.close(fd)
            value = json.loads(raw)
            if value.get("schema_version") != 2 or any("kind" not in e for e in value.get("volumes", [])):
                raise Refused(f"the inventory {self.manifest} has schema_version 1; an entry has no kind")
            if set(value) != {"schema_version", "data_disk", "reserve_bytes", "reserve_inodes", "volumes"} or type(value["schema_version"]) is not int or not isinstance(value["volumes"], list) or len(value["volumes"]) > MAX_SPACES:
                raise ValueError("Unsupported provider inventory shape")
            if value["data_disk"] != str(self.pool):
                raise Refused(f"the inventory names a path outside {self.pool}")
            specs = []
            for entry in value["volumes"]:
                if set(entry) != {"slot_id", "mount_path", "image_path", "filesystem_uuid", "max_bytes", "max_inodes", "kind"} or entry["kind"] not in (*SLOT_KINDS, *LEGACY_SLOT_KINDS):
                    raise ValueError("Invalid provider volume entry")
                slot = entry["slot_id"]
                if not isinstance(slot, str) or not SLOT.fullmatch(slot) or entry["image_path"] != str(self.pool / f"{slot}.img") or entry["mount_path"] != str(self.pool / f"{slot}.volume"):
                    raise Refused(f"the inventory names a path outside {self.pool}")
                for key in ("image_path", "mount_path"):
                    no_symlinks(Path(entry[key]))
                specs.append(FixedVolumeSpec(**{**entry, "mount_path": Path(entry["mount_path"]), "image_path": Path(entry["image_path"])}))
            return PreparedVolumeCatalog(specs, data_disk=self.pool, reserve_bytes=value["reserve_bytes"], reserve_inodes=value["reserve_inodes"])
        except Refused:
            raise
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise Refused(f"the inventory {self.manifest} cannot be read: {exc}") from exc

    def publish(self, inventory: PreparedVolumeCatalog):
        value = dict(schema_version=2, data_disk=str(self.pool), reserve_bytes=RESERVE_BYTES, reserve_inodes=RESERVE_INODES, volumes=[])
        for spec in inventory.volumes.values():
            entry = asdict(spec)
            del entry["host_image_path"]
            entry.update(mount_path=str(spec.mount_path), image_path=str(spec.image_path))
            value["volumes"].append(entry)
        fd, name = tempfile.mkstemp(prefix=".inventory-", dir=self.pool)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(value, stream, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fchown(stream.fileno(), 1000, 1000)
                os.fchmod(stream.fileno(), 0o440)
                os.fsync(stream.fileno())
            os.replace(name, self.manifest)
            self.sync_directory()
        finally:
            Path(name).unlink(missing_ok=True)

    def sync_directory(self):
        fd = os.open(self.pool, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def document(self, command, note, returncode=0, **fields):
        return dict(command=command, returncode=returncode, note=note, pool=str(self.pool), problems=self.unlisted(), **fields)

    def unlisted(self):
        inventory = self.load(optional=True)
        listed = set(inventory.volumes) if inventory else set()
        return [f"image {p.name} is not listed in the inventory; remove it with: forget {p.stem}" for p in sorted(self.pool.glob("*.img")) if p.stem not in listed]

    def loop(self, image: Path) -> str | None:
        no_symlinks(image)
        lines = self.host.run("losetup", "-j", str(image)).splitlines()
        if not lines:
            return None
        if len(lines) != 1 or not re.fullmatch(r"/dev/loop[0-9]+", lines[0].partition(":")[0]):
            raise Refused(f"cannot establish the loop device of {image}")
        return lines[0].partition(":")[0]

    def mount(self, spec):
        no_symlinks(spec.image_path)
        no_symlinks(spec.mount_path)
        self.host.run("mount", "-o", FIXED_VOLUME_MOUNT_OPTIONS, str(spec.image_path), str(spec.mount_path))
        if not os.path.ismount(spec.mount_path):
            raise Refused(f"slot {spec.slot_id} was mounted on the host and is not visible here; the mount of {self.data_dir} is not shared (findmnt -no PROPAGATION --target {self.data_dir})")

    def mount_all(self):
        inventory = self.load()
        self._prepare_runtime_owner()
        self._prepare_native_creates()
        mounted, failed, already = [], [], 0
        for spec in inventory.volumes.values():
            try:
                if os.path.ismount(spec.mount_path):
                    already += 1
                else:
                    self.mount(spec)
                    mounted.append(spec.slot_id)
                with self._qualified_parent(spec) as (root, _image):
                    self._set_mode(root, 0, 1000, 0o770)
            except (Refused, OSError, BackingUnavailable) as exc:
                failed.append(dict(slot_id=spec.slot_id, error=str(exc)))
        return self.document("mount-all", f"{len(inventory.volumes)} spaces: {len(mounted)} mounted now, {already} already mounted, {len(failed)} failed", 2 if failed else 0, mounted=mounted, already=already, failed=failed)

    def _prepare_runtime_owner(self):
        from deerflow.spaces.runtime_owner import RUNTIME_LOCK

        no_symlinks(self.pool)
        parent = os.open(self.pool, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        descriptor = None
        try:
            flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            try:
                descriptor = os.open(RUNTIME_LOCK, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
                created = True
            except FileExistsError:
                descriptor = os.open(RUNTIME_LOCK, flags, dir_fd=parent)
                created = False

            def qualify():
                opened = os.fstat(descriptor)
                named = os.stat(RUNTIME_LOCK, dir_fd=parent, follow_symlinks=False)
                if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 or opened.st_size != 0 or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino):
                    raise Refused("runtime ownership must be a stable empty single-link regular file; retained evidence was not changed")
                return opened

            metadata = qualify()
            if created or (metadata.st_uid, metadata.st_gid, stat.S_IMODE(metadata.st_mode)) != (1000, 1000, 0o600):
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise Refused("runtime ownership metadata cannot be repaired while a Gateway holds it") from exc
                qualify()
                self._set_mode(descriptor, 1000, 1000, 0o600)
                qualify()
                os.fsync(descriptor)
                os.fsync(parent)
            # Valid metadata needs no exclusive acquisition or modification:
            # prepare/mount-all can retain the file of a running Gateway.
        except OSError as exc:
            raise Refused("runtime ownership file is unavailable; no replacement was made") from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
            os.close(parent)

    def _prepare_native_creates(self):
        """Publish the private durable journal namespace once, never repair it.

        Staging remains distinguishable outside the published directory after
        interruption. Existing records and unrecognized stages are preserved.
        """
        from deerflow.files.store import StoreError, open_directory_source
        from deerflow.spaces.filesystem import ConfinedFilesystem, FileConflict, FilesystemUnavailable
        from deerflow.spaces.native_create_evidence import DIRECTORY

        parent = descriptor = None
        try:
            parent = open_directory_source(self.pool)
            pool_identity = os.fstat(parent)
            if (pool_identity.st_uid, pool_identity.st_gid, stat.S_IMODE(pool_identity.st_mode)) != (0, 1000, 0o750):
                raise Refused("native creation evidence requires the private root:1000/0750 pool")

            def current_parent():
                current = open_directory_source(self.pool)
                try:
                    facts = os.fstat(current)
                    if (facts.st_dev, facts.st_ino) != (pool_identity.st_dev, pool_identity.st_ino):
                        raise Refused("native creation evidence pool changed; retained evidence was not replaced")
                    if (facts.st_uid, facts.st_gid, stat.S_IMODE(facts.st_mode)) != (0, 1000, 0o750):
                        raise Refused("native creation evidence pool permissions changed")
                finally:
                    os.close(current)

            def qualify(name):
                opened = os.fstat(descriptor)
                named = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if (
                    not stat.S_ISDIR(opened.st_mode)
                    or not stat.S_ISDIR(named.st_mode)
                    or (opened.st_dev, opened.st_ino) != (named.st_dev, named.st_ino)
                    or opened.st_dev != pool_identity.st_dev
                    or (opened.st_uid, opened.st_gid, stat.S_IMODE(opened.st_mode)) != (1000, 1000, 0o700)
                    or (named.st_uid, named.st_gid, stat.S_IMODE(named.st_mode)) != (1000, 1000, 0o700)
                ):
                    raise Refused("native creation evidence must remain a private 1000:1000/0700 directory; no repair was made")
                current_parent()

            try:
                descriptor = os.open(DIRECTORY, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
            except FileNotFoundError:
                stage = DIRECTORY + "-stage-" + uuid.uuid4().hex
                os.mkdir(stage, mode=0o700, dir_fd=parent)
                created = os.stat(stage, dir_fd=parent, follow_symlinks=False)
                descriptor = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=parent)
                opened = os.fstat(descriptor)
                if (opened.st_dev, opened.st_ino) != (created.st_dev, created.st_ino):
                    raise Refused("native creation evidence stage changed before ownership setup")
                self._set_mode(descriptor, 1000, 1000, 0o700)
                os.fsync(descriptor)
                qualify(stage)
                ConfinedFilesystem._rename_no_replace(parent, stage, parent, DIRECTORY)
            qualify(DIRECTORY)
            # Retrying an interrupted publication must establish durability
            # even when the rename already left the valid directory visible.
            os.fsync(descriptor)
            os.fsync(parent)
            qualify(DIRECTORY)
        except (OSError, StoreError, FileConflict, FilesystemUnavailable) as exc:
            raise Refused("native creation evidence is unavailable; retained files and stages were not replaced") from exc
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if parent is not None:
                os.close(parent)

    @staticmethod
    def fstab_line(spec):
        def escape(path):
            return str(path).replace("\\", "\\134").replace(" ", "\\040").replace("\t", "\\011").replace("\n", "\\012")

        # Scheduled FITRIM would punch holes in the fully reserved loop image.
        # nodiscard alone controls online discard, not an explicit FITRIM ioctl.
        return f"{escape(spec.image_path)} {escape(spec.mount_path)} ext4 {FIXED_VOLUME_MOUNT_OPTIONS},nofail,X-fstrim.notrim,x-systemd.requires-mounts-for={escape(spec.image_path.parent.parent)},x-systemd.before=docker.service 0 0"

    def fstab_sync(self):
        inventory = self.load()
        entries = [self.fstab_line(s) for s in inventory.volumes.values()]
        try:
            current = self.host.run("cat", str(self.fstab_path))
            updated, added, removed = fstab_text(current, entries)
            changed = current != updated
            if changed:
                self.replace_host_file(self.fstab_path, updated)
            return self.document("fstab-sync", f"/etc/fstab block {'rewritten' if changed else 'in sync'}: {len(entries)} entries, {added} added, {removed} removed", entries=len(entries), added=added, removed=removed, changed=changed)
        except (Refused, OSError) as exc:
            if "marker" in str(exc) or "block; nothing" in str(exc):
                raise
            raise Refused(f"/etc/fstab cannot be written: {exc}; until it is, the Gateway mounts the Spaces at its own start and nothing mounts them at boot", **getattr(exc, "fields", {})) from exc

    def replace_host_file(self, path: Path, content: str):
        """Replace a file of the host: its content is durable before the rename, and the rename before this returns.

        Only this file and its directory are flushed. The host's ``sync`` command
        cannot be trusted with that: ``sync -f`` flushes the whole filesystem, and
        the Rust coreutils of newer Ubuntu releases flush every filesystem for a
        plain ``sync FILE``. Right after an image pull that is gigabytes.
        """
        # Resolve symlinks, as the host sees them, rather than replacing the link.
        target = Path(self.host.run("readlink", "-f", "--", str(path)).removesuffix("\n"))
        directory = os.open(HOST_ROOT / target.parent.relative_to("/"), os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            meta = os.stat(target.name, dir_fd=directory, follow_symlinks=False)
            name = f"{target.name}.hartmesh.{uuid.uuid4().hex}"
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fchown(stream.fileno(), meta.st_uid, meta.st_gid)
                    os.fchmod(stream.fileno(), stat.S_IMODE(meta.st_mode))
                    os.fsync(stream.fileno())
                os.replace(name, target.name, src_dir_fd=directory, dst_dir_fd=directory)
                os.fsync(directory)
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=directory)
        finally:
            os.close(directory)

    def pool_plan(self, inventory):
        fit = storage_fit(self.pool, self.plan, inventory, capacities=self.capacities)
        fields = dict(
            plan={k: dict(count=fit.required[k], capacity_bytes=self.capacities[k]) for k in KINDS},
            prepared=fit.present,
            missing=fit.missing,
            required_bytes=sum(fit.required[k] * self.capacities[k] for k in KINDS),
            reserved_bytes=sum(s.max_bytes for s in inventory.volumes.values()) if inventory else 0,
            headroom_bytes=fit.headroom_bytes,
            free_bytes=fit.free_bytes,
            free_inodes=fit.free_inodes,
            fits=fit.fits,
            data_disk=dict(fstype="ext4", size_bytes=fit.disk_bytes, free_bytes=fit.free_bytes),
        )
        return fit, fields

    def layout(self, spec):
        with self._qualified_parent(spec, repair_image=True) as (root, image):
            self._set_mode(image, 0, 1000, 0o640)
            self._set_mode(root, 0, 1000, 0o770)
            for name, mode in (("data", 0o770), ("control", 0o700)):
                try:
                    os.mkdir(name, mode=mode, dir_fd=root)
                except FileExistsError:
                    pass
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_DIRECTORY, dir_fd=root)
                try:
                    self._set_mode(fd, 1000, 1000, mode)
                finally:
                    os.close(fd)
            os.fsync(root)

    @staticmethod
    def _set_mode(fd, uid, gid, mode):
        before = os.fstat(fd)
        if (before.st_uid, before.st_gid, stat.S_IMODE(before.st_mode)) != (uid, gid, mode):
            os.fchown(fd, uid, gid)
            os.fchmod(fd, mode)
            os.fsync(fd)

    @contextlib.contextmanager
    def _qualified_parent(self, spec, *, repair_image=False):
        """Retain the exact image and mounted root through permission repair."""
        image = root = None
        try:
            no_symlinks(spec.image_path)
            no_symlinks(spec.mount_path)
            image = os.open(spec.image_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            metadata = os.fstat(image)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or metadata.st_size != spec.max_bytes:
                raise Refused(f"slot {spec.slot_id} has an unqualified image")
            verify_image_extents(image, spec.max_bytes)
            identity = _ext4_identity(image)
            if identity != spec.filesystem_uuid:
                raise Refused(f"slot {spec.slot_id} has another image UUID")
            root = os.open(spec.mount_path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            facts = self._mounted_root_facts(spec, root, image_uuid=identity)
            if not {"rw", "nodev", "nosuid"} <= facts["options"] or "ro" in facts["options"]:
                raise Refused(f"slot {spec.slot_id} is not a qualified writable mount")
            if mounted_ext4_identity(root) != identity:
                raise Refused(f"slot {spec.slot_id} has another mounted UUID")
            self._current_parent_names(spec, root, image)
            if repair_image:
                self._set_mode(image, 0, 1000, 0o640)
            self._protect_loop(spec, root, image)
            yield root, image
            self._current_parent_names(spec, root, image)
        finally:
            try:
                if root is not None:
                    os.close(root)
            finally:
                if image is not None:
                    os.close(image)

    def _protect_loop(self, spec, root, image):
        from deerflow.spaces.loop_reservation import protect_loop_reservation

        def write(path, *, pass_fds):
            # The helper's sysfs can be read-only. Change only this pinned
            # loop's queue in the host mount namespace. Inherited root/image
            # descriptors retain the qualification if the Python owner dies.
            script = 'test -d "/proc/self/fd/$2" && test -f "/proc/self/fd/$3" && printf "0\\n" > "$1" && test "$(cat "$1")" = 0'
            self.host.run("sh", "-eu", "-c", script, "storage-init-reservation", str(path), str(root), str(image), pass_fds=pass_fds)

        try:
            protect_loop_reservation(spec, root, image, writer=write)
        except BackingUnavailable as exc:
            raise Refused(f"slot {spec.slot_id} cannot protect its physical reservation: {exc}") from exc

    @staticmethod
    def _current_parent_names(spec, root, image):
        for path, fd in ((spec.mount_path, root), (spec.image_path, image)):
            current, held = path.lstat(), os.fstat(fd)
            if (current.st_dev, current.st_ino) != (held.st_dev, held.st_ino):
                raise Refused(f"slot {spec.slot_id} changed during parent qualification")

    def prepare_slot(self, kind):
        slot = uuid.uuid4().hex
        spec = FixedVolumeSpec(slot, self.pool / f"{slot}.volume", self.pool / f"{slot}.img", str(uuid.uuid4()), self.capacities[kind], self.capacities[kind] // INODE_BYTES, kind=kind)
        spec.mount_path.mkdir(mode=0o750)
        os.chown(spec.mount_path, 0, 1000)
        fd = os.open(spec.image_path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o640)
        try:
            os.fchown(fd, 0, 1000)
            os.posix_fallocate(fd, 0, spec.max_bytes)
            # Direct IO prevents formatting each new image from filling the
            # startup cgroup with buffer cache. Keep eager initialization and
            # the existing allocation/fsync/verification boundaries intact.
            self.host.run("mkfs.ext4", "-D", "-q", "-F", "-U", spec.filesystem_uuid, "-N", str(spec.max_inodes), "-m", "0", "-O", "^casefold", "-E", "nodiscard,lazy_itable_init=0,lazy_journal_init=0", str(spec.image_path), timeout=120)
            os.posix_fallocate(fd, 0, spec.max_bytes)
            os.fsync(fd)
            # Drop only clean pages of this exclusively created, unmounted
            # image. Never evict an existing pool or replace durability with
            # cache advice; unsupported advice leaves preparation unchanged.
            with contextlib.suppress(OSError):
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        finally:
            os.close(fd)
        self.mount(spec)
        self.layout(spec)
        return spec

    def restore_allocation(self, spec):
        """Fill what a trim punched in an image, returning the bytes restored.

        posix_fallocate only fills holes, so this keeps the data, needs no detach and can
        repeat. An image of any other size is left for verification to report, because
        this call would extend it.
        """
        no_symlinks(spec.image_path)
        try:
            fd = os.open(spec.image_path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            return 0
        try:
            image = os.fstat(fd)
            if not stat.S_ISREG(image.st_mode) or image.st_nlink != 1 or image.st_size != spec.max_bytes:
                return 0
            shortfall = max(0, image.st_size - image.st_blocks * 512)
            if not shortfall:
                try:
                    verify_image_extents(fd, image.st_size)
                    return 0
                except BackingUnavailable:
                    pass
            fit = storage_fit(self.pool, self.plan, self.load(), growth_bytes=shortfall)
            if not fit.fits:
                raise Refused(f"restoring {shortfall / (1 << 30):.1f} GiB would leave {(fit.free_bytes - shortfall) / (1 << 30):.1f} GiB free and {fit.headroom_bytes / (1 << 30):.1f} GiB must stay free")
            os.posix_fallocate(fd, 0, spec.max_bytes)
            os.fsync(fd)
            restored = max(0, os.fstat(fd).st_blocks - image.st_blocks) * 512
            if restored:
                print(f"storage-init: restored space {spec.slot_id}, {restored / (1 << 20):.1f} MiB", file=sys.stderr, flush=True)
            return restored
        finally:
            os.close(fd)

    def restore_allocations(self, inventory):
        """One slot that cannot be restored must not stop the rest."""
        restored, problems = {}, []
        for spec in inventory.volumes.values():
            try:
                count = self.restore_allocation(spec)
            except (Refused, OSError, BackingUnavailable) as exc:
                problems.append(f"slot {spec.slot_id} could not be restored: {exc}")
                continue
            if count:
                restored[spec.slot_id] = count
        return dict(spaces=len(restored), bytes=sum(restored.values())), problems

    def relabel(self, inventory):
        """Record every slot an earlier release labelled assistant or employee as a synth slot, keeping its identity, size and files.

        One atomic republication: an interrupted run has relabelled every slot or none, and the next run
        relabels what is left. Returns how many slots of each older kind this run relabelled, and the
        problems. A publication that fails (a full disk, an I/O error) is a problem, not a reason to stop:
        every reader counts these slots as synth slots until they are relabelled, so the run goes on to
        mount and fstab the pool and reports itself incomplete.
        """
        older = {spec.slot_id: spec.kind for spec in inventory.volumes.values() if spec.kind in LEGACY_SLOT_KINDS}
        counts = {kind: sum(value == kind for value in older.values()) for kind in LEGACY_SLOT_KINDS}
        if not older:
            return counts, []
        for slot, kind in older.items():
            inventory.volumes[slot] = replace(inventory.volumes[slot], kind="synth")

        def undo():
            # The failed publication may or may not have replaced the file (the directory sync comes after
            # the replace), so this catalogue keeps the kinds it was read with; the next run relabels what
            # is left, and a file already relabelled leaves it nothing to do.
            for slot, kind in older.items():
                inventory.volumes[slot] = replace(inventory.volumes[slot], kind=kind)

        try:
            self.publish(inventory)
        except (OSError, Refused) as exc:
            undo()
            problem = f"{len(older)} {'space' if len(older) == 1 else 'spaces'} could not be relabelled as synth ({exc}); they count as synth spaces and the next run relabels them"
            return dict.fromkeys(LEGACY_SLOT_KINDS, 0), [problem]
        except BaseException:
            undo()
            raise
        print(f"storage-init: relabelled {len(older)} {'space' if len(older) == 1 else 'spaces'} as synth ({counts['assistant']} assistant, {counts['employee']} employee)", file=sys.stderr, flush=True)
        return counts, []

    def prepare(self):
        if self.plan is None:
            return self.off("prepare")
        self.preflight()
        inventory = self.load(optional=True)
        if inventory is None:
            inventory = PreparedVolumeCatalog([], data_disk=self.pool, reserve_bytes=RESERVE_BYTES, reserve_inodes=RESERVE_INODES)
            self.publish(inventory)
        # Before the fit check, which counts the slots present by kind, and before the pool is mounted from the file.
        relabelled, relabel_problems = self.relabel(inventory)
        # Before the fit: a hole reads as free disk that the image already owns.
        restored, restore_problems = self.restore_allocations(inventory)
        mounted = self.mount_all()
        fit, fields = self.pool_plan(inventory)
        if len(inventory.volumes) + sum(fit.missing.values()) > MAX_SPACES:
            raise Refused(f"the existing pool plus missing slots would exceed {MAX_SPACES} Spaces; remove unused surplus slots with forget, or lower the counts, before preparing more")
        count_before, now = len(inventory.volumes), dict.fromkeys(KINDS, 0)
        previous_slots = set(inventory.volumes)
        new_slots = set()
        problems = [*relabel_problems, *restore_problems, *(f"slot {e['slot_id']} did not mount: {e['error']}" for e in mounted["failed"])]
        verdict, started = "nothing-to-do", time.monotonic()
        if sum(fit.missing.values()) and not fit.fits:
            verdict = "disk"
        elif sum(fit.missing.values()):
            verdict = "complete"
            for kind in KINDS:
                for index in range(fit.missing[kind]):
                    slot_started = time.monotonic()
                    try:
                        spec = self.prepare_slot(kind)
                        inventory.volumes[spec.slot_id] = spec
                        self.publish(inventory)
                        now[kind] += 1
                        new_slots.add(spec.slot_id)
                        print(f"storage-init: prepared {kind} space {index + 1} of {fit.missing[kind]} in {time.monotonic() - slot_started:.1f} s", file=sys.stderr, flush=True)
                    except (OSError, Refused) as exc:
                        problems.append(f"{kind} slot could not be prepared: {exc}")
                        verdict = "incomplete"
                        break
                if verdict == "incomplete":
                    break
        # Reflect the durable visible inventory after a late publication error,
        # rather than reporting an unpublished in-memory slot as prepared.
        inventory = self.load()
        new_slots = set(inventory.volumes) - previous_slots
        now = {kind: sum(inventory.volumes[slot].kind == kind for slot in new_slots) for kind in KINDS}
        probe = self.pool / ".probe"
        no_symlinks(probe)
        probe.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(probe, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fchown(fd, 1000, 1000)
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
        fstab = dict(entries=len(inventory.volumes), changed=False)
        try:
            fstab.update({k: v for k, v in self.fstab_sync().items() if k in ("entries", "changed")})
        except (Refused, OSError) as exc:
            problems.append(str(exc))
        for spec in inventory.volumes.values():
            try:
                inventory.verify(spec.slot_id)
            except (ValueError, OSError, BackingUnavailable) as exc:
                problems.append(f"slot {spec.slot_id} is unverified: {exc}")
        capacity = os.statvfs(self.pool)
        prepared = {k: sum(canonical_kind(s.kind) == k for s in inventory.volumes.values()) for k in KINDS}
        fields.update(
            prepared=prepared,
            missing={k: max(0, fit.required[k] - prepared[k]) for k in KINDS},
            reserved_bytes=sum(s.max_bytes for s in inventory.volumes.values()),
            free_bytes=capacity.f_bavail * capacity.f_frsize,
            free_inodes=capacity.f_favail,
        )
        fields["data_disk"]["free_bytes"] = fields["free_bytes"]
        seconds = time.monotonic() - started
        if verdict == "disk":
            parts = [f"{fit.missing[k]} {k} {'space' if fit.missing[k] == 1 else 'spaces'} of {self.capacities[k] / (1 << 30):g} GiB" for k in ("user", "synth", "company") if fit.missing[k]]
            prefix = "nothing prepared" if not count_before else f"{count_before} spaces ({sum(os.path.ismount(s.mount_path) for s in inventory.volumes.values())} mounted), nothing new prepared"
            note = (
                f"pool {self.pool}: {prefix}. The keys call for {fit.missing_bytes / (1 << 30):.1f} GiB{' more' if count_before else ''} ({', '.join(parts)}) "
                f"and {fit.headroom_bytes / (1 << 30):.1f} GiB must stay free (the larger of 4 GiB and 10% of the {fit.disk_bytes / (1 << 30):.1f} GiB data disk): "
                f"{(fit.missing_bytes + fit.headroom_bytes) / (1 << 30):.1f} GiB needed, {fit.free_bytes / (1 << 30):.1f} GiB free. "
                + ("Existing spaces keep working. " if count_before else "")
                + f"Grow the data disk, or lower the counts or capacities in {self.data_dir}/.env, then run docker compose up -d --wait."
            )
        else:
            note = (
                f"pool {self.pool}: {len(inventory.volumes)} spaces ({sum(os.path.ismount(s.mount_path) for s in inventory.volumes.values())} mounted), "
                f"{sum(now.values())} prepared in {seconds:.0f} s, {restored['spaces']} restored, fstab {fstab['entries']} entries; {fields['reserved_bytes'] / (1 << 30):.1f} GiB reserved; "
                f"{fields['free_bytes'] / (1 << 30):.1f} GiB free"
            )
        if problems and verdict != "disk":
            verdict = "incomplete"
        result = self.document(
            "prepare",
            note,
            2 if verdict in ("disk", "incomplete") else 0,
            prepared_now=now,
            relabelled=relabelled,
            restored=restored,
            fstab=fstab,
            seconds=seconds,
            verdict=verdict,
            spaces=[
                dict(slot_id=s.slot_id, kind=s.kind, max_bytes=s.max_bytes, max_inodes=s.max_inodes, mounted=os.path.ismount(s.mount_path), mounted_now=s.slot_id in mounted["mounted"] or s.slot_id in new_slots)
                for s in inventory.volumes.values()
            ],
            **fields,
        )
        result["problems"].extend(problems)
        return result

    def selected(self, slots=(), kind=None, *, optional=False):
        inventory = self.load(optional=optional)
        values = list(inventory.volumes.values()) if inventory else []
        if kind:
            # A slot not yet relabelled is a synth slot, so `resize --kind synth` grows it.
            values = [s for s in values if canonical_kind(s.kind) == kind]
            if not values:
                raise Refused(f"no slot of kind {kind} in the inventory")
        if slots:
            missing = [s for s in slots if not inventory or s not in inventory.volumes]
            if missing:
                raise Refused(f"no slot {missing[0]} in the inventory")
            values = [inventory.volumes[s] for s in slots]
        return inventory, values

    def require_unheld(self, specs, *, quiesce=False):
        loops = {s.slot_id: self.loop(s.image_path) for s in specs}
        holders = container_holders(loops)
        if holders:
            first = holders[0]
            end = (
                "stop the stack and remove sandboxes and workspace containers first"
                if quiesce
                else f"remove every container of the slot (docker ps --filter label=hartmesh.storage.space.{first['slot_id']}) and stop the Gateway (docker compose stop gateway) first"
            )
            raise Refused(f"process {first['pid']} of container {first['container_id']} still has slot {first['slot_id']} mounted; {end}", holders=holders)

    def mounted_image_facts(self, spec, *, full=True):
        """Prove the mounted filesystem belongs to this confined image.

        Permission repair and emptiness checks use this before trusting any
        mounted directory. It also works for unlisted slots without a UUID claim.
        """

        no_symlinks(spec.mount_path)
        no_symlinks(spec.image_path)
        root = os.open(spec.mount_path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            return self._mounted_root_facts(spec, root, full=full)
        finally:
            os.close(root)

    def _mounted_root_facts(self, spec, root, *, full=True, image_uuid=None):
        from deerflow.spaces.backings import _mount_record

        try:
            facts = _mount_record(root)
            meta = os.fstat(root)
            device = f"{os.major(meta.st_dev)}:{os.minor(meta.st_dev)}"
            if facts["type"] != "ext4" or facts["root"] != "/" or facts["path"] != str(spec.mount_path) or facts["device"] != device:
                raise Refused(f"slot {spec.slot_id} has a different mount")
            loop = Path(f"/sys/dev/block/{device}/loop")
            kernel_image = "/" + (loop / "backing_file").read_text(encoding="utf-8").strip().lstrip("/")
            if kernel_image != str(spec.image_path):
                raise Refused(f"slot {spec.slot_id} is mounted from another image")
            if full:
                validate_loop_range({name: int((loop / name).read_text(encoding="utf-8").strip()) for name in ("offset", "sizelimit", "autoclear")})
            if full and (image_uuid is not None or spec.image_path.exists()) and mounted_ext4_identity(root) != (image_uuid if image_uuid is not None else read_ext4_identity(spec.image_path)):
                raise Refused(f"slot {spec.slot_id} has another mounted filesystem UUID")
            return facts
        except (OSError, BackingUnavailable, ValueError) as exc:
            raise Refused(f"cannot verify mount identity of slot {spec.slot_id}: {exc}") from exc

    def detach(self, spec):
        if os.path.ismount(spec.mount_path):
            self.mounted_image_facts(spec, full=False)
            self.host.run("umount", str(spec.mount_path))
        if os.path.ismount(spec.mount_path):
            raise Refused(f"slot {spec.slot_id} remains mounted")
        return self.loop(spec.image_path) is None

    def all_slots(self):
        inventory = self.load(optional=True)
        specs = dict(inventory.volumes) if inventory else {}
        for mount in self.pool.glob("*.volume"):
            if SLOT.fullmatch(mount.stem) and mount.stem not in specs:
                no_symlinks(mount)
                image = self.pool / f"{mount.stem}.img"
                no_symlinks(image)
                # Only the image/mount names matter to holder and loop checks.
                specs[mount.stem] = FixedVolumeSpec(mount.stem, mount, image, str(uuid.UUID(int=0)), 1, 1)
        return inventory, list(specs.values())

    def quiesce(self):
        inventory, specs = self.all_slots()
        self.require_unheld(specs, quiesce=True)
        unmounted, busy, already = [], [], 0
        problems = []
        for spec in specs:
            was_mounted = os.path.ismount(spec.mount_path)
            try:
                free = self.detach(spec)
                if was_mounted:
                    unmounted.append(spec.slot_id)
                elif inventory and spec.slot_id in inventory.volumes:
                    already += 1
                if not free:
                    busy.append(spec.slot_id)
            except (OSError, Refused) as exc:
                problems.append(f"slot {spec.slot_id} could not be unmounted: {exc}")
        note = f"{len(unmounted)} spaces unmounted; up -d mounts them again" if specs else "no spaces to unmount"
        if busy:
            note = f"{len(busy)} spaces were unmounted and their loop devices are still attached"
        doc = self.document("quiesce", note, 2 if busy or problems else 0, unmounted=unmounted, already=already, busy=busy, holders=[])
        doc["problems"].extend(problems)
        return doc

    def empty(self, spec):
        if not os.path.ismount(spec.mount_path):
            return None
        self.mounted_image_facts(spec)
        for name in ("data", "control"):
            path = spec.mount_path / name
            no_symlinks(path)
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                if os.listdir(fd):
                    return False
            finally:
                os.close(fd)
        return True

    def forget(self, slot, *, discard=False):
        if not SLOT.fullmatch(slot):
            raise Refused("give a 32-hex slot id")
        inventory, specs = self.all_slots()
        spec = next((s for s in specs if s.slot_id == slot), None)
        image, mount = self.pool / f"{slot}.img", self.pool / f"{slot}.volume"
        if spec is None:
            if not image.exists():
                raise Refused(f"no slot and no image named {slot} in {self.pool}")
            no_symlinks(image)
            spec = FixedVolumeSpec(slot, mount, image, str(uuid.UUID(int=0)), 1, 1)
        listed = bool(inventory and slot in inventory.volumes)
        if image.exists():
            no_symlinks(image)
            meta = image.lstat()
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise Refused("refusing to delete a nonexclusive provider image")
        self.require_unheld([spec])
        if image.exists() and not os.path.ismount(mount) and not discard:
            if not mount.exists():
                mount.mkdir(mode=0o750)
                os.chown(mount, 0, 1000)
            self.mount(spec)
        # An explicit discard can reclaim even an image interrupted during mkfs.
        # For an unmounted corrupt image, absence of files cannot be established.
        try:
            had_data = self.empty(spec) is not True if os.path.ismount(mount) else image.exists()
        except (OSError, Refused):
            if not discard:
                raise
            had_data = True
        if had_data and not discard:
            raise Refused(f"slot {slot} holds files; have its agent deleted or its seat released, which frees the slot, or pass --discard to destroy them")
        fields = dict(slot_id=slot, kind=spec.kind, listed=listed, had_data=had_data, image_deleted=False, holders=[], busy=[], verdict="forgotten")
        if not self.detach(spec):
            return self.document("forget", f"slot {slot} was unmounted and its loop device is still attached", 2, **{**fields, "busy": [slot]})
        # Remove durable references first. An interruption then leaves an
        # unlisted image, which a repeated forget explicitly reclaims.
        if listed:
            del inventory.volumes[slot]
            self.publish(inventory)
        if inventory:
            self.fstab_sync()
        if image.exists():
            no_symlinks(image)
            meta = image.lstat()
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise Refused("refusing to delete a nonexclusive provider image")
            image.unlink()
            fields["image_deleted"] = True
        if mount.exists():
            no_symlinks(mount)
            mount.rmdir()
        self.sync_directory()
        return self.document("forget", f"slot {slot} forgotten: inventory entry and fstab line removed, image deleted", **fields)

    def resize(self, size, *, slot=None, kind=None, capacity_bytes=None):
        if not re.fullmatch(r"[0-9]+", str(size)) or len(str(size)) > 4 or not 1 <= int(size) <= 1024:
            raise Refused("give the new size as a whole number of GiB from 1 to 1024")
        if bool(slot) == bool(kind):
            raise Refused("give a slot id or --kind user, synth or company")
        inventory, specs = self.selected([slot] if slot else (), kind)
        target = int(size) << 30 if capacity_bytes is None else capacity_bytes
        if type(target) is not int or target < 32 << 20 or target % 4096:
            raise Refused("Invalid aligned growth capacity")
        unchanged = [s.slot_id for s in specs if s.max_bytes >= target]
        if slot and unchanged:
            raise Refused(f"resize only grows (slot {slot} is {specs[0].max_bytes / (1 << 30):g} GiB)")
        specs = [s for s in specs if s.max_bytes < target]
        growth = 0
        for spec in specs:
            no_symlinks(spec.image_path)
            meta = spec.image_path.lstat()
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise Refused("Backing image must be an exclusive regular file")
            if meta.st_size > target:
                raise Refused(f"the image of slot {spec.slot_id} is already {meta.st_size / (1 << 30):g} GiB; give that size or a larger one")
            if read_ext4_identity(spec.image_path) != spec.filesystem_uuid:
                raise Refused(f"slot {spec.slot_id} has another filesystem UUID")
            growth += max(0, target - meta.st_size)
        if specs:
            fit = storage_fit(self.pool, self.plan, inventory, growth_bytes=growth)
            if not fit.fits:
                raise Refused(
                    f"growing {len(specs)} {kind or specs[0].kind} spaces by {growth / (1 << 30):.1f} GiB would leave {(fit.free_bytes - growth) / (1 << 30):.1f} GiB free on the data disk; "
                    f"{fit.headroom_bytes / (1 << 30):.1f} GiB must stay free"
                )
            self.require_unheld(specs)
        grown, busy, problems = [], [], []
        for spec in specs:
            if not self.detach(spec):
                busy.append(spec.slot_id)
                break
            fd = os.open(spec.image_path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                # No truncate: interrupted growth is either continued or refused.
                os.posix_fallocate(fd, 0, target)
                os.fsync(fd)
                self.host.run("e2fsck", "-f", "-p", str(spec.image_path), timeout=120, accepted=(0, 1))
                self.host.run("resize2fs", str(spec.image_path), timeout=120)
                os.posix_fallocate(fd, 0, target)
                os.fsync(fd)
                larger = replace(spec, max_bytes=target, max_inodes=target // INODE_BYTES)
                inventory.volumes[spec.slot_id] = larger
                self.publish(inventory)
                self.mount(larger)
                grown.append(dict(slot_id=spec.slot_id, from_bytes=spec.max_bytes, max_inodes=larger.max_inodes))
            except (OSError, Refused) as exc:
                problems.append(f"the image of slot {spec.slot_id} was grown and resize2fs failed: {exc}; the space is unverified until resize is run again")
                break
            finally:
                os.close(fd)
        doc = self.document(
            "resize",
            f"{len(grown)} spaces grown; restart the Gateway to accept them",
            2 if busy or problems else 0,
            kind=kind,
            to_bytes=target,
            grown=grown,
            unchanged=unchanged,
            holders=[],
            busy=busy,
            verdict="grown" if specs else "already-that-size",
        )
        doc["problems"].extend(problems)
        return doc

    def slot_state(self, spec, *, repair=False):
        row = dict(slot_id=spec.slot_id, kind=spec.kind, state="ok", loop=None, filesystem_uuid=None, image_bytes=None, used_bytes=None, fstab=False, detail=None, restored_bytes=0)
        try:
            row["fstab"] = self.fstab_line(spec) in self.host.run("cat", str(self.fstab_path)).splitlines()
            if not spec.image_path.exists():
                row["state"] = "image-missing"
                return row
            if repair:
                try:
                    row["restored_bytes"] = self.restore_allocation(spec)
                except (Refused, OSError) as exc:
                    row.update(state="not-allocated", detail=str(exc))
                    return row
            fd = os.open(spec.image_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                image = os.fstat(fd)
                row["image_bytes"] = image.st_size
                if not stat.S_ISREG(image.st_mode) or image.st_nlink != 1 or image.st_size != spec.max_bytes:
                    row["state"] = "wrong-size"
                    return row
                try:
                    verify_image_extents(fd, spec.max_bytes)
                except (OSError, BackingUnavailable) as exc:
                    row.update(state="not-allocated", detail=str(exc))
                    return row
            finally:
                os.close(fd)
            row["filesystem_uuid"] = read_ext4_identity(spec.image_path)
            if row["filesystem_uuid"] != spec.filesystem_uuid:
                row["state"] = "uuid-mismatch"
                return row
            row["loop"] = self.loop(spec.image_path)
            repaired = row["restored_bytes"] > 0
            if not os.path.ismount(spec.mount_path):
                if not repair:
                    row["state"] = "not-mounted"
                    return row
                try:
                    self.mount(spec)
                except Unfinished:
                    raise  # Whether it was mounted is unknown: no fsck.
                except Refused:
                    # Never fsck while any process still has the loop filesystem.
                    if self.loop(spec.image_path):
                        row["state"] = "needs-fsck"
                        return row
                    self.host.run("e2fsck", "-p", str(spec.image_path), timeout=120, accepted=(0, 1))
                    self.mount(spec)
                repaired = True
            try:
                facts = self.mounted_image_facts(spec)
            except Refused as exc:
                row.update(state="wrong-mount", detail=str(exc))
                return row
            if repair:
                with self._qualified_parent(spec, repair_image=True):
                    pass
                repaired = repaired or (image.st_uid, image.st_gid, stat.S_IMODE(image.st_mode)) != (0, 1000, 0o640)
            root = os.open(spec.mount_path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                cap = os.fstatvfs(root)
                row["used_bytes"] = (cap.f_blocks - cap.f_bfree) * cap.f_frsize
            finally:
                os.close(root)
            if facts["type"] != "ext4" or facts["root"] != "/" or facts["path"] != str(spec.mount_path) or not {"nodev", "nosuid"} <= facts["options"]:
                row["state"] = "wrong-mount"
                return row
            if "ro" in facts["options"]:
                row["state"] = "read-only"
                return row
            expected = (
                (self.pool, 0, 1000, 0o750),
                (self.manifest, 1000, 1000, 0o440),
                (spec.image_path, 0, 1000, 0o640),
                (spec.mount_path, 0, 1000, 0o770),
                (spec.mount_path / "data", 1000, 1000, 0o770),
                (spec.mount_path / "control", 1000, 1000, 0o700),
            )
            wrong = any((p.lstat().st_uid, p.lstat().st_gid, stat.S_IMODE(p.lstat().st_mode)) != (uid, gid, mode) for p, uid, gid, mode in expected)
            if wrong or not row["fstab"]:
                if not repair:
                    row["state"] = "wrong-modes"
                    return row
                self.layout(spec)
                self.fstab_sync()
                row["fstab"], repaired = True, True
            catalog = PreparedVolumeCatalog([spec], data_disk=self.pool, reserve_bytes=RESERVE_BYTES, reserve_inodes=RESERVE_INODES)
            try:
                catalog.verify(spec.slot_id)
            except (OSError, BackingUnavailable) as exc:
                row.update(state="wrong-mount", detail=str(exc))
                return row
            row["state"] = "repaired" if repaired else "ok"
        except (OSError, BackingUnavailable, Refused) as exc:
            row.update(state="needs-fsck", detail=str(exc))
        return row

    def verify(self, slots=(), *, repair=False):
        if repair:
            self.setup(repair=True)
        if repair and self.manifest.exists():
            fd = os.open(self.manifest, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode) or os.fstat(fd).st_nlink != 1:
                    raise Refused("inventory must be an exclusive regular file")
                os.fchown(fd, 1000, 1000)
                os.fchmod(fd, 0o440)
            finally:
                os.close(fd)
        inventory, specs = self.selected(slots)
        rows = [self.slot_state(spec, repair=repair) for spec in specs]
        ok = sum(row["state"] in ("ok", "repaired") for row in rows)
        restored = dict(spaces=sum(row["restored_bytes"] > 0 for row in rows), bytes=sum(row["restored_bytes"] for row in rows))
        return self.document("verify", f"{ok} of {len(rows)} spaces ok", 0 if ok == len(rows) else 2, repair=repair, spaces=rows, ok=ok, total=len(rows), restored=restored)

    def off(self, command):
        return dict(command=command, returncode=0, note="Storage Spaces are off (HARTMESH_USERS absent); nothing to do", pool=str(self.pool), problems=[], verdict="nothing-to-do")

    def status(self):
        inventory = self.load(optional=True)
        if self.plan is None:
            return self.off("status")
        fit, fields = self.pool_plan(inventory)
        rows = []
        current = self.host.run("cat", str(self.fstab_path))
        entries = [self.fstab_line(s) for s in inventory.volumes.values()] if inventory else []
        for spec in inventory.volumes.values() if inventory else []:
            mounted = os.path.ismount(spec.mount_path)
            capacity = os.statvfs(spec.mount_path) if mounted else None
            rows.append(
                dict(
                    slot_id=spec.slot_id,
                    kind=spec.kind,
                    image_bytes=spec.image_path.lstat().st_size if spec.image_path.exists() else None,
                    max_inodes=spec.max_inodes,
                    mounted=mounted,
                    loop=self.loop(spec.image_path),
                    fstab=self.fstab_line(spec) in current.splitlines(),
                    used_bytes=(capacity.f_blocks - capacity.f_bfree) * capacity.f_frsize if capacity else None,
                    empty=self.empty(spec),
                )
            )
        fields["data_disk"].update(fstype=self.host.run("findmnt", "-no", "FSTYPE", "--target", str(self.pool)).strip(), propagation=self.host.run("findmnt", "-no", "PROPAGATION", "--target", str(self.pool)).strip())
        fields["fits"] = fit.fits if sum(fit.missing.values()) else True
        note = f"pool {self.pool}: {len(rows)} spaces; {fields['reserved_bytes'] / (1 << 30):.1f} GiB reserved; {fields['free_bytes'] / (1 << 30):.1f} GiB free; {'fits' if fields['fits'] else 'does not fit'}"
        if inventory is None:
            note = (
                f"no inventory, nothing prepared; the keys call for {fields['required_bytes'] / (1 << 30):.1f} GiB and {fit.headroom_bytes / (1 << 30):.1f} GiB kept free, "
                f"{fit.free_bytes / (1 << 30):.1f} GiB free: {'fits' if fit.fits else 'does not fit'}"
            )
        return self.document("status", note, inventory=inventory is not None, spaces=rows, fstab_in_sync=fstab_text(current, entries)[0] == current, **fields)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refused(message)


def parser():
    p = Parser(description=__doc__)
    verbs = p.add_subparsers(dest="command", required=True)
    prepare = verbs.add_parser("prepare")
    prepare.add_argument("--at-start", action="store_true")
    for name in ("mount-all", "fstab-sync", "quiesce", "status"):
        verbs.add_parser(name)
    verify = verbs.add_parser("verify")
    verify.add_argument("slots", nargs="*")
    verify.add_argument("--repair", action="store_true")
    forget = verbs.add_parser("forget")
    forget.add_argument("slot")
    forget.add_argument("--discard", action="store_true")
    resize = verbs.add_parser("resize")
    resize.add_argument("values", nargs="+")
    resize.add_argument("--kind", choices=KINDS)
    return p


def main(argv=None) -> int:
    args, command, is_start = None, None, False
    try:
        args = parser().parse_args(argv)
        command = args.command
        is_start = bool(getattr(args, "at_start", False))
        if is_start:
            doc = at_start()
        else:
            raw = os.environ.get("HARTMESH_DATA_DIR", "").strip()
            if not raw:
                raise Refused("HARTMESH_DATA_DIR is not set")
            tool = StorageInitializer(Path(raw), None)
            with tool.locked(repair_pool=command == "prepare" or bool(getattr(args, "repair", False))):
                # The pool exists even when the operator's keys are invalid.
                tool.plan = parse_plan(os.environ)
                tool.capacities = plan_capacities(tool.plan) if tool.plan else tool.capacities
                if tool.plan is None and command not in ("status", "quiesce"):
                    doc = tool.off(command)
                else:
                    if command != "prepare":
                        tool.preflight()
                    if command == "verify":
                        doc = tool.verify(args.slots, repair=args.repair)
                    elif command == "forget":
                        doc = tool.forget(args.slot, discard=args.discard)
                    elif command == "resize":
                        if (args.kind and len(args.values) != 1) or (not args.kind and len(args.values) != 2):
                            raise Refused("give a slot id or --kind user, synth or company")
                        doc = tool.resize(args.values[-1], kind=args.kind, slot=None if args.kind else args.values[0])
                    else:
                        doc = getattr(tool, command.replace("-", "_"))()
    except Refused as exc:
        doc = refusal(command, str(exc), **exc.fields)
    except Exception as exc:
        doc = refusal(command, f"{type(exc).__name__}: {exc}", note="failed; run the verb again")
    print(json.dumps(doc, sort_keys=True), flush=True)
    return 0 if is_start else doc["returncode"]


if __name__ == "__main__":
    raise SystemExit(main())

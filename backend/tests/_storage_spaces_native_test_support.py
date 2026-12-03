"""Task-owned native fixture lifecycle, never a production attachment adapter."""

import errno
import os
import re
import sqlite3
import stat
import subprocess
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from deerflow.spaces.docker import ATTACHMENT_LABEL, HOST_LABEL


def read_sqlite_page_snapshot(path):
    """Close host readback before backing teardown, including on query failure."""
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("PRAGMA integrity_check").fetchone(), connection.execute("SELECT body FROM pages").fetchall()


def read_loop_binding(sysfs):
    facts = {name: (sysfs / "loop" / name).read_text(encoding="utf-8").strip() for name in ("backing_file", "offset", "sizelimit", "autoclear")}
    facts["backing_file"] = "/" + facts["backing_file"].lstrip("/")
    return facts


def _loop_identity(sysfs):
    current = sysfs.stat()
    return current.st_dev, current.st_ino


@dataclass(frozen=True)
class FreshFixtureLoop:
    """Identities observed when the fixture created its destination loop."""

    sysfs: Path
    sysfs_identity: tuple[int, int]
    node: Path
    node_stat: os.stat_result

    def verify_identity(self):
        if _loop_identity(self.sysfs) != self.sysfs_identity:
            raise RuntimeError("Fresh loop sysfs identity changed")
        current = self.node.lstat()
        initial = self.node_stat
        if not stat.S_ISBLK(current.st_mode) or (current.st_dev, current.st_ino, current.st_rdev) != (initial.st_dev, initial.st_ino, initial.st_rdev):
            raise RuntimeError("Fresh loop canonical node changed")

    def require_unbound(self):
        try:
            (self.sysfs / "loop").stat()
        except FileNotFoundError:
            self.verify_identity()
        else:
            raise RuntimeError("Fresh loop device is already bound")


def _wait_for_loop_retirement(sysfs, expected, retiring_binding, deadline, clock, sleep):
    """Observe the original autoclear binding until its sysfs directory disappears."""
    while True:
        if _loop_identity(sysfs) != expected:
            raise RuntimeError("Loop device identity changed during retirement")
        try:
            (sysfs / "loop").stat()
        except FileNotFoundError:
            if _loop_identity(sysfs) != expected:
                raise RuntimeError("Loop device identity changed during retirement")
            return
        if retiring_binding is None:
            raise RuntimeError("Loop device is still bound; no removal attempted")
        try:
            facts = read_loop_binding(sysfs)
        except OSError as exc:
            # A sysfs attribute can lose its device before the directory goes.
            if exc.errno not in (errno.ENOENT, errno.ENODEV):
                raise
        else:
            if facts != retiring_binding or any(facts[name] != value for name, value in (("offset", "0"), ("sizelimit", "0"), ("autoclear", "1"))):
                raise RuntimeError("Loop binding changed during retirement")
        if clock() >= deadline:
            raise TimeoutError("Autoclear loop binding did not retire")
        sleep(0.05)


def remount_fixture_loop(spec, sysfs, fresh, *, runner=subprocess.run, clock=time.monotonic, sleep=time.sleep):
    """Remount on the fresh loop after the verified mount's autoclear binding retires."""
    identity = _loop_identity(sysfs)
    original = read_loop_binding(sysfs)
    if original != {"backing_file": str(spec.host_image_path or spec.image_path), "offset": "0", "sizelimit": "0", "autoclear": "1"}:
        raise RuntimeError("Original loop binding does not match the verified image")
    runner(["umount", str(spec.mount_path)], check=True, timeout=30)
    _wait_for_loop_retirement(sysfs, identity, original, clock() + 5, clock, sleep)
    fresh.require_unbound()
    runner(["mount", "-o", f"loop={fresh.node},nodev,nosuid,nodiscard", str(spec.image_path), str(spec.mount_path)], check=True, timeout=30)
    fresh.verify_identity()


def remove_owned_loop(control, number, sysfs, *, expected, retiring_binding=None, ioctl=None, clock=time.monotonic, sleep=time.sleep):
    """Wait for the proved autoclear binding, then drain unbound openers."""
    if ioctl is None:
        import fcntl

        ioctl = fcntl.ioctl
    deadline = clock() + 5
    while True:
        _wait_for_loop_retirement(sysfs, expected, retiring_binding, deadline, clock, sleep)
        try:
            result = ioctl(control, 0x4C81, number)
        except OSError as exc:
            if exc.errno != errno.EBUSY or clock() >= deadline:
                raise
            # udev may still have an unbound device open after umount. Reprove
            # identity and absence of a binding before every removal attempt.
            sleep(0.05)
        else:
            if result != 0:
                raise RuntimeError("Owned loop removal returned an unknown result")
            return


def prepare_consumer_container(plan, image, program, containers, containment, *, runner=subprocess.run):
    previously_confirmed = containment["confirmed"]
    containment["confirmed"] = False
    arguments = [
        "docker",
        "create",
        "--pull=never",
        "--name",
        "hartmesh-consumer-" + plan.id,
        "--label",
        ATTACHMENT_LABEL + "=" + plan.id,
        "--label",
        HOST_LABEL + "=" + plan.host_id,
        "--read-only",
        "--user",
        "1000:1000",
        "--cap-drop=ALL",
        "--security-opt",
        "no-new-privileges",
        "--network",
        "none",
        "--memory",
        "128m",
        "--pids-limit",
        "64",
    ]
    writer_runtime = os.environ.get("HARTMESH_NATIVE_WRITER_RUNTIME")
    if writer_runtime:
        index = arguments.index("--pull=never") + 1
        arguments[index:index] = ["--runtime", writer_runtime]
    for view in plan.views:
        arguments += ["--mount", "type=bind,src=" + view.source + ",dst=" + view.destination + ("" if view.writable else ",readonly")]
    result = runner([*arguments, image, "python", "-c", program], check=True, capture_output=True, text=True, timeout=30)
    identity = result.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{64}", identity):
        raise RuntimeError("Native fixture creation did not capture an exact container ID")
    containers.append((identity, plan.id))
    containment["confirmed"] = previously_confirmed
    return identity

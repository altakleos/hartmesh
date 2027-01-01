"""Check a proposed team policy independently of the other pack areas."""

import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from deerflow.access.team_policy import Policy, PolicyError, parse
from deerflow.config.product_identity import _read

_FILE = "teams.json"
_LIMIT = 16 * 1024


@dataclass(frozen=True, slots=True)
class Proposal:
    policy: Policy | None = None
    fault: str = ""
    unexpected: bool = False

    def report(self) -> str:
        status = "absent"
        if self.policy:
            status = f"valid format {self.policy.version}, sha256 {self.policy.digest}"
        elif self.fault:
            status = f"invalid ({self.fault})"
        extra = " (unexpected entries in access/ ignored)" if self.unexpected else ""
        return f"access/teams.json: {status}{extra}"


def _load(root: Path, stack: ExitStack) -> Proposal:
    # Walk from the filesystem root on *every* read. In particular, keep no
    # descriptor to a pack that could have been renamed during a review.
    def directory(name, parent=None):
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, fd)
        return fd

    parent = None
    for part in root.absolute().parts:
        parent = directory(part, parent)
    try:
        area = directory("access", parent)
    except FileNotFoundError:
        return Proposal()
    mode = os.fstat(area).st_mode
    if not mode & 0o444 or not mode & 0o111:
        raise PermissionError
    with os.scandir(area) as files:
        unexpected = any(entry.name != _FILE for entry in files)
    try:
        info = os.stat(_FILE, dir_fd=area, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or not info.st_mode & 0o444:
            raise PermissionError
        raw = _read(area, _FILE, _LIMIT)
    except FileNotFoundError:
        return Proposal(fault="incomplete access directory", unexpected=unexpected)
    except (OSError, ValueError):
        return Proposal(fault="expected a readable regular file without links, at most 16 KiB", unexpected=unexpected)
    try:
        return Proposal(parse(raw.decode("utf-8")), unexpected=unexpected)
    except UnicodeDecodeError:
        return Proposal(fault="expected UTF-8", unexpected=unexpected)
    except PolicyError as exc:
        # The parser names only known actions and fields.
        return Proposal(fault=str(exc), unexpected=unexpected)


def read_proposal(root: Path | None) -> Proposal:
    if root is None:
        return Proposal()
    try:
        if not {os.open, os.stat} <= os.supports_dir_fd or os.stat not in os.supports_follow_symlinks:
            # Preserve omission on hosts without descriptor-relative reads.
            # Reject links and reparse points before checking a child.
            path = root.absolute()
            for parent in (*reversed(path.parents), path):
                info = parent.lstat()
                if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise NotImplementedError
            try:
                (path / "access").lstat()
            except FileNotFoundError:
                return Proposal()
            raise NotImplementedError
        with ExitStack() as stack:
            return _load(root, stack)
    except FileNotFoundError:
        return Proposal(fault="incomplete installation, pack directory missing")
    except (AttributeError, NotImplementedError, TypeError):
        return Proposal(fault="safe directory access unavailable")
    except (OSError, ValueError):
        return Proposal(fault="expected accessible pack and access directories without links")

"""Run with Python 3 on the Compose host while upgrading an installation."""

import fcntl
import os
import re
import secrets
import stat
import sys

SETTING = "HARTMESH_PROVIDER_KEYS_SECRET"


def ensure(path):
    if os.environ.get(SETTING):
        return
    # Never create a second environment or replace a provisioned value.
    fd = os.open(path, os.O_APPEND | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "a+", encoding="utf-8") as stream:
        fcntl.flock(fd, fcntl.LOCK_EX)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError
        stream.seek(0)
        content = stream.read()
        matches = re.findall(rf"^[ \t]*(?:export[ \t]+)?{SETTING}[ \t]*(?:=|:)(.*)$", content, re.M)
        if any(value.strip() not in ("", "''", '""') for value in matches):
            return
        if not info.st_mode & stat.S_IWUSR:
            raise ValueError
        os.fchmod(fd, 0o600)
        stream.write(("" if content.endswith("\n") else "\n") + SETTING + "=" + secrets.token_urlsafe(32) + "\n")
        stream.flush()
        os.fsync(fd)


if __name__ == "__main__":
    try:
        ensure(sys.argv[1])
    except (IndexError, ValueError, OSError):
        sys.exit(f"Supply {SETTING} in the Compose environment. No environment file could be prepared.")

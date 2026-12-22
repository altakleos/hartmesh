"""Prove inside a remote sandbox that nothing has a path."""

from __future__ import annotations

#: POSIX ``sh`` script. ``$1`` is an absolute path and ``$2`` a token that is
#: fresh for each call. It prints ``<token>:missing`` only when absence is proved.
CONFIRM_ABSENT_SCRIPT = """\
# A failed test alone could mean denied access or a dangling symlink.
# Require a successful listing that lacks the first missing component.
path=$1
while test -n "$path" && ! test -e "$path" && ! test -L "$path"; do
    parent=${path%/*}
    test "$parent" != "$path" || exit 1
    parent=${parent:-/}
    if test -d "$parent"; then
        test -x "$parent" || exit 1
        found=$(find "$parent"/. -mindepth 1 -maxdepth 1 -exec sh -c '
            name=$1
            shift
            for entry do
                if test "${entry##*/}" = "$name"; then printf present; fi
            done
        ' probe "${path##*/}" {} +) || exit 1
        test -z "$found" && printf '%s:missing' "$2"
        exit $?
    fi
    test "$path" != / || exit 1
    path=$parent
done
exit 1
"""

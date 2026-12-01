"""The folders of one agent run, applied by the host to what each call sends its workspace.

A workspace is one container, and two runs may use it at once, so no name inside
it can lead each of them to its own folder. The host therefore resolves the
three compatibility names from the run's own execution on every call. The
workspace holds no link for them: a path the host never saw, such as one
written inside a script, fails there instead of reaching a place two runs share.
"""

import re
from collections.abc import Mapping

from deerflow.config.paths import VIRTUAL_PATH_PREFIX
from deerflow.sandbox.path_patterns import PATH_START_BOUNDARY

_NAMES = (("workspace", "workspace_path"), ("uploads", "uploads_path"), ("outputs", "outputs_path"))

# The token the local sandbox translates, for the same reasons: the root must
# start a path, so an artifact URL is left alone, and the tail ends where a
# shell word or a ``:``-joined list entry ends. ``translate_path`` then decides
# by whole segments, so a sibling such as ``outputs-old`` and the read-only
# ``shared`` mount keep their names.
_COMMAND_PATH = re.compile(rf"{PATH_START_BOUNDARY}{re.escape(VIRTUAL_PATH_PREFIX)}(?=/|$|[^\w./-])(/[^\s\"';&|<>():,]*)?")


def run_paths(context: object) -> dict[str, str] | None:
    """The folders the host admitted for this agent run, or ``None`` for any other run.

    They come from the execution the host placed in the run's context. Thread
    state is never consulted: it is saved in the checkpoint and can carry the
    folders of an earlier run.
    """
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution

    execution = context.get(AGENT_EXECUTION_CONTEXT_KEY) if isinstance(context, Mapping) else None
    return dict(execution.thread_paths) if isinstance(execution, AgentExecution) else None


def translate_path(path: str, paths: Mapping[str, str]) -> str:
    """*path* with a leading compatibility name replaced by this run's folder."""
    for name, key in _NAMES:
        base = f"{VIRTUAL_PATH_PREFIX}/{name}"
        if path == base:
            return paths[key]
        if path.startswith(base + "/"):
            return paths[key] + path[len(base) :]
    return path


def translate_command(command: str, paths: Mapping[str, str]) -> str:
    """*command* with every compatibility name in its text replaced likewise."""
    if VIRTUAL_PATH_PREFIX not in command:
        return command
    return _COMMAND_PATH.sub(lambda match: translate_path(match.group(0), paths), command)

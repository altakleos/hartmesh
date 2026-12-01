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

# Only the name itself is replaced, so whatever follows it (a quoted space, an
# escape, a glob, a closing quote) stays as the model wrote it. The root must
# start a path, as in the local sandbox, so an artifact URL is left alone; the
# name must be a whole segment, so a sibling such as ``outputs-old`` and the
# read-only ``shared`` mount keep theirs.
_COMMAND_NAME = re.compile(rf"{PATH_START_BOUNDARY}{re.escape(VIRTUAL_PATH_PREFIX)}/({'|'.join(name for name, _ in _NAMES)})(?![\w.~-])")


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
    """*command* with every compatibility name in its text replaced likewise.

    The text of a command includes what it writes, such as a here-document.
    """
    folders = {name: paths[key] for name, key in _NAMES}
    return _COMMAND_NAME.sub(lambda match: folders[match.group(1)], command)

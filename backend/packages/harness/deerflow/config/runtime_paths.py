"""Runtime path resolution for standalone harness usage."""

import os
from pathlib import Path

from deerflow.utils.host_paths import extended_length_path


def project_root() -> Path:
    """Return the caller project root for runtime-owned files."""
    if env_root := os.getenv("DEER_FLOW_PROJECT_ROOT"):
        root = Path(env_root).resolve()
        if not root.exists():
            raise ValueError(f"DEER_FLOW_PROJECT_ROOT is set to '{env_root}', but the resolved path '{root}' does not exist.")
        if not root.is_dir():
            raise ValueError(f"DEER_FLOW_PROJECT_ROOT is set to '{env_root}', but the resolved path '{root}' is not a directory.")
        return root
    return Path.cwd().resolve()


def runtime_home() -> Path:
    """Return the writable DeerFlow state directory."""
    if env_home := os.getenv("DEER_FLOW_HOME"):
        return Path(env_home).resolve()
    return project_root() / ".deer-flow"


def resolve_path(value: str | os.PathLike[str], *, base: Path | None = None) -> Path:
    """Resolve absolute paths as-is and relative paths against the project root."""
    path = Path(value)
    if not path.is_absolute():
        path = (base or project_root()) / path
    try:
        return path.resolve()
    except OSError as exc:
        if getattr(exc, "winerror", None) != 206:
            raise
        io_path = extended_length_path(path)
        if io_path == path:
            raise
        # Resolve links through the extended namespace, then return a drive or
        # UNC path for callers that pass the result to a sandbox.
        resolved = io_path.resolve()
        if resolved.drive.upper().startswith("\\\\?\\UNC\\"):
            return Path("\\\\" + str(resolved)[8:])
        if resolved.drive.startswith("\\\\?\\") and len(resolved.drive) == 6 and resolved.drive.endswith(":"):
            return Path(str(resolved)[4:])
        if resolved.drive.startswith(("\\\\?\\", "\\\\.\\")):
            raise  # A device-only target has no ordinary mount spelling.
        return resolved


def existing_project_file(names: tuple[str, ...]) -> Path | None:
    """Return the first existing named file under the project root."""
    root = project_root()
    for name in names:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None

"""Source-free diagnostics for configuration files included in support reports."""

from pathlib import Path


def config_error_location(path: Path, exc: Exception) -> str:
    detail = f"{path}: {type(exc).__name__}"
    # PyYAML's mark contains a source buffer. Only its numeric coordinates
    # are suitable for an issue draft; even the parser's problem can quote input.
    mark = getattr(exc, "problem_mark", None)
    if mark is not None:
        detail += f" at line {mark.line + 1}, column {mark.column + 1}"
    return detail


def diagnostic_config_version(config: dict, path: Path) -> int:
    try:
        return int(config.get("config_version", 0))
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f"{path}: config_version must be an integer") from None

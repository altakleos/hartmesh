"""Which parts of the product may use the protocol library, and that its archived wrapper is gone."""

import ast
from pathlib import Path

import yaml

BACKEND = Path(__file__).resolve().parents[1]
SOURCES = [*(BACKEND / "packages").rglob("*.py"), *(BACKEND / "app").rglob("*.py")]


def _imports(path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


def _library_names(path: Path) -> list[str]:
    nodes = [node for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in ("mcp", "mcp_types")]
    return [f"{node.module}.{alias.name}" for node in nodes for alias in node.names]


def test_the_archived_client_package_is_neither_imported_nor_installed():
    assert [str(path) for path in SOURCES if "langchain_mcp_adapters" in _imports(path)] == []
    for name in ("pyproject.toml", "packages/harness/pyproject.toml", "uv.lock"):
        assert "langchain-mcp-adapters" not in (BACKEND / name).read_text(encoding="utf-8")


def test_the_library_is_used_in_these_modules_and_by_its_public_names():
    """The next change of the library then touches these files and no other."""
    used = {path.name: _library_names(path) for path in SOURCES if {"mcp", "mcp_types"} & _imports(path)}
    assert set(used) == {"wire.py", "remote_http.py", "local_session.py", "session_pool.py", "tool_call.py", "tool_answer.py", "traces.py", "business.py"}
    assert [name for names in used.values() for name in names if any(part.startswith("_") for part in name.split("."))] == []


def test_the_newer_http_library_is_used_for_mcp_only():
    used = {path.name for path in SOURCES if "httpx2" in _imports(path)}
    assert used == {"wire.py", "remote_http.py", "service_connections.py", "discovery_errors.py", "call_outcome.py"}


def test_only_these_modules_start_servers_or_open_connections():
    openers = {"stdio_client", "sse_client", "streamablehttp_client", "streamable_http_client"}
    found = {path.name for path in SOURCES if any(isinstance(node, ast.ImportFrom) and openers & {alias.name for alias in node.names} for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))}
    assert found == {"local_session.py", "wire.py"}


def test_a_change_of_the_locked_libraries_alone_runs_the_server_matrix():
    workflow = yaml.load((BACKEND.parent / ".github/workflows/mcp-server-matrix.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    paths = workflow["on"]["pull_request"]["paths"]
    assert {"backend/uv.lock", "backend/pyproject.toml", "backend/packages/harness/pyproject.toml"} <= set(paths)
    assert all(list(BACKEND.parent.glob(path)) for path in paths), "a path of the workflow matches no file"

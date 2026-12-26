"""Which parts of the product may use the protocol library, and that its archived wrapper is gone."""

import ast
from pathlib import Path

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


def test_the_archived_client_package_is_neither_imported_nor_installed():
    assert [str(path) for path in SOURCES if "langchain_mcp_adapters" in _imports(path)] == []
    for name in ("pyproject.toml", "packages/harness/pyproject.toml", "uv.lock"):
        assert "langchain-mcp-adapters" not in (BACKEND / name).read_text(encoding="utf-8")


def test_only_these_modules_start_servers_or_open_connections():
    openers = {"stdio_client", "sse_client", "streamablehttp_client", "streamable_http_client"}
    found = {path.name for path in SOURCES if any(isinstance(node, ast.ImportFrom) and openers & {alias.name for alias in node.names} for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))))}
    assert found == {"local_session.py", "wire.py"}

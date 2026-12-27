"""The product's MCP client against published server libraries, each in an environment of its own.

``python tests/mcp_servers/run.py [part of a name]``, from ``backend``; it
needs ``uv``, ``node`` and ``npm``. Every server lists its tool, runs it, and
fails in it once. No act may arrive twice, whatever the outcome. A server that
does not work today is named in ``NOT_WORKING``; one that starts to work is
reported too, so the list stays true.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path

from deerflow.mcp import wire

HERE = Path(__file__).parent
MODES = ("stateful", "stateful-json", "stateless", "stateless-json", "sse")
# Each library with the day after its release, so that it always runs with the packages of its time.
PYTHON = {
    "mcp==1.8.1": "2025-05-13",
    "mcp==1.9.4": "2025-06-13",
    "mcp==1.12.4": "2025-08-08",
    "mcp==1.16.0": "2025-10-03",
    "mcp==1.20.0": "2025-10-31",
    "mcp==1.25.0": "2025-12-20",
    "mcp==1.30.0": "2026-09-08",
    "mcp==2.0.1": "2026-08-27",
    "mcp==2.4.1": "2026-12-24",
    "fastmcp==3.4.17": "2026-12-23",
    "fastmcp==4.0.11": "2026-10-05",
    "fastmcp==4.2.11": "2026-12-23",
}
TYPESCRIPT = {
    "@modelcontextprotocol/sdk@1.11.4": ("stateful", "stateless", "sse"),
    "@modelcontextprotocol/sdk@1.20.0": ("stateful", "stateless", "sse"),
    "@modelcontextprotocol/sdk@1.32.3": ("stateful", "stateless", "sse"),
    "@modelcontextprotocol/server@2.0.0": ("both-forms", "new-form-only"),
    "@modelcontextprotocol/server@2.6.0": ("both-forms", "new-form-only"),
}
# Both answer the first request with HTTP 500.
NOT_WORKING = {"mcp==1.8.1 stateless", "mcp==1.8.1 stateless-json"}
START_SECONDS = 120  # A first start downloads the library.


def servers(node_folder: Path):
    """The name, the mode and the command of each server; the command is made when it is needed."""
    for package, day in PYTHON.items():
        environment = ["uv", "run", "--no-project", "--isolated", "--python", "3.12", "--exclude-newer", day, "--with", package, "--with", "uvicorn", "python"]
        for mode in MODES:
            command = [*environment, str(HERE / "server.py"), package.split("==")[0], mode]
            yield f"{package} {mode}", mode, lambda command=command: command
    for package, modes in TYPESCRIPT.items():
        for mode in modes:
            yield f"{package} {mode}", mode, lambda package=package, mode=mode: ["node", str(_installed(package, node_folder) / "server.mjs"), package.rpartition("@")[0], mode]


def _installed(package: str, node_folder: Path) -> Path:
    folder = node_folder / package.replace("/", "-")
    if not folder.exists():
        folder.mkdir()
        shutil.copy(HERE / "server.mjs", folder)
        subprocess.run(["npm", "install", "--silent", "--no-audit", "--no-fund", "--ignore-scripts", "--prefix", str(folder), package], check=True)
    return folder


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _wait_for(port: int, process: subprocess.Popen, log) -> None:
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline and process.poll() is None:
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    log.seek(0)
    sys.exit(f"The server did not start:\n{log.read()[-2000:]}")


def _text(answer) -> str:
    return " ".join(block.text for block in answer.content)


async def _use(mode: str, port: int) -> None:
    wire.forms.clear()
    connection = {"transport": "sse", "url": f"http://127.0.0.1:{port}/sse"} if mode == "sse" else {"transport": "http", "url": f"http://127.0.0.1:{port}/mcp"}
    async with asyncio.timeout(30):
        [tool] = await wire.list_remote_tools(connection, server="address")

        async def act(text):
            return await wire.call_remote_tool(connection, tool.name, {"text": text}, server="address", input_schema=tool.input_schema)

        good, bad = await act("one"), await act("fail")
    # Many libraries send a plain value twice, as text and wrapped in ``result``; the model reads it once.
    if good.isError or _text(good) != "done:one" or not bad.isError:
        raise RuntimeError(f"Unexpected answers: {_text(good)!r}, {_text(bad)!r}")


def attempt(mode: str, command: list[str]) -> tuple[str | None, list[str]]:
    """What went wrong, if anything, and each act that arrived."""
    with tempfile.TemporaryDirectory() as folder, open(Path(folder) / "log", "w+", encoding="utf-8") as log:
        port, ran, failure = _free_port(), Path(folder) / "ran", None
        ran.touch()
        process = subprocess.Popen([*command, str(port), str(ran)], stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            _wait_for(port, process, log)
            asyncio.run(_use(mode, port))
        except Exception as exc:
            while isinstance(exc, ExceptionGroup):
                exc = exc.exceptions[0]
            failure = f"{type(exc).__name__}: {exc}"
        finally:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        return failure, ran.read_text(encoding="utf-8").splitlines()


def main() -> int:
    wanted, wrong = " ".join(sys.argv[1:]), 0
    with tempfile.TemporaryDirectory() as node_folder:
        for name, mode, command in servers(Path(node_folder)):
            if wanted not in name:
                continue
            failure, ran = attempt(mode, command())
            twice = len(ran) != len(set(ran))
            good = not twice and (failure is None) == (name not in NOT_WORKING) and (failure is not None or ran == ["one", "fail"])
            wrong += not good
            print(f"{'ok   ' if good else 'WRONG'} {name}: {failure or 'works'}{', AN ACT ARRIVED TWICE' if twice else ''}", flush=True)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())

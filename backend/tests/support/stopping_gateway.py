"""The product's Gateway as a process of its own that a test stops in the middle of a request.

Its model never answers a message with ``slowly`` in it. With a file named in
``HOLD_BEFORE_ADMISSION``, it writes that file and holds every start of a run just
before the run would exist.
"""

import asyncio
import os
import signal
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import httpx
import uvicorn
from _replay_fixture import build_config_yaml, prepare_hermetic_extras
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

ANSWER = "It is noted."


class Slow(BaseChatModel):
    @property
    def _llm_type(self):
        return "slow"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=ANSWER))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if any("slowly" in str(message.content) for message in messages):
            await asyncio.sleep(600)
        return self._generate(messages)


class StoppingGateway:
    def __init__(self, home: Path, port: int, token: str):
        self.home, self.port, self.token = home, port, token
        self.url = f"http://127.0.0.1:{port}"
        self.held = home / "held"
        self.process = None
        home.mkdir()
        model = "  - name: slow\n    display_name: Slow\n    use: support.stopping_gateway:Slow\n    model: slow"
        (home / "config.yaml").write_text(build_config_yaml(model_block=model, home=home), encoding="utf-8")
        self.extensions = prepare_hermetic_extras(home)

    async def start(self, *, hold: bool = False):
        environment = {
            **os.environ,
            "PYTHONPATH": os.pathsep.join(path for path in sys.path if path),
            "DEER_FLOW_HOME": str(self.home),
            "DEER_FLOW_CONFIG_PATH": str(self.home / "config.yaml"),
            "DEER_FLOW_EXTENSIONS_CONFIG_PATH": str(self.extensions),
            "DEER_FLOW_AUTH_DISABLED": "0",
            "DEER_FLOW_INTERNAL_AUTH_TOKEN": self.token,
            "AUTH_JWT_SECRET": "made-up-session-secret",
            "HOLD_BEFORE_ADMISSION": str(self.held) if hold else "",
        }
        with (self.home / "gateway.log").open("ab") as log:
            self.process = await asyncio.create_subprocess_exec(sys.executable, "-m", "support.stopping_gateway", str(self.port), env=environment, stdout=log, stderr=log)
        async with httpx.AsyncClient(trust_env=False) as client:
            for _ in range(900):
                assert self.process.returncode is None, self.log()
                try:
                    if (await client.get(self.url + "/health")).status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.1)
        raise AssertionError("The Gateway did not start.\n" + self.log())

    async def stop(self, *, kill: bool = False):
        process, self.process = self.process, None
        if process is not None and process.returncode is None:
            process.send_signal(signal.SIGKILL if kill else signal.SIGTERM)
            await process.wait()

    def log(self) -> str:
        return (self.home / "gateway.log").read_text(encoding="utf-8", errors="replace")[-4000:]

    def runs(self) -> list[tuple[str, str]]:
        with closing(sqlite3.connect(self.home / "db" / "deerflow.db", timeout=30)) as database:
            return database.execute("SELECT run_id, status FROM runs ORDER BY created_at").fetchall()

    def thread_of(self, run_id: str) -> str:
        with closing(sqlite3.connect(self.home / "db" / "deerflow.db", timeout=30)) as database:
            return database.execute("SELECT thread_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()[0]


def _hold(marker: str):
    from app.gateway.routers import runs, thread_runs

    async def held(*_args, **_options):
        Path(marker).touch()
        await asyncio.sleep(600)

    runs.start_run_reporting_reuse = thread_runs.start_run_reporting_reuse = held


if __name__ == "__main__":
    if marker := os.environ["HOLD_BEFORE_ADMISSION"]:
        _hold(marker)
    uvicorn.run("app.gateway.app:app", port=int(sys.argv[1]), log_config=None, timeout_graceful_shutdown=1)

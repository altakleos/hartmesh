"""The product's Gateway as a process of its own that a test stops in the middle of a request.

Its model never answers a message with ``slowly`` in it, says a few words of an
answer to one with ``Begin``, and keeps one with ``patiently`` waiting until the
file ``may answer`` is there. With a file named in
``HOLD_BEFORE_ADMISSION``, it writes that file and holds every start of a run just
before the run would exist. A stop has as long as it needs to save how its runs
ended; with ``LOSE_ENDS`` it has a second, and nothing it saves gets through.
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
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

ANSWER = "It is noted."
BEGINNING = "The first part"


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
        if "patiently" in str(messages[-1].content):
            await _may_answer()
        return self._generate(messages)

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if any("Begin" in str(message.content) for message in messages):
            yield ChatGenerationChunk(message=AIMessageChunk(content=BEGINNING))
        answer = await self._agenerate(messages)
        yield ChatGenerationChunk(message=AIMessageChunk(content=answer.generations[0].message.content))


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

    async def start(self, *, hold: bool = False, lose_ends: bool = False):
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
            "LOSE_ENDS": "1" if lose_ends else "",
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


def _limit_the_stop(lose_ends: bool):
    from app.gateway import deps
    from deerflow.persistence.run.sql import RunRepository

    deps._RUN_DRAIN_TIMEOUT_SECONDS = 1 if lose_ends else 120

    async def never(*_args, **_options):
        await asyncio.sleep(600)

    if lose_ends:
        RunRepository.finalize_owned = RunRepository.finalize_if_not_cancelled = never


async def _may_answer():
    """Waits for the test's word. A stop that closes the chat apps meanwhile lasts until the answer is saved."""
    from app.gateway import app as gateway

    async def closed_after_the_answers(app, supervisor, close=gateway._shutdown_channel_services):
        await asyncio.wait([record.task for record in app.state.run_manager._runs.values()], timeout=60)
        await close(app, supervisor)

    gateway._shutdown_channel_services = closed_after_the_answers
    home = Path(os.environ["DEER_FLOW_HOME"])
    with (home / "waits").open("a") as waits:
        waits.write("x")
    while not (home / "may answer").exists():
        await asyncio.sleep(0.05)


if __name__ == "__main__":
    if marker := os.environ["HOLD_BEFORE_ADMISSION"]:
        _hold(marker)
    _limit_the_stop(bool(os.environ["LOSE_ENDS"]))
    uvicorn.run("app.gateway.app:app", port=int(sys.argv[1]), log_config=None, timeout_graceful_shutdown=1)

"""The whole Gateway with a synth in it. Stood in for: the prepared disks, the sandbox, and what the synth thinks.

A synth's work is one turn: it reports a result, or asks if ``Desk.asks``. ``Desk.closed`` holds it before that.
"""

import asyncio
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

from _agent_e2e_helpers import FakeToolCallingModel
from _storage_spaces_test_support import FixtureCatalog, operation
from langchain.agents import create_agent
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from support.real_gateway import PASSWORD, started_again


class Desk:
    """Where the synth works. While it is closed, work begins and does not end."""

    def __init__(self):
        self.begun, self.asks, self._open = 0, False, threading.Event()
        self._open.set()

    @contextmanager
    def closed(self):
        self._open.clear()
        try:
            yield
        finally:
            self.open()

    def open(self):
        self._open.set()

    async def work(self):
        self.begun += 1
        while not self._open.is_set():
            await asyncio.sleep(0.02)


def settings(home, **scheduler):
    lines = {"enabled": "true", "poll_interval_seconds": 1, "min_once_delay_seconds": 1, **scheduler}
    return f"""\
agents_api:
  enabled: true
storage_spaces:
  enabled: true
  user_spaces: false
  inventory_path: {home / "inventory.json"}
scheduler:
""" + "".join(f"  {name}: {value}\n" for name, value in lines.items())


def stand_in(monkeypatch, disks):
    from app.gateway import resident_runtime, services
    from app.gateway import storage_spaces as storage
    from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
    from deerflow.agent_instances.runtime import InstanceSandboxProvider
    from deerflow.agent_instances.work_execution_contract import ReportWork
    from deerflow.community.aio_sandbox.aio_sandbox import AioSandbox

    desk = Desk()
    disks.mkdir()
    catalog = FixtureCatalog(disks)
    catalog.data_disk = disks
    for spec, kind in zip(catalog.volumes.values(), ("company", "synth", "synth", "synth"), strict=True):
        spec.kind = kind
    monkeypatch.setattr(storage.PreparedVolumeCatalog, "from_manifest", lambda path: catalog)

    async def room(*_args, **_options):
        return storage.Allowance(3, 3, 3, 0, 3)

    async def attachments(_files):
        return None, SimpleNamespace(provider=SimpleNamespace(host_id="stand-in"))

    monkeypatch.setattr(storage, "_allowance", room)
    monkeypatch.setattr(storage, "qualified_attachments", attachments)
    monkeypatch.setattr(resident_runtime, "install_resident_runtime", lambda *_args, **_kwargs: None)

    @tool
    async def report(runtime: ToolRuntime) -> str:
        """Report the result, or ask a question."""
        await desk.work()
        active = runtime.context[AGENT_EXECUTION_CONTEXT_KEY]

        async def tell(**said):
            now = await active.work.context(active)
            await active.work.report(active, ReportWork(operation_id=operation(), expected_revision=now["work"]["revision"], **said))

        if desk.asks:
            await tell(action="request_input", statement="Which list counts?", purpose="information", reason="There are two", expected_response="One of them")
            return "asked"
        now = await active.work.context(active)
        if now["request"]:
            basis = {name: now["request"][name] for name in ("id", "revision", "request_revision")}
            await tell(action="assess_input", statement="It is the second", request_basis={**basis, "response_ids": [answer["id"] for answer in now["responses"]]})
        await tell(action="outcome", statement="Three invoices are unpaid")
        return "reported"

    async def prepare(bound, *, app_config, run_id):
        with patch("deerflow.community.aio_sandbox.aio_sandbox.AioSandboxClient"):
            sandbox = AioSandbox(id="stand-in", base_url="http://localhost:8080")
        return InstanceSandboxProvider(bound, sandbox, app_config=app_config, skill_revision="stand-in")

    def agent(**_kwargs):
        turns = [AIMessage("", tool_calls=[{"name": "report", "args": {}, "id": "report"}]), AIMessage("It is done.")]
        return create_agent(model=FakeToolCallingModel(responses=turns), tools=[report], context_schema=dict)

    monkeypatch.setattr("deerflow.agent_instances.runtime.prepare_environment", prepare)
    monkeypatch.setattr(services, "resolve_agent_factory", lambda *_args: agent)
    return desk


class Company:
    """One person, their synth, and the Gateway they are signed in to."""

    def __init__(self, browser, desk, config):
        self.browser, self.desk, self._config = browser, desk, config
        self.person = browser.get("/api/v1/auth/me").json()["id"]
        self.synth = self.make_synth("private")

    def make_synth(self, sharing):
        made = self.browser.post("/api/agent-instances", json={"creation_id": operation(), "name": "Invoice chaser", "sharing": sharing, "brief": "Look after the invoices."})
        assert made.status_code == 201, made.text
        return made.json()["id"]

    def share_with_a_colleague(self):
        """Gives what lets this new person use the browser for a while."""
        browser = self.browser
        mine = dict(browser.cookies), browser.headers["X-CSRF-Token"]
        browser.cookies.clear()
        joined = browser.post("/api/v1/auth/register", json={"email": "colleague@example.com", "password": PASSWORD})
        assert joined.status_code == 201, joined.text
        colleague, theirs = joined.json()["id"], (dict(browser.cookies), browser.cookies["csrf_token"])

        def sits_down(session):
            browser.cookies.clear()
            browser.cookies.update(session[0])
            browser.headers["X-CSRF-Token"] = session[1]

        @contextmanager
        def there():
            sits_down(theirs)
            try:
                yield
            finally:
                sits_down(mine)

        sits_down(mine)
        shared = browser.post("/api/agent-instances/sharing", json={"instance_ids": [self.synth], "add": [colleague]})
        assert shared.status_code == 200, shared.text
        return there

    @property
    def scheduler(self):
        return self.browser.app.state.scheduled_task_service

    @contextmanager
    def restarted(self, *changes):
        """The next start of the Gateway, with these pairs of words exchanged in its configuration."""
        from deerflow.config import app_config

        words = self._config.read_text(encoding="utf-8")
        for old, new in changes:
            assert old in words
            words = words.replace(old, new)
        self._config.write_text(words, encoding="utf-8")
        app_config.reset_app_config()
        with started_again(self.browser) as self.browser:
            yield self

    async def poll(self):
        await self.scheduler.run_once(now=datetime.now(UTC))

    def rows(self, table, *where):
        from sqlalchemy import select

        async def read():
            async with self.browser.app.state.scheduled_task_repo._sf() as session:
                return list(await session.scalars(select(table).where(*where)))

        return self.browser.portal.call(read)

    def write(self, table, *where, **values):
        from sqlalchemy import update

        async def change():
            async with self.browser.app.state.scheduled_task_repo._sf() as session, session.begin():
                await session.execute(update(table).where(*where).values(**values))

        self.browser.portal.call(change)

    def until(self, reached, *, seconds=30):
        """Wait for something only the Gateway itself can bring about."""
        end = time.monotonic() + seconds
        while not (found := reached()):
            assert time.monotonic() < end, "it did not happen"
            time.sleep(0.05)
        return found

"""The served Gateway takes what its start loaded out of later garbage collections.

A full collection holds the event loop while it walks every tracked object. Only the app
that a server runs asks for this: a test or a program that builds its own app, or only
imports the library, must not keep its objects forever.
"""

import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.gateway import app as gateway


@pytest.fixture
def calls(monkeypatch):
    """What the start did, in order. A recorder stands in for the collector, so nothing is really frozen."""
    calls: list[str] = []
    fails: list[bool] = []

    @asynccontextmanager
    async def resources(app):
        calls.append("start")
        if fails:
            raise RuntimeError("no start")
        yield

    monkeypatch.setattr(gateway, "_lifespan_resources", resources)
    monkeypatch.setattr(gateway, "gc", SimpleNamespace(collect=lambda: calls.append("collect"), freeze=lambda: calls.append("freeze")), raising=False)
    return SimpleNamespace(seen=calls, fails=fails)


def _app(*, served: bool):
    app = gateway.create_app()
    # A policy already there, so the start reads no configuration file.
    app.state.customer_administration_policy = SimpleNamespace(enabled=False)
    if served:
        app.state.freeze_start_objects = gateway.app.state.freeze_start_objects
    return app


async def _serve(app, calls):
    async with gateway.lifespan(app):
        calls.seen.append("requests")


@pytest.mark.anyio
async def test_the_served_app_sets_its_start_aside_once_before_requests(calls):
    app = _app(served=True)

    await _serve(app, calls)
    assert calls.seen == ["start", "collect", "freeze", "requests"]

    calls.seen.clear()
    await _serve(app, calls)
    assert calls.seen == ["start", "requests"]


@pytest.mark.anyio
async def test_an_app_built_by_a_program_or_a_test_keeps_the_collector_as_it_is(calls):
    await _serve(_app(served=False), calls)

    assert calls.seen == ["start", "requests"]


@pytest.mark.anyio
async def test_a_start_that_fails_sets_nothing_aside(calls):
    calls.fails.append(True)

    with pytest.raises(RuntimeError, match="no start"):
        await _serve(_app(served=True), calls)

    assert calls.seen == ["start"]


def test_importing_the_gateway_sets_nothing_aside():
    backend = Path(__file__).parents[1]
    code = "import gc\nbefore = gc.get_freeze_count()\nfrom app.gateway.app import app\nassert app.state.freeze_start_objects\nassert gc.get_freeze_count() == before\n"

    subprocess.run([sys.executable, "-c", code], cwd=backend, check=True, timeout=120)

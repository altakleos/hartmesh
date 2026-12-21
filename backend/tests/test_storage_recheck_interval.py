"""The storage maintenance interval is configurable, falls back to 60 s, and the Compose rehearsals derive every wait from it."""

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from _compose_recheck import bundle_interval, configured_interval, held_window, repair_wait, settlement_bound

from app.gateway import storage_spaces as ss
from app.gateway.storage_interval import DEFAULT_RECHECK_SECONDS, RECHECK_ENV, recheck_seconds

BACKEND = Path(__file__).resolve().parents[1]
WARNING = "storage: HARTMESH_STORAGE_RECHECK_SECONDS must be a number of at least 5 seconds; using 60"


def test_unset_or_blank_is_the_production_interval_without_a_warning(caplog):
    with caplog.at_level(logging.WARNING):
        assert recheck_seconds(None) == recheck_seconds("") == recheck_seconds("  ") == DEFAULT_RECHECK_SECONDS == 60
    assert not caplog.records


@pytest.mark.parametrize(("raw", "expected"), [("15", 15), (" 15 ", 15), ("5", 5), ("7.5", 7.5), ("120", 120), ("1e1", 10)])
def test_a_number_at_or_above_the_floor_is_used(raw, expected, caplog):
    with caplog.at_level(logging.WARNING):
        assert recheck_seconds(raw) == expected
    assert not caplog.records


@pytest.mark.parametrize("raw", ["4", "4.99", "0", "-15", "nan", "inf", "-inf", "fifteen", "15s", "0x10"])
def test_a_bad_value_falls_back_to_the_production_interval_with_one_warning(raw, caplog):
    with caplog.at_level(logging.WARNING, logger="app.gateway.storage_interval"):
        assert recheck_seconds(raw) == 60
    assert [record.getMessage() for record in caplog.records] == [WARNING]


@pytest.mark.parametrize(("value", "interval", "warned"), [("15", "15", False), ("2", "60", True)])
def test_the_gateway_reads_the_key_when_it_starts(value, interval, warned):
    """The module constant is what the loop, the mount retry and the backoff read; a new process shows the key reaches it."""
    environment = {name: setting for name, setting in os.environ.items() if name != RECHECK_ENV}
    environment[RECHECK_ENV] = value
    result = subprocess.run([sys.executable, "-c", "from app.gateway.storage_spaces import RECHECK_SECONDS; print(RECHECK_SECONDS)"], cwd=BACKEND, env=environment, capture_output=True, text=True, timeout=180, check=False)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip() == interval
    assert (WARNING in result.stderr) is warned


@pytest.mark.asyncio
async def test_the_pending_backoff_stops_at_the_interval(monkeypatch):
    armed = []
    monkeypatch.setattr(asyncio.get_running_loop(), "call_later", lambda delay, callback: armed.append(delay))
    for interval, expected in ((60, [5, 10, 20, 40]), (15, [5, 10]), (5, [])):
        monkeypatch.setattr(ss, "RECHECK_SECONDS", interval)
        app = SimpleNamespace(state=SimpleNamespace(agent_execution=ss.ExecutionStatus(pending_reconcile=["attachment"]), storage_recheck_wake=asyncio.Event()))
        armed.clear()
        for _ in range(8):
            ss._recheck_pending_soon(app)
        assert armed == expected, interval


@pytest.mark.asyncio
async def test_the_loop_waits_one_interval_between_passes(monkeypatch):
    monkeypatch.setattr(ss, "RECHECK_SECONDS", 15)
    stop = asyncio.Event()
    app = SimpleNamespace(state=SimpleNamespace(storage_recheck_stop=stop))
    monkeypatch.setattr(ss, "storage_recheck", AsyncMock())
    waited = []

    async def wait(tasks, *, timeout, return_when):
        waited.append(timeout)
        stop.set()
        return set(), set(tasks)

    monkeypatch.setattr(ss.asyncio, "wait", wait)
    await ss._recheck_loop(app)
    assert waited == [15]


@pytest.mark.asyncio
async def test_a_failed_mount_is_tried_again_after_one_interval(monkeypatch):
    monkeypatch.setattr(ss, "RECHECK_SECONDS", 15)
    monkeypatch.setattr(ss, "run_storage_init", AsyncMock(return_value={"returncode": 2, "timed_out": True, "note": "storage-init mount-all did not finish"}))
    status = ss.ExecutionStatus()
    app = SimpleNamespace(state=SimpleNamespace(agent_execution=status))
    before = time.monotonic()
    assert not await ss._mount_step(app, timeout=5)
    assert status.mount_pending and 15 <= status.mount_retry_at - before <= 20


def write_env(tmp_path, *lines):
    path = tmp_path / ".env"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_a_rehearsal_reads_the_interval_from_the_bundle_env_file(tmp_path, monkeypatch):
    base = ["HARTMESH_SYNTHS=5", "HARTMESH_COMPANY_STORAGE_GIB=1"]
    assert configured_interval(write_env(tmp_path, *base)) == 60
    assert configured_interval(tmp_path / "missing.env") == 60
    assert configured_interval(write_env(tmp_path, *base, f"{RECHECK_ENV}=15")) == 15
    assert configured_interval(write_env(tmp_path, *base, f"{RECHECK_ENV}=30", f"{RECHECK_ENV}='15'")) == 15
    assert configured_interval(write_env(tmp_path, *base, f"{RECHECK_ENV}=2")) == 60
    assert configured_interval(write_env(tmp_path, f"#{RECHECK_ENV}=15", f"X{RECHECK_ENV}=15")) == 60
    monkeypatch.setenv("HARTMESH_BUNDLE_ENV_FILE", str(write_env(tmp_path, f"{RECHECK_ENV}=20")))
    assert configured_interval() == 20
    monkeypatch.delenv("HARTMESH_BUNDLE_ENV_FILE")
    assert configured_interval() == 60


def test_the_waits_keep_their_meaning_at_both_intervals():
    # The production lane keeps every number it had: two intervals and 5 s, two intervals and 30 s, one interval and 40 s.
    assert (held_window(60), settlement_bound(60), repair_wait(60)) == (125, 150, 100)
    assert (held_window(15), settlement_bound(15), repair_wait(15)) == (35, 60, 55)


def test_only_short_rehearsals_exclude_gateway_downtime_from_the_restart_clock():
    from _compose_recheck import restart_eligibility

    assert restart_eligibility(60, cutoff=10, ready=55) == 10
    assert restart_eligibility(15, cutoff=10, ready=55) == 55


def test_a_rehearsal_derives_only_from_the_interval_the_gateway_runs_at(tmp_path, monkeypatch):
    monkeypatch.setenv("HARTMESH_BUNDLE_ENV_FILE", str(write_env(tmp_path, f"{RECHECK_ENV}=15")))
    compose = Mock(state={})
    compose.gateway.return_value = "15"
    assert bundle_interval(compose) == bundle_interval(compose) == 15
    assert compose.gateway.call_count == 1, "the Gateway is asked once for the run"
    compose.gateway.assert_called_once_with("python", "-c", "from app.gateway.storage_spaces import RECHECK_SECONDS; print(RECHECK_SECONDS)")
    # A key that did not reach the Gateway would leave a two-interval wait spanning fewer passes than it claims.
    stale = Mock(state={})
    stale.gateway.return_value = "60"
    with pytest.raises(AssertionError, match="runs its storage maintenance every 60 s"):
        bundle_interval(stale)
    assert "recheck_seconds" not in stale.state


@pytest.mark.parametrize(("store", "interval", "budget"), [("redis", 60, 480), ("memory", 60, 240), ("redis", 15, 390), ("memory", 15, 150)])
def test_the_reader_wait_follows_the_interval_the_gateway_reports(store, interval, budget):
    from _compose_shared_reader import retire_reader

    compose, session = Mock(), Mock()
    compose.gateway.return_value = json.dumps({"store": store, "lease_seconds": 120, "recheck_seconds": interval, "startup_seconds": 120, "idle_seconds": 1800})
    compose.invoke.side_effect = [SimpleNamespace(stdout="reader\n"), SimpleNamespace(stdout="")]
    session.request.return_value.json.return_value = {"success": True}
    waits = []

    def wait_ready(person, *, timeout=90):
        waits.append(timeout)
        return {"execution": "ready"}

    retire_reader(compose, session, "thread", "reader", {}, wait_ready=wait_ready)
    assert waits[0] == budget

"""Run the resident control command against the deployed proxy's SQLite format."""

import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_aio_sandbox_local_backend import _restricted_backend

from deerflow.agent_instances.runtime import InstanceSandboxProvider
from deerflow.community.aio_sandbox import network_proxy as relay
from deerflow.community.aio_sandbox.aio_sandbox_provider import AioSandboxProvider
from deerflow.community.aio_sandbox.local_backend import LocalContainerBackend

ALLOW = "allow_temporary"


@pytest.fixture
def resident(tmp_path, monkeypatch):
    path = tmp_path / "policy.sqlite"
    monkeypatch.setattr(relay, "POLICY_DB", path)
    monkeypatch.setenv("DEERFLOW_POLICY_DB", str(path))
    monkeypatch.setattr(LocalContainerBackend, "_detect_runtime", lambda self: "docker")
    backend = _restricted_backend()
    backend._network_config["temporary_grant_ttl"] = 99
    record = SimpleNamespace(
        phase="prepared",
        network_mode="allowlist",
        policy_digest=backend._network_policy_digest(),
        resources=[SimpleNamespace(role="network-proxy", identity="f" * 64)],
    )
    backend._native_creation = SimpleNamespace(ready=True, assert_current=Mock(), residents=SimpleNamespace(for_attachment=lambda sid: record if sid == "original" else None))

    def run(command, **options):
        assert command[:5] == ["docker", "exec", "f" * 64, "python", "-c"]
        return subprocess.run([sys.executable, *command[4:]], **options)

    backend._run = run
    baseline = object.__new__(AioSandboxProvider)
    baseline._backend = backend
    baseline._pool_runtime_current = lambda: True
    provider = InstanceSandboxProvider(None, SimpleNamespace(id="original"), baseline=baseline)
    return provider, backend, record


def card(host="demo.example"):
    request = relay.record_denial(host, 443, "CONNECT")
    assert relay.pending_events()[0]["request_id"] == request
    return request


def grants():
    with relay._connect_db() as db:
        return db.execute("SELECT * FROM grants").fetchall()


def test_decision_proof_outlives_access_without_renewal(resident):
    provider, _, _ = resident
    decide = provider.resident_network_decision
    first = card()
    with relay._connect_db() as db:
        db.execute("UPDATE events SET created_at = created_at - 31")
    second = card()
    assert second != first
    assert provider.network_policy_request_pending("original", first)
    assert decide("original", first, ALLOW, action="inspect") == "pending"
    assert not grants()
    start = time.time()
    assert provider.decide_network_policy_request("original", first, ALLOW)
    assert not provider.network_policy_request_pending("original", first)
    granted = grants()
    assert start + 99 <= granted[0][2] <= time.time() + 99
    assert decide("original", first, ALLOW, action="retire") == "confirmed"
    assert decide("original", first, "deny", action="inspect") == "conflict"
    assert decide("original", second, "deny", action="apply") == "applied"
    assert decide("original", second, "deny", action="inspect") == "confirmed"
    assert grants() == granted
    assert not relay._is_granted("demo.example", 443, granted[0][2] + 1)
    assert decide("original", first, ALLOW, action="inspect") == "confirmed"
    assert decide("original", first, ALLOW, action="apply") == "confirmed"
    assert not grants()


def test_retire_only_surfaced_exact_request_and_allow_fresh_card(resident):
    provider, _, _ = resident
    decide = provider.resident_network_decision
    first = card()
    other = relay.record_denial("other.example", 443, "CONNECT")
    assert decide("original", other, ALLOW, action="retire") == "missing"
    assert decide("original", "forged", ALLOW, action="apply") == "missing"
    assert relay.pending_events()[0]["request_id"] == other
    assert relay.record_denial("demo.example", 443, "CONNECT") == first
    assert decide("original", first, ALLOW, action="retire") == "retired"
    assert decide("original", first, ALLOW, action="inspect") == "retired"
    assert decide("original", first, "deny", action="retire") == "conflict"
    assert not provider.decide_network_policy_request("original", first, ALLOW)
    assert not grants()
    fresh = card()
    assert fresh != first
    assert decide("original", fresh, ALLOW, action="apply") == "applied"
    assert decide("original", other, ALLOW, action="inspect") == "pending"


@pytest.mark.parametrize("winner", ["apply", "retire"])
def test_decision_and_retirement_contend_after_read(resident, winner, tmp_path):
    provider, backend, _ = resident
    request = card()
    decide = provider.resident_network_decision
    run = backend._run

    # Pause the first process at its write, after it has read the pending row.
    # Observe the second reaching the lock before letting the first proceed.
    def contend(command, **options):
        command[5] = f"""
import sqlite3, time
from pathlib import Path
first = {command[-1] == winner}
reading = Path({str(tmp_path / "read")!r})
waiting = Path({str(tmp_path / "wait")!r})
def wait(marker):
    deadline = time.monotonic() + 3
    while not marker.exists():
        if time.monotonic() > deadline:
            raise TimeoutError()
        time.sleep(0.01)
class Connection(sqlite3.Connection):
    def execute(self, sql, *args):
        if not first and sql.startswith('BEGIN'):
            wait(reading)
            super().execute("PRAGMA busy_timeout=0")
            try:
                super().execute(sql)
            except sqlite3.OperationalError as error:
                assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
            else:
                raise AssertionError("The first process did not own the write lock")
            super().execute("PRAGMA busy_timeout=5000")
            waiting.touch()
        result = super().execute(sql, *args)
        if first and sql.startswith('SELECT'):
            reading.touch()
            wait(waiting)
        return result
connect = sqlite3.connect
sqlite3.connect = lambda *args, **kw: connect(*args, factory=Connection, **kw)
""" + command[5]
        return run(command, **options)

    backend._run = contend
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(decide, "original", request, ALLOW, action=winner)
        second = pool.submit(decide, "original", request, ALLOW, action="apply" if winner == "retire" else "retire")
        assert first.result() == ("applied" if winner == "apply" else "retired")
        assert second.result() == ("confirmed" if winner == "apply" else "retired")
    assert (tmp_path / "wait").exists()
    assert bool(grants()) == (winner == "apply")


def test_no_untrusted_identity_or_policy_fallback(resident):
    provider, backend, record = resident
    backend._run = Mock()
    for sid, decision in (("other", ALLOW), ("original", "allow_sandbox"), ("original", "unknown")):
        with pytest.raises((RuntimeError, ValueError)):
            provider.resident_network_decision(sid, "request", decision, action="apply")
    record.phase = "retiring"
    with pytest.raises(RuntimeError):
        provider.resident_network_decision("original", "request", ALLOW, action="apply")
    record.phase = "prepared"
    backend._native_creation.assert_current.side_effect = RuntimeError("stale")
    with pytest.raises(RuntimeError, match="stale"):
        provider.resident_network_decision("original", "request", ALLOW, action="apply")
    backend._native_creation.assert_current.side_effect = None
    backend._network_config["temporary_grant_ttl"] += 1
    with pytest.raises(RuntimeError):
        provider.resident_network_decision("original", "request", ALLOW, action="apply")
    backend._run.assert_not_called()


def test_incompatible_response_proves_nothing(resident):
    provider, backend, _ = resident
    backend._run = Mock(return_value=subprocess.CompletedProcess([], 0, stdout="applied\n"))
    with pytest.raises(RuntimeError):
        provider.resident_network_decision("original", "request", ALLOW, action="inspect")


def test_absent_database_and_lost_response_are_uncertain(resident):
    provider, backend, _ = resident
    decide = provider.resident_network_decision
    with pytest.raises(RuntimeError):
        decide("original", "missing", ALLOW, action="retire")
    assert not relay.POLICY_DB.exists()
    request = card()
    run = backend._run

    def timeout(command, **options):
        assert run(command, **options).returncode == 0
        raise subprocess.TimeoutExpired(command, 10)

    backend._run = timeout
    with pytest.raises(RuntimeError):
        decide("original", request, ALLOW, action="apply")
    backend._run = run
    assert decide("original", request, ALLOW, action="retire") == "confirmed"
    assert grants()


def test_grant_failure_rolls_back_decision(resident):
    provider, _, _ = resident
    request = card()
    with relay._connect_db() as db:
        db.execute("CREATE TRIGGER full BEFORE INSERT ON grants BEGIN SELECT RAISE(FAIL, 'no room'); END")
    with pytest.raises(RuntimeError):
        provider.resident_network_decision("original", request, ALLOW, action="apply")
    assert provider.network_policy_request_pending("original", request)
    assert not grants()

"""Strict CI records canonical pytest node IDs, including parameterized cases."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import blocking_io_evidence as evidence


def test_real_shards_match_an_independent_unsharded_collection(tmp_path):
    (tmp_path / "test_sample.py").write_text(
        "import pytest\n@pytest.mark.parametrize('value', [1, 2, 3, 4])\ndef test_values(value):\n    if value == 3: pytest.skip('controlled skip')\n",
        encoding="utf-8",
    )
    (tmp_path / ".test_durations").write_text("{}", encoding="utf-8")

    def run(name, *args):
        env = dict(os.environ, PYTHONPATH=str(Path(evidence.__file__).parents[1]), BLOCKING_IO_REPORT=str(tmp_path / name))
        env.pop("PYTEST_ADDOPTS", None)
        subprocess.run([sys.executable, "-m", "pytest", "-p", "scripts.blocking_io_evidence", "-q", *args], cwd=tmp_path, env=env, check=True)

    run("expected.json", "--collect-only")
    for group in (1, 2):
        run(f"shard-{group}.json", "--splits", "2", "--group", str(group), "--splitting-algorithm", "least_duration")
    rows = [[f"test_sample.py::test_values[{n}]", "skipped" if n == 3 else "passed"] for n in range(1, 5)]
    digest = hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
    assert evidence.verify(tmp_path, 2) == {"total": 4, "passed": 3, "skipped": 1, "sha256": digest}
    first = tmp_path / "shard-1.json"
    original = json.loads(first.read_text())
    first.write_text(json.dumps(original + original))
    with pytest.raises(ValueError, match="duplicate"):
        evidence.verify(tmp_path, 2)
    first.write_text(json.dumps(original[1:]))
    with pytest.raises(ValueError, match="missing"):
        evidence.verify(tmp_path, 2)
    first.unlink()
    with pytest.raises(FileNotFoundError):
        evidence.verify(tmp_path, 2)


def test_hosted_timings_distinguish_queue_runtime_and_wall_clock():
    jobs = [
        {"name": f"backend-blocking-io ({index})", "created_at": "2026-01-01T00:00:10Z", "started_at": start, "completed_at": end, "conclusion": "success"}
        for index, start, end in ((1, "2026-01-01T00:00:13Z", "2026-01-01T00:00:43Z"), (2, "2026-01-01T00:00:30Z", "2026-01-01T00:01:00Z"))
    ]
    assert evidence.timing(jobs, 6, 2) == {"shards": 6, "jobs": 2, "max_queue_s": 20, "max_runtime_s": 30, "runner_seconds": 60, "shard_wall_s": 50}
    with pytest.raises(ValueError, match="expected 2 successful jobs running 6 shards"):
        evidence.timing(jobs[:1], 6, 2)
    # Six jobs are no longer a six-shard run: the shards run three per job.
    with pytest.raises(ValueError, match="successful jobs"):
        evidence.timing(jobs, 6, 6)


def test_outcome_digest_ignores_shard_order_but_detects_an_exchanged_skip(tmp_path):
    nodeids = [f"case::{index}" for index in range(28)]
    (tmp_path / "expected.json").write_text(json.dumps(nodeids))

    def layout(shards, skipped):
        for index in range(shards):
            rows = [[case, "skipped" if case == skipped else "passed"] for case in reversed(nodeids[index::shards])]
            (tmp_path / f"shard-{index + 1}.json").write_text(json.dumps(rows))
        return evidence.verify(tmp_path, shards)

    baseline = layout(28, nodeids[0])
    assert layout(6, nodeids[0]) == baseline
    different = layout(6, nodeids[1])
    assert (baseline["passed"], baseline["skipped"]) == (different["passed"], different["skipped"])
    assert different["sha256"] != baseline["sha256"]


def test_comparison_requires_successful_non_overlapping_dispatches_of_the_same_revision(monkeypatch, capsys):
    workflow = {"path": ".github/workflows/backend-blocking-io-tests.yml", "event": "workflow_dispatch", "run_attempt": 1, "conclusion": "success", "head_sha": "a" * 40}
    runs = {
        6: workflow | {"html_url": "six", "created_at": "2026-01-01T02:59:00Z", "updated_at": "2026-01-01T03:01:00Z"},
        28: workflow | {"html_url": "baseline", "created_at": "2026-01-01T01:59:00Z", "updated_at": "2026-01-01T02:01:00Z"},
    }
    summaries = {count: {"total": 100, "passed": 97, "skipped": 3, "sha256": "b" * 64} for count in runs}

    def response(argv):
        if argv[1:3] == ["run", "download"]:
            assert argv[4:7] == ["--name", "strict-io-outcomes-1", "--dir"]
            (Path(argv[7]) / "outcomes.json").write_text(json.dumps(summaries[int(argv[3])]))
            return b""
        path = argv[-1].split("/runs/")[1]
        count = int(path.split("/")[0])
        if "/attempts/" not in path:
            return json.dumps(runs[count]).encode()
        run = runs[count]
        times = {"created_at": run["created_at"], "started_at": run["created_at"], "completed_at": run["updated_at"]}
        jobs = [times | {"name": f"backend-blocking-io ({n})", "conclusion": "success"} for n in range(1, {6: 2, 28: 28}[count] + 1)]
        return json.dumps([{"jobs": jobs}]).encode()

    monkeypatch.setattr(evidence.subprocess, "check_output", response)
    monkeypatch.setattr(sys, "argv", ["evidence", "compare", "6", "28"])
    evidence.main()
    comparison = json.loads(capsys.readouterr().out)
    assert comparison["sha"] == "a" * 40
    assert comparison["outcomes"] == summaries[6]
    assert comparison["runs"]["six"]["shards"] == 6 and comparison["runs"]["baseline"]["shards"] == 28
    assert comparison["runs"]["six"]["jobs"] == 2 and comparison["runs"]["baseline"]["jobs"] == 28
    refusals = [
        ("head_sha", "b" * 40, "revisions differ"),
        ("created_at", "2026-01-01T02:00:00Z", "non-overlapping"),
        ("run_attempt", 2, "first-attempt"),
        ("conclusion", "cancelled", "successful"),
    ]
    for key, value, message in refusals:
        with monkeypatch.context() as patch:
            patch.setitem(runs[6], key, value)
            with pytest.raises(ValueError, match=message):
                evidence.main()
    with monkeypatch.context() as patch:
        patch.setitem(summaries[6], "sha256", "c" * 64)
        with pytest.raises(ValueError, match="outcomes differ"):
            evidence.main()
    with monkeypatch.context() as patch:
        patch.setitem(summaries[6], "total", 99)
        with pytest.raises(ValueError, match="invalid outcome counts"):
            evidence.main()

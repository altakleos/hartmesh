"""Pytest evidence for strict I/O shards and same-revision hosted comparisons."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

# This plugin is loaded explicitly only for the strict I/O CI command.
_outcomes = []


def pytest_runtest_logreport(report):
    if report.when == "call" or (report.when == "setup" and report.skipped):
        _outcomes.append([report.nodeid, report.outcome])


def pytest_sessionfinish(session, exitstatus):
    if exitstatus == 0:
        rows = [item.nodeid for item in session.items] if session.config.option.collectonly else _outcomes
        Path(os.environ["BLOCKING_IO_REPORT"]).write_text(json.dumps(rows), encoding="utf-8")


def verify(directory, shards):
    expected = json.loads((directory / "expected.json").read_text(encoding="utf-8"))
    if not expected or len(set(expected)) != len(expected):
        raise ValueError("empty or duplicate unsharded collection")
    observed = {}
    for group in range(1, shards + 1):
        rows = json.loads((directory / f"shard-{group}.json").read_text(encoding="utf-8"))
        if not rows:
            raise ValueError(f"empty shard {group}")
        for nodeid, outcome in rows:
            if outcome not in {"passed", "skipped"}:
                raise ValueError(f"{nodeid}: {outcome}")
            if nodeid in observed:
                raise ValueError(f"duplicate node ID: {nodeid}")
            observed[nodeid] = outcome
    missing = sorted(set(expected) - observed.keys())
    extra = sorted(observed.keys() - set(expected))
    if missing or extra:
        raise ValueError(f"missing={missing} extra={extra}")
    canonical = json.dumps(sorted(observed.items()), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    skipped = sum(value == "skipped" for value in observed.values())
    return {"total": len(observed), "passed": len(observed) - skipped, "skipped": skipped, "sha256": hashlib.sha256(canonical).hexdigest()}


def timing(jobs, shards, count):
    """Time a run's `count` strict I/O jobs, which together ran `shards` groups."""
    selected = [job for job in jobs if job["name"].startswith("backend-blocking-io (")]
    expected = {f"backend-blocking-io ({n})" for n in range(1, count + 1)}
    names = {job["name"] for job in selected}
    if names != expected or len(selected) != count or any(job["conclusion"] != "success" for job in selected):
        raise ValueError(f"expected {count} successful jobs running {shards} shards")
    created = [datetime.fromisoformat(job["created_at"]) for job in selected]
    started = [datetime.fromisoformat(job["started_at"]) for job in selected]
    completed = [datetime.fromisoformat(job["completed_at"]) for job in selected]
    queue = [(start - birth).total_seconds() for start, birth in zip(started, created, strict=True)]
    runtime = [(end - start).total_seconds() for end, start in zip(completed, started, strict=True)]
    elapsed = max(completed) - min(created)
    return {"shards": shards, "jobs": count, "max_queue_s": max(queue), "max_runtime_s": max(runtime), "runner_seconds": sum(runtime), "shard_wall_s": elapsed.total_seconds()}


def hosted_run(run_id, shards, count):
    path = f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}"
    run = json.loads(subprocess.check_output(["gh", "api", path]))
    if run["path"] != ".github/workflows/backend-blocking-io-tests.yml" or run["event"] != "workflow_dispatch" or run["conclusion"] != "success" or run["run_attempt"] != 1:
        raise ValueError(f"{run_id}: use a successful first-attempt strict I/O workflow dispatch")
    pages = json.loads(subprocess.check_output(["gh", "api", "--paginate", "--slurp", f"{path}/attempts/1/jobs?per_page=100"]))
    return run, timing([job for page in pages for job in page["jobs"]], shards, count)


def hosted_outcomes(run_id, attempt, shards):
    with TemporaryDirectory() as destination:
        subprocess.check_output(["gh", "run", "download", str(run_id), "--name", f"strict-io-outcomes-{attempt}", "--dir", destination])
        report = json.loads((Path(destination) / "outcomes.json").read_text(encoding="utf-8"))
    if not isinstance(report, dict) or report.keys() != {"total", "passed", "skipped", "sha256"}:
        raise ValueError(f"{run_id}: invalid outcome summary")
    if any(type(report[key]) is not int or report[key] < 0 for key in ("total", "passed", "skipped")) or report["total"] < shards or report["passed"] + report["skipped"] != report["total"]:
        raise ValueError(f"{run_id}: invalid outcome counts")
    if not isinstance(report["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", report["sha256"]):
        raise ValueError(f"{run_id}: invalid outcome digest")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    verify_parser = commands.add_parser("verify")
    verify_parser.add_argument("directory", type=Path)
    verify_parser.add_argument("shards", type=int)
    verify_parser.add_argument("--write-summary", type=Path)
    compare = commands.add_parser("compare", help="Compare two sequential manual runs from this repository; requires gh.")
    compare.add_argument("six_run", type=int)
    compare.add_argument("twenty_eight_run", type=int)
    args = parser.parse_args()
    if args.command == "verify":
        outcomes = verify(args.directory, args.shards)
        if args.write_summary:
            args.write_summary.write_text(json.dumps(outcomes) + "\n", encoding="utf-8")
        print(f"{outcomes['total']} distinct tests reported once across {args.shards} shards ({outcomes['passed']} passed, {outcomes['skipped']} skipped).")
        return
    # The six shards run three at once on each of two jobs; the 28 one per job.
    six, six_timing = hosted_run(args.six_run, 6, 2)
    baseline, baseline_timing = hosted_run(args.twenty_eight_run, 28, 28)
    if six["head_sha"] != baseline["head_sha"]:
        raise ValueError("workflow revisions differ")
    if not (six["updated_at"] <= baseline["created_at"] or baseline["updated_at"] <= six["created_at"]):
        raise ValueError("use non-overlapping benchmark runs")
    outcomes = hosted_outcomes(args.six_run, six["run_attempt"], 6)
    if outcomes != hosted_outcomes(args.twenty_eight_run, baseline["run_attempt"], 28):
        raise ValueError("six- and 28-shard outcomes differ")
    print(json.dumps({"sha": six["head_sha"], "outcomes": outcomes, "runs": {six["html_url"]: six_timing, baseline["html_url"]: baseline_timing}}, indent=2))


if __name__ == "__main__":
    main()

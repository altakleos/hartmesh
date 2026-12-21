"""PR checks test copies of upstream's sandbox images; a daily job watches upstream's tags."""

import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
SMOKE = ROOT / ".github/workflows/sandbox-image-smoke.yml"
WATCH = ROOT / ".github/workflows/sandbox-upstream-watch.yml"
SCRIPT = ROOT / "scripts/check_sandbox_upstream.sh"
UPSTREAM = "enterprise-public-cn-beijing.cr.volces.com/vefaas-public/all-in-one-sandbox"
COPIES = "ghcr.io/altakleos/hartmesh-sandbox-base"
PIN = re.compile(r"^\$\{\{ vars\.\w+ \|\| '(" + re.escape(COPIES) + r"@sha256:[0-9a-f]{64})' \}\}$")


def _pins():
    env = yaml.safe_load(SMOKE.read_text(encoding="utf-8"))["jobs"]["sandbox-image-smoke"]["env"]
    pins = {}
    for variable in ("SANDBOX_SMOKE_IMAGE_REF", "FOWNER_SMOKE_IMAGE_REF"):
        match = PIN.fullmatch(env[variable])
        assert match, f"{variable} must default to a copy in {COPIES} pinned by digest: {env[variable]}"
        pins[variable] = match.group(1).split("@", 1)[1]
    return pins


def test_the_smoke_job_downloads_nothing_from_the_beijing_registry():
    pins = _pins()
    assert len(set(pins.values())) == 2
    text = SMOKE.read_text(encoding="utf-8")
    assert "volces.com" not in text and "cn-beijing" not in text


def test_the_watch_runs_daily_outside_pr_checks_and_writes_nothing():
    workflow = yaml.safe_load(WATCH.read_text(encoding="utf-8"))
    # PyYAML reads the key "on" as True.
    assert set(workflow[True]) == {"schedule", "workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    (job,) = workflow["jobs"].values()
    assert "permissions" not in job and job["timeout-minutes"] <= 15
    assert job["steps"][-1]["run"] == "bash scripts/check_sandbox_upstream.sh"
    pr_gate = (ROOT / ".github/workflows/pr-gate.yml").read_text(encoding="utf-8")
    assert "sandbox-upstream-watch" not in pr_gate


# A crane that answers from $ANSWERS ("reference digest" lines) and fails for anything else.
FAKE_CRANE = """#!/usr/bin/env bash
echo "$*" >> "$CALLS"
[ "$1" = digest ] || exit 99
answer=$(awk -v ref="$2" '$1 == ref { print $2 }' "$ANSWERS")
[ -n "$answer" ] || { echo "no such image: $2" >&2; exit 1; }
echo "$answer"
"""


def _watch(tmp_path, answers, workflow=SMOKE):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    crane = bin_dir / "crane"
    crane.write_text(FAKE_CRANE, encoding="utf-8")
    crane.chmod(0o755)
    (tmp_path / "answers").write_text("".join(f"{ref} {digest}\n" for ref, digest in answers.items()), encoding="utf-8")
    calls, summary = tmp_path / "calls", tmp_path / "summary"
    calls.write_text("", encoding="utf-8")
    result = subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "CALLS": str(calls),
            "ANSWERS": str(tmp_path / "answers"),
            "SANDBOX_SMOKE_WORKFLOW": str(workflow),
            "SANDBOX_WATCH_PAUSE": "0",
            "GITHUB_STEP_SUMMARY": str(summary),
        },
        text=True,
        capture_output=True,
        check=False,
    )
    return result, calls.read_text(encoding="utf-8").splitlines(), summary.read_text(encoding="utf-8") if summary.exists() else ""


def _unchanged():
    pins = _pins()
    latest, fowner = pins["SANDBOX_SMOKE_IMAGE_REF"], pins["FOWNER_SMOKE_IMAGE_REF"]
    return {
        f"{UPSTREAM}:latest": latest,
        f"{UPSTREAM}:1.11.0": fowner,
        f"{COPIES}@{latest}": latest,
        f"{COPIES}@{fowner}": fowner,
    }


def test_unchanged_tags_pass_and_read_only_digests(tmp_path):
    result, calls, summary = _watch(tmp_path, _unchanged())
    assert result.returncode == 0, result.stdout + result.stderr
    assert all(call.startswith("digest ") for call in calls) and len(calls) == 4
    assert summary.count("unchanged") == 2


def test_a_moved_tag_fails_with_the_copy_and_the_pin_to_change(tmp_path):
    moved = "sha256:" + "c" * 64
    answers = {**_unchanged(), f"{UPSTREAM}:latest": moved}
    result, _, summary = _watch(tmp_path, answers)
    assert result.returncode == 1
    assert "::error title=Upstream sandbox image moved::" in result.stdout
    assert f"crane copy {UPSTREAM}@{moved} {COPIES}:upstream-latest-cccccccccccc" in result.stdout
    assert f"change SANDBOX_SMOKE_IMAGE_REF in {SMOKE} to {COPIES}@{moved}" in result.stdout
    assert "moved to" in summary and "1.11.0`: unchanged" in summary


def test_a_missing_copy_fails(tmp_path):
    answers = _unchanged()
    del answers[f"{COPIES}@{_pins()['FOWNER_SMOKE_IMAGE_REF']}"]
    result, _, _ = _watch(tmp_path, answers)
    assert result.returncode == 1 and "::error title=Copy missing::" in result.stdout


def test_an_unreachable_upstream_is_asked_three_times_then_only_warns(tmp_path):
    answers = _unchanged()
    del answers[f"{UPSTREAM}:latest"]
    result, calls, summary = _watch(tmp_path, answers)
    assert result.returncode == 0 and "::warning title=Upstream unreachable::" in result.stdout
    assert calls.count(f"digest {UPSTREAM}:latest") == 3
    assert "upstream did not answer" in summary and "1.11.0`: unchanged" in summary


def test_a_pin_it_cannot_read_fails(tmp_path):
    broken = tmp_path / "smoke.yml"
    broken.write_text(SMOKE.read_text(encoding="utf-8").replace(f"'{COPIES}@", "'example.com/other@"), encoding="utf-8")
    result, _, _ = _watch(tmp_path, _unchanged(), workflow=broken)
    assert result.returncode == 1 and result.stdout.count("::error title=Pin not found::") == 2

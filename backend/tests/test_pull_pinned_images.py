"""Pinned images already on the runner are not asked for again, and a failed pull is tried again."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/pull_pinned_images.sh"
HERE = "ghcr.io/example/present@sha256:" + "a" * 64
AWAY = "ghcr.io/example/absent@sha256:" + "b" * 64

# A docker that has the images named in $PRESENT, fails the first $FAILS pulls,
# and stalls on the first pull when $STALL is set.
FAKE_DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$CALLS"
case "$1 $2" in
  "image inspect") grep -qxF "$3" "$PRESENT" ;;
  "pull --quiet")
    count=$(grep -c '^pull ' "$CALLS")
    if [ -n "${STALL:-}" ] && [ "$count" -eq 1 ]; then exec "$REAL_SLEEP" 30; fi
    if [ "$count" -le "$FAILS" ]; then echo "registry said no" >&2; exit 7; fi
    echo "$3" ;;
  *) exit 99 ;;
esac
"""
# A sleep that only records how long it was asked to wait.
FAKE_SLEEP = '#!/usr/bin/env bash\necho "$1" >> "$SLEEPS"\n'


def _run(tmp_path, *images, present=(), fails=0, env=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, text in (("docker", FAKE_DOCKER), ("sleep", FAKE_SLEEP)):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    calls = tmp_path / "calls"
    calls.write_text("", encoding="utf-8")
    known = tmp_path / "present"
    known.write_text("".join(f"{image}\n" for image in present), encoding="utf-8")
    settings = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(calls),
        "PRESENT": str(known),
        "FAILS": str(fails),
        "SLEEPS": str(tmp_path / "sleeps"),
        "REAL_SLEEP": shutil.which("sleep"),
        **(env or {}),
    }
    result = subprocess.run(["bash", str(SCRIPT), *images], env=settings, text=True, capture_output=True, check=False)
    return result, calls.read_text(encoding="utf-8").splitlines()


def _pulls(calls):
    return [call for call in calls if call.startswith("pull ")]


def _sleeps(tmp_path):
    path = tmp_path / "sleeps"
    return path.read_text(encoding="utf-8").split() if path.exists() else []


def test_an_image_already_here_is_not_asked_for(tmp_path):
    result, calls = _run(tmp_path, HERE, present=[HERE])
    assert result.returncode == 0, result.stderr
    assert calls == [f"image inspect {HERE}"]
    assert f"{HERE} is already here" in result.stdout


def test_only_the_missing_image_is_pulled(tmp_path):
    result, calls = _run(tmp_path, HERE, AWAY, present=[HERE])
    assert result.returncode == 0, result.stderr
    assert _pulls(calls) == [f"pull --quiet {AWAY}"]


def test_a_failed_pull_is_tried_again(tmp_path):
    result, calls = _run(tmp_path, AWAY, fails=2)
    assert result.returncode == 0, result.stderr
    assert _pulls(calls) == [f"pull --quiet {AWAY}"] * 3
    assert result.stdout.count("::warning title=Image pull tried again::") == 2


def test_a_pull_that_keeps_failing_fails_the_step_after_three_tries(tmp_path):
    result, calls = _run(tmp_path, AWAY, HERE, fails=5)
    assert result.returncode == 7
    assert "::error title=Image pull failed::" in result.stdout and "3 tries, last exit status 7" in result.stdout
    assert _sleeps(tmp_path) == ["15", "45"]
    # It stops at the image it could not get.
    assert len(_pulls(calls)) == 3 and f"image inspect {HERE}" not in calls


def test_the_pauses_are_15_then_45_seconds_and_the_last_one_repeats(tmp_path):
    result, _ = _run(tmp_path, AWAY, fails=3, env={"PULL_PINNED_ATTEMPTS": "4"})
    assert result.returncode == 0, result.stderr
    assert _sleeps(tmp_path) == ["15", "45", "45"]
    assert re.findall(r"trying again in (\d+)s", result.stdout) == ["15", "45", "45"]


def test_a_pull_that_stalls_is_stopped_and_tried_again(tmp_path):
    result, calls = _run(tmp_path, AWAY, env={"STALL": "1", "PULL_PINNED_TIMEOUT": "1"})
    assert result.returncode == 0, result.stderr
    assert _pulls(calls) == [f"pull --quiet {AWAY}"] * 2
    assert "ended with exit status 124" in result.stdout


@pytest.mark.parametrize("image", ["ghcr.io/example/tagged:latest", "ghcr.io/example/short@sha256:abc", "postgres:17"])
def test_an_image_that_is_not_pinned_by_digest_is_refused_before_any_pull(tmp_path, image):
    result, calls = _run(tmp_path, HERE, image, present=[HERE])
    assert result.returncode == 2
    assert "is not pinned by digest" in result.stderr
    assert calls == []


@pytest.mark.parametrize(
    "env",
    [{"PULL_PINNED_ATTEMPTS": "0"}, {"PULL_PINNED_ATTEMPTS": "x"}, {"PULL_PINNED_TIMEOUT": "0"}, {"PULL_PINNED_PAUSES": "   "}, {"PULL_PINNED_PAUSES": "15 soon"}],
)
def test_bad_settings_are_refused(tmp_path, env):
    result, calls = _run(tmp_path, AWAY, env=env)
    assert result.returncode == 2 and calls == []


def test_no_image_is_a_usage_error(tmp_path):
    result, _ = _run(tmp_path)
    assert result.returncode == 2 and "usage:" in result.stderr


def test_the_compose_lanes_ask_the_registry_only_for_missing_images():
    steps = {step["name"]: step.get("run", "") for step in yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))["jobs"]["bundle-instances"]["steps"] if "name" in step}
    fetch, prefetch = steps["Fetch the pinned images during the build"], steps["Prefetch every pinned bundle image"]
    status = steps["10 Ask the shipped one-shot whether the keys fit, before anything exists"]
    assert "xargs -n 1 -P 3 bash scripts/pull_pinned_images.sh" in fetch
    assert "bash scripts/pull_pinned_images.sh" in prefetch and "docker pull" not in prefetch
    # Compose asks the registry about any image it pulls, even one pinned by digest and already here.
    assert not re.search(r"\$C\s+pull\b", status)
    # The background log is shown as text, so a pull it failed and the step then made leaves no error notice.
    # The runner trims leading spaces before it looks for "::", so only a prefix keeps a line from being a command.
    assert "sed 's/^/fetch: /' \"${RUNNER_TEMP}/fetch-images.log\"" in prefetch and "cat " not in prefetch

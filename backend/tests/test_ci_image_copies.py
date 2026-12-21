"""CI's service containers and named pulls use GHCR copies of Docker Hub images; a daily job keeps them."""

import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / ".github/ci-image-copies.txt"
WORKFLOW = ROOT / ".github/workflows/ci-image-copies.yml"
SCRIPT = ROOT / "scripts/check_ci_image_copies.sh"
COPIES = "ghcr.io/altakleos/hartmesh-ci-images"
PIN = re.compile(re.escape(COPIES) + r"@(sha256:[0-9a-f]{64})")
DOCKER_HUB = ("postgres", "redis", "registry", "python", "nginx", "busybox", "alpine", "node", "ubuntu", "debian", "searxng")


def _listed():
    entries = {}
    for line in LIST.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            image, digest = line.split()
            assert re.fullmatch(r"[a-z0-9._-]+:[A-Za-z0-9._-]+", image) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest), line
            entries[image] = digest
    return entries


def _workflows():
    return {path.name: path.read_text(encoding="utf-8") for path in sorted((ROOT / ".github/workflows").glob("*.y*ml"))}


def test_every_pinned_copy_is_listed_and_every_listed_copy_is_pinned():
    listed = _listed()
    pinned = {digest for text in _workflows().values() for digest in PIN.findall(text)}
    assert pinned == set(listed.values())


def test_no_service_container_comes_from_docker_hub():
    # The runner pulls service containers before the first step; on 2026-12-16 Docker Hub failed every unit shard there.
    images = {digest: image for image, digest in _listed().items()}
    services = 0
    for name, text in _workflows().items():
        for job_name, job in (yaml.safe_load(text).get("jobs") or {}).items():
            assert "container" not in job, f"{name}:{job_name} runs in a container"
            for service_name, service in (job.get("services") or {}).items():
                services += 1
                match = PIN.fullmatch(service["image"])
                assert match, f"{name}:{job_name} runs {service['image']}"
                image = images.get(match.group(1))
                assert image, f"{name}:{job_name}:{service_name} pins a copy not listed in {LIST.name}"
                # A service is named after its image (postgres runs a postgres copy), so swapped pins show.
                assert image.split(":")[0] == service_name, f"{name}:{job_name}: service {service_name!r} runs {image}; name it after its image"
    assert services >= 4


def test_no_workflow_pulls_or_runs_a_docker_hub_image_by_name():
    named = re.compile(r"docker (?:pull|run)\b[^\n]*?\s(?:docker\.io/)?(?:library/)?(" + "|".join(DOCKER_HUB) + r")(?::[\w.-]+)?(?:\s|$)")
    for name, text in _workflows().items():
        assert not named.search(text), f"{name}: {named.search(text).group(0)}"


def test_the_copy_job_runs_daily_outside_pr_checks():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    # PyYAML reads the key "on" as True.
    assert set(workflow[True]) == {"schedule", "workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read", "packages": "write"}
    (job,) = workflow["jobs"].values()
    assert job["steps"][-1]["run"] == "bash scripts/check_ci_image_copies.sh"
    assert "ci-image-copies" not in (ROOT / ".github/workflows/pr-gate.yml").read_text(encoding="utf-8")


# A crane over $ANSWERS ("reference digest" lines). A copy records its destination and the copy's digest
# reference, unless $COPY_FAILS is set. Every call goes to $CALLS.
FAKE_CRANE = """#!/usr/bin/env bash
echo "$*" >> "$CALLS"
case "$1" in
  digest)
    [ "$2" != "${STALLS:-}" ] || exec sleep 30
    answer=$(awk -v ref="$2" '$1 == ref { print $2 }' "$ANSWERS" | tail -1)
    [ -n "$answer" ] || { echo "no such image: $2" >&2; exit 1; }
    echo "$answer" ;;
  copy)
    [ -z "${COPY_FAILS:-}" ] || exit 1
    digest=${2##*@}
    printf '%s %s\\n%s@%s %s\\n' "$3" "$digest" "$COPIES_REPO" "$digest" "$digest" >> "$ANSWERS" ;;
  *) exit 99 ;;
esac
"""
A = "sha256:" + "a" * 64
B = "sha256:" + "b" * 64


def _check(tmp_path, answers, lines=f"# comment\n\nredis:7-alpine {A}\n", **env):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "crane").write_text(FAKE_CRANE, encoding="utf-8")
    (bin_dir / "crane").chmod(0o755)
    (tmp_path / "answers").write_text("".join(f"{ref} {digest}\n" for ref, digest in answers.items()), encoding="utf-8")
    (tmp_path / "list").write_text(lines, encoding="utf-8")
    (tmp_path / "calls").write_text("", encoding="utf-8")
    settings = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CALLS": str(tmp_path / "calls"),
        "ANSWERS": str(tmp_path / "answers"),
        "COPIES_REPO": COPIES,
        "CI_IMAGE_LIST": str(tmp_path / "list"),
        "CI_IMAGE_PAUSE": "0",
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        **env,
    }
    result = subprocess.run(["bash", str(SCRIPT)], cwd=ROOT, env=settings, capture_output=True, text=True, check=False)
    return result, (tmp_path / "calls").read_text(encoding="utf-8").splitlines(), (tmp_path / "summary").read_text(encoding="utf-8")


def test_an_unchanged_tag_with_its_copy_passes_and_copies_nothing(tmp_path):
    result, calls, summary = _check(tmp_path, {f"{COPIES}@{A}": A, "docker.io/library/redis:7-alpine": A})
    assert result.returncode == 0, result.stdout + result.stderr
    assert calls == [f"digest {COPIES}@{A}", "digest docker.io/library/redis:7-alpine"]
    assert "`redis:7-alpine`: unchanged" in summary


def test_a_missing_copy_is_copied_by_digest_and_checked(tmp_path):
    result, calls, _ = _check(tmp_path, {"docker.io/library/redis:7-alpine": A})
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"copy docker.io/library/redis@{A} {COPIES}:redis-7-alpine-{A[7:19]}" in calls
    assert f"digest {COPIES}:redis-7-alpine-{A[7:19]}" in calls
    assert "::notice title=Copy made::" in result.stdout


def test_a_copy_that_cannot_be_made_fails(tmp_path):
    result, _, _ = _check(tmp_path, {"docker.io/library/redis:7-alpine": A}, COPY_FAILS="1")
    assert result.returncode == 1 and "::error title=Copy missing::" in result.stdout


def test_a_moved_tag_is_copied_and_fails_with_the_pins_to_change(tmp_path):
    result, calls, summary = _check(tmp_path, {f"{COPIES}@{A}": A, "docker.io/library/redis:7-alpine": B})
    assert result.returncode == 1
    assert f"copy docker.io/library/redis@{B} {COPIES}:redis-7-alpine-{B[7:19]}" in calls
    assert "::error title=Docker Hub image moved::redis:7-alpine is now " + B in result.stdout
    assert f"{COPIES}@{A}" in result.stdout and f"{COPIES}@{B}" in result.stdout
    assert "change the pins" in summary


def test_a_docker_hub_that_does_not_answer_is_asked_three_times_then_only_warns(tmp_path):
    result, calls, summary = _check(tmp_path, {f"{COPIES}@{A}": A})
    assert result.returncode == 0 and "::warning title=Docker Hub unreachable::" in result.stdout
    # The warning carries the registry's own answer.
    assert "(no such image: docker.io/library/redis:7-alpine)" in result.stdout
    assert calls.count("digest docker.io/library/redis:7-alpine") == 3
    assert "Docker Hub did not answer" in summary


def test_a_stalled_docker_hub_is_given_up_on_and_only_warns(tmp_path):
    hub = "docker.io/library/redis:7-alpine"
    result, calls, _ = _check(tmp_path, {f"{COPIES}@{A}": A}, STALLS=hub, CI_IMAGE_READ_TIMEOUT="1")
    assert result.returncode == 0 and "after 3 tries (timed out after 1s)" in result.stdout
    assert calls.count(f"digest {hub}") == 3


def test_a_last_line_without_a_newline_is_checked(tmp_path):
    result, _, _ = _check(tmp_path, {f"{COPIES}@{A}": A, "docker.io/library/redis:7-alpine": B}, lines=f"redis:7-alpine {A}")
    assert result.returncode == 1 and "::error title=Docker Hub image moved::" in result.stdout


def test_one_image_failing_does_not_stop_the_others(tmp_path):
    lines = f"redis:7-alpine {A}\npostgres:17 {B}\n"
    result, _, summary = _check(tmp_path, {f"{COPIES}@{A}": A, f"{COPIES}@{B}": B, "docker.io/library/redis:7-alpine": B, "docker.io/library/postgres:17": B}, lines=lines)
    assert result.returncode == 1 and "`postgres:17`: unchanged" in summary


def test_a_bad_line_or_an_empty_list_fails(tmp_path):
    (tmp_path / "a").mkdir()
    result, _, _ = _check(tmp_path / "a", {}, lines="redis:7-alpine sha256:short\n")
    assert result.returncode == 1 and "::error title=Bad line::" in result.stdout
    (tmp_path / "b").mkdir()
    result, _, _ = _check(tmp_path / "b", {}, lines="# nothing here\n")
    assert result.returncode == 1 and "::error title=No images::" in result.stdout


def test_the_real_list_is_read_by_the_script(tmp_path):
    answers = {}
    for image, digest in _listed().items():
        answers[f"{COPIES}@{digest}"] = digest
        answers[f"docker.io/library/{image}"] = digest
    result, _, summary = _check(tmp_path, answers, lines=LIST.read_text(encoding="utf-8"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert summary.count(": unchanged") == len(answers) // 2

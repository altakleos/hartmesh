"""Require every applicable PR workflow to succeed on this run of the gate."""

import json
import os
from pathlib import Path

COMPONENTS = {
    "backend": ("backend-unit-tests", "backend-blocking-io-tests"),
    "frontend": ("frontend-unit-tests",),
    "compose": ("compose-instances",),
    "docker": ("docker-acceptance", "storage-init-memory"),
}


def expected_results(scope, manifest):
    expected = {"scope": "success", "lint": "success"}
    for key, jobs in COMPONENTS.items():
        if scope.get(key) not in {"true", "false"}:
            raise ValueError(f"Missing or invalid scope for {key}")
        for job in jobs:
            expected[job] = "success" if scope[key] == "true" else "skipped"
    # A change with no backend path runs the unit tests that can read the
    # repository. Strict I/O has none, so it is not selected.
    repository = scope.get("backend_repository") or "false"
    if repository not in {"true", "false"}:
        raise ValueError("Invalid scope for backend_repository")
    if repository == "true":
        if scope["backend"] != "true":
            raise ValueError("backend_repository requires the backend unit tests")
        expected["backend-blocking-io-tests"] = "skipped"
    selected = json.loads(scope["specialized"])
    if not isinstance(selected, list) or not all(
        isinstance(name, str) for name in selected
    ):
        raise ValueError("Invalid specialized check list")
    if selected != ["*"] and set(selected) - manifest:
        raise ValueError("Unrecognized specialized check")
    for filename in manifest:
        expected[Path(filename).stem] = (
            "success" if selected == ["*"] or filename in selected else "skipped"
        )
    return expected


def check_results(scope, manifest, jobs):
    expected = expected_results(scope, manifest)
    if jobs.keys() != expected.keys():
        raise ValueError(
            f"Jobs missing or unexpected: {sorted(jobs.keys() ^ expected.keys())}"
        )
    for job, result in expected.items():
        actual = jobs[job]["result"]
        if actual != result:
            raise ValueError(f"{job}: expected {result}, received {actual}")


if __name__ == "__main__":
    results = json.loads(os.environ["PR_JOB_RESULTS"])
    manifest = json.loads(
        Path(".github/pr-check-paths.json").read_text(encoding="utf-8")
    )
    check_results(results["scope"]["outputs"], set(manifest), results)

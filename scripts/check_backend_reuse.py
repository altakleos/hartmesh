"""Verify a merge candidate ran every applicable check before reusing its results on main."""

import json
import os
import re
import subprocess
from collections import Counter

# Pin the actual job names, including every matrix entry. A new shard or a
# changed name makes reuse ineligible until the inventory is updated too.
BACKEND = {
    "backend-unit-tests": [
        "default-install-collection",
        *(f"backend-unit-tests ({n})" for n in range(1, 17)),
    ],
    "backend-blocking-io-tests": [
        "backend-blocking-io",
        *(f"backend-blocking-io ({n})" for n in range(1, 7)),
    ],
}
DOCKER = {
    "docker-acceptance": [
        "Managed storage hard limits (Linux Docker)",
        "Production Docker acceptance (postgres-redis)",
        "Production Docker acceptance (sqlite)",
    ],
    "storage-init-memory": ["Storage startup memory (31 real spaces)"],
}
SPECIALIZED = {
    "e2e-tests": [
        "chromium-phone",
        "webkit-desktop",
        "webkit-phone",
        *(f"e2e-tests ({n})" for n in range(1, 5)),
    ],
    "replay-e2e": [
        "Layer 1 — backend golden (no API key)",
        "Layer 2 — full-stack render (no API key)",
    ],
    "backend-benchmark-tests": ["backend-benchmark-tests"],
    "bundled-extension-tests": ["bundled-extension-tests"],
    "extension-package-check": ["check-packages"],
    "jev-plugin-package": ["installed-package"],
    "skill-script-tests": ["skill-script-tests"],
}
RUNS = "actions/workflows/pr-gate.yml/runs"


def selected_jobs(scope):
    lint = ["agent-guidance", "label-declarations"]
    selected = {"scope": ["Classify PR paths"], "lint": lint}
    if scope["backend"]:
        lint.append("lint-backend")
        selected.update(BACKEND)
    if scope["frontend"]:
        lint.append("lint-frontend")
        selected["frontend-unit-tests"] = ["frontend-unit-tests"]
    if scope["docker"]:
        selected.update(DOCKER)
    for workflow, jobs in SPECIALIZED.items():
        if scope["specialized"] == ["*"] or workflow + ".yml" in scope["specialized"]:
            selected[workflow] = jobs
    return selected


def candidate(api, head, number):
    # GitHub can rewrite the temporary commit on merge. Check the newest
    # matching queue branch, then compare the actual Git objects below.
    prefix = f"gh-readonly-queue/main/pr-{number}-"
    groups = api(f"{RUNS}?event=merge_group&per_page=30")["workflow_runs"]
    for group in groups:
        branch = group["head_branch"]
        if branch.startswith(prefix):
            return (
                group,
                "merge_group",
                group["head_sha"],
                f"refs/heads/{branch}",
                "Queue gate",
            )
    runs = api(f"{RUNS}?event=pull_request&head_sha={head}")["workflow_runs"]
    if len(runs) == 1:
        return runs[0], "pull_request", head, f"refs/pull/{number}/merge", "PR gate"
    return None


def verified_run(*, repository, before, after, parents, tree, scope, api):
    """Only a merged PR and a complete first attempt on the same tree qualify."""
    if len(parents) != 2 or parents[0] != before:
        return None
    head = parents[1]
    pulls = api(f"commits/{after}/pulls")
    if len(pulls) != 1:
        return None
    pull = pulls[0]
    if not (
        pull["merged_at"]
        and pull["merge_commit_sha"] == after
        and pull["base"]["ref"] == "main"
        and pull["head"]["sha"] == head
        and pull["head"]["repo"]["full_name"] == repository
    ):
        return None

    match = candidate(api, head, pull["number"])
    if not match:
        return None
    run, event, run_head, ref, gate = match
    if not (
        run["event"] == event
        and run["path"] == ".github/workflows/pr-gate.yml"
        and run["head_sha"] == run_head
        and run["head_repository"]["full_name"] == repository
        and run["status"] == "completed"
        and run["conclusion"] == "success"
        and run["run_attempt"] == 1
        and type(run["id"]) is int
    ):
        return None

    # All selected jobs must use the same temporary revision as the scope.
    selected = selected_jobs(scope)
    paths = {"scope": "pr-check-scope", "lint": "lint-check"}
    sha = None
    for key in selected:
        path = f"{repository}/.github/workflows/{paths.get(key, key)}.yml@"
        calls = [w for w in run["referenced_workflows"] if w["path"].startswith(path)]
        if len(calls) != 1:
            return None
        call = calls[0]
        if sha is None:
            sha = call["sha"]
        if (
            not re.fullmatch("[a-f0-9]{40}", sha)
            or call["sha"] != sha
            or call["path"] != path + sha
            or call["ref"] != ref
            or (event == "merge_group" and sha != run_head)
        ):
            return None
    tested = api(f"git/commits/{sha}")
    if (
        tested["sha"] != sha
        or tested["tree"]["sha"] != tree
        or [p["sha"] for p in tested["parents"]] != parents
    ):
        return None

    page = api(f"actions/runs/{run['id']}/jobs?per_page=100")
    if page["total_count"] != len(page["jobs"]):
        return None
    expected = Counter(
        [
            gate,
            *(f"{key} / {name}" for key, names in selected.items() for name in names),
        ]
    )
    jobs = [
        j
        for j in page["jobs"]
        if j["name"] == gate
        or (j["name"].partition(" / ")[0] in selected and j["conclusion"] != "skipped")
    ]
    if Counter(j["name"] for j in jobs) != expected or any(
        j["conclusion"] != "success" for j in jobs
    ):
        return None
    return run["id"]


def check(repository, before, after):
    def api(endpoint):
        return json.loads(
            subprocess.check_output(
                ["gh", "api", f"repos/{repository}/{endpoint}"], timeout=20
            )
        )

    # Changes to workflow definitions and selection scripts require fresh runs.
    if subprocess.run(
        ["git", "diff", "--quiet", before, after, "--", ".github", "scripts"]
    ).returncode:
        return None
    tree, *parents = subprocess.check_output(
        ["git", "show", "-s", "--format=%T %P", after], text=True
    ).split()
    scope = json.loads(
        subprocess.check_output(
            ["python3", "-I", "scripts/pr_check_scope.py", before, after], timeout=45
        )
    )
    return verified_run(
        repository=repository,
        before=before,
        after=after,
        parents=parents,
        tree=tree,
        scope=scope,
        api=api,
    )


if __name__ == "__main__":
    try:
        run_id = check(
            os.environ["GITHUB_REPOSITORY"],
            os.environ["BEFORE"],
            os.environ["GITHUB_SHA"],
        )
    except (
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"Evidence unavailable ({type(exc).__name__}). Running fresh checks.")
    else:
        if run_id:
            print(f"run={run_id}")
        else:
            print("No matching first-pass gate. Running fresh checks.")

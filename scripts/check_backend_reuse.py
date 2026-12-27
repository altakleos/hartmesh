"""Verify a merge candidate ran every applicable check before reusing its results on main."""

import json
import os
import re
import subprocess
import time
from collections import Counter

# Pin the actual job names, including every matrix entry. A new shard or a
# changed name makes reuse ineligible until the inventory is updated too.
BACKEND = {
    "backend-unit-tests": [
        "default-install-collection",
        *(f"backend-unit-tests ({n})" for n in range(1, 25)),
    ],
    "backend-blocking-io-tests": [
        "backend-blocking-io",
        # Two jobs, each running three of the six strict I/O groups.
        *(f"backend-blocking-io ({n})" for n in range(1, 3)),
    ],
}
# A product UI source change: nine unit shards and no strict I/O suite.
REPOSITORY = {
    "backend-unit-tests": [
        "default-install-collection",
        *(f"backend-unit-tests ({n})" for n in range(1, 10)),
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
        "chromium-phone-1",
        "chromium-phone-2",
        "chromium-phone-3",
        "webkit-desktop-1",
        "webkit-desktop-2",
        "webkit-desktop-3",
        "webkit-phone-1",
        "webkit-phone-2",
        "webkit-phone-3",
        "webkit-phone-4",
        "webkit-phone-5",
        *(f"e2e-tests ({n})" for n in range(1, 5)),
        "e2e-tests (sign-in)",
        "e2e-tests (services-1)",
        "e2e-tests (services-2)",
        "e2e-tests (slack-app-1)",
        "e2e-tests (slack-app-2)",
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
# What decides whether a result can be reused. A merge that changes one of
# these cannot be judged by its own new version of it.
JUDGES = (
    ".github/workflows/main-backend.yml",
    "scripts/check_backend_reuse.py",
    "scripts/pr_check_scope.py",
)


def selected_jobs(scope, reduced=False):
    lint = ["agent-guidance", "label-declarations"]
    selected = {"scope": ["Classify PR paths"], "lint": lint}
    if scope["backend"]:
        lint.append("lint-backend")
        selected.update(REPOSITORY if reduced else BACKEND)
    if scope["frontend"]:
        lint.append("lint-frontend")
        selected["frontend-unit-tests"] = ["frontend-unit-tests"]
    if scope["docker"]:
        selected.update(DOCKER)
    for workflow, jobs in SPECIALIZED.items():
        if scope["specialized"] == ["*"] or workflow + ".yml" in scope["specialized"]:
            selected[workflow] = jobs
    return selected


def selections(scope):
    """Every complete set of jobs for this scope.

    The repository variable chooses between the reduced backend run and every
    backend test for a product UI source change, so a queue run with either
    set tested the merge.
    """
    full = selected_jobs(scope)
    if scope["backend"] and scope.get("repository_only") is True:
        return [selected_jobs(scope, reduced=True), full]
    return [full]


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


def closed(run, api):
    """The run once it has closed, or as last seen after a minute and a half.

    The queue merges when the gate job passes. The run closes after its last
    job, some seconds later, and has no conclusion until then.
    """
    for _ in range(9):
        if run["status"] == "completed":
            break
        time.sleep(10)
        run = api(f"actions/runs/{run['id']}")
    return run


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
    run, *rest = match
    run = closed(run, api)
    match = (run, *rest)
    event, run_head, ref, gate = rest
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
    for selected in selections(scope):
        if complete_run(repository, parents, tree, api, match, selected):
            return run["id"]
    return None


def complete_run(repository, parents, tree, api, match, selected):
    """Every selected job ran once on the merged tree and passed."""
    run, event, run_head, ref, gate = match
    # All selected jobs must use the same temporary revision as the scope.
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

    # The queue ran any other workflow and script change on this same tree.
    if subprocess.run(
        ["git", "diff", "--quiet", before, after, "--", *JUDGES]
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

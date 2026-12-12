"""Prove a main merge already ran the complete backend suite on its exact tree."""

import json
import os
import re
import subprocess
from collections import Counter

PREFIX = "backend-unit-tests / "
EXPECTED = Counter(
    [
        "PR gate",
        PREFIX + "default-install-collection",
        *(PREFIX + f"backend-unit-tests ({n})" for n in range(1, 17)),
    ]
)


def verified_run(*, repository, before, after, parents, tree, api):
    """Return a run ID only when GitHub independently identifies the tested merge."""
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
    ):
        return None

    # A run's head_sha identifies the contributor commit. The called workflow
    # records the actual refs/pull/N/merge SHA used by actions/checkout.
    runs = api(
        f"actions/workflows/pr-gate.yml/runs?event=pull_request&head_sha={head}"
    )["workflow_runs"]
    if len(runs) != 1:
        return None
    run = runs[0]
    if not (
        run["event"] == "pull_request"
        and run["path"] == ".github/workflows/pr-gate.yml"
        and run["head_sha"] == head
        and run["head_repository"]["full_name"] == repository
        and run["status"] == "completed"
        and run["conclusion"] == "success"
        and run["run_attempt"] == 1
        and type(run["id"]) is int
    ):
        return None
    path = f"{repository}/.github/workflows/backend-unit-tests.yml@"
    calls = [w for w in run["referenced_workflows"] if w["path"].startswith(path)]
    if len(calls) != 1:
        return None
    sha = calls[0]["sha"]
    if (
        not re.fullmatch("[a-f0-9]{40}", sha)
        or calls[0]["path"] != path + sha
        or calls[0]["ref"] != f"refs/pull/{pull['number']}/merge"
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
    jobs = [
        j
        for j in page["jobs"]
        if j["name"] == "PR gate" or j["name"].startswith(PREFIX)
    ]
    if Counter(j["name"] for j in jobs) != EXPECTED or any(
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

    # Don't reuse tests when the caller, tested workflow or selection policy changed.
    if subprocess.run(
        ["git", "diff", "--quiet", before, after, "--", ".github", "scripts"]
    ).returncode:
        return None
    tree, *parents = subprocess.check_output(
        ["git", "show", "-s", "--format=%T %P", after], text=True
    ).split()
    return verified_run(
        repository=repository,
        before=before,
        after=after,
        parents=parents,
        tree=tree,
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
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        print(
            f"Evidence unavailable ({type(exc).__name__}). Running the backend suite."
        )
    else:
        if run_id:
            print(f"run={run_id}")
        else:
            print("No matching first-pass gate. Running the backend suite.")

"""Weekly run metadata and local per-shard JUnit summaries."""

import json
import math
import os
import re
import statistics
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import UTC, datetime, timedelta

OMITTED = {
    "integration": {
        "backend-unit-tests",
        "backend-blocking-io-tests",
        "lint / lint-backend",
    },
    "UI": {
        "backend-unit-tests",
        "backend-blocking-io-tests",
        "lint / lint-backend",
        "compose-instances",
        "docker-acceptance",
        "storage-init-memory",
    },
}
AGGREGATES = {
    "PR gate",
    "Queue gate",
    # Watches the queue run and proves nothing itself.
    "Stop at the first failed job",
    "compose-instances / Compose acceptance result",
    "backend-blocking-io-tests / backend-blocking-io",
}


def preview(jobs):
    for job in jobs:
        if job["name"] == "scope / Classify PR paths":
            for step in job["steps"]:
                for lane in OMITTED:
                    if (
                        step["name"] == f"Preview {lane} scope"
                        and step["conclusion"] == "success"
                    ):
                        return lane
    return None


def omitted_failures(jobs):
    omitted = OMITTED.get(preview(jobs), set())
    failures = set()
    for job in jobs:
        if job.get("conclusion") in {"failure", "timed_out"}:
            name = job["name"]
            component = name if name in omitted else name.partition(" / ")[0]
            if component in omitted:
                failures.add(component)
    return sorted(failures)


def minutes(start, end):
    return (
        datetime.fromisoformat(end) - datetime.fromisoformat(start)
    ).total_seconds() / 60


def summarize(runs, api, repository):
    elapsed, waits, risks, recoveries = [], [], [], Counter()
    counts = Counter()
    admissions = []
    for run in runs:
        if run["conclusion"] not in {"success", "failure", "timed_out", "cancelled"}:
            continue
        run_id = int(run["id"])
        page = api(f"actions/runs/{run_id}/attempts/1/jobs?per_page=100")
        jobs = page["jobs"]
        if len(jobs) != page["total_count"]:
            raise ValueError(f"Incomplete job list for run {run_id}")
        if run.get("event") == "pull_request" and any(
            step["name"] == "Queue admission" and step["conclusion"] == "success"
            for j in jobs
            if j["name"] == "scope / Classify PR paths"
            for step in j["steps"]
        ):
            if run["conclusion"] == "success":
                admissions.append(minutes(run["created_at"], run["updated_at"]))
            counts["admissions"] += 1
            continue
        lane = preview(jobs)
        link = f"[{run_id}](https://github.com/{repository}/actions/runs/{run_id}/attempts/1)"
        if lane:
            # A push can cancel the remaining jobs after a real failure.
            # Report the failure, but never count a partial run as validation.
            if run["conclusion"] != "cancelled" and not any(
                j.get("conclusion") == "cancelled" for j in jobs
            ):
                counts[lane] += 1
            else:
                counts["incomplete"] += 1
            if missed := omitted_failures(jobs):
                risks.append(f"| {lane} | {', '.join(missed)} | {link} |")
        if run["conclusion"] == "success":
            elapsed.append(minutes(run["created_at"], run["updated_at"]))
            if run["run_attempt"] > 1:
                for job in jobs:
                    if (
                        job.get("conclusion") in {"failure", "timed_out"}
                        and job["name"] not in AGGREGATES
                    ):
                        # Job names can be set by a PR. Limit them to plain text.
                        name = re.sub(r"[^a-zA-Z0-9 ()/._-]", "", job["name"])[:100]
                        recoveries[name] += 1
            else:
                work = [
                    j
                    for j in jobs
                    if j["name"]
                    not in {"PR gate", "Queue gate", "Stop at the first failed job"}
                    and j["conclusion"] == "success"
                ]
                if work:
                    last = max(work, key=lambda j: j["completed_at"])
                    waits.append(minutes(last["created_at"], last["started_at"]))

    print("## Pull request checks over the past seven days\n")
    print("| Metric | Result |\n| --- | ---: |")
    print(f"| Queue admissions (excluded from gate timings) | {counts['admissions']} |")
    if admissions:
        print(f"| Admission median | {statistics.median(admissions):.1f} min |")
    print(f"| Successful runs | {len(elapsed)} |")
    print(f"| Cancelled runs | {sum(r['conclusion'] == 'cancelled' for r in runs)} |")
    if elapsed:
        print(f"| Successful gate median | {statistics.median(elapsed):.1f} min |")
        print(
            f"| Successful gate p90 | {sorted(elapsed)[math.ceil(len(elapsed) * 0.9) - 1]:.1f} min |"
        )
    if waits:
        print(
            f"| Median queue wait of last dependency on first-pass successes | {statistics.median(waits):.1f} min |"
        )
    print(f"| Incomplete preview runs (excluded) | {counts['incomplete']} |")
    for lane in OMITTED:
        print(f"| {lane} preview runs | {counts[lane]} |")
    print("\n### First-attempt failures the preview would omit\n")
    if risks:
        print("| Preview | Check | Run |\n| --- | --- | --- |")
        print(*risks, sep="\n")
    else:
        print(
            "None observed. Check the preview sample sizes before drawing conclusions."
        )
    print("\n### Recovered on a later attempt of the same run\n")
    print(
        "Investigate these signals for intermittent failures. A successful retry alone does not establish a cause.\n"
    )
    for name, count in recoveries.most_common():
        print(f"- {name} ({count})")


def shard_summary(paths):
    """Aggregate locally without publishing test identities, parameters or tracebacks."""
    count, skipped, failed, seconds = Counter(), Counter(), Counter(), Counter()
    for path in paths:
        for case in ET.parse(path).iter("testcase"):
            area = (
                "Telegram"
                if case.get("classname", "").startswith("tests.test_telegram_")
                else "Other"
            )
            count[area] += 1
            skipped[area] += case.find("skipped") is not None
            failed[area] += (
                case.find("failure") is not None or case.find("error") is not None
            )
            seconds[area] += float(case.get("time", 0))
    print("### Backend test-case time (excludes collection and runner wait)\n")
    print(
        "| Area | Cases | Skips | Failures or errors | Seconds | Share |\n| --- | ---: | ---: | ---: | ---: | ---: |"
    )
    for area in ("Telegram", "Other"):
        share = seconds[area] / seconds.total() if seconds.total() else 0
        print(
            f"| {area} | {count[area]} | {skipped[area]} | {failed[area]} | {seconds[area]:.1f} | {share:.1%} |"
        )


def read_page(repository, endpoint):
    """Retry a transient GitHub read, never a test or a partial report."""
    command = ["gh", "api", f"repos/{repository}/{endpoint}"]
    for attempt in range(3):
        try:
            return json.loads(
                subprocess.check_output(command, timeout=30, stderr=subprocess.PIPE)
            )
        except subprocess.CalledProcessError as exc:
            if attempt == 2 or not re.search(rb"HTTP 50[234]\b", exc.stderr or b""):
                raise
        except subprocess.TimeoutExpired:
            if attempt == 2:
                raise
        time.sleep(2**attempt)


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--junit":
        shard_summary(sys.argv[2:])
        return
    repository = os.environ["GITHUB_REPOSITORY"]

    def api(endpoint):
        return read_page(repository, endpoint)

    now = datetime.now(UTC)
    since = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    until = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    runs = {}
    for event in ("pull_request", "merge_group"):
        inventory = {}
        for page in range(1, 6):
            batch = api(
                f"actions/workflows/pr-gate.yml/runs?event={event}&created={since}..{until}&per_page=100&page={page}"
            )
            inventory.update((r["id"], r) for r in batch["workflow_runs"])
            if len(inventory) >= batch["total_count"]:
                break
        else:
            raise ValueError(
                "Incomplete weekly inventory. Check pagination and the API budget."
            )
        runs.update(inventory)
    summarize(runs.values(), api, repository)


if __name__ == "__main__":
    main()

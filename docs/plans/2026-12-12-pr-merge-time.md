# Reducing HartMesh PR latency

## What to measure

From the introduction of the strict main ruleset on December 3 through PR #758,
89 merged PRs took a median 132 minutes from creation to merge. The final
successful gate took a median 64 minutes. Median time from green to merge was
49 seconds. Draft and editing time contribute to creation-to-merge. These
medians describe different distributions.

Of 77 full final gates that passed without retries, backend unit tests finished
last before aggregation in 74. The median full run used 613 runner-minutes,
including 439 for backend collection and units. In 23 of the latest 30 merges,
the final PR run began while a previous main unit workflow was running.
Queue time and execution time both matter.

Track the median and p90 for merged PRs separately from successful workflow
runs. Aim for a median below 30 minutes and p90 below 90 minutes for merges,
and less than two minutes of median queue time for the last dependency.
Compare the same mix of changes, record cancellations, and track failures
discovered after merge. These are goals. No estimate below is a hosted speedup.

## 1. Eliminate verified repeat work

The strict required PR gate stays in force. On a main push, the
[backend regression workflow](../../.github/workflows/main-backend.yml)
checks GitHub metadata with read-only access. A successful PR head alone
cannot establish equivalence. Require one merged PR and one successful
first-attempt gate from this repository. Resolve the backend workflow's
temporary merge revision, compare both parents in order and the Git tree,
then verify collection, every shard and the gate succeeded. No PR scripts,
logs or artifacts supply this proof.

In a read-only replay of the last 12 merges through #758, eight qualified.
The remainder would run again. Missing evidence, retries, direct or forced
pushes, different trees, changed workflows or scripts, forks, and API errors
all retain the backend run. Scheduled and manual runs always run the suite.
The daily run is independent of push cancellation. Other main checks, including
the single-stack Compose rehearsal, keep their own triggers.

After deployment, inspect the evidence job summaries on main and compare
the linked runs to the merge commits. Use the manual **Main backend regression**
workflow on a suspect revision. To disable reuse, restore the main push trigger
on the unit workflow and remove the main wrapper in the same change.

## 2. Measure scope changes before enforcing them

[PR check scope](../../.github/workflows/pr-check-scope.yml) still selects
required results with the target branch's policy. For one week or longer,
compare proposals against actual first attempts. The preview is local to the
scope job. No required job reads it.

| Candidate | Keep before merge | Proposed savings |
| --- | --- | --- |
| Listed UI components, locale changes and frontend tests | Guidance, labels, frontend checks, Chromium, WebKit, replay and selected specialized checks | Backend lint, units, strict I/O, Compose and Docker |
| Listed chat and interaction components | All of the above plus Compose, Docker acceptance and storage startup | Backend lint, units and strict I/O |
| Mixed, unrecognized, auth, shared contracts, packaging or infrastructure | Existing broad qualification | None |

Five of the 89 historical final diffs matched these additional candidates.
This conservative start leaves most frontend work on the existing path.
Evaluate more paths individually using actual failures. Never classify a
change from a PR title, label, or a truncated file list.

Run **PR check timing and retries** manually or read its Monday Actions summary.
For a local comparison with a full checkout and authenticated GitHub CLI, run

```sh
python3 -I scripts/pr_check_scope.py BASE_SHA HEAD_SHA
python3 -I scripts/pr_check_scope.py BASE_SHA HEAD_SHA --preview
GITHUB_REPOSITORY=altakleos/hartmesh python3 -I scripts/pr_ci_report.py
```

The weekly report reads first-attempt jobs, including cancelled runs. Check
each linked failure that would have been omitted. A successful rerun does
not rule out a real defect. Incomplete samples cannot qualify a scope.
Review representative additions, deletions, renames, mixed diffs and real
successes for each candidate. If a relevant failure would have slipped
through, narrow that rule, add a regression, and repeat the observation.
Promote a qualified scope in a separate policy PR with all checks running.
Revert the promotion on any escaped regression. No date automatically
turns off a check.

## 3. Reduce expensive test setup and review coverage

In [run 48924828848](https://github.com/altakleos/hartmesh/actions/runs/48924828848)
the 16 JUnit files contained 73,588 cases. Modules named
`tests.test_telegram_*` contributed 13,031 cases and 14,350 of 20,831 recorded
seconds (68.9%). These times exclude collection, runner wait and other jobs.
Sum seconds across shards to compare shares. Each shard reports its counts
and time. For an aggregate, use the 16 XML files from the same attempt.

```sh
python3 -I scripts/pr_ci_report.py --junit path/to/results/backend-unit-shard-*.xml
```

A separate sample of 88 failed backend shards across 19 PR runs from
December 7–12 contained one Telegram failure among 166 failure/error lines.
One migration test module accounted for 126 lines. This is a triage sample
with correlated failures, not an estimate of defects prevented.

- The Telegram repository fixture now builds the empty SQLite schema once
  per worker. Each test gets independent on-disk bytes, connections and WAL.
  PostgreSQL still gets a unique schema per case. Compare the same node IDs
  on both dialects and run a cold strict-I/O case after fixture changes.
- Start the coverage review with retained management refusal, start access
  refusal and retained stop refusal. The first exercises 32 combinations
  of action, permission loss, admission and database. Map each assertion to
  its failure mode before replacing repeated full journeys with focused tests.
  Keep both databases for transaction, concurrency and ownership behavior.
  Retain real SDK, worker and recovery journeys at their integration boundaries.
- Keep full coverage for Telegram, shared runtime, permissions, persistence
  and cross-component changes. First evaluate omitting this work on unrelated
  UI diffs using the preview above. Inspect the conflict/pause notice failure
  in [run 48478737825](https://github.com/altakleos/hartmesh/actions/runs/48478737825).
- The first weekly sample found repeat passes after failed storage-agents
  jobs, backend shards and service browser checks. Investigate queued-file
  visibility in #758 and account lifecycle visibility in #757 against the
  original failure artifacts. Keep failures visible and deadlines unchanged.

## 4. Qualify the merge queue separately

For a merge group, classify the combined diff against the event base. Require
that base to be an ancestor of the checked-out group head. On uncertainty
run all checks. Exercise a mixed pair and a failed predecessor before
changing main rules. Keep strict freshness until the queue can enforce it.

GitHub requires checks both to enter the queue and on the integrated candidate.
Enabling it with two expensive passes could increase latency. Before rollout,
separate fast admission feedback from complete integrated qualification and
verify that no direct path can merge with admission alone. Start with one
concurrent group and require every PR to pass. Compare throughput and queue
wait against the preceding week. Restore the strict rule before disabling the
queue on any regression. See [GitHub's merge queue semantics](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue).

Runner provisioning stays with the [estate pilot](../repository-guidance-details.md#estate-ci-pilot).
Reassess capacity after measuring the reduced workload.

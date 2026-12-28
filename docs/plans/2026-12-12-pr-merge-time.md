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

## 1. Select checks from the full diff

[PR check scope](../../.github/workflows/pr-check-scope.yml) uses the
[target branch policy](../../scripts/pr_check_scope.py). Read Git objects,
including deleted paths and both sides of renames. Missing ancestry, empty
diffs, non-regular files and policy changes require every check. Every
qualification verifies the complete set of required results.

| Change | Required qualification |
| --- | --- |
| Listed documentation only | Guidance and labels |
| Listed UI primitives, styles, locales and frontend tests | Guidance, labels, frontend lint, types, build, units, Chromium, WebKit, replay and selected specializations |
| Listed chat and file interactions | UI checks plus Compose, Docker acceptance and storage startup |
| Mixed, unrecognized, auth, shared contracts, packaging or infrastructure | All components plus selected specializations |

Five of 89 merged diffs from December 3 through #758 qualified for the new
UI or interaction rules. Retrospective review covered #701, #727, #747,
#748 and #758. The narrower suites retain the
[frontend lint failure](https://github.com/altakleos/hartmesh/actions/runs/48502557013)
and [Compose failure](https://github.com/altakleos/hartmesh/actions/runs/48942628911/attempts/1).
The [cancelled revision](https://github.com/altakleos/hartmesh/actions/runs/47729159039)
failed guidance, which stays required. Its aggregates also reported cancelled
workers. Exclude that incomplete sample. This small replay supports a narrow
allowlist. It cannot quantify rare escapes.

Only named additional paths are under observation. A preview never changes
required outcomes. Run **PR check timing and retries** manually or inspect
Monday's summary for first-attempt failures a future expansion could omit.
For a local comparison with a full checkout and authenticated GitHub CLI, run

```sh
python3 -I scripts/pr_check_scope.py BASE_SHA HEAD_SHA
python3 -I scripts/pr_check_scope.py BASE_SHA HEAD_SHA --preview
GITHUB_REPOSITORY=altakleos/hartmesh python3 -I scripts/pr_ci_report.py
```

Keep any scope with an unexplained omission under observation. Revert the
specific promotion and add a regression on any escaped defect.

## 2. Reuse the exact integrated result

[Main checks and backend regression](../../.github/workflows/main-backend.yml)
verifies GitHub metadata with read-only access. Require one merged PR and
a successful first attempt from this repository. Compare both parents in
order and the Git tree with the temporary merge revision. Recompute scope,
verify the called revisions and check every applicable job being reused,
including collection, all 24 unit shards and both strict I/O jobs when
backend is selected, or collection and the nine unit shards of the
[reduced backend run](#telegram-test-selection). A queue admission cannot
prove integration. Logs and artifacts cannot supply this proof. A unit job
that passed after it retried a test by itself counts as passed.

A read-only replay qualified eight of twelve merges through #758. Missing
evidence, retries, forced or direct pushes, different trees, forks and API
errors retain fresh checks. So does a merge that changes what judges the
reuse: the main workflow, the reuse check or the scope script. Other workflow
and script changes reuse the queue's result, which ran them on the same tree.
A step that runs only on a push, such as the guidance check of the pushed
range, waits for a merge that runs fresh checks. The backend suite
runs independently every day and on manual dispatch. The single-stack
Compose rehearsal, push-specific skill review, sandbox image freshness,
label sync and release workflows keep their independent triggers. Development
branches retain their existing checks.

Inspect the evidence summary on main and compare the linked run with the
merge. Rerun the whole push workflow for fresh checks. To disable reuse,
remove the evidence job's proof step and its run output together so every
push runs the fallback suites.

## 3. Qualify the integrated candidate

HartMesh enabled the [main merge queue](https://github.com/altakleos/hartmesh/queue/main)
on December 12, 2026, after [#760](https://github.com/altakleos/hartmesh/pull/760)
passed all 63 jobs. The [main ruleset](https://github.com/altakleos/hartmesh/rules/28618882)
requires a PR, the GitHub Actions **Queue gate** and the queue, with no bypass
actors. It uses merge commits, one build and one merge at a time, ALLGREEN
and a 240-minute response timeout. The integrated revision provides freshness.
See [GitHub's merge queue semantics](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/configuring-pull-request-merges/managing-a-merge-queue).

### Submit and follow a change

1. Mark the PR ready and wait for **Queue gate**. For an existing branch
   missing that context, merge the latest main into the branch and push to
   start the current workflow. Before enqueueing, verify that the PR records
   [human confirmation or independent AI panel approval](../../CONTRIBUTING.md#ai-assistance-disclosure)
   for the exact head you will submit.
2. Select **Merge when ready**. Some GitHub CLI builds try to enable
   auto-merge, which is disabled here. To enqueue the exact reviewed commit
   directly, run this from the reviewed branch after admission.

   ```sh
   gh api graphql -f query='
     mutation($id: ID!, $head: GitObjectID!) {
       enqueuePullRequest(input: {pullRequestId: $id, expectedHeadOid: $head}) {
         mergeQueueEntry { position state }
       }
     }' -f id="$(gh pr view --json id --jq .id)" -f head="$(git rev-parse HEAD)"
   ```

3. Follow the queue entry to its **Pull request checks** run. The event is
   `merge_group`. A failed candidate leaves the queue at its first failed
   job: **Stop at the first failed job** cancels the rest of the run, so the
   other jobs show as cancelled and only the one it names needs reading.
   That job holds one runner while the others run, and ends when the gate
   job appears. A job still running ten minutes after one of its steps
   failed, such as one whose runner lost contact, counts as failed too.
   Inspect that run, resolve the failure and renew review for any changed
   head before requeueing.
4. After merge, inspect **Main checks and backend regression** for that commit.
   Its evidence job links the integrated run when verification succeeds.
   An independent **Compose instances** run is expected.

Fast admission requires active branch rules for all three protections from
the same ruleset. Policy changes keep full checks. A merge group always
classifies the combined delta from its own event base and runs the required
suites. Validate the checkout SHA and base ancestry. A failed predecessor
requires a new candidate. Never use an admission as a group result.
Measure admission latency separately in the weekly report.

Admission runs scope, guidance, labels and the backend lint. In the 40 most
recent admission runs before this change the median run took 4.3 minutes. The
frontend lint, types and build job took 2.3 to 4.0 of them in 39 runs, and in
38 runs no other job took more than half a minute. That job now reports as
**Pull request lint** beside admission and stays required on the integrated
revision. A frontend lint failure therefore reaches
the queue instead of stopping at admission, where the first failed job ends
the entry.

### Roll back if qualification fails

Pause new entries, remove queued PRs and disable pending auto-merge.
In one update to the main ruleset,
restore the strict **PR gate** required check bound to GitHub Actions (app
15368) and remove the queue requirement. Keep the PR requirement and empty
bypass list. Verify the active rules with
`gh api repos/altakleos/hartmesh/rules/branches/main` and confirm the empty
bypass list with `gh api repos/altakleos/hartmesh/rulesets/28618882 --jq .bypass_actors`.
Queue admissions carry a different name and cannot satisfy that rule. Refresh
open PRs against the base for a full qualification after rollback.

Runner provisioning stays with the [estate pilot](../repository-guidance-details.md#estate-ci-pilot).
Reassess capacity after measuring the reduced workload.

## Telegram test selection

The base policy can recommend essential Telegram coverage on the **integrated
merge group** when a frontend change still needs backend checks. That choice
leaves strict I/O, browser, Compose and every non-Telegram suite whole. Existing
qualified UI and docs paths still have their own separate selection rules.

For the same changes the base policy can also select the **reduced backend
run**, on the pull request and the merge group alike. A change made only of
product UI source reaches a backend test only when the test reads the checkout
outside `backend/`. The run therefore keeps every non-Telegram unit test and
the four Telegram modules that look there themselves, on nine shards, and leaves
out the other Telegram modules and the strict I/O suite, none of whose tests
reads `frontend-hm`. The Telegram modules were 14,350 of 20,831 recorded
seconds in the run cited below. `backend/tests/test_telegram_ci.py` fails
when a Telegram module that reads the checkout is missing from
`REPOSITORY_READERS`, or when a strict I/O test starts reading `frontend-hm`.

The same changes do not wait for the Compose lanes. In a merge group those
lanes start the bundle with the released UI image that
`deploy/compose/compose.yaml` names by digest; only a manual run builds the
UI from the commit. For a change of product UI source they therefore run the
same backend and the same UI as the entry before it, in nine lanes of about
8 to 11 minutes.
Production Docker acceptance builds both images from the commit and drives
them in a browser, and stays, as do backend lint, the browser suites and
every other selected check. Compose still starts on `main` after each merge,
where a newer merge cancels an unfinished run.
`backend/tests/test_pr_gate.py` fails when a Compose step that runs in the
queue, a test file it runs, or the backend image starts reading
`frontend-hm`.

Set the repository variable `HARTMESH_BACKEND_REPOSITORY` to `v1` to switch
both on, and remove it to give those changes every backend test and the
Compose lanes again. Main accepts either set of backend jobs as proof of
such a merge. To compare on one revision, run **Unit Tests** with
`repository_only=true`.

- **Essential** keeps all modules by default. Examples include account binding
  and erasure, route and grant changes, migrations, competing writers, delivery
  after uncertain commits, SDK recovery and the tracked-token scan. Selected
  database cases run on SQLite and PostgreSQL. New modules run automatically.
- **Comprehensive** runs the whole backend suite for Telegram code, shared
  dependencies, backend changes, policy changes, mixed or uncertain inputs.
  Only regular files under `frontend-hm/src` and `frontend-hm/tests` with
  approved extensions and limited accompanying guidance can qualify for a
  reduction. Sensitive paths, dedicated Telegram files, changed Telegram
  references in product code and shared Telegram integration modules are
  screened by [the base policy](../../scripts/pr_check_scope.py).
- **Extended** cases are the [explicit list](../../.github/telegram-extended.txt)
  of additional journeys included in comprehensive runs. They always run in
  the scheduled main regression, manual full runs and before release-tag
  container publication. An ordinary local `make test` keeps them too.

The module list is a code review decision. Keep unique cross-component and
high-risk assertions required. For a new test in an extended module, move any
new core invariant into an essential module. Justify repeated SDK journeys by
the distinct failure each catches and identify any database-specific behavior
before duplicating a behavioral matrix. A slow test alone is no reason to move it.
No discovery pattern, time threshold or PR label can opt a module out.

### Qualification and rollback

1. With the repository variable `HARTMESH_TELEGRAM_ESSENTIAL` unset, every
   selected backend run includes the extended cases. Review reports from
   first attempts, including failed shards. Do not count incomplete reports
   as clean. A failure in an extended case needs investigation before promotion.
   For example, the [failed #763 run](https://github.com/altakleos/hartmesh/actions/runs/49021661851)
   keeps the PostgreSQL assignment prompt case and the SQLite supervisor
   notice case essential.
2. After a full run, use **Unit Tests** on the same revision with
   `telegram_pilot=true`. This standalone comparison cannot qualify a merge.
   Collect every unit XML file from each run (each of the 24 shards writes
   one per process). Check that the pilot runs
   the full set minus only the reviewed cases, including all remaining SQL
   variants, and investigate any failures or new skips. Both runs give each
   test file to the same one of the 24 shards. A shard collects its own
   modules, then deselects the exact items.
3. For each set of XML files, run
   `python3 -I scripts/telegram_ci.py --junit path/to/backend-unit-shard-*.xml`.
   Budget essential Telegram tests at most half the summed time of the
   reduced backend suite. Use the aggregate, excluding skips, and track the
   last required job separately. A budget miss calls for review, never
   automatic test removal.
4. Set `HARTMESH_TELEGRAM_ESSENTIAL` to `v1` only after qualification.
   The scope job resolves the flag once for the entire matrix. Remove it
   to restore comprehensive coverage for all newly planned backend runs.
   If a missed failure turns up, restore full coverage, reproduce the case,
   promote the affected module and requalify. A malformed list blocks
   selection instead of silently changing the shard inventory.

## Browser job parts

Between the queue runs of #1027 (2026-12-23) and #1121 (2026-12-27) the browser
tests grew from 5,363 to 6,669 and their summed durations from 323 to 431
minutes. New tests account for about 96 of the 108 extra minutes. The phone and
WebKit projects therefore run in three, five and three parts, up from two, four
and two. Before adding parts again, read per-test durations from the
`playwright-report-*` artifacts and check whether a suite grew or one part is slow.

Playwright cuts parts by test count. The WebKit phone parts therefore carry
`weights`, the number of tests each takes, passed as `PWTEST_SHARD_WEIGHTS`.
`scripts/browser_shard_weights.py` works them out from recent reports; rerun it
when one part drifts well past the others. A Playwright release that dropped the
variable would go back to equal counts and still run every test.

## Short jobs start later

A full queue run wants about 68 jobs at once and the organisation runs 60. All
of them ask in the same second, so GitHub picks which wait, and a long job that
waits ends the run that much later. The browser matrix `e2e-tests` therefore
runs six jobs at once, and the frontend unit tests, the replay tests and the
title search measurement start after `lint`. Replaying the job times of eight
full queue runs from 2026-12-26 and 27, each alone on the runners, this saved a
median of 0.6 minutes and at most 1.3. It does not make a run alone on the
runners shorter than its longest job.

## SQLite cases run after the merge

Deployments use PostgreSQL. About a third of the backend unit test time was the
SQLite run of tests that also run on PostgreSQL. Pull request and queue runs now
leave those out (`HARTMESH_SQLITE_TWINS=skip`,
`backend/tests/support/database_twins.py`), and `sqlite-tests.yml` runs them on
`main` in eight jobs. One such run works and one waits, so merges close together
share one. A release, the nightly run and a `main` push that cannot reuse the
queue's result run both databases.

A test stays in the queue on SQLite when it has no PostgreSQL case, or is listed
in `backend/tests/sqlite_stays.txt` because its PostgreSQL case skips. A queue
run fails when a PostgreSQL case skips whose SQLite case it left out.

The cost: a fault that only SQLite shows now reaches `main` before it is found.
A red run of "SQLite tests after merge" is that signal; fix or revert before the
next release.

## Test cost and reliability

In [run 48924828848](https://github.com/altakleos/hartmesh/actions/runs/48924828848)
the 16 JUnit files contained 73,588 cases. Modules named
`tests.test_telegram_*` contributed 13,031 cases and 14,350 of 20,831 recorded
seconds (68.9%). These times exclude collection, runner wait and other jobs.
Sum seconds across shards to compare shares. Each shard reports its counts
and time. For an aggregate, use every shard's XML files from the same attempt.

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
- The [Telegram refusal tests](../../backend/docs/tests-guidance-details.md#telegram-repository-tests)
  now exercise 34 recorded SDK journeys per dialect, down from 46. Management
  uses eight pairwise cases, Start retains 17 distinct gestures and delivery
  conditions, and Stop uses nine cases across commands and callbacks.
  Count the focused decision tests in timing comparisons. Exclude skipped
  cases when reporting database coverage. The ordinary jobs run both
  dialects and hosted strict I/O runs these journeys on SQLite.
- Keep full coverage for Telegram, shared runtime, permissions, persistence
  and cross-component changes. Measure savings on unrelated UI diffs.
  Inspect the conflict/pause notice failure
  in [run 48478737825](https://github.com/altakleos/hartmesh/actions/runs/48478737825).
- The first weekly sample found repeat passes after failed storage-agents
  jobs, backend shards and service browser checks. Investigate queued-file
  visibility in #758 and account lifecycle visibility in #757 against the
  original failure artifacts. Keep failures visible and deadlines unchanged.

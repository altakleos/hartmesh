# Releasing HartMesh

Use the HartMesh procedure below for this repository. The
[pinned upstream release guide](https://github.com/bytedance/deer-flow/blob/67db3d883c38264e2a188d9aaad44f7a7b55015d/RELEASING.md)
describes DeerFlow's separate publishing workflows.

## HartMesh distribution releases

HartMesh is a distribution of DeerFlow. A release ships the single-VM profile
under `deploy/compose/` and five
container images, including the separately deployed provisioner. The Helm
chart in this tree is upstream's, unchanged and not qualified against this
build; a release tag here does not publish it.

The tag workflow requires a complete backend test run before it adopts the
candidate images. It includes the extended Telegram matrix even when
unrelated UI changes qualify for essential coverage in the merge queue.
Manual candidate builds keep their existing preflight.

### Version

A HartMesh release is `X.Y.Z+hartmesh.N`: `X.Y.Z` is the upstream version the
build is based on and `N` increases with every release. These five sources must
agree:

| Source | Version field |
| --- | --- |
| `backend/pyproject.toml` | Root project `version` |
| `backend/packages/harness/pyproject.toml` | `deerflow-harness` `version` |
| `backend/uv.lock` | Root `deer-flow` package version (uv's normalized spelling) |
| `frontend-hm/package.json` | `version` |
| `deploy/helm/deer-flow/Chart.yaml` | Both `version` and `appVersion` |

The pinned upstream `frontend/package.json` is excluded from HartMesh version
bumps. `bash scripts/bump_version.sh <version>` updates the product sources and
refreshes the lockfile; `bash scripts/verify_versions.sh <version>` checks all
five. The publishing workflows stop when a source disagrees.

For `2.1.0+hartmesh.1` the spellings are: git tag `v2.1.0+hartmesh.1`,
container image tag `v2.1.0-hartmesh.1`, and `sha-<first seven characters of
the commit>` for lookup by commit. `scripts/release_tag_spellings.sh` is the
one implementation; workflows call it. The images are
`ghcr.io/<owner>/<repo>-backend`, `-frontend`, `-provisioner`, `-sandbox` and
`-sandbox-network-proxy`. `ghcr.io/<owner>/<repo>-sandbox-base` is a
cache of the sandbox's upstream base image, not something to deploy.

### Procedure

The compose profile must reference its images by digest in the tagged tree,
so a release builds its images before the tag exists.

Every release's `CHANGELOG.md` entry must include a `### Schema changes`
section comparing its database schema with the previous HartMesh release.
Describe added, changed or removed tables and columns, migration revisions,
and the upgrade behavior or required operator action. If the database schema
is unchanged, state explicitly: "No database schema changes since v<previous
release>." Changes to a manifest or configuration format should be described
separately from the database schema.

Before committing the release version, rename `## [Unreleased]` to the chosen
version, keep its schema section, and start a new Unreleased section. Preview
the notes with `python3 scripts/release_notes.py <version>`. The manifest
workflow requires a nonempty schema section and publishes that release's
changelog entry as the GitHub Release notes; rerunning it updates those notes
from the same tagged source.

For changes to the service-pack mechanism, rehearse the upgrade with the
candidate's example pack and with no pack. Operators use `cn pack` to check
a pack and `python -m app.connections.pack_report` to compare its entries.

1. **Choose the version** and write it to every source:
   ```bash
   bash scripts/bump_version.sh 2.1.0+hartmesh.1
   bash scripts/verify_versions.sh 2.1.0+hartmesh.1
   ```
2. **Commit and push** that change (a branch is fine; the candidate build
   reads the ref it is dispatched on).
3. **Build the candidate images** from that commit:
   ```bash
   gh workflow run container.yaml --repo altakleos/hartmesh --ref <that branch> -f version=2.1.0+hartmesh.1
   ```
   A dispatch builds all five images under the release's tag spelling and
   never reuses a pinned digest, whatever `deploy/compose/images.txt` carries.
   It refuses a version whose Git tag or GitHub Release already exists;
   lookup failures also stop publication. Use the canonical `X.Y.Z+hartmesh.N`
   spelling without a leading `v`. Publication is serialized per version.
   Wait for every job to succeed.
4. **Pin the compose profile** to the digests that build published, and
   commit the pins:
   ```bash
   scripts/pin_compose_images.py --release 2.1.0+hartmesh.1
   scripts/pin_compose_images.py --check
   git add deploy/compose
   git commit -m "release: pin compose profile for v2.1.0+hartmesh.1"
   ```
   `--release` first points the four profile lines for this repository's
   images at this release's candidate tags and then resolves every tag to a
   digest, in `deploy/compose/images.txt`, `compose.yaml` and `config.yaml`
   together. Without it the script refuses while any of those lines is a tag:
   between releases the tree carries the previous release's pins, and pinning
   them again would ship the previous release under the new name.
5. **Test the exact candidate application images**, after pushing the pin
   commit to that branch:
   ```bash
   gh workflow run docker-acceptance.yml --repo altakleos/hartmesh --ref <that branch> \
     -f backend_image=ghcr.io/altakleos/hartmesh-backend@sha256:<backend-digest> \
     -f frontend_image=ghcr.io/altakleos/hartmesh-frontend@sha256:<frontend-digest>
   ```
   Wait for the whole run to complete successfully, including both SQLite and
   PostgreSQL/Redis. With `crane` and authenticated `gh` available, provide
   `GH_TOKEN` with repository Actions, packages and attestations read access,
   then record that run:
   ```bash
   python3 scripts/release_artifacts.py record-acceptance \
     --repository altakleos/hartmesh --version 2.1.0+hartmesh.1 --run-id <run-id>
   git add deploy/compose/acceptance.json
   git commit -m "release: record candidate image acceptance"
   git push origin <that branch>
   ```
   Record creation verifies all five candidates and committed Compose pins,
   then authenticates the completed run and both attempt-specific result
   artifacts through GitHub. Each result must show the exact backend/frontend
   digests, matching inspected/running image IDs, the same workflow/harness
   inputs, and the fixture declarations and identities. The record (schema 1)
   binds the version, run, attempt and both archive SHA-256 values. An arbitrary
   local `result.json` or an uncommitted record cannot admit a release.

   If either store fails, fix the cause and rerun **all jobs**, or dispatch a
   new complete run. A partial-job rerun cannot combine evidence from different
   attempts. Regenerate and commit the record before tagging. Changes to the
   workflow, runner, browser test directory, fixtures or test dependency controls
   require fresh acceptance; changes to image build inputs also require fresh
   candidates and pins.
   Tenant-VM qualification belongs to the separate infra/consumer workflow;
   it is not a prerequisite for cutting a HartMesh release and is never performed
   by the release session. Automated image acceptance above remains mandatory.
   If a consumer separately supplies tenant-class results for the pinned bundle,
   preserve the
   native and complete 27-case bundle JUnit reports, the measured guest facts,
   the eight manually verified steps and six timings, and the bundle's image
   list. An optional `tenant_class` receipt can be recorded with:
   ```bash
   python3 scripts/tenant_class_receipt.py \
     --record deploy/compose/acceptance.json --version 2.1.0+hartmesh.1 \
     --native-junit <native.xml> --acceptance-junit <acceptance.xml> \
     --steps <steps.json> --guest <guest.json> --images deploy/compose/images.txt
   git add deploy/compose/acceptance.json
   git commit -m "release: record tenant-class qualification"
   ```
   The receipt tool derives runtime and mount-propagation evidence from the
   two required acceptance cases, refuses skipped or incomplete reports and
   preserves the five authenticated image-acceptance fields. Its ten checks
   comprise eight manually verified steps and those two derived results. Required
   CI also runs all 27 bundle cases, but its scripted model and runc alias cannot
   attest the tenant VM class or gVisor. Release admission permits the receipt to
   be absent and strictly validates it when supplied; never generate a human
   qualification claim from CI results.
   Refreshing image admission replaces its five fields and removes an older
   tenant receipt. A consumer must qualify the new pinned bundle separately
   before a replacement tenant receipt can be attached.

6. **Tag and push** the commit containing the verified record:
   ```bash
   git tag v2.1.0+hartmesh.1
   git push origin v2.1.0+hartmesh.1
   ```
   Before any image is re-tagged, the container workflow verifies all five
   candidates, including the provisioner. Each immutable digest must carry
   verified build provenance for this repository's container workflow and a
   source revision whose tracked build inputs match the tagged source. The
   candidate's recorded input fingerprint must match too. The four Compose
   pins must resolve to those candidate digests. The same preflight re-verifies
   the committed acceptance record, authenticated run, artifact hashes and
   exact-image results before publishing aliases for the release commit. Missing, failed,
   expired or mismatched evidence stops publication; there is no rebuild fallback.

   Candidates built before these guards lack the required input evidence and
   cannot be adopted. Build new candidates under an unused version. Once a
   version has a Git tag or GitHub Release, source corrections require a new
   version rather than rebuilding or moving the existing release tag. An
   unchanged tag's publication can be retried after a transient failure while
   its acceptance artifacts remain available. Candidate result artifacts request
   90-day retention, subject to repository retention policy and earlier deletion.
   A tag is immutable: if its artifacts expire or its recorded run is superseded
   by another attempt, an incomplete release needs a new version and verified
   record. Refresh the record before tagging; never move a tag to refresh it.

   Root release notes and Compose pins may change after the candidate build.
   Changes to image source trees, shipped skills, Dockerfiles, or build controls
   require another candidate build before tagging. Build-input checks include
   documentation inside those source trees conservatively. Adoption preserves
   the candidate bytes and their original build revision, and adds the final
   commit's `sha-` lookup tag.
7. **Record the release**, once the five image jobs have succeeded:
   ```bash
   gh workflow run release-manifest.yaml --repo altakleos/hartmesh -f version=2.1.0+hartmesh.1
   ```
   It checks out the tag, resolves each image, checks every line of
   `deploy/compose/images.txt` against what was published, repeats the candidate
   provenance, source and acceptance checks, and requires both release and
   final-commit image tags to resolve to those verified digests. It attaches
   `release-manifest.json` and the separate `release-acceptance.json` record
   to the GitHub Release. The manifest retains schema 4 and
   lists the five images by repository, tag and digest, and the Compose
   profile's `images.txt` with its SHA-256. Verify a downloaded copy offline:
   ```bash
   python3 scripts/verify_release_manifest.py release-manifest.json
   ```

A package GHCR creates is private until its visibility is changed in the
package's settings; do that once for each of the five images.

### New chat performance

When the release changes New chat or its startup path, run the production
mobile performance check before publishing:

```bash
cd frontend-hm
pnpm exec playwright test -c playwright.new-chat-performance.config.ts
pnpm perf:check
```

The browser test verifies typing, the caret and successful submission across
three cold loads. The asset check limits the scripts the initial document links.
CI runs only its Chinese dictionary part, on each frontend build; the size
budgets and the browser test run nowhere but here.

`pnpm perf:check` fails today, and has since v2.2.0+hartmesh.134. Every route
links the same single Tailwind stylesheet, which is over each stylesheet budget.
The scripts of `/login` and `/workspace/chats` are over theirs too; New chat's
are within. The browser test passes with little room on its 25 s to Send.

### Docker acceptance

With Docker, the frontend test dependencies, and Playwright Chromium already
available, run from the repository root:

```bash
python3 scripts/docker_acceptance.py --artifacts /tmp/hartmesh-docker-acceptance
```

To test already-built immutable application images with disposable PostgreSQL
and Redis, use the same journey without rebuilding either application image:

```bash
python3 scripts/docker_acceptance.py \
  --backend-image ghcr.io/altakleos/hartmesh-backend@sha256:<backend-digest> \
  --frontend-image ghcr.io/altakleos/hartmesh-frontend@sha256:<frontend-digest> \
  --stores postgres-redis --artifacts /tmp/hartmesh-image-acceptance
```

Both image arguments are required together and must contain full SHA-256
digests. Missing images are pulled by those digests. Omitting them retains
source builds; `--stores` also works with that default. SQLite remains the CLI
default. CI runs both store modes; workflow dispatch accepts the same optional
image pair. Use a new artifact directory for each run.

The runner builds the production backend and `frontend-hm` Dockerfiles from
tracked working-tree files. It starts a uniquely named Compose project with
nginx, the Gateway, the frontend, and a scripted OpenAI-compatible model on an
internal network. Nginx also joins a separate ingress network and is the only
published service, on a dynamically assigned loopback port. Configuration and
accounts are synthetic; sandbox tools run inside the disposable Gateway
container.

The browser journey covers registration, rejected and successful sign-in,
upload, streamed tools, downloads, Files and Shared, persisted history, account
export/download/discard, model errors, confirmed deletion and logout against
real application services. Logs, browser failure evidence and `result.json` go
to the selected directory. The summary records the store mode, harness commit
and harness fingerprint, inspected/running application image IDs/digests, actual
fixture image identities and configured references. Results use schema 2 and
record workflow/run/attempt context when executed in GitHub Actions. Each
application container's image ID must match its
recorded image. OCI source revision labels are recorded declarations; this runner
does not verify build attestations. Source mode separately records the build
commit and tracked working-tree fingerprint; image mode never labels the harness
commit as the supplied image's source.

Cleanup removes only this run's containers, volumes, networks and source-built
image tags, including on failed setup or interruption. Supplied images and shared
fixture images are preserved. `.github/workflows/docker-acceptance.yml` runs both
store modes in CI.

This exercises disposable application/store integration with local sandbox
execution. It does not qualify a full deployment profile, real model quality,
AIO/gVisor isolation, OIDC, VM infrastructure or Kubernetes; those remain separate
consumer qualification. It creates no VM image.

### Preview measurements on candidate images

For a release changing installed previews, dispatch the following workflow after
the candidate image build, while the branch still points at the version commit
used for that build. Pass the two immutable digests from the successful build.

```bash
gh workflow run preview-measurement.yml --repo altakleos/hartmesh --ref <candidate-branch> \
  -f backend_image=ghcr.io/altakleos/hartmesh-backend@sha256:<backend-digest> \
  -f frontend_image=ghcr.io/altakleos/hartmesh-frontend@sha256:<frontend-digest>
```

The workflow verifies the signed build provenance, release version and build
inputs of both digests. It matches their source revisions to its checkout and
their IDs to the running containers, then exercises signed-in previews on the
disposable Docker stack under the distribution Gateway limits. It retains
the per-trial timings, Gateway memory and privilege observations, rendered
Office fixtures and original download hashes, browser output, startup logs and
`preview-result.json` in the attempt's measurement artifact. Check the
observation file even when a browser check fails. Record the run, attempt,
commit, digests, measured values and any outstanding criteria in the bundle
README before choosing which presentations to enable. A missing criterion
keeps a new presentation disabled by default. The ordinary Docker acceptance
workflow still qualifies both store profiles after pinning.

Rebuild and remeasure if an image input changes. Repeat the measurement if
its harness changes. A bundle-only evidence or presentation configuration
commit can reuse the measured images when all image and harness inputs match.

### Conversation sharing

When a release changes conversation sharing, run the mounted snapshot qualification.
Without a backend image it builds the backend from the selected commit; for the
release, run it on the release branch after committing the signed image pins and
supply the pinned backend digest, which the workflow verifies with its frontend.

```sh
gh workflow run compose-instances.yml --repo altakleos/hartmesh --ref <release-branch> \
  -f backend_image=<backend-repository>@sha256:<digest> -f verify_shared_snapshots=true
```

Check both `snapshot-publications.json` and `agent-sharing.json` in the run’s
artifact. The first records one ordinary chat's share finished across three
Gateway kills, its continuation and its member links. The second records that
a synth's conversation is refused publication to the person in it and to the
owner, and that the owner reads it once the person adds them.

### Synth conversation jobs and assignments

For changes to conversation jobs or assignments, dispatch `compose-instances.yml`
with `verify_agent_jobs=true` and `connections=skip`. Leave the backend image
unset for a source rehearsal. For release qualification, supply the signed
backend digest on the release pin commit. The workflow verifies both pinned
application images and enables batches on its disposable installation.

Check `employee-jobs.xml` and `employee-jobs.json` for overlapping synth
and personal checks, a third person's completed chat, Gateway memory, stored
token counts, and final-turn connection calls. Check the interrupted final
reply, the replacement run's newly switched-on connection, and the switched-off
control. The scripted provider reports fixed token usage. Tenant performance
and provider pricing require separate measurements. The ordinary mounted
qualification of every pull request covers assignments themselves: attempts,
Stop, a killed Gateway, questions to the owner and the assignment's own folder.

### Workspace file browser and lost uploads

When a release changes the file browser or how files reach a synth, dispatch
`compose-instances.yml` with `verify_file_browser=true`. Without image inputs
it builds both applications from the selected commit; for the release, select
the pin commit and supply its backend digest.

```sh
gh workflow run compose-instances.yml --repo altakleos/hartmesh --ref <release-branch> \
  -f verify_file_browser=true -f backend_image=<backend-repository>@sha256:<digest>
```

Check `workspace-files.json` for the timed folders, a lost library upload
confirmed across a Gateway restart and the refused second person.
`library_upload_sizes` records the browser, proxy and Gateway results, the
saved receipts and the browser refusal above 64 MiB. Check
`attachment-browser.json` and `interrupted-conversation-upload.json` for a file
attached in a synth conversation from Chromium while the Gateway is killed: the
proxy's 502, the unavailable result, and one confirmed file after the restart.
The same signed-image run exercises queued files through both product composers.
Check `queued-composer.xml`, `queued-files-ordinary.json` and
`queued-files-synth.json`. Each pair of same-named attachments must produce
two separate child runs whose file-tool results match their expected hashes.

### Upgrade rehearsal

Rehearse a release that changes stored data in place before cutting it. The workflow
installs a published release's bundle on a data disk of its own, creates data through
that release, copies the quiesced disk and starts the candidate on the same `.env`.
What the two releases are is read from their bundles and databases, never from a
version number. Two jobs run per dispatch:

- `agents`: from a release before synths, the people and instances
  of `AGENTS` in `backend/tests/_compose_upgrade_rehearsal.py`: both kinds, inactive and
  deleted agents, a lifecycle change left pending for each action, a pending copy and
  backup, a protected mark, a Telegram thread, a turned-off owner, a released one, a
  full Home and Homes with a top-level `library` and `before-upgrade`. The `.env`
  holds the old keys and synth keys below what is in use. On the disk copy it first
  rehearses a start with `--scale storage-init=0` and a Gateway killed while a Home's
  files move, putting the copy back after each. After the kept upgrade it checks the
  start-up lines, `ai list` and `ai status`, the moved files on the host, who reads which
  conversation and file, settles the waiting moves as the runbook says, and runs again.
- `no-agents`: an installation that offered no agents gets synths from absent keys.

Between two releases with synths, both jobs also create an enabled company
connection by address, a switched-off company connection and a personal
definition. The job with synths grants the enabled connection to a shared synth.
The older and candidate Gateways call its authenticated local MCP tool. If the
older image includes the sign-in schema, the rehearsal seeds switches, a client,
company and personal accounts and a pending sign-in with the installation's
wrapping key, and switches the personal account on for the shared synth. After
the upgrade its owner must still see it on, limited as a shared synth is and
with no amount to choose. The candidate must open the existing ciphertext and preserve the
earlier fields of each row. When startup binds those credentials to their issued
hosts, the rehearsal also checks the exact new host lists. Newly added connection
or grant tables must start empty. Use
`way_back=snapshot` when either schema is introduced. The candidate then writes
new credential data. The restored
older image must recover exactly the saved rows, definitions and grants. The
evidence includes counts and digests. The rehearsal installs the example pack
from the selected candidate commit and compares its digest with the installed
Gateway's `cn pack` report. It checks operator, administrator and member views
and attempts to enable each undated entry. The Gateway must refuse each of them
and leave newly introduced switches off. The rehearsal then restarts the
candidate without the pack, checks retained rows and saves a connection by
address. It restores the example pack and checks that the earlier view returns.

Every job also saves one synthetic web-search key with the older release's own
code. The candidate must hold it, with who added it and when, and so must the
older release after the way back. A release that saves no search keys is said so
in the evidence.

Between two releases with synths, the `agents` job also carries assignments: finished
ones, one whose result waits and one that waits for an answer. After the upgrade
everybody must read what they read before, nothing that ended before may count as
new, and only the person who gave an assignment may accept its result. An answer
must let the work go on, and a new task at a set time must run once. Where the older
release starts every task closed, the job opens the shared ones there and leaves one
closed, which must stay its giver's alone. The restored older release must have the
same rows. Read `assignments-before.json` and `assignments-after-upgrade.json`.

From a release without the first page, every job between releases with synths
puts a `starters.json` in the old form, a plain list, in the tenant folder. After
the upgrade whoever had an answer must not be greeted and gets none of its rows,
whoever had none gets them, an administrator has the company's row and page, and
a saved setting is unchanged. `first_reply_completed` in each person's
preferences, by which the page greets, is true exactly for those who had an
answer. The restored release must have the same people. From a release that has
the first page, both checks are `not-applicable`.

Between releases with synths the jobs also compare rows. The candidate's start
must change none of the synths, their people, switches, conversations or model
choices, and the restored release must have them, the preferences and the
new-chat rows as saved. From a release without the pages about where text goes,
the older release gets two more models, a chat with each, and an administrator
switches one off. After the upgrade it is still off, a chat that had its own
model goes on with it, and one that had the switched-off model is answered by the
default with the choice kept. The jobs do not rehearse `starts_off`: only a
versioned model list is read for marks, and its rows cannot go to the scripted
model. From a release without the new beginning of a synth, a `roles.json` in the
old form lies in the tenant folder, instructions and people are as before and a
synth is created from the job it gives. A check whose subject the older release
already has is `not-applicable`.

Every job also compares who is an administrator. The upgrade must leave each
account its role and its sessions and record one source per administrator. An
administrator then gives the role on the page **People** and ends it, and
`accounts make-administrator` gives it once more. While a role that was given
after the upgrade stands, the migration must refuse to be undone. The restored
older release must have its own administrators again.

The `agents` job repeats this for a company sign-in, on a SQLite database of its
own with networking disabled: the list of administrators, someone who is turned
off, the last administrator, a role given by the operator and a claim that
decides. The older image must refuse the upgraded database if it does not know
its schema. Read `administrators.json` in the artifact.

The `agents` job also opens a separate populated SQLite database using the
older, candidate, then older backend image. Each runs its installed migrations
with networking disabled. For a snapshot return, the older image reads a
SQLite backup made before the upgrade. For a bundle return, it reads the
candidate's written data. The artifact `sqlite-connections.json` records the
image digests, schema revisions, row counts and content hashes for all three
phases. The database and fixture credentials stay outside the artifact.

`way_back=snapshot` restores the disk copy with the older bundle and its own `.env`:
`ai list`, `ai status`, the pending operations, every Home and the conversations must
be as saved, and a file must open. An upgrade that turns agents into synths refuses
`way_back=bundle` before it starts. Between two releases with synths, `bundle`
confirms Gateway shutdown and runs `ai check-rollback` with PostgreSQL and the
Space mounts still available. It then puts the older bundle on the upgraded
data. A changed schema needs `way_back=snapshot`; `bundle` then fails.
Read `check-rollback.json` and `upgrade-rehearsal.json` in each job's
artifact: every check is `passed`, `failed`, `not-run` or `not-applicable`, and only
`passed` counts.

```sh
gh workflow run upgrade-rehearsal.yml --repo altakleos/hartmesh --ref <release-branch> \
  -f from_release=v2.2.0+hartmesh.<previous> -f way_back=snapshot \
  -f backend_image=<backend-repository>@sha256:<digest> \
  -f frontend_image=<frontend-repository>@sha256:<digest>
```

### Conversation title search measurements

Pull requests changing the title search measurement or its search handler build
the production images from tracked source and exercise a disposable PostgreSQL
stack. For release delivery, dispatch the same journey on the candidate
build commit after signed image verification is available:

```sh
gh workflow run title-search-measurement.yml --repo altakleos/hartmesh --ref <candidate-branch> \
  -f backend_image=<backend-repository>@sha256:<digest> \
  -f frontend_image=<frontend-repository>@sha256:<digest>
```

The signed-in reader has 2,000 conversations. The browser opens an older
matching title, and the runner measures 60 search requests through nginx after
warmup. Record the nearest-rank p95, the 300 ms limit, the actual container
limits, both running image digests, the source commit and workflow attempt
from `title-search-result.json` and `title-search-observations.json`. A miss
requires fixing and remeasuring the title path before the release. These
measurements use hosted runner hardware. Continue normal two-store
qualification after pinning the measured images.

### Message search measurement

Run the dedicated hosted workflow on the release candidate build commit before
enabling the message-search package in the distributed configuration.

```sh
gh workflow run message-search-measurement.yml --repo altakleos/hartmesh --ref <candidate-branch> \
  -f backend_image=<backend-repository>@sha256:<digest> \
  -f frontend_image=<frontend-repository>@sha256:<digest>
```

The rehearsal uses the same signed applications for the off control, enabled
measurement and off replay. It loads 800,000 visible messages across 20 users.
The heaviest reader owns 2,000 conversations and 400,000 messages. Headless
Chromium signs in, opens an older result and follows it to its conversation.
PostgreSQL and Gateway use the distribution's memory, swap, CPU and process
limits. The PostgreSQL extension probe rolls back its transaction.

Record the workflow attempt, source, both running image identities, archive
digest, observations and thresholds in the Compose release guide. The
eight gates are message and title p95 (60 ingress requests each after warmup),
whole-user catch-up, median chat time during catch-up, median added deletion
time for 500 messages, stored bytes including indexes versus visible UTF-8
bytes, both constraint timeouts and retries, and peak PostgreSQL cgroup memory.
The receipt records raw observations. Timeouts, incomplete history coverage
and absent measurements cannot establish a pass. The separate runner's disk
and CPU differ from a tenant installation.

Only `message-search-observations.json` with `decision: pass` on a fully
verified candidate permits the default configuration change. A completed
measurement can record `miss`; leave the package disabled in that release.
For an unverified result, correct the rehearsal or retain the disabled default.
Repeat the measurement on fresh candidates after any change to an image input.
Continue ordinary release acceptance separately.

### The sandbox base image

`docker/sandbox/Dockerfile` builds on upstream's all-in-one sandbox image,
pinned by digest. The release build reads that base from this repository's
own `-sandbox-base` cache so that a release does not depend on a third-party
registry. To move the base: mirror the new digest with
`gh workflow run sandbox-image-mirror.yaml --repo altakleos/hartmesh -f source=<registry>/<image>@sha256:<digest> -f version=<next version>`,
then change the digest in `docker/sandbox/Dockerfile`, the sandbox entry of
`.github/workflows/container.yaml`, and the restricted-profile base in
`.github/workflows/sandbox-image-smoke.yml`. Run the sandbox smoke workflow
before merging.

The sandbox smoke job also tests upstream's own `:latest` and `:1.11.0`
images, from copies in the same package, pinned by digest, so that no PR check
downloads from the upstream registry. Once a day
`.github/workflows/sandbox-upstream-watch.yml` checks that upstream's tags
still name those digests. If one has moved, it fails and prints the
`crane copy` command and the pin to change in a PR.

### Merging upstream

Three things in this tree follow upstream by hand, each checked by a test or a
gate so that a merge cannot leave one behind:

- **`frontend/`** is upstream's application and is never edited here; the
  product's own is `frontend-hm/`. After a merge, record the upstream commit
  the merged `frontend/` is a copy of, and commit the result with the merge:
  ```bash
  python3 scripts/verify_frontend_isolation.py --pin <upstream remote>/main
  ```
- **Database migrations.** Preserve every published revision's identity,
  `down_revision` and `depends_on`. Never insert a new prerequisite behind a
  published head: Alembic treats it as already applied and silently skips its DDL
  when upgrading that head, even if fresh installation and single-head checks pass.
  Append imported upstream DDL after the current HartMesh head. Reconcile revision
  ID collisions (IDs must fit 32 characters), imported dependencies and ordering
  before publication; record the upstream-to-HartMesh mapping in the new revision.
  A branched import needs a reviewed merge/forward migration plan, not automatic
  reparenting of published revisions. Update the current-head assertions in
  `backend/tests/test_migration_chain_head.py`, retain its historical ancestry
  fixtures unchanged, and add an upgrade fixture for each newly published head.
  Verify both fresh bootstrap and upgrades from supported published heads with
  existing rows, on SQLite and PostgreSQL. Describe schema changes and upgrade
  actions in release notes, or explicitly state that there are none.
- **Version sources.** When upstream changes its version, the five sources
  must agree again: `scripts/verify_versions.sh` says which one does not.

## Company connection qualification

Run the mounted company-connection rehearsal before enabling connections for synths
and again against the final release images after changing the bundle default.
Dispatch on the release branch at the commit used to build both images.
The workflow verifies both signatures, source revisions, and running image IDs.

```bash
gh workflow run compose-instances.yml --repo altakleos/hartmesh --ref <candidate-branch> \
  -f connections=explicit \
  -f backend_image=ghcr.io/altakleos/hartmesh-backend@sha256:<backend-digest> \
  -f frontend_image=ghcr.io/altakleos/hartmesh-frontend@sha256:<frontend-digest>
```

Without either image input the rehearsal builds both applications from the
selected commit; give both digests or neither.

Use `connections=bundle-default` on the final candidate. The initial run
supplies an explicit feature option in its disposable template. The final
run starts with the shipped default, then exercises the operator's off/on
switch. Both use one shared synth's mounted Home, which its owner switches the
connection on for, a synthetic model and three isolated HTTPS fixtures. A temporary CA is added to each disposable Gateway's trusted
roots. Two service addresses appear in its private endpoint list.

With both signed image digests, this dispatch also opens the candidate Settings
in Chromium against a disposable Gateway connection fixture. It signs in to a
synthetic Sample Mail account and enters a synthetic Sample Pay company key, checks and
uses one read-only tool for each, then disconnects and verifies that both tools
are unavailable. The browser, packaged applications and provider stubs share
only loopback. Download `catalogue-lifecycle.json` for the verified build SHA,
image digests and tool names. Provider accounts and live verification dates
require the separate checks in the operator's connections runbook.

The same receipt records the ordinary-chat suggestion check. Chromium dismisses
one saved offer, signs in from another and returns to that conversation. The
previously issued tool must stop offering Sample Mail after the personal connection
is saved.

Read the workflow attempt's `connections.json` and JUnit results for browser,
assignment, and revocation outcomes. `connection-opening-browser.xml` covers
the loopback Chromium checks. When the mounted browser uses **Reload conversation**,
`connections.json` records both attempts under `chat.initial_reads` and `chat.reload_reads`.
No older bundle is started on the data:
once synth slots exist, the way back is the data-disk snapshot, not an older
bundle. Keep the ordinary two-store Docker acceptance record
and the ordinary mounted qualification for the final release as separate gates.

The signed `bundle-default` dispatch also writes `personal-senders.json`. Two ordinary accounts
authorize distinct synthetic Sample Mail accounts, grant access to the same synth and send turns in the
same conversation. The receipt records the running image digests and revisions, the users, run and
message IDs, connection receipts and provider counts. After the first person withdraws access,
their next turn makes no provider request and the second person's next read still succeeds. This
test uses a loopback provider and the signed Gateway's installed authentication, runtime and journal.
An incomplete receipt names the stage reached. External provider consent and verification dates
are qualified separately.

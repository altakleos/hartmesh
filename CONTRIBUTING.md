# Contributing to DeerFlow

Thank you for your interest in contributing to DeerFlow! This guide will help you set up your development environment and understand our development workflow.

## Development Environment Setup

We offer two development environments. **Docker is recommended** for the most consistent and hassle-free experience.

### Option 1: Docker Development (Recommended)

Docker provides a consistent, isolated environment with all dependencies pre-configured. No need to install Node.js, Python, or nginx on your local machine.

#### Prerequisites

- Docker Desktop or Docker Engine
- Docker Compose **v2.24 or newer** (check with `docker compose version`). Both
  Compose files mark their `env_file` entries optional using the long-form
  `path`/`required` syntax; older clients reject it with
  `services.gateway.env_file.0 must be a string`. `make docker-start` verifies the
  version and tells you to upgrade — direct `docker compose` callers get that raw
  message instead.
- pnpm (for caching optimization)

#### Setup Steps

1. **Configure the application**:
   ```bash
   # Copy example configuration
   cp config.example.yaml config.yaml

   # Set your API keys
   export OPENAI_API_KEY="your-key-here"
   # or edit config.yaml directly
   ```

2. **Initialize Docker environment** (first time only):
   ```bash
   make docker-init
   ```
   This pulls the sandbox image that the container sandbox modes run, so the
   first sandbox container does not wait on the download. It is a no-op in
   local sandbox mode (the default), which needs no image.

3. **Start development services**:
   ```bash
   make docker-start
   ```
   `make docker-start` reads `config.yaml` and starts `provisioner` only for provisioner/Kubernetes sandbox mode.

   Prefer this wrapper over invoking Compose yourself: it checks your Compose
   version, creates the missing `.env` files, and exports `DEER_FLOW_ROOT`.

   If you do run Compose directly, run it **from the repository root** and set
   `DEER_FLOW_ROOT` to the absolute path of your checkout. The default command
   starts the local/AIO development stack without Kubernetes; add
   `--profile provisioner` only when you need provisioner/Kubernetes sandbox
   mode. Compose interpolates `DEER_FLOW_ROOT` into host-side paths
   (`DEER_FLOW_HOST_BASE_DIR`, `THREADS_HOST_PATH`) that the AIO and provisioner
   sandbox modes bind-mount; leaving it unset renders them as
   `/backend/.deer-flow`, so those mounts silently miss your checkout instead of
   failing:

   ```bash
   # macOS / Linux
   DEER_FLOW_ROOT="$PWD" docker compose -f docker/docker-compose-dev.yaml up --build
   ```

   ```powershell
   # Windows PowerShell
   $env:DEER_FLOW_ROOT = (Get-Location).Path
   docker compose -f docker/docker-compose-dev.yaml up --build
   ```

   Do not reuse that `-f` path from inside `docker/` — it resolves to
   `docker/docker/docker-compose-dev.yaml` and fails with a file-not-found error.

   All services will start with hot-reload enabled:
   - Frontend changes are automatically reloaded
   - Backend changes trigger automatic restart
   - Gateway-hosted LangGraph-compatible runtime supports hot-reload

4. **Access the application**:
   - Web Interface: http://localhost:2026
   - API Gateway: http://localhost:2026/api/*
   - LangGraph-compatible API: http://localhost:2026/api/langgraph/*

#### Docker Commands

```bash
# Pull the sandbox image used by the container sandbox modes
make docker-init
# Start Docker services (mode-aware, localhost:2026)
make docker-start
# Stop Docker development services
make docker-stop
# View Docker development logs
make docker-logs
# View Docker frontend logs
make docker-logs-frontend
# View Docker gateway logs
make docker-logs-gateway
```

If Docker builds are slow in your network, you can override the default package registries before running `make docker-start`:

```bash
export UV_INDEX_URL=https://pypi.org/simple
export NPM_REGISTRY=https://registry.npmjs.org
```

Keep `UV_INDEX_URL` at `https://pypi.org/simple`: the gateway image installs with `uv sync --locked`, and `uv.lock` is locked to that index, so a mirror makes the build fail with ``The lockfile at `uv.lock` needs to be updated, but `--locked` was provided``.

#### Recommended host resources

Use these as practical starting points for development and review environments:

| Scenario | Starting point | Recommended | Notes |
|---------|-----------|------------|-------|
| `make dev` on one machine | 4 vCPU, 8 GB RAM | 8 vCPU, 16 GB RAM | Best when DeerFlow uses hosted model APIs. |
| `make docker-start` review environment | 4 vCPU, 8 GB RAM | 8 vCPU, 16 GB RAM | Docker image builds and sandbox containers need extra headroom. |
| Shared Linux test server | 8 vCPU, 16 GB RAM | 16 vCPU, 32 GB RAM | Prefer this for heavier multi-agent runs or multiple reviewers. |

`2 vCPU / 4 GB` environments often fail to start reliably or become unresponsive under normal DeerFlow workloads.

#### Linux: Docker daemon permission denied

If `make docker-init`, `make docker-start`, or `make docker-stop` fails on Linux with an error like below, your current user likely does not have permission to access the Docker daemon socket:

```text
unable to get image 'deer-flow-gateway': permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock
```

Recommended fix: add your current user to the `docker` group so Docker commands work without `sudo`.

1. Confirm the `docker` group exists:
   ```bash
   getent group docker
   ```
2. Add your current user to the `docker` group:
   ```bash
   sudo usermod -aG docker $USER
   ```
3. Apply the new group membership. The most reliable option is to log out completely and then log back in. If you want to refresh the current shell session instead, run:
   ```bash
   newgrp docker
   ```
4. Verify Docker access:
   ```bash
   docker ps
   ```
5. Retry the DeerFlow command:
   ```bash
   make docker-stop
   make docker-start
   ```

If `docker ps` still reports a permission error after `usermod`, fully log out and log back in before retrying.

#### Docker Architecture

```
Host Machine
  ↓
Docker Compose (deer-flow-dev)
  ├→ nginx (port 2026) ← Reverse proxy
  ├→ web (port 3000) ← Frontend with hot-reload
  ├→ gateway (port 8001) ← Gateway API + LangGraph-compatible runtime with hot-reload
  └→ provisioner (optional, port 8002) ← Started only in provisioner/K8s sandbox mode
```

**Benefits of Docker Development**:
- ✅ Consistent environment across different machines
- ✅ No need to install Node.js, Python, or nginx locally
- ✅ Isolated dependencies and services
- ✅ Easy cleanup and reset
- ✅ Hot-reload for all services
- ✅ Production-like environment

### Option 2: Local Development

If you prefer to run services directly on your machine:

#### Prerequisites

Check that you have all required tools installed:

```bash
make check
```

Required tools:
- Node.js 22+
- pnpm
- uv (Python package manager)
- nginx

#### Setup Steps

1. **Configure the application** (same as Docker setup above)

2. **Install dependencies** (this also sets up pre-commit hooks):
   ```bash
   make install
   ```

3. **Run development server** (starts all services with nginx):
   ```bash
   make dev
   ```

4. **Access the application**:
   - Web Interface: http://localhost:2026
   - All API requests are automatically proxied through nginx

#### Manual Service Control

If you need to start services individually:

1. **Start backend service**:
   ```bash
   # Terminal 1: Start Gateway API + embedded agent runtime (port 8001)
   cd backend
   make dev

   # Terminal 2: Start Frontend (port 3000)
   cd frontend-hm
   pnpm dev
   ```

2. **Start nginx** (run from the repo root):
   ```bash
   make nginx
   ```

   This runs `scripts/nginx.sh`, which launches nginx in the foreground the same way `scripts/serve.sh` (used by `make dev` / `make start`) does: it pre-creates the `logs/` and `temp/` directories and uses the local dev config at `docker/nginx/nginx.local.conf`.

3. **Access the application**:
   - Web Interface: http://localhost:2026

#### Nginx Configuration

The nginx configuration provides:
- Unified entry point on port 2026
- Rewrites `/api/langgraph/*` to Gateway's LangGraph-compatible API (8001)
- Routes other `/api/*` endpoints to Gateway API (8001)
- Routes non-API requests to Frontend (3000)
- Same-origin API routing; split-origin or port-forwarded browser clients should use the Gateway `GATEWAY_CORS_ORIGINS` allowlist
- SSE/streaming support for real-time agent responses
- Optimized timeouts for long-running operations

## Project Structure

```
deer-flow/
├── config.example.yaml      # Configuration template
├── extensions_config.example.json  # MCP and Skills configuration template
├── Makefile                 # Build and development commands
├── scripts/
│   └── docker.sh           # Docker management script
├── docker/
│   ├── docker-compose-dev.yaml  # Docker Compose configuration
│   └── nginx/
│       ├── nginx.conf      # Nginx config for Docker
│       └── nginx.local.conf # Nginx config for local dev
├── backend/                 # Backend application
│   ├── packages/harness/   # deerflow-harness package (import: deerflow.*)
│   │   └── deerflow/       # Agents, tools, sandbox, MCP, skills, config
│   ├── app/                # FastAPI Gateway + IM channels (import: app.*)
│   │   ├── gateway/        # Gateway API and LangGraph-compatible runtime (port 8001)
│   │   └── channels/       # IM channel integrations
│   ├── docs/               # Backend documentation
│   └── Makefile            # Backend commands
├── frontend-hm/            # HartMesh product application
│   └── Makefile            # Product frontend commands
├── frontend/               # Pinned upstream reference; do not edit for HartMesh
└── skills/                 # Agent skills
    ├── public/             # Public skills
    └── custom/             # Custom skills
```

## Architecture

```
Browser
  ↓
Nginx (port 2026) ← Unified entry point
  ├→ Frontend (port 3000) ← / (non-API requests)
  └→ Gateway API (port 8001) ← /api/* and /api/langgraph/* (LangGraph-compatible agent interactions)
```

## Development Workflow

Work on HartMesh UI changes in `frontend-hm/`. The sibling `frontend/` stays
identical to its pinned upstream commit, including its guidance and version.
Run `make check-frontend-isolation` before pushing; see
[source ownership and product scope](docs/FRONTEND_ISOLATION.md).

1. **Create a feature branch**:
   ```bash
   git checkout -b feature/your-feature-name
   ```

2. **Make your changes** with hot-reload enabled

3. **Format and lint your code** (CI will reject unformatted code):
   ```bash
   # Backend
   cd backend
   make format   # ruff check --fix + ruff format

   # Frontend
   cd frontend-hm
   pnpm format:write   # Prettier
   ```

4. **Test your changes** thoroughly

5. **Commit your changes**:
   ```bash
   git add <changed-paths>
   git commit -m "feat: description of your changes"
   ```

6. **Push and create a Pull Request**:
   ```bash
   git push origin feature/your-feature-name
   ```

Please don't include changes to `CHANGELOG.md` or `CHANGELOG_zh.md` in your
pull request. Maintainers add the changelog entry at merge time: this keeps
the Unreleased section's structure and entry ordering consistent and its
English and Chinese files in sync, and it avoids conflicts with other
in-flight merges, where the Unreleased section changes frequently. If your
PR touches the changelog, a reviewer will ask you to drop that hunk — the
rest of the PR is unaffected.

## AI assistance disclosure

Every HartMesh pull request must complete the **AI assistance** section of
the [PR template](.github/pull_request_template.md). Name the tools used and
explain their roles, including review. Write `none` if you used no AI tools.

Before enqueueing or merging, record the full PR head SHA and complete **one**
of the following review options for that revision.

- **Human confirmation.** A human confirms they have read and understand
  every line of the change and take responsibility for it. Only that person
  may give this confirmation.
- **Independent AI panel.** A panel of independent AI reviewers approves the
  change under the requirements below. This satisfies the review requirement
  without a human attestation. Leave the human checkbox unchecked.

### Independent AI panel

1. **Choose the best available models.** Check the models available at review
   time. Use the strongest model for each review task and high reasoning effort
   where supported. Use different models when comparably capable options are
   available. Assign distinct perspectives relevant to the change, such as
   correctness, security, usability or failure recovery.
2. **Keep judgments independent.** Use multiple reviewers who did not author
   or implement the change. Give each a fresh session, the same base and head,
   the full diff and the relevant requirements and test evidence. Collect each
   assessment before sharing other reviewers’ conclusions. One agent adopting
   several roles cannot form a panel. If only one model is available, use
   separate reviewers with distinct perspectives and disclose the limitation.
3. **Resolve findings.** Cover every changed line and the interactions between
   components. Investigate disagreements, fix confirmed problems and retest.
   Each reviewer must explicitly approve the final revision. A majority vote
   cannot clear an unresolved objection.
4. **Record the evidence.** In the PR, explain the model selection and list
   each reviewer’s model, scope and verdict. Summarize material findings,
   their resolution and any limits on verification. Keep private data and
   session links out of this record.

If the head changes, renew the chosen review for the new SHA before enqueueing,
requeueing or merging. Hold the PR if neither option is complete. Both options
preserve independent review before publication, repository permissions and all
required CI and merge queue checks.

## Testing

Start with the smallest regression that demonstrates the changed behavior, then
make it pass. Before committing/publishing, run tests and static checks for the
affected contracts and obtain independent review. Include compatibility,
dialect/profile and blocking-I/O coverage where relevant. Reuse passed checks
and parent CI while the exercised code, configuration and fixtures are unchanged.

Publish promptly so CI starts early. Merge requires fresh successful applicable
CI on the exact published head, preserving every existing required gate. An
optional broad local run need not delay publication; retain its ownership,
report failures and drain owned work.

Mark a PR ready for review to start checks. With the main merge queue
active, **Queue gate** checks guidance, labels and the backend lint before
admission, in about a minute. The frontend lint, types and build take three
more and report beside it as **Pull request lint**, which admission does not
wait for. Choose **Merge when ready** to enter the queue. The integrated
revision must then pass every applicable check, the frontend job included, and
leaves the queue at its first failed job. A green admission alone cannot
merge. Without the queue the strict **PR gate** runs the same qualification on
the up-to-date PR. Drafts produce neither required context.

Both pull request workflows give draft runs their own concurrency group.
Approval can release a fork's draft run after the PR is ready, and a shared
group would let that skipped run cancel the ready checks. Converting a PR to
draft still ends its running checks, except on a PR from a fork.

The target branch's policy selects checks from the complete Git diff, including
deletions and both sides of renames. Allowlisted docs require guidance and
label checks. Listed UI, locale and test changes also require frontend lint,
types, build, units, browser and replay checks. Listed chat and file interactions
keep Compose, Docker and storage coverage. Other product changes require all
component suites and the checks selected by `.github/pr-check-paths.json`.
Policy changes exercise every check. See the
[CI rollout plan](docs/plans/2026-12-12-pr-merge-time.md) for scope evidence,
main result verification, weekly reporting and rollback.

[Telegram test selection](docs/plans/2026-12-12-pr-merge-time.md#telegram-test-selection)
can shorten the backend suite for a change made only of product UI source:
nine unit shards without the Telegram behaviour modules, and no strict I/O.
Such a change also does not wait for the Compose lanes, which start the
released UI image in the queue; Docker acceptance drives the change itself.
A Telegram test module that reads the checkout outside `backend/` belongs in
`REPOSITORY_READERS` of `scripts/telegram_ci.py`, which keeps it in that run.
Keep new authorization, SQL isolation, concurrency and recovery safeguards in
essential modules. All local tests and scheduled backend regression retain
the complete matrix.

Triage labels open, ready pull requests when GitHub requests their checks.
Every four hours it revisits up to twelve open PRs in creation order, rotating
pages to include forks waiting for approval and PRs with merge conflicts.
It reads GitHub's current file list, labels and contributor association.

For PRs that need mounted Compose acceptance, GitHub runs nine lanes, each on a
fresh stack: three of storage cases, two of agent cases and four of recovery
cases (Shared, Home, chat and manager). Main and signed
acceptance use the full rehearsal on one stack. See the
[strict I/O benchmark instructions](docs/scripts-guidance-details.md) to compare
runner wait, execution and elapsed time using the same commit.

Full local suites before/after every change are not required. Use broader runs
for a concrete failure or cross-cutting risk, following the
[backend test restrictions](backend/tests/AGENTS.md), including native/Compose
acceptance. Reuse prepared dependencies; update them only when needed.

Record commands, outcomes and the reviewed revision once in the PR. Add further
diagnostics for failures or required qualification; do not create routine
continuation manifests or duplicate baseline/evidence pipelines.

```bash
# Public skill scripts (from the repository root)
python -m pip install -r tests/skills/requirements.txt
python -m pytest tests/skills -q

# Focused backend regression in a prepared environment (hosted CI uses 24 core shards)
cd backend
PYTHONPATH=. uv run --no-sync pytest tests/test_<feature>.py -q

# Relevant strict blocking-I/O regression
PYTHONPATH=. uv run --no-sync pytest tests/blocking_io/test_<feature>.py -q --tb=short

# Behavior suites of the bundled extension examples
make test-bundled-extensions

# Offline tests for benchmark scripts
make test-benchmark

# Live DeerFlowClient integration tests (explicit opt-in)
# Requires a valid root config.yaml and API credentials.
make test-live

# Frontend unit tests
cd frontend-hm
make test

# Frontend E2E tests (requires Chromium; builds and auto-starts the Next.js production server)
cd frontend-hm
make test-e2e
```

`make test` (four parallel shards; `make test TEST_JOBS=1` runs them sequentially),
`make test-blocking-io` and `make test-shard` remain available for justified broad
diagnostics.

If a host-configured uv package mirror blocks dependencies while running the
config upgrade tests, run `make test-config-version` from the repository root.
That command uses public PyPI for this suite and its subprocesses without
changing the host's uv settings or the normal config upgrade command.

`make test-live` calls real external APIs and may incur API costs or create
local sandboxes, artifacts, and files. It is never run by the default backend
test command or CI. Direct pytest invocations of `tests/test_client_live.py`
must also set `DEER_FLOW_RUN_LIVE_TESTS=1`.

### Auditing backend tests

Review one behavior across all the suites that exercise it before you merge,
move or remove its tests. Start from the base commit, record the selected pytest
IDs, failures, skips and timings, and keep the same environment for the
comparison. Count setup and teardown when looking for savings. Record existing
failures separately. A contract that the same PR changes keeps its full coverage.

Read the assertions and fixtures for each test or parameter row, and record the
decision under **Validation** in the PR description.

| Decision | When to use it | Evidence to include |
| --- | --- | --- |
| **R** Retain | A distinct input, boundary, side effect or past bug is protected. | Name the check and the regression it catches. |
| **F** Fix | A weak assertion can pass with the wrong result. | Show a faulty result that now fails and a passing control. |
| **C** Consolidate | Several tests exercise the same behavior. | Move each distinct check first. Map the old IDs to the surviving IDs. |
| **D** Delete | An exact duplicate remains covered elsewhere or the behavior was retired. | Identify the surviving assertion and its failure proof, or link the change that removed the contract. |

For example, a helper returning an empty string for an empty list and an HTTP
handler returning that string can protect different boundaries. Keep both when
breaking the handler alone would leave the helper test green.

1. Run the affected suites on both revisions, including the destination of
   moved cases. Compare the actual executed production lines and branch exits
   by file. Investigate every loss, even if the total percentage improved.
2. In a disposable checkout, introduce a targeted fault such as returning
   `"[]"` for an empty list. Check the old and surviving tests fail on the
   intended assertion, then pass with the correct behavior. Keep the case if
   the evidence is inconclusive. A skipped test cannot prove equivalence.
3. Account for every changed ID and skip in all the non-live backend suites:
   the core shards (`make test`), `make test-blocking-io`,
   `make test-bundled-extensions` and `make test-benchmark`, with their
   PostgreSQL cases and cases added upstream. The focused-check rule above still
   applies: where you did
   not run a broad suite, compare the hosted results of both revisions. Check
   that a moved case still runs wherever the old one did: its marker, the paths
   in `.github/pr-check-paths.json` and the
   [Telegram test selection](docs/plans/2026-12-12-pr-merge-time.md#telegram-test-selection).
   Update affected `backend/.test_durations` keys and preserve unrelated timings.
4. In the PR, report test and support line changes, timing conditions and
   remaining gaps. Have a reviewer verify the mapping before merging.

For the focused comparison in step 1, set `--source` to the module or package
under review. The example below covers message serialization in `deerflow.client`.
Run it from `backend/` on both revisions with the same source and test paths.
Keep both JSON reports outside the checkout.

```bash
report_dir=$(mktemp -d)
PYTHONPATH=. uv run --with coverage python -m coverage run --branch \
  --data-file="$report_dir/.coverage" \
  --source=deerflow.client \
  -m pytest -q tests/test_serialize_message_content.py
uv run --with coverage python -m coverage json --data-file="$report_dir/.coverage" -o "$report_dir/coverage.json"
```

Compare `executed_lines` and `executed_branches` for each file in the reports.
If the behavior crosses package boundaries, repeat the comparison on both
revisions with a broader scope such as
`--source=app,packages/harness/deerflow,packages/extension-api/deerflow_extension_api`.
Verify timing assertions in runs without tracing, because instrumentation slows
down even unchanged code.

### PR Regression Checks

Committed workflow triggers determine applicability. Every required check must
succeed on the current published head before merge. The regression workflows include:

- **Backend unit tests** — [.github/workflows/backend-unit-tests.yml](.github/workflows/backend-unit-tests.yml)
- **Bundled extension tests** — [.github/workflows/bundled-extension-tests.yml](.github/workflows/bundled-extension-tests.yml) (triggered by example packages, `backend/packages/**`, `backend/app/gateway/**` and the marked test modules)
- **Frontend unit tests** — [.github/workflows/frontend-unit-tests.yml](.github/workflows/frontend-unit-tests.yml)
- **Frontend E2E tests** — [.github/workflows/e2e-tests.yml](.github/workflows/e2e-tests.yml) (triggered by `frontend-hm/`, the pnpm runner or that workflow)
- **Production Docker acceptance** — [.github/workflows/docker-acceptance.yml](.github/workflows/docker-acceptance.yml), using real application services and synthetic inference
- **Workspace file browser qualification** exercises ordinary files on both storage profiles. A manual dispatch takes the candidate's pinned backend and frontend and the previous published tag. Each mixed pair records which image and source served the browser. [Workflow](.github/workflows/file-browser-qualification.yml)

The browser E2E and full-stack replay jobs install Chromium and its system
libraries using the Playwright version in the product's frozen lockfile.
Each job launches and closes Chromium before running tests; auth recovery tests
run only after that browser readiness check succeeds, including when an earlier
browser test fails. Jobs use the host runner with `actions/setup-python` and
verify SSL and SQLite imports before launching fixture gateways.

Every CI step that installs a Playwright browser runs it through
`scripts/install_browser.sh`. On the runner, the script first sets aside the
`packages.microsoft.com` package lists, which no browser needs and which have
refused apt. It also measures the Ubuntu mirror that the runner's
`/etc/apt/apt-mirrors.txt` puts first, and when that one gives less than 2 MB/s
it measures other mirrors and writes the fastest first, for that job only. It
then runs the install up to three times. On a runner each try is stopped after
four minutes (`INSTALL_BROWSER_TIMEOUT`) and the mirror it used is left.
Stopping a try does not stop apt, which runs as root, so before the next try
the script stops whatever holds apt's locks and finishes any package setup apt
was interrupted in. Only the install is tried again, never a test, and an
install that keeps failing still fails the job.

CI's service containers and the images its workflows pull by name use copies
of Docker Hub images in `ghcr.io/altakleos/hartmesh-ci-images`, pinned by the
digests in `.github/ci-image-copies.txt`. Docker builds, the Compose bundle
and the Docker acceptance Compose files still pull from Docker Hub. The daily
**CI image copies** workflow fails when a Docker Hub tag moves, after copying
the new image, and says which line and pins to change in a PR. To give CI
another official Docker Hub image, add its line in a PR and run that workflow
on the PR's branch, which copies it.

### Test and diagnostics notes

Offline benchmark script tests run with `cd backend && make test-benchmark`. The PR gate runs this suite for changes to the benchmark inputs, shared test infrastructure or backend implementation.

Backend `make test` runs four duration-balanced shards concurrently and reports
failure if any shard fails. Use `make test TEST_JOBS=1` to run the shards sequentially.
A shard is a run of consecutive test files in path order and collects only those. CI
runs twenty-four shards, each as four pytest processes at once
(`make test-shard SPLITS=24 GROUP=n TEST_WORKERS=4`). The shard's files are dealt to
the four by recorded time, heaviest first, and each process runs its own in path order,
with its own PostgreSQL and Redis databases. Which files share a process changes when
the files or the record do.
A test must not depend on another file having been imported or run first. A file that
fails beside busy neighbours is listed with its reason in `backend/tests/alone_files.txt`;
a CI shard runs its listed files after the four processes, in a fifth. `make test` runs
them inside its four shards, as before. Remove a file from the list when its failure is
fixed.

In a shard that runs as several processes, as in CI, a test that fails runs once more when
they are done, in a process of its own with nothing beside it and with databases no other
process used. The job passes when every failed test ran and passed that way. The run's
summary lists each retried test and how its second run ended, and the first failure stays
in the job log. A test that passes only the second time is a defect to fix, including one
that fails only after another test. Three things fail the job without a retry: more than
five failures, a process that did not run all its tests, and an error in a teardown, which
pytest can report for a test that is not at fault. `make test` does not retry.

The job log prints each process's command as the process starts, with the settings it
adds. Run it from `backend/` with `PYTHONPATH=.`, your own Python in place of the
runner's, and your own `--junitxml` and `--test-record` paths. The command of a retry also
names a `.test` file, which holds the test's id and is in the uploaded results.
`cd backend && HARTMESH_SQLITE_TWINS=skip make test-shard SPLITS=24 GROUP=n WORKER=w`
is the short form for shard `n` process `w` of a pull request or queue run, which leaves
out the SQLite cases that have a PostgreSQL twin: the same files in the same order, and
with them any file CI runs alone that falls to that process. Set `TEST_POSTGRES_URI` too, as CI does: without it, a
test whose SQLite case is left out fails. A failure caused by an earlier file repeats. A
failure caused by timing may not. The reduced run of a product UI change has nine shards of
other files: use the printed command, which carries the files it leaves out.

The job log prints a line a minute naming the test each process is on, and each
process's whole log once all are done. The logs and JUnit files are also uploaded. A
process dumps its Python-thread stacks after 120 seconds in one test, without ending it.
`HARTMESH_TEST_WORKER` numbers the processes, and `backend/tests/support/worker_services.py`
moves each to its own databases on the one PostgreSQL and Redis server. Add a new
database address variable to `POSTGRES_VARIABLES` there, or every process shares that
database. A query on a server-wide view such as `pg_locks` or `pg_stat_activity` must
name its own session or `current_database()`.

`make test` excludes live external-API, blocking-I/O and bundled-extension coverage.
Run `cd backend && make test-blocking-io` for strict blocking-I/O checks.
Maintainers can run the real `DeerFlowClient` suite with `cd backend && make test-live`.
This command requires a valid root `config.yaml` and API credentials.
It can incur API costs and create local sandboxes, artifacts, or files.
Direct pytest runs additionally require `DEER_FLOW_RUN_LIVE_TESTS=1`.

Bundled extension examples keep their behavior suites in `backend/tests/` under
the `bundled_extension` pytest marker. The core shards exclude them so an
optional example cannot fail an unrelated core PR, and a separate CI workflow
runs them when an example, the public extension contract or the bundled tests
change. Run `cd backend && make test-bundled-extensions` to exercise them
locally. Tests that validate a host mechanism — loading, registration, the
public extension API and authorization — stay in the core shards even when an
example package is the payload. The host/extension compatibility checks (an
extension requiring a newer API than the host provides, authorization of
contributed routes) live in `backend/tests/test_extension_host_contracts.py` so
a broken compatibility guarantee fails core CI.

Regression coverage includes Docker sandbox mode detection and provisioner kubeconfig-path handling tests in `backend/tests/`.
Backend blocking-IO diagnostics are available from the repository root with
`make detect-blocking-io`: it statically scans backend business code for
blocking IO that may run on the backend event loop, prints a concise summary,
and writes complete JSON findings to `.deer-flow/blocking-io-findings.json`.
The JSON includes compact review records with `priority`, `location`,
`blocking_call`, `event_loop_exposure`, `reason`, and `code`.
Gateway artifact serving now forces active web content types (`text/html` and XML documents such as `.xml`, `.xhtml`, and `.svg`) to download as attachments instead of inline rendering, reducing XSS risk for generated artifacts.

Frontend route asset budgets can be checked with `cd frontend && pnpm
perf:check`. The command measures `/login` from a normal production build, then
performs a production static-demo build for the fixture-backed workspace routes.
It measures the unique JavaScript and CSS referenced by representative routes
and writes the detailed result to `.next/performance-results.json`.

## Code Style

- **Backend (Python)**: We use `ruff` for linting and formatting. Run `make format` before committing.
- **Frontend (TypeScript)**: We use ESLint and Prettier. Run `pnpm format:write` before committing.
- CI enforces formatting — PRs with unformatted code will fail the lint check.

## Documentation

- [Configuration Guide](backend/docs/CONFIGURATION.md) - Setup and configuration
- [Architecture Overview](docs/ARCHITECTURE.md) - Technical architecture
- [MCP Setup Guide](backend/docs/MCP_SERVER.md) - Model Context Protocol configuration

## Troubleshooting Bundle

For setup, configuration, sandbox, or runtime issues, generate a redacted support
summary before filing:

```bash
make support-bundle
```

The command prints reporter next steps, writes a `*-issue-summary.md` file that
you can paste into the issue, writes a `*-issue-draft.md` file for AI-assisted
issue filing, and writes an optional evidence zip under
`.deer-flow/support-bundles/`. The zip includes toolchain versions, sanitized
`config.yaml` and `extensions_config.json` summaries, enabled tool/skill/MCP
structure, git metadata, and redacted `make doctor` output.

When filing the issue, paste the generated `*-issue-summary.md` into the issue
body. If a coding agent files the issue, start from `*-issue-draft.md` and
replace every REQUIRED placeholder before filing; the draft intentionally does
not invent reproduction steps, expected behavior, or a problem summary. Attach
the zip only if a maintainer asks for the evidence bundle, or if the summary
alone is not enough to diagnose the issue. Maintainers and AI-assisted triage
should start with `triage.json`, which contains stable signals such as
`config_missing`, `node_version_too_old`, `doctor_failed`, and suggested next
steps. The other JSON files are evidence for follow-up inspection.

It intentionally does **not** include `.env`, raw conversation messages, or the
contents of files in thread workspaces/uploads/outputs. If you need to include a
thread, run `cd backend && uv run python ../scripts/support_bundle.py --thread-id
<thread-id> --include-doctor`; this adds file manifests only. Please still review
the generated zip before attaching it to a public issue.

## Need Help?

- Check existing [Issues](https://github.com/bytedance/deer-flow/issues)
- Read the [Documentation](backend/docs/)
- Ask questions in [Discussions](https://github.com/bytedance/deer-flow/discussions)

## License

By contributing to DeerFlow, you agree that your contributions will be licensed under the [MIT License](./LICENSE).

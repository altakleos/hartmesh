DEER_FLOW_HOME ?= $(CURDIR)/.deer-flow
DEER_FLOW_HOME := $(abspath $(DEER_FLOW_HOME))
BACKEND_SANDBOX_HOME := $(abspath $(CURDIR)/sandbox)

install:
	uv sync --locked

dev:
	mkdir -p "$(DEER_FLOW_HOME)" "$(BACKEND_SANDBOX_HOME)"
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 DEER_FLOW_HOME="$(DEER_FLOW_HOME)" uv run --locked uvicorn app.gateway.app:app --host 127.0.0.1 --port 8001 \
		--reload \
		--reload-include='*.yaml' \
		--reload-include='.env' \
		--reload-exclude='*.pyc' \
		--reload-exclude='__pycache__' \
		--reload-exclude="$(BACKEND_SANDBOX_HOME)" \
		--reload-exclude="$(DEER_FLOW_HOME)"

gateway:
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run --locked uvicorn app.gateway.app:app --host 127.0.0.1 --port 8001

# Run all four duration-balanced shards locally; wait for every shard on failure.
TEST_JOBS ?= 4
TEST_SHARD_TARGETS := test-shard-1 test-shard-2 test-shard-3 test-shard-4
.PHONY: test test-shard test-bundled-extensions test-benchmark $(TEST_SHARD_TARGETS)
test:
	$(MAKE) --no-print-directory -k -j$(TEST_JOBS) $(TEST_SHARD_TARGETS)

$(TEST_SHARD_TARGETS):
	$(MAKE) --no-print-directory test-shard SPLITS=4 GROUP=$(patsubst test-shard-%,%,$@) TEST_WORKERS=0 WORKER=

test-live:
	DEER_FLOW_RUN_LIVE_TESTS=1 PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run pytest -m live tests/ -v -s

# A test that is still running after five minutes hangs: the slowest takes two.
# pytest then writes the stack of every Python thread and ends its process with
# exit code 1. That fails the job, and the process's remaining tests do not run.
TEST_STALL = -o faulthandler_timeout=300 -o faulthandler_exit_on_timeout=true

test-blocking-io:
	@test -f "$(DURATIONS_FILE)" || \
		(echo "error: $(DURATIONS_FILE) is missing" >&2; exit 1)
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run pytest tests/blocking_io --splits $(SPLITS) --group $(GROUP) --splitting-algorithm least_duration --durations-path=$(DURATIONS_FILE) -v --tb=short $(TEST_STALL)

# Run the backend unit-test suite as one shard of a parallel CI split.
#   SPLITS = total number of shards; GROUP = 1-based shard index.
# Duration-aware: `--file-shard` (tests/support/file_shards.py) cuts the test
# files, in path order, into shards weighed by their recorded wall-clock cost in
# .test_durations, and a shard collects only its own files. Shards only READ that
# file (no --store-durations), so concurrent CI jobs cannot race writes on it.
# Refresh timings when measured imbalance warrants it; reuse existing qualified
# timings where available. Full regeneration is explicit maintenance, not a
# per-change prerequisite.
# `make test-shard SPLITS=4 GROUP=2` runs shard 2 of 4; a bare `make test-shard`
# runs the whole offline suite as a single split; `make test` runs all four shards.
# TEST_WORKERS=4 runs the shard as four pytest processes at once
# (tests/support/shard_workers.py). Each is dealt a part of the shard's files by
# recorded time (WORKER=W runs process W of 4 by hand), has its own PostgreSQL and Redis databases
# (tests/support/worker_services.py), and writes its log and JUnit report to
# TEST_OUTPUT. A fifth process then runs the shard's files that
# tests/alone_files.txt lists, and up to five failed tests each run once more by
# themselves. The unit-test workflow sets 4, for a runner's four cores;
# `make test` already runs four shards at once and always runs each as one
# process.
SPLITS ?= 1
GROUP ?= 1
DURATIONS_FILE ?= .test_durations
TEST_WORKERS ?= 0
TEST_OUTPUT ?= test-results
TEST_SHARD_SELECT = -m "not live and not bundled_extension and not benchmark" --ignore=tests/blocking_io
TEST_SHARD_RUN = --durations-path=$(DURATIONS_FILE) tests/ -v $(TEST_STALL)
test-shard:
	@test -f "$(DURATIONS_FILE)" || \
		(echo "error: $(DURATIONS_FILE) is missing; run 'make test-shard-durations' to regenerate the duration baseline" >&2; exit 1)
ifeq ($(TEST_WORKERS),0)
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run pytest $(TEST_SHARD_SELECT) --file-shard $(GROUP)/$(SPLITS) $(if $(WORKER),--file-workers 4 --file-worker $(WORKER)) $(TEST_SHARD_RUN)
else
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run python tests/support/shard_workers.py --shard $(GROUP)/$(SPLITS) --workers $(TEST_WORKERS) --output "$(TEST_OUTPUT)" --name backend-unit-shard-$(GROUP) -- $(TEST_SHARD_SELECT) $(TEST_SHARD_RUN)
endif

# Regenerate .test_durations from the full offline (non-live, non-blocking-I/O)
# suite so duration-aware sharding reflects real wall-clock cost. Use when
# existing qualified results are insufficient for explicit baseline maintenance.
test-shard-durations:
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run pytest -m "not live and not bundled_extension and not benchmark" --ignore=tests/blocking_io --store-durations --clean-durations --durations-path=$(DURATIONS_FILE) tests/ -q

# Bundled extension examples own their behavior suites; the core shards exclude
# them so an optional example cannot fail an unrelated core PR. The extension CI
# workflow runs this target when an example, the extension contract or the
# bundled tests themselves change.
test-bundled-extensions:
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run pytest -m "bundled_extension and not live" tests/ -q

# Offline checks for benchmark scripts and their fixtures.
test-benchmark:
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run pytest -m "benchmark and not live" tests/test_bench_*.py -q

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check . --fix && uv run ruff format .

detect-blocking-io:
	@PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run python ../scripts/detect_blocking_io_static.py --output ../.deer-flow/blocking-io-findings.json

# Generate a new alembic revision by autogenerating the diff against the live
# ORM models. Usage: make migrate-rev MSG="add foo column to runs"
# The Gateway runs `alembic upgrade head` automatically at startup via
# `bootstrap_schema`, so there is intentionally no `migrate` / `migrate-stamp`
# target -- the single execution path keeps ops mistakes off the table.
# The script builds a fresh temp SQLite at head, then diffs the live models
# against it, so a clean checkout does NOT need a pre-existing ./data/deerflow.db.
migrate-rev:
	@if [ -z "$(MSG)" ]; then echo 'usage: make migrate-rev MSG="describe the change"'; exit 1; fi
	PYTHONPATH=. PYTHONIOENCODING=utf-8 PYTHONUTF8=1 uv run python scripts/_autogen_revision.py "$(MSG)"

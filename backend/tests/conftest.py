"""Test configuration for the backend test suite.

Sets up sys.path and pre-mocks modules that would cause circular import
issues when unit-testing lightweight config/registry code in isolation.
"""

from __future__ import annotations

import gc
import importlib.util
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

# Make 'app' and 'deerflow' importable from any working directory
sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from support.database_twins import pytest_collection_modifyitems, pytest_runtest_makereport  # noqa: E402, F401
from support.file_shards import pytest_addoption, pytest_configure, pytest_ignore_collect, pytest_report_header  # noqa: E402, F401
from support.worker_services import isolate_worker_services  # noqa: E402

# One of several pytest processes on a machine moves to its own PostgreSQL and
# Redis databases here, before any test module reads a service address.
isolate_worker_services()

# Break the circular import chain that exists in production code:
#   deerflow.subagents.__init__
#     -> .executor (SubagentExecutor, SubagentResult)
#       -> deerflow.agents.thread_state
#         -> deerflow.agents.__init__
#           -> lead_agent.agent
#             -> subagent_limit_middleware
#               -> deerflow.subagents.executor  <-- circular!
#
# By injecting a mock for deerflow.subagents.executor *before* any test module
# triggers the import, __init__.py's "from .executor import ..." succeeds
# immediately without running the real executor module.
_executor_mock = MagicMock()
_executor_mock.SubagentExecutor = MagicMock
_executor_mock.SubagentResult = MagicMock
_executor_mock.SubagentStatus = MagicMock
_executor_mock.MAX_CONCURRENT_SUBAGENTS = 3
_executor_mock.get_background_task_result = MagicMock()

sys.modules["deerflow.subagents.executor"] = _executor_mock


@pytest.fixture
def run_lease_clock(monkeypatch):
    """Control run lease timestamps without changing SQLite or PostgreSQL server time."""
    import asyncio
    from datetime import UTC, datetime, timedelta

    from deerflow.persistence.run import sql as run_sql
    from deerflow.runtime.runs import manager as run_manager
    from deerflow.runtime.runs import terminal as run_terminal
    from deerflow.runtime.runs.store import memory
    from deerflow.utils import time as runtime_time

    class ClockType(type):
        def __instancecheck__(cls, instance):
            return isinstance(instance, datetime)

    # Preserve ordinary datetimes when serializing rows and binding SQL values.
    class Clock(datetime, metaclass=ClockType):
        current = datetime.now(UTC)
        fromisoformat = staticmethod(datetime.fromisoformat)

        @classmethod
        def now(cls, tz=None):
            return cls.current.replace(tzinfo=None) if tz is None else cls.current.astimezone(tz)

        @classmethod
        def track_loop(cls):
            # Opt in only for deadline tests. Real time keeps ticking so a stalled
            # worker still times out, even when the test stops advancing the clock.
            loop = asyncio.get_running_loop()
            real_time = loop.time
            start = cls.current
            monkeypatch.setattr(loop, "time", lambda: real_time() + (cls.current - start).total_seconds())

        @classmethod
        async def advance_past(cls, deadline):
            cls.current = deadline + timedelta(milliseconds=50)
            # Queue behind all timers due at the original deadline.
            elapsed = asyncio.Event()
            asyncio.get_running_loop().call_later(0, elapsed.set)
            await elapsed.wait()

    # ``terminal`` judges lease deadlines when HartMesh settles owned terminals.
    for module in (run_manager, run_terminal, memory, run_sql, runtime_time):
        monkeypatch.setattr(module, "datetime", Clock)
    return Clock


@pytest.fixture
def set_launch_db_time(monkeypatch):
    """Advance the database clock for launch leases independently of the poll timestamp."""
    from datetime import timedelta

    from sqlalchemy import literal

    from deerflow.persistence.scheduled_task_runs import sql

    def set_time(now):
        monkeypatch.setattr(sql, "_launch_lease_time", lambda session, *, seconds_from_now=0: literal(now + timedelta(seconds=seconds_from_now)))

    return set_time


@pytest.fixture()
def provisioner_module():
    """Load docker/provisioner/app.py as an importable test module.

    Shared by test_provisioner_kubeconfig and test_provisioner_pvc_volumes so
    that any change to the provisioner entry-point path or module name only
    needs to be updated in one place.
    """
    repo_root = Path(__file__).resolve().parents[2]
    module_path = repo_root / "docker" / "provisioner" / "app.py"
    spec = importlib.util.spec_from_file_location("provisioner_app_test", module_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    previous_module = sys.modules.get(spec.name)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        module.THREAD_STORAGE_GATEWAY_SHARED_ROOT = "hostPath"
        yield module
    finally:
        if previous_module is None:
            sys.modules.pop(spec.name, None)
        else:
            sys.modules[spec.name] = previous_module


# ---------------------------------------------------------------------------
# Auto-set user context for every test unless marked no_auto_user
# ---------------------------------------------------------------------------
#
# Repository methods read ``user_id`` from a contextvar by default
# (see ``deerflow.runtime.user_context``). Without this fixture, every
# pre-existing persistence test would raise RuntimeError because the
# contextvar is unset. The fixture sets a default test user on every
# test; tests that explicitly want to verify behaviour *without* a user
# context should mark themselves ``@pytest.mark.no_auto_user``.


@pytest.fixture(autouse=True)
def _reset_sandbox_authz_config_state():
    """Reset the process-global authorization-config flag between tests.

    Several suites exercise the real ``safe_app_config()`` with an
    authorization-enabled config, while config-less suites rely on its no-op
    branch. Reset the flag for every test so collection order and pytest shard
    ordering cannot leak authorization state across modules.
    """
    from deerflow.authz import sandbox_authz

    sandbox_authz._authorization_config_loaded = False
    yield
    sandbox_authz._authorization_config_loaded = False


PRODUCT_LOGGERS = ("deerflow", "app")


@pytest.fixture(autouse=True, scope="module")
def _default_product_log_levels():
    """A Gateway that starts inside a test sets the levels of these loggers for the whole process.

    Each file starts from the default. This stands before a Gateway that the file shares, whose level then holds.
    """
    for name in PRODUCT_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)


@pytest.fixture(autouse=True)
def _keep_product_log_levels():
    """Levels that one test sets do not reach the next."""
    levels = {name: logging.getLogger(name).level for name in PRODUCT_LOGGERS}
    yield
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)


@pytest.fixture(autouse=True)
def _forget_closed_database():
    """That a database was open and is closed is process-global: the next test never had one."""
    from deerflow.persistence import engine

    engine._closed = False
    yield
    engine._closed = False


@pytest.fixture(autouse=True)
def _forget_user_store():
    """``app.gateway.deps`` keeps the user store of the first database it saw, for the whole process: no test leaves its own behind.

    Afterwards, not before: a fixture that a whole file shares is set up before this one, and may have one of its own.
    """
    yield
    if (deps := sys.modules.get("app.gateway.deps")) is not None:
        deps._cached_repo = deps._cached_local_provider = None


@pytest.fixture(autouse=True)
def _forget_company_keys():
    """The held company keys, states and choices are process-global: no test sees another's."""
    from deerflow.config import company_keys, key_states, model_choices

    company_keys.forget()
    key_states.forget_states()
    model_choices.forget_choices()
    yield
    company_keys.forget()
    key_states.forget_states()
    model_choices.forget_choices()


@pytest.fixture(autouse=True)
def _forget_run_findings():
    """What runs found is process-global and kept by run id: a test that reuses an id sees nothing of another's."""
    from deerflow.models import run_findings

    with run_findings._registry_lock:
        run_findings._registry.clear()
        run_findings._released.clear()
    yield
    with run_findings._registry_lock:
        run_findings._registry.clear()
        run_findings._released.clear()


@pytest.fixture(autouse=True)
def _reset_skill_storage_singleton():
    """Reset the SkillStorage singleton between tests to prevent cross-test contamination."""
    try:
        from deerflow.skills.storage import reset_skill_storage
    except ImportError:
        yield
        return
    reset_skill_storage()
    try:
        yield
    finally:
        reset_skill_storage()


@pytest.fixture(autouse=True)
def _reset_frozen_checkpoint_channel_mode(monkeypatch):
    """Reset the process-global frozen checkpoint channel mode between tests.

    Production treats ``checkpoint_channel_mode`` (and the delta
    ``snapshot_frequency`` frozen alongside it) as restart-required: the
    first client/app freezes it for the process. The test suite builds many
    clients and apps with different modes in one process, so the freeze must
    not leak across tests. Mirrors the per-test ``monkeypatch.setattr``
    resets already used in test_client.py / test_lead_agent_model_resolution.py.
    """
    from deerflow.runtime import checkpoint_mode

    monkeypatch.setattr(checkpoint_mode, "_frozen_checkpoint_channel_mode", None)
    monkeypatch.setattr(checkpoint_mode, "_frozen_checkpoint_snapshot_frequency", None)
    yield


@pytest.fixture(autouse=True)
def _restore_title_config_singleton():
    """Reset ``_title_config`` to its pristine default after every test.

    ``AppConfig.from_file()`` writes the on-disk ``title`` block into the
    module-level singleton (``config/app_config.py`` calls
    ``load_title_config_from_dict``). Any test that loads the real
    ``config.yaml`` therefore leaves the singleton in a state that
    ``test_title_middleware_core_logic.py`` does not expect; that suite
    relies on the pristine ``TitleConfig()`` default (``enabled=True``).
    We restore the default after every test so test files stay
    independent regardless of order.
    """
    try:
        from deerflow.config.title_config import reset_title_config
    except ImportError:
        yield
        return

    try:
        yield
    finally:
        reset_title_config()


@pytest.fixture(scope="module", autouse=True)
def _give_memory_config_back():
    """Give the next test file the memory settings this one found.

    ``AppConfig.from_file()`` writes them into the process, so a file that starts a Gateway
    without memory would switch it off for every file after it. By file and not by test: a
    Gateway that a file starts once for all its tests keeps its settings until the last one.
    """
    from deerflow.config import memory_config

    before = memory_config._memory_config
    yield
    memory_config.set_memory_config(before)


@pytest.fixture(scope="session", autouse=True)
def _formats_of_pytests_handlers():
    """The format pytest gave each of its own log handlers, read before anything can change it."""
    return {handler: handler.formatter for handler in logging.root.handlers if type(handler).__module__ == "_pytest.logging"}


@pytest.fixture(autouse=True)
def _give_root_log_handlers_back(_formats_of_pytests_handlers):
    """Give the root logger its handlers, and them their filters and format, back after every test.

    ``caplog`` reads one handler that hangs there for the whole process. A test
    that sets the product's logging up puts the redaction filter on it, and
    every later test would read rewritten lines; the format it sets reads a
    field that only the filter beside it fills in, so one without the other
    fails every later line. pytest puts no filter on its handlers, so theirs
    go, and its own format comes back, even when a module's fixture came before
    this one.
    """
    own = _formats_of_pytests_handlers
    before = [(handler, [] if handler in own else handler.filters[:], own.get(handler, handler.formatter)) for handler in logging.root.handlers]
    yield
    for handler, filters, formatter in before:
        if handler.filters != filters:
            handler.filters[:] = filters
        if handler.formatter is not formatter:
            handler.setFormatter(formatter)
    handlers = [handler for handler, *_ in before]
    if set(logging.root.handlers) != set(handlers):
        logging.root.handlers[:] = handlers


@pytest.fixture(autouse=True)
def _isolate_trace_context():
    """Give every test an unbound request trace context.

    Entry points bind a trace id unconditionally, and ``ensure_trace_id()``
    binds one for the remainder of whatever context it is called in. pytest
    runs the whole session in a single context, so without this reset one
    test's trace would leak into the next and quietly satisfy assertions
    about ids the test under exercise never bound.
    """
    from deerflow.trace_context import bind_trace_id, reset_trace_id

    token = bind_trace_id(None)
    try:
        yield
    finally:
        reset_trace_id(token)


@pytest.fixture(autouse=True)
def _give_telegram_presses_time(request, monkeypatch):
    """Let a button press outlast a busy test machine.

    The product gives a press two seconds and answers a slower one with "try
    again", without its effect. A test that presses a button beside three other
    pytest processes can need longer, and then misses what the press creates.
    A test about the limit sets its own.
    """
    if request.path.name.startswith("test_telegram_"):
        from app.telegram_bots import callbacks

        monkeypatch.setattr(callbacks, "PRESS_TIMEOUT_SECONDS", 30.0)


@pytest.fixture(autouse=True)
def _auto_user_context(request):
    """Inject a default ``test-user-autouse`` into the contextvar.

    Opt-out via ``@pytest.mark.no_auto_user``. Uses lazy import so that
    tests which don't touch the persistence layer never pay the cost
    of importing runtime.user_context.
    """
    if request.node.get_closest_marker("no_auto_user"):
        yield
        return

    try:
        from deerflow.runtime.user_context import (
            reset_current_user,
            set_current_user,
        )
    except ImportError:
        yield
        return

    user = SimpleNamespace(id="test-user-autouse", email="test@local")
    token = set_current_user(user)
    try:
        yield
    finally:
        reset_current_user(token)


@pytest.fixture(autouse=True)
def _no_remembered_protocol_forms():
    """A stub can get the port that a stub of another protocol form had before."""
    yield
    if (module := sys.modules.get("deerflow.mcp.wire")) is not None:
        module.forms.clear()


def _settle_heap() -> None:
    gc.collect()
    gc.freeze()


def pytest_collection_finish() -> None:
    # A full GC pass holds the GIL throughout, and what collection built stays referenced to
    # the end of the session, deselected items included. On CI a pass cost about two seconds,
    # landing wherever allocation put it: inside a test, against that test's own deadlines.
    _settle_heap()
    threshold0, threshold1, _ = gc.get_threshold()
    gc.set_threshold(threshold0, threshold1, 1_000_000)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    result = yield
    # Full passes run here, where no test's clock is running.
    if gc.get_count()[2] >= 200:
        _settle_heap()
    return result


@pytest.fixture(scope="session")
def ci_marked_modules() -> dict[str, set[str]]:
    """Discover both CI selections in one pass per pytest session."""
    import ast
    import unicodedata

    tests_dir = Path(__file__).resolve().parent
    marked = {"benchmark": set(), "bundled_extension": set()}
    for path in tests_dir.rglob("test_*.py"):
        source = path.read_text(encoding="utf-8")
        # CI can run the checks in separate processes. Skip parsing non-candidates
        # in each one, accounting for Python's NFKC normalization of identifiers.
        if "pytestmark" not in unicodedata.normalize("NFKC", source):
            continue
        for node in ast.parse(source, filename=str(path)).body:
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets):
                # Check only the pytestmark value so marker names in unrelated strings don't count.
                value = ast.dump(node.value)
                for marker, modules in marked.items():
                    if marker in value:
                        modules.add(path.relative_to(tests_dir).as_posix())
    return marked


@pytest.fixture(autouse=True)
def _forget_failed_memory_build():
    """A memory backend that failed to build is kept for the process: the next test tries anew."""
    yield
    manager = sys.modules.get("deerflow.agents.memory.manager")
    if manager is not None:
        manager._failed_build = None

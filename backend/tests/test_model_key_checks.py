"""Probing keys, harness side: requesting a probe, the sender the Gateway installs, and ``before_run``.

Read over configurations from ``test_model_line``'s ``lists``. The worker,
the probe's own call over a socket, the administrators' route and the
operator command are covered in ``test_model_key_check_runs`` and
``test_model_key_check_commands``.
"""

from __future__ import annotations

import asyncio
import itertools
import threading
from concurrent.futures import Future
from concurrent.futures import wait as concurrent_wait
from datetime import UTC, datetime, timedelta

import pytest
from test_model_line import key, lists, row  # noqa: F401 -- fixture

from deerflow.config import key_states
from deerflow.config.company_keys import KeyRef
from deerflow.config.key_states import CheckOutcome, CheckTarget, KeyState

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
_versions = itertools.count(1)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    key_states.forget_states()
    key_states.reset_check_receiver()
    monkeypatch.setattr(key_states, "clock", lambda: NOW)
    yield
    key_states.reset_check_receiver()
    key_states.forget_states()


def state(subject: KeyRef, kind: str = "at_limit", *, model: str | None = None, due_in: int = 0) -> KeyState:
    return KeyState(key=subject, model=model, kind=kind, provider="openai", began_at=NOW - timedelta(minutes=10), wait=10, due_at=NOW + timedelta(minutes=due_in))


def seed(*states: KeyState):
    from deerflow.config.app_config import get_app_config

    assert key_states.hold_states(states, version=next(_versions))
    return get_app_config()


class Receiver:
    """Records each target; its checks end when the test says, with the outcome it says."""

    def __init__(self) -> None:
        self.targets: list[CheckTarget] = []
        self.futures: list[Future] = []

    def __call__(self, target: CheckTarget) -> Future:
        future: Future = Future()
        self.targets.append(target)
        self.futures.append(future)
        return future

    def finish(self, works: bool = True) -> None:
        for future in self.futures:
            if not future.done():
                future.set_result(CheckOutcome(works=works, kind=None if works else "at_limit", at=NOW))


def target(subject: KeyRef, purpose: str = "confirm") -> CheckTarget:
    return CheckTarget(key=subject, model="model-alpha", entry="alpha", row="alpha", purpose=purpose, kind="at_limit")


# ── asking for a check ────────────────────────────────────────────────────────


def test_with_no_receiver_nothing_is_asked():
    assert key_states.request_check(target(KeyRef("provider", "ALPHA_KEY"))) is None
    assert key_states.checking() is False


def test_a_key_has_one_check_in_flight_and_a_second_request_joins_it():
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    alpha = KeyRef("provider", "ALPHA_KEY")

    first = key_states.request_check(target(alpha))
    again = key_states.request_check(target(alpha))
    other = key_states.request_check(target(KeyRef("company", "co")))

    assert first is again and other is not first
    assert [t.key for t in receiver.targets] == [alpha, KeyRef("company", "co")]
    receiver.finish()
    # Once it has ended, the next request is a check of its own.
    assert key_states.request_check(target(alpha)) is not first
    assert len(receiver.targets) == 3


def test_a_receiver_that_fails_leaves_nothing_in_flight():
    def broken(_target):
        raise RuntimeError("no loop")

    key_states.set_check_receiver(broken)
    assert key_states.request_check(target(KeyRef("provider", "ALPHA_KEY"))) is None
    assert key_states.checks_in_flight() == []


def test_requests_from_a_worker_thread_and_a_second_event_loop_reach_one_sender_loop():
    """The receiver sends each check to one loop of its own, as the Gateway's does; callers are a thread and a subagent's loop."""
    loop = asyncio.new_event_loop()
    serving = threading.Thread(target=loop.run_forever, daemon=True)
    serving.start()
    seen: list[threading.Thread] = []

    async def check(target: CheckTarget) -> CheckOutcome:
        seen.append(threading.current_thread())
        return CheckOutcome(works=True, kind=None, at=NOW)

    key_states.set_check_receiver(lambda target: asyncio.run_coroutine_threadsafe(check(target), loop))
    try:
        results = []
        caller = threading.Thread(target=lambda: results.append(key_states.request_check(target(KeyRef("provider", "A"))).result(5)))
        caller.start()
        caller.join(5)

        async def from_a_loop():
            return await asyncio.wrap_future(key_states.request_check(target(KeyRef("provider", "B"))))

        results.append(asyncio.run(from_a_loop()))

        assert [outcome.works for outcome in results] == [True, True]
        assert seen == [serving, serving]
    finally:
        loop.call_soon_threadsafe(loop.stop)
        serving.join(5)
        loop.close()


def _probe(subject: KeyRef, purpose: str, model: str, kind: str | None = "at_limit", **seen) -> CheckTarget:
    return CheckTarget(key=subject, model=model, entry=model, row=model, purpose=purpose, kind=kind, **seen)


def test_rechecks_of_a_used_up_key_share_one_probe_whichever_model_they_go_to():
    shared = KeyRef("provider", "SHARED_KEY")
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    key_states.hold_states([state(shared)], version=next(_versions))

    first = key_states.request_check(_probe(shared, "due", "model-alpha"))
    second = key_states.request_check(_probe(shared, "due", "model-beta"))

    assert first is second and len(receiver.targets) == 1


def test_an_administrators_check_of_one_model_never_takes_another_models_probe():
    shared = KeyRef("provider", "SHARED_KEY")
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    key_states.hold_states([state(shared)], version=next(_versions))

    due = key_states.request_check(_probe(shared, "due", "model-alpha"))
    asked = key_states.request_check(_probe(shared, "asked", "model-beta"))
    same_model = key_states.request_check(_probe(shared, "asked", "model-alpha"))

    assert asked is not due and same_model is due
    assert [(t.model, t.purpose) for t in receiver.targets] == [("model-alpha", "due"), ("model-beta", "asked")]


def test_a_recheck_asked_for_after_another_probe_moved_the_entry_on_is_not_sent():
    shared = KeyRef("provider", "SHARED_KEY")
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    key_states.hold_states([state(shared)], version=next(_versions))
    stale = _probe(shared, "due", "model-alpha", seen=NOW)
    # Another probe of the same pause landed: the entry now waits twice as long.
    key_states.hold_states([state(shared, due_in=20)], version=next(_versions))

    assert key_states.request_check(stale) is None
    assert receiver.targets == []


def test_an_unsigned_refusal_sends_one_probe_per_key_in_ten_minutes(monkeypatch):
    plain = KeyRef("provider", "PLAIN_KEY")
    moment = [NOW]
    monkeypatch.setattr(key_states, "clock", lambda: moment[0])
    receiver = Receiver()
    key_states.set_check_receiver(receiver)

    assert key_states.request_check(_probe(plain, "unsigned", "model-plain", kind=None)) is not None
    receiver.finish(works=False)
    moment[0] = NOW + timedelta(minutes=9)
    assert key_states.request_check(_probe(plain, "unsigned", "model-plain", kind=None)) is None
    # Another key is its own.
    assert key_states.request_check(_probe(KeyRef("provider", "OTHER_KEY"), "unsigned", "model-other", kind=None)) is not None
    moment[0] = NOW + timedelta(minutes=10)
    assert key_states.request_check(_probe(plain, "unsigned", "model-plain", kind=None)) is not None
    assert [t.key for t in receiver.targets] == [plain, KeyRef("provider", "OTHER_KEY"), plain]


@pytest.mark.parametrize("how", ["not built", "sender failed", "not handed over"])
def test_an_unsigned_check_that_sent_nothing_does_not_hold_back_the_next(lists, how, monkeypatch):  # noqa: F811
    """Only a check that reached the model provider starts the key's ten minutes.

    "not built" goes through the Gateway's own sender (``model_checks.register``):
    the entry the check names is not in its configuration, so nothing is sent.
    """
    from app.gateway.provider_keys import model_checks

    plain = KeyRef("provider", "PLAIN_KEY")
    config = lists.configure(row("first", "FIRST_KEY"))
    loop = asyncio.new_event_loop()
    serving = threading.Thread(target=loop.run_forever, daemon=True)
    serving.start()
    sent: list[CheckTarget] = []
    try:
        if how == "not built":
            model_checks.register(loop, sessions=None)
            monkeypatch.setattr(model_checks, "_sessions", lambda: None)
        else:

            def receiver(target: CheckTarget) -> Future:
                sent.append(target)
                if how == "not handed over":
                    raise RuntimeError("the sender's loop is closed")
                future: Future = Future()
                future.set_exception(RuntimeError("the check failed before it was sent"))
                return future

            key_states.set_check_receiver(receiver)
        unsigned = CheckTarget(key=plain, model="model-gone", entry="gone", row="gone", purpose="unsigned", config=config)

        first = key_states.request_check(unsigned)
        if first is not None:
            concurrent_wait([first], timeout=10)
        again = key_states.request_check(unsigned)
        if again is not None:
            concurrent_wait([again], timeout=10)

        if how == "not built":
            assert again is not None and again.result().code == "not_built_entry"
        else:
            # Handed to the sender again, within the ten minutes.
            assert len(sent) == 2
    finally:
        model_checks.unregister()
        key_states.reset_check_receiver()
        loop.call_soon_threadsafe(loop.stop)
        serving.join(5)
        loop.close()


# ── at the start of a run ─────────────────────────────────────────────────────


def test_nothing_due_asks_nothing(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(KeyRef("provider", "ALPHA_KEY"), due_in=5))

    assert key_states.before_run(config, "alpha") is None
    assert receiver.targets == []


def test_an_overdue_key_is_probed_on_its_earliest_row_while_the_run_proceeds(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "SHARED_KEY"), row("beta", "SHARED_KEY"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(KeyRef("provider", "SHARED_KEY")))

    # "first" still answers: nobody waits.
    assert key_states.before_run(config, "first") is None
    (sent,) = receiver.targets
    assert (sent.key, sent.row, sent.entry, sent.model, sent.purpose, sent.kind) == (KeyRef("provider", "SHARED_KEY"), "alpha", "alpha", "model-alpha", "due", "at_limit")
    # Thirty more runs while it is in flight start no other.
    for _ in range(30):
        key_states.before_run(config, "beta")
    assert len(receiver.targets) == 1


def test_a_keys_recheck_skips_a_row_whose_model_is_held_through_that_key(lists):  # noqa: F811
    """A model held ``gone`` through the key would answer the probe about itself, never about the key."""
    shared = KeyRef("provider", "SHARED_KEY")
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "SHARED_KEY"), row("beta", "SHARED_KEY"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(shared), state(shared, "gone", model="model-alpha", due_in=60))

    assert key_states.before_run(config, "first") is None
    (sent,) = receiver.targets
    assert (sent.key, sent.row, sent.model, sent.kind) == (shared, "beta", "model-beta", "at_limit")
    # So does an administrator's "Check again" on the key.
    (asked,) = key_states.targets_asked(config.without_states(), state(shared), key_states.held_states())
    assert (asked.row, asked.model) == ("beta", "model-beta")


def test_a_run_waiting_on_a_keys_recheck_has_it_sent_through_a_model_not_held(lists):  # noqa: F811
    shared = KeyRef("provider", "SHARED_KEY")
    lists.configure(*(row(name, "SHARED_KEY") for name in ("r1", "r2", "r3")))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(shared), state(shared, "gone", model="model-r1", due_in=60))

    waiting = key_states.before_run(config, "r1")

    assert waiting is not None
    (sent,) = receiver.targets
    assert (sent.row, sent.model, sent.kind, sent.purpose) == ("r2", "model-r2", "at_limit", "due")


def test_a_key_whose_every_model_is_held_through_it_is_rechecked_on_its_first_row(lists):  # noqa: F811
    """Nothing to skip to: the key's own state still needs a recheck, through its first row."""
    shared = KeyRef("provider", "SHARED_KEY")
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "SHARED_KEY"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(shared), state(shared, "gone", model="model-alpha", due_in=60))

    key_states.before_run(config, "first")

    (sent,) = receiver.targets
    assert (sent.row, sent.model, sent.kind) == ("alpha", "model-alpha", "at_limit")


def test_a_per_model_entry_is_probed_on_its_own_model_and_key(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"), row("beta", "BETA_KEY"))
    lists.hold(key("co", 1, "model-alpha", "model-beta"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(KeyRef("company", "co"), "not_answering", model="model-beta"))

    key_states.before_run(config, "first")

    (sent,) = receiver.targets
    assert (sent.key, sent.model, sent.row, sent.entry) == (KeyRef("company", "co"), "model-beta", "beta", "beta~co")
    # Named in the configuration with no state, where the check builds it.
    assert sent.config.state_of(sent.entry) is None


# ── what an administrator's "Check again" probes ──────────────────────────────


def test_check_again_on_a_models_entry_probes_that_model_through_each_key_of_its_row(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"), row("beta", "BETA_KEY"))
    lists.hold(key("co", 1, "model-alpha", "model-beta"), key("co2", 2, "model-beta"))
    asked = state(KeyRef("company", "co"), "not_answering", model="model-beta")
    beside = state(KeyRef("provider", "BETA_KEY"), "not_answering", model="model-beta")
    elsewhere = state(KeyRef("provider", "ALPHA_KEY"), "not_answering", model="model-alpha")
    config = seed(asked, beside, elsewhere).without_states()

    targets = key_states.targets_asked(config, asked, key_states.held_states())

    assert [(t.key, t.model, t.row, t.purpose) for t in targets] == [
        (KeyRef("company", "co"), "model-beta", "beta", "asked"),
        (KeyRef("provider", "BETA_KEY"), "model-beta", "beta", "asked"),
        (KeyRef("company", "co2"), "model-beta", "beta", "asked"),
    ]
    # Only what is held for that model through a key can be closed by its probe.
    assert [t.kind for t in targets] == ["not_answering", "not_answering", None]


def test_a_key_wide_entry_is_rechecked_alone_on_its_key(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    lists.hold(key("co", 1, "model-alpha"))
    asked = state(KeyRef("provider", "ALPHA_KEY"))
    config = seed(asked).without_states()

    (only,) = key_states.targets_asked(config, asked, key_states.held_states())

    assert (only.key, only.model, only.row, only.kind) == (KeyRef("provider", "ALPHA_KEY"), "model-alpha", "alpha", "at_limit")
    assert key_states.targets_asked(config, state(KeyRef("provider", "GONE_KEY")), key_states.held_states()) == []


def test_a_run_with_every_stand_in_blocked_holds_for_an_overdue_probe(lists):  # noqa: F811
    names = [f"r{n}" for n in range(1, 8)]
    lists.configure(*(row(name, "SHARED_KEY") for name in names))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(KeyRef("provider", "SHARED_KEY")))

    waiting = key_states.before_run(config, "r3")

    assert waiting is not None and not waiting.done()
    (sent,) = receiver.targets
    # The row asked, since it is due.
    assert (sent.row, sent.entry, sent.purpose) == ("r3", "r3", "due")
    receiver.finish()
    assert waiting.result(1).works


def test_with_nothing_due_a_run_that_cannot_be_answered_does_not_wait(lists):  # noqa: F811
    names = [f"r{n}" for n in range(1, 4)]
    lists.configure(*(row(name, "SHARED_KEY") for name in names))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(KeyRef("provider", "SHARED_KEY"), due_in=3))

    assert key_states.before_run(config, "r1") is None
    assert receiver.targets == []


def test_where_the_row_asked_is_not_due_the_first_due_place_of_its_line_is_checked(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"), row("beta", "BETA_KEY"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(
        state(KeyRef("provider", "ALPHA_KEY"), due_in=5),
        state(KeyRef("provider", "FIRST_KEY"), due_in=5),
        state(KeyRef("provider", "BETA_KEY")),
    )

    waiting = key_states.before_run(config, "alpha")

    assert waiting is not None
    (sent,) = receiver.targets
    assert (sent.key, sent.row) == (KeyRef("provider", "BETA_KEY"), "beta")


def test_a_run_with_a_free_stand_in_proceeds_past_an_overdue_probe(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(KeyRef("provider", "ALPHA_KEY")))

    assert key_states.before_run(config, "alpha") is None
    assert [t.key for t in receiver.targets] == [KeyRef("provider", "ALPHA_KEY")]


def test_a_message_naming_no_row_is_read_as_asking_the_default(lists):  # noqa: F811
    lists.configure(row("first", "SHARED_KEY"), row("alpha", "SHARED_KEY"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(KeyRef("provider", "SHARED_KEY")))

    assert key_states.before_run(config, None) is not None
    assert receiver.targets[0].row == "first"


# ── the run's configuration after admission ───────────────────────────────────


def _after_admission(app_config, *, instance: bool = False):
    from dataclasses import replace

    from deerflow.runtime.runs import worker

    ctx = worker.RunContext(checkpointer=None, app_config=app_config)
    if instance:
        ctx = replace(ctx, agent_execution=object())
    return asyncio.run(worker._checked_before_run(ctx, {"configurable": {"model_name": "alpha"}})).app_config


def test_a_run_is_built_without_a_state_that_ended_after_its_configuration_was_read(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    key_states.set_check_receiver(Receiver())
    read_before = seed(state(KeyRef("provider", "ALPHA_KEY"), due_in=5))
    assert not read_before.answers("alpha")
    key_states.forget_states()

    assert _after_admission(read_before).answers("alpha")


def test_an_agent_instances_configuration_is_laid_again_and_keeps_its_own_skills(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    key_states.set_check_receiver(Receiver())
    with_state = seed(state(KeyRef("provider", "ALPHA_KEY"), due_in=5))
    scoped = with_state.model_copy(update={"skills": with_state.skills.model_copy(update={"container_path": "/mnt/instance-skills"})})
    key_states.forget_states()

    built = _after_admission(scoped, instance=True)

    assert built.answers("alpha")
    assert built.skills.container_path == "/mnt/instance-skills"


def test_a_run_waits_for_a_check_no_longer_than_its_own_bound(lists, monkeypatch):  # noqa: F811
    """A check that never lands (its sender stuck past its own limit) holds a run only so long."""
    import time

    names = [f"r{n}" for n in range(1, 3)]
    lists.configure(*(row(name, "SHARED_KEY") for name in names))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    config = seed(state(KeyRef("provider", "SHARED_KEY")))
    monkeypatch.setattr(key_states, "BEFORE_RUN_WAIT_SECONDS", 0.2, raising=False)
    from deerflow.runtime.runs import worker

    started = time.monotonic()
    ctx = asyncio.run(asyncio.wait_for(worker._checked_before_run(worker.RunContext(checkpointer=None, app_config=config), {"configurable": {"model_name": "r1"}}), 10))

    assert ctx.app_config is not None and time.monotonic() - started < 5
    # The check itself goes on for the runs after this one.
    assert len(receiver.futures) == 1 and not receiver.futures[0].cancelled()


def test_a_custom_agents_own_model_is_the_row_its_run_waits_for(lists, monkeypatch):  # noqa: F811
    """A message that names no model, to an agent with a model of its own: that model's line decides whether the run waits."""
    from deerflow.config.agents_config import AgentConfig
    from deerflow.runtime.runs import worker

    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    receiver = Receiver()
    key_states.set_check_receiver(receiver)
    # Both rows are due: the run awaits the check of the row it asks, and that one is sent first.
    config = seed(state(KeyRef("provider", "ALPHA_KEY")), state(KeyRef("provider", "FIRST_KEY")))
    monkeypatch.setattr("deerflow.config.agents_config.load_agent_config", lambda name, user_id=None: AgentConfig(name=name, model="alpha") if name == "writer" else None)

    assert asyncio.run(asyncio.wait_for(_held_for_a_check(worker, config, {"configurable": {"agent_name": "writer"}}), 10))
    assert receiver.targets[0].row == "alpha"
    # A model the message names still comes first.
    assert worker._row_asked({"configurable": {"agent_name": "writer", "model_name": "first"}}, None) == "first"


@pytest.mark.parametrize("source", ["instance", "mcp task"])
def test_an_agent_instances_or_mcp_tasks_own_model_is_the_row_asked(monkeypatch, source):
    """Read where the lead agent reads them: an instance's adopted definition, or the agent an MCP task was admitted as."""
    from types import SimpleNamespace

    from deerflow.agent_instances.contract import DefinitionSnapshot
    from deerflow.config.agents_config import AgentConfig
    from deerflow.mcp.agent_auth import AGENT_AUTH_CONTEXT_KEY, AgentMcpAuthority
    from deerflow.runtime.runs import worker

    def no_file(name, user_id=None):
        raise AssertionError("the agent's file is not read for this run")

    monkeypatch.setattr("deerflow.config.agents_config.load_agent_config", no_file)
    settings = {"name": "writer", "model": "alpha"}
    if source == "instance":
        execution = SimpleNamespace(definition=DefinitionSnapshot.capture(owner_id="owner-1", config=settings, soul=""))
        asked, given = {"configurable": {"agent_name": "writer"}}, execution
    else:
        authority = AgentMcpAuthority(user_id="owner-1", references=(), definition_json=AgentConfig.model_validate(settings).model_dump_json())
        asked, given = {"configurable": {"agent_name": "writer"}, "context": {AGENT_AUTH_CONTEXT_KEY: authority}}, None

    assert worker._row_asked(asked, given) == "alpha"
    # A bootstrap run reads no agent: its row is the default.
    assert worker._row_asked({**asked, "configurable": {"agent_name": "writer", "is_bootstrap": True}}, None) is None


async def _held_for_a_check(worker, config, asked) -> bool:
    """Whether the worker's run of *asked* holds for a check; it is stopped once it does."""
    task = asyncio.create_task(worker._checked_before_run(worker.RunContext(checkpointer=None, app_config=config), asked))
    await asyncio.sleep(0.3)
    held = not task.done()
    task.cancel()
    return held


def test_outside_the_gateway_the_runs_configuration_is_left_as_given(lists):  # noqa: F811
    config = lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))

    assert _after_admission(config) is config

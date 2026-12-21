"""Keys and models in a state: what the harness holds, and what the list a run uses makes of it.

Every configuration is the product's own, read by ``get_app_config()`` from a
configuration file, with company keys held as the Gateway holds them
(``test_model_line``'s ``lists``). States are held here directly through the
harness's holder (``key_states.hold_states``); the tests that seed them
through the Gateway's own write path are in ``test_model_key_state_store``.
"""

from __future__ import annotations

import asyncio
import itertools
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from test_model_line import key, line, lists, row  # noqa: F401 -- fixture

from deerflow.config import key_states
from deerflow.config.app_config import get_app_config
from deerflow.config.company_keys import KeyRef
from deerflow.config.key_states import KeyState
from deerflow.models.factory import create_chat_model
from deerflow.models.unanswered import ModelUnanswered, UnansweredChatModel

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
_versions = itertools.count(1)


def state(subject: KeyRef, kind: str = "at_limit", *, model: str | None = None, wait: int = 10) -> KeyState:
    return KeyState(key=subject, model=model, kind=kind, provider="openai", began_at=NOW, wait=wait, due_at=NOW + timedelta(minutes=wait))


def seed(*states: KeyState):
    assert key_states.hold_states(states, version=next(_versions))
    return get_app_config()


@pytest.fixture(autouse=True)
def _no_states():
    key_states.forget_states()
    yield
    key_states.forget_states()


# ── the holder ────────────────────────────────────────────────────────────────


def test_held_states_are_swapped_whole_and_an_earlier_read_cannot_put_one_back():
    one = state(KeyRef("provider", "ONE_KEY"))
    assert key_states.hold_states([one], version=5)
    assert not key_states.hold_states([], version=4)
    assert key_states.held_states().by_subject == {one.subject: one}
    assert key_states.held_states().version == 5

    key_states.forget_states()
    assert key_states.held_states().by_subject == {}


def test_a_keys_own_state_comes_before_a_state_of_one_of_its_models():
    subject = KeyRef("company", "co")
    own, of_model = state(subject), state(subject, "not_answering", model="model-a")

    both = key_states.States({own.subject: own, of_model.subject: of_model}, 1)
    assert key_states.blocking(both, subject, "model-a") is own
    only_model = key_states.States({of_model.subject: of_model}, 1)
    assert key_states.blocking(only_model, subject, "model-a") is of_model
    assert key_states.blocking(only_model, subject, "model-b") is None
    assert key_states.blocking(only_model, KeyRef("company", "other"), "model-a") is None


def test_a_wait_starts_at_first_and_doubles_up_to_the_longest():
    pack = key_states.try_again_in_force(SimpleNamespace(model_policy={}))
    waits = [key_states.first_wait("not_answering", pack)]
    for _ in range(4):
        waits.append(key_states.next_wait("not_answering", waits[-1], pack))
    assert waits == [2, 4, 8, 15, 15]
    assert (key_states.first_wait("at_limit", pack), key_states.next_wait("at_limit", 40, pack)) == (10, 60)
    assert (key_states.first_wait("refused", pack), key_states.first_wait("gone", pack)) == (60, 60)

    customer = key_states.try_again_in_force(SimpleNamespace(model_policy={"try_again": {"not_answering": {"first": 5, "longest": 5}}}))
    assert key_states.first_wait("not_answering", customer) == 5
    assert key_states.next_wait("not_answering", 5, customer) == 5
    # Another state keeps the pack's times; a wait reached under longer lists is held to the longest now.
    assert key_states.first_wait("at_limit", customer) == 10
    assert key_states.capped("not_answering", 15, customer) == 5


# ── the list a run uses ───────────────────────────────────────────────────────


def test_a_marked_key_leaves_every_line_while_its_row_stays_listed(lists):  # noqa: F811
    before = lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"), row("beta", "BETA_KEY"))
    config = seed(state(KeyRef("provider", "ALPHA_KEY")))

    assert [model.name for model in config.rows()] == ["first", "alpha", "beta"]
    assert line(config, "first") == ["beta"]
    assert line(config, "beta") == ["first"]
    assert (config.answers("alpha"), config.answers("first"), config.answers("beta")) == (False, True, True)
    assert config.state_of("alpha").kind == "at_limit"
    # The line before states is kept beside the line in force.
    assert config.full_line_of("first") == line(before, "first") == ["alpha", "beta"]
    assert config.full_line_of("beta") == line(before, "beta")


def test_a_rows_name_goes_to_its_first_key_in_no_state(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    before = lists.hold(key("co", 1, "model-alpha"))
    assert before.key_ref_of("alpha") == KeyRef("provider", "ALPHA_KEY")
    assert line(before, "alpha") == ["alpha~co", "first"]

    config = seed(state(KeyRef("provider", "ALPHA_KEY")))

    assert config.key_ref_of("alpha") == KeyRef("company", "co")
    assert config.get_model_config("alpha").model_extra["api_key"] == "co-secret"
    assert config.key_ref_of("alpha~provider") == KeyRef("provider", "ALPHA_KEY")
    assert config.answers("alpha") is True
    assert line(config, "alpha") == ["first"]
    assert line(config, "first") == ["alpha"]
    assert config.entry_for("alpha", KeyRef("company", "co")) == "alpha"
    assert config.entry_for("alpha", KeyRef("provider", "ALPHA_KEY")) == "alpha~provider"
    # The line before states is named in the configuration with no state.
    assert config.full_line_of("alpha") == ["alpha~co", "first"]
    assert config.without_states().key_ref_of("alpha") == KeyRef("provider", "ALPHA_KEY")


def test_a_model_in_a_state_through_a_key_leaves_that_keys_other_models(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"), row("beta", "BETA_KEY"))
    lists.hold(key("co", 1, "model-alpha", "model-beta"))

    config = seed(state(KeyRef("company", "co"), "not_answering", model="model-alpha"))

    assert config.state_of("alpha~co").kind == "not_answering"
    assert config.state_of("beta~co") is None
    assert "alpha~co" not in line(config, "alpha")
    assert "beta~co" in line(config, "beta")


def test_one_used_up_key_under_seven_rows_keeps_the_list_and_default(lists):  # noqa: F811
    names = [f"r{n}" for n in range(1, 8)]
    before = lists.configure(*(row(name, "SHARED_KEY") for name in names))

    config = seed(state(KeyRef("provider", "SHARED_KEY")))

    assert [model.name for model in config.rows()] == names
    assert config.models[0].name == before.models[0].name == "r1"
    assert not any(config.answers(name) for name in names)
    assert all(line(config, name) == [] for name in names)
    assert config.full_line_of("r1") == line(before, "r1")


def test_the_list_is_built_again_when_the_held_states_change(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"), row("alpha", "ALPHA_KEY"))
    plain = get_app_config()
    assert get_app_config() is plain

    in_state = seed(state(KeyRef("provider", "ALPHA_KEY")))
    assert in_state is not plain
    assert get_app_config() is in_state

    key_states.forget_states()
    after = get_app_config()
    assert after is not in_state and after.answers("alpha")
    # With nothing in a state, the configuration is its own line before states.
    assert after.without_states() is after


# ── a row that cannot answer ──────────────────────────────────────────────────


class _Calls(BaseCallbackHandler):
    def __init__(self) -> None:
        self.seen: list[str] = []

    def on_chat_model_start(self, *args, **kwargs) -> None:
        self.seen.append("chat_model_start")

    def on_llm_start(self, *args, **kwargs) -> None:
        self.seen.append("llm_start")

    def on_llm_error(self, *args, **kwargs) -> None:
        self.seen.append("llm_error")


def test_a_row_that_cannot_answer_is_built_as_a_model_that_sends_nothing(lists):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY", context_window=64000), row("alpha", "ALPHA_KEY"))
    config = seed(state(KeyRef("provider", "FIRST_KEY")))

    model = create_chat_model("first", app_config=config)
    assert isinstance(model, UnansweredChatModel)
    assert model.profile["max_input_tokens"] == 64000
    calls = _Calls()
    options = {"callbacks": [calls]}

    attempts = [
        lambda: model.invoke("hello", config=options),
        lambda: list(model.stream("hello", config=options)),
        lambda: model.batch(["hello"], config=options),
        lambda: model.bind_tools([]).invoke("hello", config=options),
        lambda: model.with_config(tags=["a-tag"]).invoke("hello", config=options),
        lambda: asyncio.run(model.ainvoke("hello", config=options)),
        lambda: asyncio.run(_drain(model.astream("hello", config=options))),
    ]
    for attempt in attempts:
        with pytest.raises(ModelUnanswered) as raised:
            attempt()
        assert raised.value.cls == "limit_reached"
    # Nothing was sent, so nothing was started or failed for an observer either.
    assert calls.seen == []
    # The other row is built as always.
    assert not isinstance(create_chat_model("alpha", app_config=config), UnansweredChatModel)


@pytest.mark.parametrize(("kind", "cls"), [("at_limit", "limit_reached"), ("refused", "key_refused"), ("not_answering", "did_not_answer"), ("gone", "no_longer_offered")])
def test_the_unanswered_model_carries_the_class_of_its_first_keys_state(lists, kind, cls):  # noqa: F811
    lists.configure(row("first", "FIRST_KEY"))
    model = None if kind in key_states.KEY_KINDS else "model-first"
    config = seed(state(KeyRef("provider", "FIRST_KEY"), kind, model=model))

    with pytest.raises(ModelUnanswered) as raised:
        create_chat_model("first", app_config=config).invoke("hello")
    assert raised.value.cls == cls


async def _drain(stream) -> list:
    return [piece async for piece in stream]

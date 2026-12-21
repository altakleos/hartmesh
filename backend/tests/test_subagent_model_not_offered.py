"""Record subagent fallback to the parent model or the default.

No event is emitted for it: the chat says nothing.
"""

from __future__ import annotations

import logging

import pytest
from test_company_keys import lists  # noqa: F401 - fixture
from test_model_choices import hold

from deerflow.config.app_config import get_app_config
from deerflow.models import run_findings
from deerflow.models.run_findings import findings_for, release_findings
from deerflow.subagents.config import SubagentConfig, resolve_subagent_model_name, subagent_model_choice


@pytest.fixture
def executor_module(monkeypatch):
    """The production executor: conftest installs a stub in its place."""
    import importlib.util
    import sys
    from pathlib import Path

    path = Path(__file__).parents[1] / "packages/harness/deerflow/subagents/executor.py"
    spec = importlib.util.spec_from_file_location("_not_offered_executor", path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    yield module
    module._shutdown_isolated_subagent_loop()


def _named(model: str = "inherit") -> SubagentConfig:
    return SubagentConfig(name="helper", description="Helps.", system_prompt="Help.", model=model)


def test_subagent_model_choice_says_what_it_stood_in_for(lists):  # noqa: F811
    hold(off=["small"])
    config = get_app_config()
    assert subagent_model_choice(_named("large-precise"), "large", app_config=config) == ("large-precise", None)
    assert subagent_model_choice(_named("small"), "large-precise", app_config=config) == ("large-precise", "small")
    assert subagent_model_choice(_named("retired"), "large-precise", app_config=config) == ("large-precise", "retired")
    # Neither model is available. Use the default.
    assert subagent_model_choice(_named("small"), "retired", app_config=config) == ("large", "small")
    assert subagent_model_choice(_named(), "small", app_config=config) == ("large", "small")
    # The older function keeps its answer.
    assert resolve_subagent_model_name(_named("small"), "large-precise", app_config=config) == "large-precise"


@pytest.mark.parametrize("parent", ["large-precise", "retired"])
def test_subagent_off_model_uses_parent_model(lists, executor_module, parent):  # noqa: F811
    SubagentExecutor = executor_module.SubagentExecutor

    hold(off=["small"])
    try:
        executor = SubagentExecutor(config=_named("small"), tools=[], app_config=get_app_config(), parent_model=parent, run_id="run-sub-1", thread_id="thread-1", user_id="user-1")
        assert executor.model_name == ("large-precise" if parent == "large-precise" else "large")
        (stood_in,) = findings_for("run-sub-1").stand_ins
        assert stood_in == {"asked": "small", "answered": executor.model_name, "reason": "no_longer_offered", "not_offered": True, "subagent": True}
    finally:
        release_findings("run-sub-1")


def test_subagent_fallback_recorded_with_reason(lists, executor_module):  # noqa: F811
    """An offered model records nothing; a subagent of a run with no id records nowhere and raises nothing."""
    SubagentExecutor = executor_module.SubagentExecutor

    hold(off=["small"])
    try:
        SubagentExecutor(config=_named("large"), tools=[], app_config=get_app_config(), parent_model="large", run_id="run-sub-2")
        assert findings_for("run-sub-2").stand_ins == []
        SubagentExecutor(config=_named("small"), tools=[], app_config=get_app_config(), parent_model="large")
    finally:
        release_findings("run-sub-2")


def test_stand_ins_past_bound_dropped_with_one_log(monkeypatch, caplog):
    monkeypatch.setattr(run_findings, "MAX_STAND_INS", 2)
    found = run_findings.RunFindings()
    with caplog.at_level(logging.WARNING, logger="deerflow.models.run_findings"):
        for index in range(5):
            found.stood_in(f"asked-{index}", "large", "no_longer_offered", not_offered=True, subagent=True)
    assert [entry["asked"] for entry in found.stand_ins] == ["asked-0", "asked-1"]
    assert len([record for record in caplog.records if record.name == "deerflow.models.run_findings"]) == 1


def test_express_subagent_model_not_offered_refused(lists):  # noqa: F811
    from deerflow.models.selection import authorize_selected_model

    hold(off=["small"])
    for name in ("small", "retired"):
        with pytest.raises(ValueError, match="not configured"):
            authorize_selected_model(name, context={}, app_config=get_app_config())

"""No sentence says that everybody reads a task, or that its questions wait for the synth's owner, once a task may be closed."""

import re
from types import SimpleNamespace

import pytest

from app.telegram_bots import errors
from app.telegram_bots.execution_notices import execution_notice
from app.telegram_bots.render import render_plain
from app.telegram_bots.texts import en, zh_cn
from deerflow.agent_instances import chat_tools, timed_tasks, work_tools
from deerflow.agent_instances.contract import AlreadyAnswered, NotGiver
from deerflow.agents.runtime_scope import ASSIGNMENT_QUESTION_RULE, RuntimeScope

EVERYBODY = re.compile(r"\b(everyone|everybody|anyone|anybody|all colleagues|with access)\b|每个人|所有人|任何人|任何共享对象|大家", re.IGNORECASE)
TASK = re.compile(r"\b(assignment|task|work)s?\b|任务", re.IGNORECASE)
# What a synth remembers of a task is not the task: it uses that with everybody it works for.
ABOUT_ITS_MEMORY = {"privacy.memory"}


def sentences(value, key=""):
    """Each text of a language, with the last name on the way to it that names a text."""
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for name, inner in value.items():
            yield from sentences(inner, name if isinstance(name, str) and "." in name else key)
    elif isinstance(value, list | tuple):
        for inner in value:
            yield from sentences(inner, key)


def descriptions():
    tools = [*chat_tools.chat_tools(SimpleNamespace(work=None)), *work_tools.work_tools()]
    return {tool.name: " ".join(tool.description.split()) for tool in tools}


def rule():
    return RuntimeScope("instance", frozenset({"report_work"}), "disabled").working_directory()


@pytest.mark.parametrize("language", [en, zh_cn])
def test_telegram_says_of_no_task_that_everybody_reads_it(language):
    texts = list(sentences({name: value for name, value in vars(language).items() if name.isupper()}))
    assert len(texts) > 300
    found = {key for key, text in texts for part in re.split(r"(?<=[.!?。！？])\s*|\n", text) if EVERYBODY.search(part) and TASK.search(part)}
    assert found == ABOUT_ITS_MEMORY


ONLY_THE_OWNER = ["denied.respond", "denied.decide", "denied.accept", "denied.changes", "denied.other", "start.brief_changed", "work.status.needs_confirmation"]


@pytest.mark.parametrize("locale,owner", [("en", "owner"), ("zh-CN", "所有者")])
@pytest.mark.parametrize("key", ONLY_THE_OWNER)
def test_a_refusal_no_longer_names_the_synths_owner(monkeypatch, key, locale, owner):
    assert owner in render_plain(key, locale, name="Nova")
    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    assert owner not in render_plain(key, locale, name="Nova")


def test_what_only_the_giver_does_is_refused_for_that_and_not_as_a_failure():
    kinds = {"accept": "denied.accept", "decide": "denied.decide", "respond": "denied.respond", "changes_requested": "denied.changes", "activate": "denied.other"}
    assert {kind: errors.text_key_for(kind, NotGiver()) for kind in kinds} == kinds
    assert errors.text_key_for("respond", AlreadyAnswered("casey")) == "stale.changed_resend"
    refused = {"state": "refused", "reason": NotGiver().reason, "cancel_requested_at": None}
    assert [execution_notice(SimpleNamespace(kind=kind, **refused)).key for kind in ("activate", "stop")] == ["denied.other", "stop.not_yours"]


def test_the_synth_is_told_who_reads_a_task_and_whom_it_asks(monkeypatch):
    before = descriptions()
    assert "everyone with access to you can then open them" in before["propose_assignment"]
    assert "asks the person who owns you" in before["report_work"]
    assert ASSIGNMENT_QUESTION_RULE in rule()

    monkeypatch.setattr(timed_tasks, "SYNTH_TASKS_READY", True)
    now = descriptions()
    assert "whoever can read the assignment can then open them" in now["propose_assignment"]
    assert "asks whoever gave you the assignment" in now["report_work"]
    assert "in front of whoever gave the assignment" in rule()
    assert not any(EVERYBODY.search(part) and TASK.search(part) for text in now.values() for part in text.split(". "))
    assert not any("owner" in text or "owns you" in text for text in now.values()) and "synth's owner" not in rule()
    assert {name for name in now if now[name] != before[name]} == {"propose_assignment", "report_work"}

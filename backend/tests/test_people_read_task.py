"""What a synth is given to do is called a task wherever somebody reads it.

The code, the database and the API say ``assignment`` and go on doing so. These
tests read the sentences: all of Telegram's, and every string in the server that
could be one. A string that may keep the word stands in ``KEPT`` with its reason.
"""

import ast
import re
from pathlib import Path

import pytest

from app.telegram_bots import texts
from app.telegram_bots.adapter import FIXED_COMMANDS
from app.telegram_bots.profile import _MENUS

BACKEND = Path(__file__).resolve().parents[1]
OLD_WORD = re.compile(r"assignments?(?![a-z])|/assign\b", re.IGNORECASE)
# Identifiers inside a sentence, such as ``expected_assignment_revision``.
IDENTIFIER = re.compile(r"[\w-]*(?:_[Aa]ssignments?|[Aa]ssignments?_)[\w-]*")

PATH, DATABASE, ANOTHER = "a path of files", "SQL, which nobody reads", "something else is assigned here"
KEPT = {
    ("app/gateway/storage_spaces.py", "Role assignment requires"): ANOTHER,
    ("app/gateway/storage_spaces.py", "hartmesh-space-assignment"): DATABASE,
    ("app/gateway/storage_spaces.py", "role changed during assignment"): ANOTHER,
    ("packages/extension-api/deerflow_extension_api/contracts.py", "item assignment"): ANOTHER,
    ("packages/harness/deerflow/agent_instances/work_tools.py", "assignments/<work id>/outputs"): PATH,
    ("packages/harness/deerflow/persistence/agent_instances/model.py", "kind IN ("): DATABASE,
    ("packages/harness/deerflow/runtime/runs/worker.py", "The turn ended on an assignment proposal"): "noted with a goal, shown to nobody, and compared word for word with contracts/thread_goal_contract.json",
    ("packages/harness/deerflow/skills/skillscan/orchestrator.py", "Secret-like assignment"): ANOTHER,
    ("packages/harness/deerflow/spaces/service.py", "User storage assignment"): ANOTHER,
    ("packages/harness/deerflow/tools/builtins/task_tool.py", "Delegate a bounded task to a specialized subagent"): "what an agent gives a subagent, with a task named beside it",
}


def old_word(text):
    return OLD_WORD.search(IDENTIFIER.sub("", text)) is not None


def _is_log(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id in {"logger", "log"}


def _is_tool(node):
    return any("tool" in {getattr(part, "id", None) for part in ast.walk(decorator)} for decorator in getattr(node, "decorator_list", ()))


def sentences(tree):
    """The strings of a module that somebody could read: no log lines, no single names, and of the docstrings only a tool's, which a model reads."""
    passed_over = set()
    for node in ast.walk(tree):
        if _is_log(node):
            passed_over.update(id(part) for part in ast.walk(node))
        elif isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body and not _is_tool(node):
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                passed_over.add(id(first.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in passed_over and (re.search(r"\s", node.value) or node.value[:1].isupper() or node.value == "/assign"):
            yield node.value


def of_the_server():
    for root in ("app", "packages"):
        for path in sorted((BACKEND / root).rglob("*.py")):
            name = path.relative_to(BACKEND).as_posix()
            if "/migrations/" in name or "/tests/" in name or "/.venv/" in name:
                continue
            source = path.read_text(encoding="utf-8")
            if OLD_WORD.search(source):
                yield from ((name, text) for text in sentences(ast.parse(source)) if old_word(text))


def _all_texts(value):
    if isinstance(value, str):
        yield value
    else:
        for part in value.values():
            yield from _all_texts(part)


@pytest.mark.parametrize("locale", ["en-US", "zh-CN"])
def test_no_text_in_telegram_says_it_otherwise(locale):
    said = [text for part in (texts.catalog(locale), texts.forms(locale), texts.words(locale)) for text in _all_texts(part)]
    assert len(said) > 500
    assert [text for text in said if old_word(text)] == []


def test_no_sentence_of_the_server_says_it_otherwise():
    found = set(of_the_server())
    used = {(file, part) for file, part in KEPT for name, text in found if name == file and part in text}
    kept = {(name, text) for name, text in found if any(name == file and part in text for file, part in KEPT)}
    assert sorted(found - kept) == []
    assert sorted(KEPT.keys() - used) == [], "nothing needs these exceptions any more"


def test_the_menu_shows_the_new_command_and_the_older_one_goes_on_working():
    assert "task" in _MENUS["instance"]
    assert not any("assign" in menu for menu in _MENUS.values())
    assert {"task", "assign"} <= set(FIXED_COMMANDS)


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ('raise Refusal("This assignment is closed")', True),
        ('raise Refusal(f"{name} has 3 assignments")', True),
        ('TITLE = "Assignment"', True),
        ('SAY = "Send /assign again"', True),
        ('@tool\ndef give():\n    """Give an assignment."""', True),
        ('def give():\n    """Give an assignment."""', False),
        ('logger.warning("An assignment was lost")', False),
        ('KIND = "assignment"', False),
        ('FOLDER = "/assignments/"', False),
        ('SAY = "Send expected_assignment_revision again"', False),
        ('SAY = "An administrator can assign an owner"', False),
    ],
)
def test_the_search_finds_what_somebody_reads(source, found):
    assert any(old_word(text) for text in sentences(ast.parse(source))) is found

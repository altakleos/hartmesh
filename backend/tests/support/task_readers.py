"""Finds in the code itself every function that can reach what a task holds.

A function is found when it names a table with a task's words, notes, questions,
answers or results, also under an alias or in plain SQL; when it names the
folder a task's files lie in; when it looks at which task a conversation belongs
to; when it asks who may use a synth, which is how a conversation is reached;
when it fetches an assignment and says that nobody reads it (``reader=None``); or
when it takes up one of the stores that hand out a conversation's runs, events,
title, batches, set times or state by an id alone: as a name or an attribute,
with ``getattr`` and the name written out, or from a ``get_...`` function.

It goes by names, and so it does not see

- a store that is handed over under a name of its own and read by a method that
  other things have too, such as ``get``;
- a name that is put together while the program runs;
- a reader who is a variable and happens to be None;
- who calls a method of a step or of the host whose name is a common one, such as
  ``context``, ``finish`` or ``report``;
- whether a check that is there is the right one, or comes first.
"""

import ast
import re
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
ROOTS = ("app", "packages/harness/deerflow")
# The models themselves, upgrades, which no person calls, and the two modules that hold the rules.
LEFT_OUT = (
    "packages/harness/deerflow/persistence/migrations/",
    "packages/harness/deerflow/persistence/models/",
    "packages/harness/deerflow/agent_instances/agent_access.py",
    "packages/harness/deerflow/agent_instances/task_access.py",
)

MODELS = {
    "AgentWorkRow": "agent_work",
    "AgentWorkAttemptRow": "agent_work_attempts",
    "AgentWorkEventRow": "agent_work_events",
    "HumanInputRequestRow": "human_input_requests",
    "HumanInputResponseRow": "human_input_responses",
    "HumanInputEventRow": "human_input_events",
    "ScheduledTaskDetailsRow": "scheduled_task_details",
    "ScheduledTaskPieceRow": "scheduled_task_pieces",
    "ScheduledTaskActRow": "scheduled_task_acts",
    "AgentConversationRow": "agent_conversations",
    # What a conversation holds, a task's among them.
    "RunRow": "runs",
    "RunEventRow": "run_events",
    "ThreadMetaRow": "threads_meta",
    "CompletedRunSnapshotRow": "completed_run_snapshots",
    "SubagentBatchRow": "subagent_batches",
    "SubagentBatchItemRow": "subagent_batch_items",
    "ThreadShareRow": "thread_shares",
    # What waits to be sent to a chat.
    "NotificationDeliveryRow": "notification_deliveries",
    "TelegramOutboxRow": "telegram_outbox",
}
TABLES = frozenset(MODELS.values())
FILES, SYNTH = "a task's folder", "who may use the synth"
RULE = "task_access"
_SQL = re.compile(r'\b(?:from|join|into|update)\s+["`]?(\w+)', re.IGNORECASE)
_ACCESS = {"has_access", "access", "people", "manages", "meets", "may_answer"}
# These keep and hand out what belongs to a conversation's id. Whoever calls them has opened the conversation.
STORES = tuple(
    f"packages/harness/deerflow/{store}"
    for store in (
        "persistence/notification_deliveries/",
        "persistence/run/",
        "persistence/scheduled_task_runs/",
        "persistence/scheduled_tasks/",
        "persistence/subagent_batches/",
        "persistence/thread_meta/",
        "persistence/thread_reads/",
        "persistence/thread_shares/",
        "runtime/events/store/",
        "runtime/runs/",
    )
)
# What the stores are called where somebody takes them up, also with ``get_`` or ``_`` before it.
KEEPERS = frozenset(
    """
    RunRepository DbRunEventStore SubagentBatchRepository ThreadMetaRepository ScheduledTaskRepository ScheduledTaskRunRepository
    RunManager run_manager run_store run_event_store event_store thread_store checkpointer
    subagent_batch_repo batch_repo scheduled_task_repo scheduled_task_run_repo task_repo task_run_repo
    """.split()
)
KEPT = "a store of conversations"
_READING = re.compile(r"a?(get|list|read|scan|search|latest|find|fetch|load)(_|$)")
_CHECKPOINTS = ("packages/harness/deerflow/runtime/checkpoint", "packages/harness/deerflow/runtime/goal.py")
_CHECKPOINTER = frozenset({".aget_tuple", ".get_tuple", ".alist"})
# What the stores are put together from, the models, whose ``run_manager`` is another library's,
# and the terminal's own client, where one person has the machine.
MACHINERY = (
    "packages/harness/deerflow/models/",
    *STORES,
    *_CHECKPOINTS,
    "packages/harness/deerflow/agents/factory.py",
    "packages/harness/deerflow/client.py",
    "packages/harness/deerflow/config/",
    "packages/harness/deerflow/runtime/journal.py",
    "packages/harness/deerflow/runtime/store/",
    "packages/harness/deerflow/tui/",
)
_TASK_FOLDER = re.compile(r"(^|/)assignments(/|$)")
# Who may read a conversation is decided here for the whole server, a task's included.
CONVERSATIONS = "packages/harness/deerflow/agent_instances/conversations.py::AgentConversations"
CONVERSATION = ("allowed", "clause", "inspection", "locked_permission", "open_threads", "open_to", "readable_threads")
# Telegram's waiting messages are read all over it; what counts is that sending one asks again.
_OWN_OUTBOX = "app/telegram_bots/"


@dataclass
class Found:
    reaches: set = field(default_factory=set)
    calls: set = field(default_factory=set)
    asks: bool = False
    # A route that turns away whoever may not read the conversation it is called with.
    door: bool = False


def _names_of(tree):
    """What this module calls each model, also when it was imported under another name."""
    known = {name: name for name in MODELS}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            known.update({item.asname: item.name for item in node.names if item.asname and item.name in MODELS})
    return known


def _reaches(node, known):
    if isinstance(node, ast.Name):
        return {MODELS[known[node.id]]} if node.id in known else {FILES} if node.id == "ASSIGNMENT" else set()
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Name) and node.value.id == "agent_access" and node.attr in _ACCESS:
            return {SYNTH}
        return {MODELS[node.attr]} if node.attr in MODELS else {FILES} if node.attr == "ASSIGNMENT" else set()
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return set(_SQL.findall(node.value)) & TABLES | ({FILES} if _TASK_FOLDER.search(node.value) else set())
    return set()


def _keeps(node):
    name = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" and isinstance(node.args[1], ast.Constant):
        name = node.args[1].value
    return {KEPT} if name.lstrip("_").removeprefix("get_") in KEEPERS else set()


def _for_nobody(node):
    """Whether an assignment is fetched here without a person who must be able to read it."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_row"):
        return set()
    return {MODELS["AgentWorkRow"]} if any(given.arg == "reader" and isinstance(given.value, ast.Constant) and given.value.value is None for given in node.keywords) else set()


def _is_door(node):
    """The check looks at the conversation. What else the route is given the id of, a run or a batch, may be of another one."""
    arguments = getattr(node, "args", None)
    if isinstance(arguments, ast.arguments) and any(given.arg.endswith("_id") and given.arg != "thread_id" for given in arguments.args + arguments.kwonlyargs):
        return False
    asked = [call for call in getattr(node, "decorator_list", []) if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "require_permission"]
    return any(given.arg == "owner_check" and isinstance(given.value, ast.Constant) and given.value.value is True for call in asked for given in call.keywords)


class _Reader(ast.NodeVisitor):
    def __init__(self, module, tree):
        self.module, self.known, self.path, self.found = module, _names_of(tree), [], {}
        here = _file(module)
        self.functions = {node.name: f"{here}.{node.name}" for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                self.functions |= {item.asname or item.name: f"{node.module.rpartition('.')[2]}.{item.name}" for item in node.names}

    def _inside(self, node):
        self.path.append(node)
        self._here().door |= _is_door(node)
        for _name, value in ast.iter_fields(node):
            for child in value if isinstance(value, list) else [value]:
                # A docstring reads nothing.
                if isinstance(child, ast.AST) and not (isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant)):
                    self.visit(child)
        self.path.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _inside

    def visit_Import(self, node):
        pass

    visit_ImportFrom = visit_Import

    def generic_visit(self, node):
        here = self._here()
        here.reaches |= _reaches(node, self.known) | _keeps(node) | _for_nobody(node)
        # A function handed over without being called is used all the same.
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            owner = node.value.id
            here.calls.add(f"self.{node.attr}" if owner in {"self", "cls"} else f"{owner}.{node.attr}")
            here.asks |= owner == RULE
        elif isinstance(node, ast.Name) and node.id in self.functions:
            here.calls.add(self.functions[node.id])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            here.calls.add("." + node.func.attr)
        super().generic_visit(node)

    def _here(self):
        """A function inside a function belongs to it: ``perform`` alone says nothing."""
        names = []
        for node in self.path:
            names.append(node.name)
            if not isinstance(node, ast.ClassDef):
                break
        return self.found.setdefault(f"{self.module}::{'.'.join(names) or '<module>'}", Found())


def read(source: str, module: str) -> dict[str, Found]:
    """Every function of one module, with what it reaches and what it uses."""
    tree = ast.parse(source)
    reader = _Reader(module, tree)
    for child in tree.body:
        if not (isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant)):
            reader.visit(child)
    return reader.found


@cache
def functions() -> dict[str, Found]:
    found = {}
    for root in ROOTS:
        for path in sorted((BACKEND / root).rglob("*.py")):
            module = path.relative_to(BACKEND).as_posix()
            if not module.startswith(LEFT_OUT):
                found.update(read(path.read_text(encoding="utf-8"), module))
    return found


@cache
def reading() -> frozenset[str]:
    """The stores' own names for reading, where nothing else has a function of that name."""
    kept, others = set(), set()
    for where in functions():
        owner, name = _parts(where)
        if owner and _READING.match(name):
            (kept if where.startswith(STORES + _CHECKPOINTS) else others).add(f".{name}")
    return frozenset(kept - others) | _CHECKPOINTER


def ways(found: dict[str, Found]) -> set[str]:
    reached = set()
    for where, function in found.items():
        reaches = function.reaches - {KEPT} - ({"telegram_outbox"} if where.startswith(_OWN_OUTBOX) else set())
        by_id = KEPT in function.reaches or not function.calls.isdisjoint(reading())
        if (reaches and not where.startswith(STORES)) or (by_id and not function.door and not where.startswith(MACHINERY)):
            reached.add(where)
    return reached


def _module(where):
    return where.partition("::")[0]


def _file(module):
    return module.rpartition("/")[2].removesuffix(".py")


def _parts(where):
    owner, _, name = where.rpartition("::")[2].rpartition(".")
    return owner, name


def asking(found: dict[str, Found], listed: set[str]) -> set[str]:
    """Of the ``listed``, those that ask the rule themselves or through something that does.

    ``self.name`` counts within one module, a function by its module's name, and
    ``.name`` on anything else only where no other thing can be meant by it.
    """
    asks = {where for where, function in found.items() if function.asks}
    while True:
        near, far = defaultdict(set), {f".{name}" for name in CONVERSATION if f"{CONVERSATIONS}.{name}" in asks}
        for where in asks:
            owner, name = _parts(where)
            if owner:
                near[_module(where)].add(f"self.{name}")
            if not owner or name.startswith("_"):
                far.add(f"{'' if owner else _file(_module(where))}.{name}")
        more = {where for where, function in found.items() if where not in asks and function.calls & (near[_module(where)] | far)}
        if not more:
            return listed & asks
        asks |= more


def users(found: dict[str, Found], helper: str) -> set[str]:
    """Who uses this helper: in its own module if its name or its class begins with ``_``, else everywhere."""
    module, (owner, name) = _module(helper), _parts(helper)
    private = (owner or name).startswith("_") or name.startswith("_")
    written = f"{'' if owner else _file(module)}.{name}"
    return {where for where, function in found.items() if where != helper and not where.startswith(STORES) and written in function.calls and (not private or _module(where) == module)}

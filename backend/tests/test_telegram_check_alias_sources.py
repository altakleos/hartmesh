"""Every source of a permission check takes its aliases from ``statement_aliases``, and writes the same SQL with them."""

import ast
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import inspect, select
from test_telegram_statement_aliases import no_statement, written

import app.telegram_bots
from app.telegram_bots.assignment_consent import DelegationConsent
from app.telegram_bots.assignment_drafts import DraftProjection
from app.telegram_bots.assignment_lineage import DelegateFamily
from app.telegram_bots.notification_retries import _RetryProjection
from app.telegram_bots.statement_aliases import one_statement
from app.telegram_bots.work_command_stop_origins import CommandStopModeProof, CommandStopProof
from app.telegram_bots.work_continuation_sources import ActivationParentProjection
from app.telegram_bots.work_request_continuation_sources import RequestParentProof, RequestPrimaryProof
from app.telegram_bots.work_saved_assignment_refusals import SavedAssignmentProof
from app.telegram_bots.work_saved_composite_refusals import SavedCompositeProof
from app.telegram_bots.work_saved_stop_refusals import SavedCommandStopProof, SavedStopProof
from app.telegram_bots.work_start_conversation_sources import ContextParentProjection
from app.telegram_bots.work_stop_refusals import StopRefusalProof
from deerflow.persistence.agent_instances.model import AgentInstanceRow
from deerflow.persistence.telegram_bots.model import TelegramBotLinkRow

KEPT = "app.telegram_bots.statement_aliases"


def modules():
    return {f"app.telegram_bots.{path.stem}": ast.parse(path.read_text(encoding="utf-8")) for path in Path(app.telegram_bots.__file__).parent.glob("*.py")}


def functions(tree):
    return [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]


def of_checks(trees):
    """The modules with an ``extend(query)``, and those from which they import."""
    sources = {name for name, tree in trees.items() if any(function.name == "extend" and "query" in [one.arg for one in function.args.args] for function in functions(tree))}
    used = {node.module for name in sources for node in ast.walk(trees[name]) if isinstance(node, ast.ImportFrom)}
    return sources | used & trees.keys() - {KEPT}


def takes_sqlalchemys_own(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("sqlalchemy") and any(one.name == "aliased" for one in node.names):
            return True
        if isinstance(node, ast.Attribute) and node.attr == "aliased":
            return True
    return False


def test_the_sources_of_a_check_take_their_aliases_from_statement_aliases():
    trees = modules()
    checked = of_checks(trees)
    assert "app.telegram_bots.work_details" in checked and "app.telegram_bots.task_relations" in checked
    own = sorted(name for name in checked if takes_sqlalchemys_own(trees[name]))
    assert not own, f"A permission check uses these modules: {', '.join(own)}. Write `from {KEPT} import aliased` there. SQLAlchemy's own `aliased` copies all columns of the table for every check."


def test_no_part_with_a_kept_alias_is_kept_for_another_statement():
    kept = []
    for name, tree in modules().items():
        for function in functions(tree):
            takes = any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "aliased" for node in ast.walk(function))
            others = {ast.unparse(one) for one in function.decorator_list} - {"property", "classmethod", "staticmethod"}
            if name != KEPT and takes and others:
                kept.append(f"{name}.{function.name}")
    assert not kept, f"{', '.join(kept)}: a decorator may keep what the function wrote. Two statements get the same aliases, so a part of one must not stand in another. See {KEPT}."


def made(cls, **values):
    """A source with what its ``extend`` reads. Its own preparation reads the database."""
    source = object.__new__(cls)
    vars(source).update(values)
    return source


def identity(number):
    return f"{number:032x}"


LINK = SimpleNamespace(id=identity(1), owner_user_id="toni", agent_ref=identity(2), connection_id=identity(3), chat_id=7, binding_generation=1)
ORIGIN = {"callback_id": identity(4), "anchor_outbox_id": identity(5), "presentation_version": 0, "signature": "a" * 64}
ACT = SimpleNamespace(
    id=identity(4),
    work_id=identity(6),
    operation_ids=(),
    link_id=LINK.id,
    chat_id=LINK.chat_id,
    binding_generation=1,
    continuation={
        "version": 1,
        "delegate_source": {"draft_id": identity(7), "draft_signature": "b" * 64, "authorized_at": datetime(2026, 1, 1, tzinfo=UTC).isoformat(), "start": True, "due_text": None, "parent_id": None, "origin_kind": "callback"},
        "delegate_origin": ORIGIN,
    },
)
CHILD = SimpleNamespace(id=identity(8), work_id=ACT.work_id, continuation={"activation_parent": {"act_id": ACT.id}})
INPUT = {"link_id": LINK.id, "chat_id": LINK.chat_id, "message_id": 9}
REQUEST = {"origin": ORIGIN, "outcome_id": identity(10), "input": INPUT}


def saved(cls, **values):
    common = {"link": LINK, "item": SimpleNamespace(id=identity(11), work_id=ACT.work_id), "root_id": ACT.id, "effective_id": identity(7), "parent_id": identity(5), "group_id": identity(12), "primary_id": identity(13)}
    return made(cls, **{**common, "captured": SimpleNamespace(item=SimpleNamespace(id=identity(14))), **values})


def stop(cls, **values):
    return saved(cls, original_id=identity(15), no_effect=made(StopRefusalProof, identity=ACT.id), **values)


def command_stop():
    selection = {"origin": {"callback_id": identity(16), "anchor_outbox_id": identity(5)}}
    proof = made(CommandStopProof, incoming=INPUT, marker={"basis": {"selection": selection}})
    return stop(SavedCommandStopProof, command_mode=made(CommandStopModeProof, root=ACT, proof=proof))


def composite(**values):
    return saved(SavedCompositeProof, original=ACT, state={"work_id": ACT.work_id, "child_id": CHILD.id}, detail=None, **values)


def context(**values):
    absent = dict.fromkeys(("request", "draft", "family", "consent", "proposal"))
    news = SimpleNamespace(extend=lambda query: query)
    common = {"child": CHILD, "effective_child": CHILD, "link": LINK, "parent_id": ACT.id, "root_id": identity(7), "news": news}
    return made(ContextParentProjection, root=ACT, child=CHILD, parent=made(ActivationParentProjection, **{**absent, **common, **values}))


def draft():
    return made(DraftProjection, origin=INPUT, saved=SimpleNamespace(id=identity(7)), callback=None, criteria_origin=INPUT)


def retry():
    group = SimpleNamespace(anchor_outbox_id=identity(5), selected=SimpleNamespace(group_id=identity(12)))
    return made(_RetryProjection, guard=SimpleNamespace(group=group, callback=SimpleNamespace(target_id=identity(14))))


SOURCES = {
    "saved assignment": lambda: saved(SavedAssignmentProof, original_act=ACT, child_id=CHILD.id),
    "saved assignment without a child": lambda: saved(SavedAssignmentProof, original_act=ACT, child_id=None, captured=None, primary_id=None),
    "saved composite of a delegation": lambda: composite(consent=DelegationConsent(LINK, ACT), family=DelegateFamily(identity(7), ACT.id)),
    "saved composite of a request": lambda: composite(consent=None, request=made(RequestPrimaryProof, source=REQUEST)),
    "saved stop": lambda: stop(SavedStopProof),
    "saved command stop": command_stop,
    "retry": retry,
    "context parent": context,
    "context parent of a request": lambda: context(request=made(RequestParentProof, source=REQUEST, child=CHILD, effective_child=CHILD)),
    "context parent of a draft": lambda: context(draft=draft(), family=DelegateFamily(identity(7), ACT.id)),
    "context parent of a confirmed draft": lambda: context(draft=draft(), family=DelegateFamily(identity(7), ACT.id), consent=DelegationConsent(LINK, ACT)),
}


@pytest.mark.parametrize("name", SOURCES)
def test_a_source_that_the_other_tests_never_check_writes_the_same_sql_with_kept_aliases(name):
    base = select(TelegramBotLinkRow, AgentInstanceRow).join(AgentInstanceRow, AgentInstanceRow.id == TelegramBotLinkRow.agent_ref).where(TelegramBotLinkRow.id == LINK.id)

    def query(within):
        with within():
            return SOURCES[name]().extend(base)

    def aliases(query):
        return {id(column["entity"]) for column in query.column_descriptions if column["entity"] is not None and inspect(column["entity"]).is_aliased_class}

    ordinary, kept = query(no_statement), query(one_statement)
    assert written(kept) == written(ordinary)
    # The kept ones were really in it.
    assert aliases(kept) and aliases(kept) == aliases(query(one_statement)) and not aliases(kept) & aliases(ordinary)

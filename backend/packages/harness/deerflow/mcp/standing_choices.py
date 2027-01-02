"""In-memory choices for a controlled review host. No installed service uses these.

Inside the host's credential and work admissions, supply the live Current and
Authority, exact tool definition and Limits. Keep the standalone reasons()
comparison for older callers. Reviews evaluates the actual bound contribution.
The host orders changes to permissions and limits through the same admissions.
"""

from collections.abc import Callable
from dataclasses import dataclass

from deerflow.mcp.account_continuity import Current, _valid
from deerflow.mcp.draft_files import Authority
from deerflow.mcp.tool_descriptions import Classification, _digest, _operation_rule
from deerflow.mcp.tool_reviews import version
from deerflow.runtime.result_history import Contribution


@dataclass(frozen=True, repr=False)
class Task:
    """Host-attested identities. Never reuse a revision after an edit, even on reversion."""

    task: str
    revision: str
    schedule: str
    owner: str
    team: str | None = None
    end_at: str | None = None
    max_runs: int | None = None
    zone: str | None = None

    def approval_scope(self):
        if not _valid(self.task, self.revision, self.schedule, self.owner):
            raise ValueError("Invalid task")
        if any(value is not None and not _valid(value) for value in (self.team, self.end_at, self.zone)):
            raise ValueError("Invalid scope")
        if self.max_runs is not None and (type(self.max_runs) is not int or self.max_runs < 1):
            raise ValueError("Invalid limit")
        fields = [self.task, self.revision, self.schedule, self.owner, self.team, self.end_at, self.max_runs]
        return _digest(fields if self.zone is None else [*fields, self.zone])


def _operation(auth: Authority, match: Classification):
    if type(match) is not Classification or match.status != "matched" or match.effect not in ("send", "change") or not match.operation:
        raise ValueError("Invalid operation")
    op = match.operation
    # The canonical JSON preserves the difference between false, 0 and 0.0.
    return _digest([auth.route.tool, match.effect, op.selector, op.selector_value, _operation_rule(op)])


@dataclass(frozen=True)
class Limits:
    """Independent host policy. Ordinary permission covers only eligible tools."""

    ordinary: frozenset[str] = frozenset()
    excluded: frozenset[str] = frozenset()
    drafts_only: bool = False
    always_ask: bool = False

    def require(self, auth: Authority) -> None:
        if self.drafts_only is not False or auth.route.tool in self.excluded:
            raise ValueError("Action unavailable")


def _target(auth: Authority, kind: str):
    route = auth.route
    scope = (auth.owner, route.service, route.destination, route.connection, kind)
    if kind in ("task", "task_outside"):
        return (*scope, auth.actor, auth.work)
    if kind == "tool":
        return (*scope, route.tool)
    if kind in ("all", "connection", "outside"):
        return scope
    raise ValueError("Unknown choice")


def _period(current: Current | None, auth: Authority) -> tuple[str, str] | None:
    if current is None:
        return None
    if type(current) is not Current or not _valid(current.connection, current.service, current.period, current.account, current.sign_in):
        raise ValueError("Account unavailable")
    route = auth.route
    if (route.connection, route.service, route.account, auth.credential_sign_in) != (current.connection, current.service, current.account, current.sign_in):
        raise ValueError("Stale authority")
    return current.account, current.period


def _definition(auth: Authority, definition: dict | None) -> str:
    if definition is None:
        raise ValueError("Missing definition")
    fingerprint = version(definition)
    if definition["name"] != auth.route.tool:
        raise ValueError("Unexpected definition")
    return fingerprint


class Choices:
    """The trusted caller checks management rights for this person, action and scope.

    Connection and task choices cover ordinary actions. A tool choice binds
    the reviewed definition. The 'all' choice includes later tools. Outside
    input allowances may follow a task or connection and confer no right to act.
    """

    def __init__(self, may_manage: Callable[[str, Authority, str], bool], *, tasks=None):
        self._may_manage = may_manage
        self._grants = {}
        self.tasks = tasks

    def _manage(self, actor: str, auth: Authority, kind: str):
        target = _target(auth, kind)
        if type(actor) is not str or not actor or self._may_manage(actor, auth, kind) is not True:
            raise ValueError("Choice unavailable")
        return target

    def grant(self, current: Current | None, auth: Authority, kind: str, *, actor: str, definition: dict | None = None, task: Task | None = None, operation: Classification | None = None) -> None:
        target = self._manage(actor, auth, kind)
        period = _period(current, auth)
        if period is None:
            raise ValueError("Account unavailable")
        fingerprint = _definition(auth, definition) if kind == "tool" else None
        if kind == "task_outside" and (task is not None or operation is not None):
            self._manage(actor, auth, "outside")
            self._manage(actor, auth, "task")
            if type(task) is not Task:
                raise ValueError("Task unavailable")
            fingerprint = (task.approval_scope(), _operation(auth, operation))
        self._grants[target] = period, fingerprint

    def allows_outside(self, current: Current, auth: Authority, task: Task | None, match: Classification) -> bool:
        period = _period(current, auth)
        if period is None:
            return False
        if self._grants.get(_target(auth, "outside")) == (period, None):
            return True
        # A legacy choice without an operation never covers a protected call.
        if type(task) is not Task:
            return False
        expected = period, (task.approval_scope(), _operation(auth, match))
        return self._grants.get(_target(auth, "task_outside")) == expected

    def withdraw(self, auth: Authority, kind: str, *, actor: str) -> None:
        self._grants.pop(self._manage(actor, auth, kind), None)

    def ordinary(self, current: Current, auth: Authority, limits: Limits, *, include_task=True) -> bool:
        period = _period(current, auth)
        kinds = ("connection", "task") if include_task else ("connection",)
        return period is not None and auth.route.tool in limits.ordinary and any(self._grants.get(_target(auth, kind)) == (period, None) for kind in kinds)

    def reasons(self, current: Current | None, auth: Authority, *, limits: Limits, definition: dict, source: Contribution | None = None) -> tuple[str, ...]:
        limits.require(auth)
        period = _period(current, auth)
        fingerprint = _definition(auth, definition)

        def allows(kind):
            expected = (period, fingerprint if kind == "tool" else None)
            return period is not None and self._grants.get(_target(auth, kind)) == expected

        ordinary = self.ordinary(current, auth, limits)
        reasons = []
        if limits.always_ask is not False or not (ordinary or allows("all") or allows("tool")):
            reasons.append("approval")
        if source is None:
            return tuple(reasons)
        if source.reads and not (allows("outside") or allows("task_outside")):
            reasons.append("outside")
        if source.unknown or source.instruction_gap or source.instructions:
            reasons.append("origin")
        return tuple(reasons)

"""In-memory choices for a controlled review host. No installed service uses these.

Inside the host's credential and work admissions, supply the live Current and
Authority, exact tool definition and origin evidence. Use Limits.require in
authorize and append Choices.reasons to the other review reasons. The host
orders changes to permissions and limits through the same admissions.
"""

from collections.abc import Callable
from dataclasses import dataclass

from deerflow.mcp.account_continuity import Current, _valid
from deerflow.mcp.draft_files import Authority
from deerflow.mcp.tool_reviews import version
from deerflow.runtime.result_history import Contribution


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

    def __init__(self, may_manage: Callable[[str, Authority, str], bool]):
        self._may_manage = may_manage
        self._grants = {}

    def _manage(self, actor: str, auth: Authority, kind: str):
        target = _target(auth, kind)
        if type(actor) is not str or not actor or self._may_manage(actor, auth, kind) is not True:
            raise ValueError("Choice unavailable")
        return target

    def grant(self, current: Current | None, auth: Authority, kind: str, *, actor: str, definition: dict | None = None) -> None:
        target = self._manage(actor, auth, kind)
        period = _period(current, auth)
        if period is None:
            raise ValueError("Account unavailable")
        fingerprint = _definition(auth, definition) if kind == "tool" else None
        self._grants[target] = period, fingerprint

    def withdraw(self, auth: Authority, kind: str, *, actor: str) -> None:
        self._grants.pop(self._manage(actor, auth, kind), None)

    def reasons(self, current: Current | None, auth: Authority, *, limits: Limits, source: Contribution, definition: dict) -> tuple[str, ...]:
        limits.require(auth)
        period = _period(current, auth)
        fingerprint = _definition(auth, definition)

        def allows(kind):
            expected = (period, fingerprint if kind == "tool" else None)
            return period is not None and self._grants.get(_target(auth, kind)) == expected

        ordinary = auth.route.tool in limits.ordinary and (allows("connection") or allows("task"))
        reasons = []
        if limits.always_ask is not False or not (ordinary or allows("all") or allows("tool")):
            reasons.append("approval")
        if source.reads and not (allows("outside") or allows("task_outside")):
            reasons.append("outside")
        if source.unknown or source.instruction_gap or source.instructions:
            reasons.append("origin")
        return tuple(reasons)

"""Scoped sending decisions inside the controlled review transaction.

A trusted local adapter reads the original launch independently of current
task state. Neither a launch nor a saved preference confers access.
"""

from dataclasses import asdict, dataclass
from unicodedata import normalize
from uuid import uuid4

from deerflow.mcp.account_continuity import _valid
from deerflow.mcp.call_checkpoint import authorized_request, rules_for
from deerflow.mcp.service_questions import catalogue_account
from deerflow.mcp.standing_choices import Task, _operation
from deerflow.mcp.tool_descriptions import Classification, _digest


def _require(ok):
    if not ok:
        raise ValueError("Task choice unavailable")


@dataclass(frozen=True, repr=False)
class Launch:
    """Append-only host record. Only an explicit independent action has no task."""

    owner: str
    actor: str
    work: str
    revision: str
    task: Task | None


@dataclass(frozen=True, repr=False)
class Control:
    """Current, actor-specific evidence. Either missing right prevents even preview."""

    actor: str
    owner: str
    connection: str
    task: Task
    task_right: str | None
    connection_right: str | None
    settings_revision: str
    policy_revision: str
    team_name: str
    task_name: str
    connection_name: str


@dataclass(frozen=True, repr=False)
class Description:
    identity: str
    title: str


@dataclass(frozen=True, repr=False)
class Operation:
    key: str
    title: str | None
    selected: bool


@dataclass(frozen=True, repr=False)
class Option:
    mode: str
    title: str
    effect: str
    later: str
    reason: str | None = None

    @property
    def available(self):
        return self.reason is None


@dataclass(frozen=True, repr=False)
class Review:
    team: str
    task: str
    connection: str
    account: str | None
    setting: str
    choice: str
    block: str | None
    active: bool
    reason: str | None
    options: tuple[Option, ...]
    operations: tuple[Operation, ...]
    token: str
    notice: str = "Saving sends nothing. It changes future checks and leaves open questions and previous results alone."


def _scope(store, auth):
    return store.seal(["task choices", auth.owner, auth.route.connection])


def _pair(store, task):
    return store.seal(["team task", task.team, task.task])


def _area(store, auth, db):
    area = db.get("task_choices", {}).get(_scope(store, auth), {})
    _require(type(area) is dict)
    return area


def _read(store, auth, db, task):
    key = _pair(store, task)
    area = _area(store, auth, db)
    if key not in area:
        return dict(choice="follow")
    row = area[key]
    _require(type(row) is dict and row.get("choice") in {"ask", "automatic", "follow"})
    _require(row.get("seal") == store.seal([_scope(store, auth), key, {k: v for k, v in row.items() if k != "seal"}]))
    return row


def _approved(task):
    _require(type(task) is Task and _valid(task.team, task.zone))
    scope = task.approval_scope()
    _require(task.max_runs is None or task.max_runs < 2**63)
    return scope


def _launch(store, service, auth):
    _require(type(service) is TaskSending)
    run = service.launch(store.transaction(), auth)
    _require(type(run) is Launch and _valid(run.owner, run.actor, run.work, run.revision))
    _require((run.owner, run.actor, run.work) == (auth.owner, auth.actor, auth.work))
    scope = _approved(run.task) if run.task is not None else None
    return run.task, store.seal([run.owner, run.actor, run.work, run.revision, scope])


def capture_run(store, host, auth, inputs):
    service = getattr(getattr(getattr(host, "tool_trust", None), "choices", None), "tasks", None)
    if service is None:
        return
    task, binding = _launch(store, service, auth)
    if task is None:
        _require(inputs["task"] is None)
        inputs["independent_run"] = binding
    else:
        # Task-specific outside allowances also need the original launch.
        inputs.update(team_run=binding, task=_approved(task))


def require_unmanaged(store, auth, db, action):
    if db.get("task_choices"):
        _require(not _area(store, auth, db))
    _require(not {"team_run", "independent_run"}.intersection(action.get("inputs", {})))


def published(row, observation):
    """An intervening replacement ends a grant even when the first tool returns."""
    if "intervals" not in row:
        return
    previous = row["intervals"]
    row["intervals"] = {}
    for name, tool in observation.tools.items():
        if tool.identity:
            current = _digest([observation.contract, name, tool.identity])
            row["intervals"][current] = previous.get(current, observation.revision)


def _identity(state, match):
    name = state.auth.route.tool
    tool = state.observation.tools[name]
    _require(tool.identity)
    contract = state.observation.contract
    key = _digest([contract, name, tool.identity])
    since = state.row.get("intervals", {}).get(key, state.observation.revision)
    return _digest([key, since, tool.version, state.auth.route.service, state.auth.route.destination, _operation(state.auth, match)])


def _grant(state, task, operation):
    return state.store.seal([_approved(task), state.row["period"], operation.key, operation.title])


def _current(service, store, auth, task_id):
    _require(_valid(task_id))
    task = service.current(store.transaction(), auth, task_id)
    _require(_approved(task) and task.task == task_id)
    return task


def permits(state, host, choices, db, action, call, decision):
    """Compute ordinary permission only. Independent restrictions still apply."""
    auth, store, service = state.auth, state.store, choices.tasks
    if service is None:
        require_unmanaged(store, auth, db, action)
        return decision.covered or choices.ordinary(state.current, auth, state.limits)
    original, binding = _launch(store, service, auth)
    inputs = action.get("inputs", {})
    if original is None:
        _require(binding == inputs.get("independent_run"))
        return decision.covered or choices.ordinary(state.current, auth, state.limits)
    _require(binding == inputs.get("team_run") and inputs.get("task") == _approved(original))
    task = _current(service, store, auth, original.task)
    _require(task.team == original.team)
    if call.match.effect == "send":
        saved = _read(store, auth, db, task)
        if saved["choice"] == "ask":
            return False
        if saved["choice"] == "automatic" and _approved(task) == inputs["task"]:
            terms = service._terms(state, host, decision, task, saved)
            if terms.active and saved["operation"] == _identity(state, call.match):
                return True
    return decision.covered or choices.ordinary(state.current, auth, state.limits, include_task=False)


def _operations(state, host, describe, saved):
    auth = state.auth
    route = auth.route
    definition, request, schema = host.checkpoint()
    _require(definition.service_connection.get("connection_id") == route.connection and definition.service_connection.get("service_id") == route.service)
    _require(definition.url == route.destination and request.name == route.tool and catalogue_account.get() == (route.connection, auth.sign_in))
    tool = state.observation.tools.get(route.tool)
    with authorized_request(definition, request):
        rules = rules_for(request)
    if not tool or not tool.identity or tool.schema != _digest(schema) or not rules or rules.faulty or not rules.descriptions:
        return (), False
    declaration = rules.descriptions.tools.get(route.tool)
    if not declaration or len(declaration.variants) > 256:
        return (), False
    rows = []
    titles = set()
    for operation in declaration.variants.values():
        if operation.effect != "send" and not any(field.can_send for field in operation.fields.values()):
            continue
        identity = _identity(state, Classification("matched", "described", effect="send", operation=operation))
        label = describe(state.store.transaction(), auth, identity, operation)
        title = None
        if type(label) is Description and label.identity == identity and _valid(label.title):
            title = label.title
            titles.add(" ".join(normalize("NFKC", title).casefold().split()))
        rows.append(Operation(identity, title, saved.get("operation") == identity))
    return tuple(rows), bool(rows) and len(titles) == len(rows)


@dataclass(frozen=True, repr=False)
class _Terms:
    account: str | None
    operations: tuple[Operation, ...]
    block: str | None
    limit: str | None
    inactive: str | None

    @property
    def active(self):
        return self.inactive is None


def _options(setting, terms):
    automatic = "This operation may send without asking. Other checks still apply."
    ask = "Someone must approve each send."
    effect = {"automatic": automatic, "ask": ask, "conditional": "Sending depends on the tool review."}[setting]
    return (
        Option("follow", "Follow the connection", terms.block or effect, "Future changes to the connection apply here too."),
        Option("ask", "Always ask before sending", terms.block or ask, "This stays in place through edits and reconnections."),
        Option("automatic", "Allow automatic sending", terms.limit or automatic, "Only the selected operation with this account, task and schedule. It can continue when the connection starts asking.", terms.limit),
    )


class TaskSending:
    """Local host callbacks run under the same admissions as the last send check."""

    def __init__(self, current, launch, management, describe, sender):
        self.current = current
        self.launch = launch
        self.management = management
        self.describe = describe
        self.sender = sender

    def _terms(self, state, host, decision, task, saved):
        auth = state.auth
        limits = state.limits
        identity = state.row["period"]
        sender = self.sender(state.store.transaction(), auth, identity)
        account = sender.title if type(sender) is Description and sender.identity == identity and _valid(sender.title) else None
        operations, distinct = _operations(state, host, self.describe, saved)
        block = None
        if limits.drafts_only is not False or decision.excluded or decision.pending or host.checkpoint()[0].enabled is not True:
            block = "Sending is blocked."
        elif limits.always_ask is not False:
            block = "The current rules require approval for every send."
        reason = block
        if not reason:
            if auth.route.tool not in limits.ordinary:
                reason = "The current rules do not allow this exception."
            elif not account:
                reason = "The account cannot be shown."
            elif not distinct:
                reason = "The available operations cannot be identified separately."
        inactive = None
        if saved["choice"] == "automatic":
            inactive = reason
            if inactive is None and not any(item.selected and saved["grant"] == _grant(state, task, item) for item in operations):
                inactive = "The permission no longer covers this task, account or operation."
        return _Terms(account, operations, block, reason, inactive)

    def _review(self, store, host, db, task_id):
        from deerflow.mcp.tool_trust import ToolTrust

        source = host.tool_trust
        _require(type(source) is ToolTrust and source.choices.tasks is self)
        actor = host.person()
        state = source._read(store, host, db)
        auth = state.auth
        task = _current(self, store, auth, task_id)
        rights = self.management(store.transaction(), auth, actor, task)
        _require(type(rights) is Control and (rights.actor, rights.owner, rights.connection) == (actor, auth.owner, auth.route.connection))
        _require(_approved(rights.task) == _approved(task))
        _require(_valid(actor, rights.task_right, rights.connection_right, rights.settings_revision, rights.policy_revision, rights.team_name, rights.task_name, rights.connection_name))
        source.choices._manage(actor, auth, "connection")
        source.choices._manage(actor, auth, "task")
        saved = _read(store, auth, db, task)
        limits = state.limits
        name = auth.route.tool
        decision = state.check(name)
        terms = self._terms(state, host, decision, task, saved)
        connection = source.choices.ordinary(state.current, auth, limits, include_task=False)
        setting = "automatic" if decision.covered or connection else "conditional" if decision.scope == "keep" else "ask"
        evidence = [auth.binding, decision.token, asdict(rights), saved, setting, terms.account, terms.block, terms.limit, terms.inactive, [asdict(o) for o in terms.operations]]
        token = store.seal([*evidence, sorted(limits.ordinary), sorted(limits.excluded), limits.drafts_only, limits.always_ask])
        _require(actor == host.person() and host.authorize() == auth)
        view = Review(rights.team_name, rights.task_name, rights.connection_name, terms.account, setting, saved["choice"], terms.block, terms.active, terms.inactive, _options(setting, terms), terms.operations, token)
        return view, state, task

    def inspect(self, store, host, task_id):
        with store.write() as db:
            return self._review(store, host, db, task_id)[0]

    def save(self, store, host, task_id, token, mode, operation=None):
        with store.write() as db:
            view, state, task = self._review(store, host, db, task_id)
            _require(type(token) is str and token == view.token)
            _require(type(mode) is str and any(item.mode == mode and item.available for item in view.options))
            record = dict(choice=mode, revision=uuid4().hex)
            if mode == "automatic":
                _require(type(operation) is str and any(item.key == operation for item in view.operations))
                if "intervals" not in state.row:
                    state.row["intervals"] = {}
                    published(state.row, state.observation)
                    state.save()
                selected = next(item for item in view.operations if item.key == operation)
                record.update(operation=operation, grant=_grant(state, task, selected))
            else:
                _require(operation is None)
            owner, key = _scope(store, state.auth), _pair(store, task)
            area = db.setdefault("task_choices", {}).setdefault(owner, {})
            area[key] = {**record, "seal": store.seal([owner, key, record])}
            _require(len(area) <= 1024)

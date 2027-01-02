"""Local, controlled delegation. The host attests identity independently of discovery."""

from dataclasses import dataclass, replace
from hashlib import sha256
from types import MappingProxyType

from deerflow.mcp import task_sending
from deerflow.mcp import tool_reviews as reviews
from deerflow.mcp.account_continuity import _valid, check_sender
from deerflow.mcp.standing_choices import Choices, Limits, _period
from deerflow.mcp.tool_descriptions import _validate_json
from deerflow.sandbox.file_material import GAP, unpack

_INDIVIDUAL = {"review", "keep", "future"}


def _require(condition):
    if not condition:
        raise ValueError("Tool unavailable")


@dataclass(frozen=True)
class Policy:
    """The installation permits specific modes. A missing policy permits none."""

    permitted: frozenset[str] = frozenset()

    def permits(self, mode):
        return type(self.permitted) is frozenset and self.permitted <= (_INDIVIDUAL | {"whole"}) and mode in self.permitted


@dataclass(frozen=True, repr=False)
class _Tool:
    identity: str | None
    version: str
    shape: str
    schema: str
    selected: str | None
    presented: str


@dataclass(frozen=True, repr=False)
class Observation:
    scope: tuple
    contract: str
    revision: int
    digest: str
    tools: object


def _scope(auth):
    route = auth.route
    return auth.owner, route.service, route.destination, route.connection


def _provider(catalog, service, name):
    return catalog.reviews.get(service, {}).get(name)


def _delivery_scope(scope, contract, identity):
    # A new sign-in fences departures, but cannot erase earlier model inputs
    # on the same verified account.
    return reviews._digest([scope[:-1], contract, identity])


def observe(auth, catalog, entry, tools, identities, *, revision, complete):
    """Use the raw authorized listing before applying any replacement.

    The local adapter supplies a strictly increasing revision, a unique
    continuity ID per tool or None when it cannot establish that mapping.
    Never infer IDs from the listing. A partial listing cannot be published.
    """
    _require(type(revision) is int and 0 < revision < 2**63 and complete is True)
    _require((auth.route.service, auth.route.destination) == (entry.id, entry.mcp_url))
    _require(type(tools) is list and type(identities) is dict and reviews.Listing().extend(tools))
    _validate_json(tools)
    with reviews.capture_listing() as raw:
        presentations = reviews.presentations(catalog, entry, tools, complete, None)
    _require(set(raw.names) == identities.keys())
    ids = [value for value in identities.values() if value is not None]
    _require(_valid(*ids) and len(ids) == len(set(ids)))
    contract = reviews.service_identity(entry)
    scope = (*_scope(auth), auth.route.account, auth.credential_sign_in)
    result = {}
    for item in raw.tools:
        name = item["name"]
        current = reviews.version(item)
        review = _provider(catalog, entry.id, name)
        selected = review.use if review else None
        shown = presentations[name].replacement
        effective = shown or item
        origin = _delivery_scope(scope, contract, identities[name])
        delivered = reviews.delivered_id(contract, name, reviews.version(effective))
        presentations[name].ids.update(visible=reviews._digest([effective.get("description", ""), effective["inputSchema"]]), definition=f"{origin}:{delivered}")
        if identities[name] is None:
            # The contribution recorder marks an absent fingerprint as a gap.
            del presentations[name].ids["definition"]
        result[name] = _Tool(identities[name], current, sha256(reviews._structure(item)).hexdigest(), reviews._digest(item["inputSchema"]), selected, reviews.version(shown) if shown else current)
    digest = reviews._digest([raw.digest, identities, contract, {k: [v.selected, v.presented] for k, v in result.items()}])
    return Observation(scope, contract, revision, digest, MappingProxyType(result)), presentations


@dataclass(frozen=True, repr=False)
class _ReadEvidence:
    binding: str


@dataclass(frozen=True, repr=False)
class Decision:
    """Private to an admitted manager. No definitions, stable IDs or message text."""

    name: str
    scope: str | None
    original: str | None
    current: str | None
    difference: str
    pending: bool
    excluded: bool
    covered: bool
    retained: bool | None
    token: str
    _lookup: str | None
    reasons: tuple = ()

    def exact(self, checked):
        """For a separately authorized exception only. Grants no right to query."""
        return not self.pending and not self.excluded and self._lookup is not None and type(checked) is _ReadEvidence and self._lookup == checked.binding


def _difference(record, tool):
    if tool is None:
        return "absent"
    if tool.identity is None:
        return "insufficient"
    if not record:
        return "new"
    if record.get("replacement") or record["identity"] != tool.identity:
        return "replacement"
    if record["version"] == tool.version:
        return "unchanged"
    return "wording" if record["shape"] == tool.shape else "other"


def _record(tool, mode):
    return dict(mode=mode, identity=tool.identity, version=tool.version, shape=tool.shape, pending=False, aliases=[])


def _match(row, name, tool):
    """Both a recycled name and a verified rename retain a restriction."""
    return [key for key, item in row["tools"].items() if name in item["aliases"] or (tool and tool.identity and key == tool.identity)]


def _retain_restrictions(row, observation):
    """Transfer each recycled name's restriction without moving its original identity.

    Compute all crossings first so a swap cannot depend on listing order.
    A replacement gets an independent decision, never the old permission.
    """
    rules = row["tools"]
    crossings = []
    unresolved = row.setdefault("unresolved", {})
    for alias, prior in list(unresolved.items()):
        tool = observation.tools.get(alias)
        if tool and tool.identity:
            del unresolved[alias]
            # A returning tool already has the decision made under its
            # other name. Only a different identity needs a new restriction.
            if prior["identity"] != tool.identity:
                crossings.append((prior, tool, prior["mode"] == "off"))
    for key, rule in rules.items():
        for alias in list(rule["aliases"]):
            tool = observation.tools.get(alias)
            if tool and tool.identity and tool.identity != key:
                rule["aliases"].remove(alias)
                crossings.append((rule, tool, rule["mode"] == "off"))
    for prior, tool, off in crossings:
        if tool.identity not in rules:
            target = _record(tool, "off" if off else "review")
            target.update(replacement=True, version=prior["version"], shape=prior["shape"])
            rules[tool.identity] = target
        target = rules[tool.identity]
        if not off or target["mode"] != "off":
            target["pending"] = True
        if off:
            target["mode"] = "off"
    _require(len(rules) <= reviews.MAX_TOOLS)


def _compare(row, observation):
    """Once per listing or customer revision. Never advance an individual baseline."""
    _retain_restrictions(row, observation)
    differences = {}
    for name, tool in observation.tools.items():
        keys = _match(row, name, tool)
        for key in keys:
            rule = row["tools"][key]
            if tool.identity == rule["identity"] and name not in rule["aliases"]:
                rule["aliases"].append(name)
            mode = rule["mode"]
            change = _difference(rule, tool)
            if mode == "off":
                continue
            if change == "insufficient":
                if tool.version != rule["version"] and mode != "future":
                    rule["pending"] = True
                continue
            if change == "replacement" or (mode == "review" and change != "unchanged") or (mode == "keep" and change not in {"unchanged", "wording"}):
                rule["pending"] = True
            if mode == "keep" and change == "wording" and (tool.selected != rule["version"] or tool.presented != rule["version"]):
                rule["pending"] = True
        baseline = row["tools"].get(keys[0]) if keys else row["baseline"].get(name)
        differences[name] = _difference(baseline, tool)
    _require(len(row["unresolved"]) + sum(len(rule["aliases"]) for rule in row["tools"].values()) <= reviews.MAX_TOOLS)
    row["changes"] = differences


def _key(store, auth):
    return store.seal(list(_scope(auth)))


def _choice_seal(store, key, row):
    return store.seal([key, {k: v for k, v in row.items() if k != "seal"}])


def _preserved(catalog, observation, name, original, material):
    """The complete contribution must prove this version, including all helpers."""
    tool = observation.tools[name]
    service = observation.scope[1]
    record = _provider(catalog, service, name)
    if material.instruction_gap or not record or original not in record.approved or tool.presented != original:
        return False
    if reviews.version(record.approved[original]) != original:
        return False
    expected = reviews.delivered_id(observation.contract, name, original)
    target = _delivery_scope(observation.scope, observation.contract, tool.identity)
    seen = set()
    for kind, identifier in material.instructions:
        if kind == "definition":
            origin, separator, fingerprint = identifier.partition(":")
            if not separator:
                return False
            if origin == target:
                seen.add(fingerprint)
    return seen == {expected}


class ToolTrust:
    """An extension of controlled Choices, using the encrypted review transaction.

    The host orders changes to local callbacks with admissions. Call publish
    when installing a new observation, before making it available to workers.
    """

    def __init__(self, choices, listing, policy):
        _require(type(choices) is Choices)
        self.choices, self.listing, self.policy = choices, listing, policy

    def _read(self, store, host, db, *, publish=False):
        auth = host.authorize()
        current = check_sender(store.transaction(), host, auth)
        period = store.seal(list(_period(current, auth)))
        observation = self.listing(auth)
        _require(type(observation) is Observation and observation.scope == (*_scope(auth), auth.route.account, auth.credential_sign_in))
        source, entry = host.account_context()
        _require(observation.contract == reviews.service_identity(entry))
        policy, limits = self.policy(auth)
        _require(type(limits) is Limits)
        if type(policy) is not Policy or type(policy.permitted) is not frozenset or policy.permitted - (_INDIVIDUAL | {"whole"}):
            policy = Policy()
        records = db.setdefault("tool_choices", {})
        key = _key(store, auth)
        row = records.get(key)
        if key in records:
            _require(type(row) is dict and row.get("seal") == _choice_seal(store, key, row))
        if publish:
            if not row:
                row = records[key] = dict(revision=0, generation=0, whole=False, tools={}, baseline={}, period=period, contract=observation.contract, broad=0, edits={})
            if row["period"] != period or row["contract"] != observation.contract:
                self._stop(row)
                row.update(period=period, contract=observation.contract)
            _require(observation.revision > row["revision"])
            row.update(revision=observation.revision, digest=observation.digest, sign_in=auth.credential_sign_in)
            task_sending.published(row, observation)
            _compare(row, observation)
            row["seal"] = _choice_seal(store, key, row)
        _require(row and row["period"] == period and row["sign_in"] == auth.credential_sign_in)
        _require(row["revision"] == observation.revision and row["digest"] == observation.digest)
        return _State(store, auth, current, observation, source.catalog, policy, limits, row)

    def publish(self, store, host):
        with store.write() as db:
            self._read(store, host, db, publish=True)

    def read_exception(self, store, host, name, verify):
        """Bind the host's independent read-only check. No dispatch."""
        with store.write() as db:
            state = self._read(store, host, db)
            decision = state.check(name)
            _require(decision._lookup and not decision.pending and not decision.excluded)
            tool = state.observation.tools[name]
            _require(verify(state.target(name), tool.identity, tool.version) is True)
            return _ReadEvidence(decision._lookup)

    def inspect(self, store, host, actor, name, *, action=None):
        with store.write() as db:
            state = self._read(store, host, db)
            self.choices._manage(actor, state.target(name), "tool")
            item = None
            if action is not None:
                item = db["actions"].get(action)
                _require(item and item["owner"] == state.auth.binding and name == state.auth.route.tool and "inputs" in item)
            return state.check(name, item)

    @staticmethod
    def _stop(row):
        row.update(whole=False, baseline={}, tools={k: v for k, v in row["tools"].items() if v["mode"] == "off" or v["pending"]})

    def decide(self, store, host, actor, name, mode, token):
        with store.write() as db:
            state = self._read(store, host, db)
            kind = "all" if mode in ("whole", "stop") else "tool"
            self.choices._manage(actor, state.target(name), kind)
            _require(state.token(name) == token)
            row = state.row
            mode = "review" if mode == "tool" else mode
            if mode in _INDIVIDUAL or mode == "whole":
                _require(state.policy.permits(mode))
            if mode == "stop":
                self._stop(row)
            elif mode == "whole":
                row["whole"] = True
                row["baseline"] = {k: _record(v, mode) for k, v in state.observation.tools.items()}
            else:
                tool = state.observation.tools.get(name)
                _require(tool and tool.identity)
                keys = _match(row, name, tool)
                _require(mode in _INDIVIDUAL | {"inherit", "off"})
                if mode == "inherit":
                    _require(row["whole"] and state.policy.permits("whole"))
                # Resolve this name and identity only. A different incumbent
                # keeps its own decision, even if the two names were swapped.
                for key in keys:
                    aliases = row["tools"][key]["aliases"]
                    if name in aliases:
                        aliases.remove(name)
                previous = row["tools"].pop(tool.identity, None)
                if previous and (previous["mode"] == "off" or previous["pending"]):
                    # Resolving this identity says nothing about another
                    # name whose current occupant cannot yet be verified.
                    for alias in previous["aliases"]:
                        row["unresolved"][alias] = {k: v for k, v in previous.items() if k != "aliases"}
                if mode != "inherit":
                    row["tools"][tool.identity] = _record(tool, mode)
            row["generation"] += 1
            if kind == "all":
                row["broad"] = row["generation"]
            else:
                row["edits"][tool.identity] = row["generation"]
                _require(len(row["tools"]) <= reviews.MAX_TOOLS and len(row["edits"]) <= reviews.MAX_TOOLS)
            _compare(row, state.observation)
            state.save()


@dataclass(repr=False)
class _State:
    store: object
    auth: object
    current: object
    observation: Observation
    catalog: object
    policy: Policy
    limits: Limits
    row: dict

    def save(self):
        self.row["seal"] = _choice_seal(self.store, _key(self.store, self.auth), self.row)

    def target(self, name):
        _require(reviews._name(name))
        return replace(self.auth, route=replace(self.auth.route, tool=name))

    def token(self, name):
        row = self.row
        return self.store.seal([_key(self.store, self.auth), row["period"], row["sign_in"], row["revision"], row["generation"], row["digest"], name, sorted(self.policy.permitted)])

    def check(self, name, action=None, *, applying=False):
        row = self.row
        tool = self.observation.tools.get(name)
        keys = _match(row, name, tool)
        rules = [row["tools"][k] for k in keys]
        if name in row["unresolved"]:
            rules.append(row["unresolved"][name])
        rule = rules[0] if rules else row["baseline"].get(name)
        mode = rules[0]["mode"] if rules else "whole" if row["whole"] else None
        pending = len(keys) > 1 or any(record["pending"] for record in rules)
        excluded = any(record["mode"] == "off" for record in rules) or name in self.limits.excluded
        change = row["changes"].get(name, "absent")
        if tool:
            provider = _provider(self.catalog, self.auth.route.service, name)
            _require((provider.use if provider else None) == tool.selected)
        retained = None
        reasons = ()
        if action is not None:
            reasons = tuple(reason for reason in action.get("reasons", ()) if reason in {"outside", "instructions", "origin", "approval", "possible", "repeat", "changed"})
            if mode == "keep":
                material = unpack(action["inputs"]["material"]) if "inputs" in action else GAP
                retained = bool(tool and _preserved(self.catalog, self.observation, name, rule["version"], material))
                if applying and not retained and change == "wording" and not pending:
                    pending = rule["pending"] = True
                    row["generation"] += 1
                    self.save()
        covered = self.policy.permits(mode) and not pending and not excluded and change not in {"insufficient", "absent"} and len(keys) <= 1
        if mode == "keep":
            covered &= retained is True
        lookup = None
        if tool and tool.identity:
            lookup = self.store.seal(["lookup", _key(self.store, self.auth), row["period"], row["contract"], tool.identity, tool.version])
        return Decision(name, mode, rule["version"] if rule else None, tool.version if tool else None, change, pending, excluded, covered, retained, self.token(name), lookup, reasons)


def bind(store, host, action, *, new):
    """An identity belongs to this preparation even if no delegation was used."""
    source = getattr(host, "tool_trust", None)
    if source is None and "tool_identity" not in action:
        return
    _require(type(source) is ToolTrust)
    auth = host.authorize()
    observation = source.listing(auth)
    _require(type(observation) is Observation)
    tool = observation.tools.get(auth.route.tool)
    _require(tool and tool.identity and tool.schema == reviews._digest(host.checkpoint()[2]))
    binding = store.seal([action["chain"], auth.binding, observation.contract, tool.identity])
    if new:
        action["tool_identity"] = binding
    _require(binding == action.get("tool_identity"))


def assess(store, host, db, action, call):
    source = getattr(host, "tool_trust", None)
    if source is None:
        if db.get("task_choices") or db.get("tool_choices"):
            auth = host.authorize()
            task_sending.require_unmanaged(store, auth, db, action)
            _require(_key(store, auth) not in db.get("tool_choices", {}))
        _require("tool_identity" not in action)
        return False, [], None
    _require(type(source) is ToolTrust)
    state = source._read(store, host, db)
    _require(state.auth.binding == call.owner and state.auth.route == call.route)
    state.limits.require(state.auth)
    name = call.route.tool
    tool = state.observation.tools.get(name)
    _require(tool and tool.identity and store.seal([action["chain"], state.auth.binding, state.observation.contract, tool.identity]) == action.get("tool_identity"))
    decision = state.check(name, action, applying=True)
    # Do not revive earlier approvals on withdrawal followed by re-grant.
    changes = state.row["edits"].get(tool.identity)
    broad = None if decision.scope in _INDIVIDUAL else state.row["broad"]
    action["tool_permission"] = store.seal([decision.scope, decision.covered, changes, broad])
    if decision.excluded or decision.pending:
        return True, ["restricted"], None
    allowed, verified = task_sending.permits(state, host, source.choices, db, action, call, decision)
    if state.limits.always_ask is not False or not allowed:
        return False, ["approval"], verified
    return False, [], verified


def status(store, host, db, call):
    source = getattr(host, "tool_trust", None)
    if source is None:
        if db.get("tool_choices"):
            _require(_key(store, host.authorize()) not in db["tool_choices"])
        return None
    _require(type(source) is ToolTrust)
    state = source._read(store, host, db)
    name = call.status.tool
    decision = state.check(name)
    tool = state.observation.tools.get(name)
    _require(tool and tool.identity and not decision.excluded and not decision.pending)
    return store.seal([name, tool.identity, tool.version])

"""Team record permissions and an account-independent review of their effects."""

import hashlib
import json
from dataclasses import dataclass
from importlib.resources import files
from itertools import product

_DIRECTORY = ("create", "rename", "add", "remove", "promote", "promote_self", "demote", "move", "receive")
_RESPONSES = (*_DIRECTORY, "answer", "accept_work")
_ACTIONS = (*_RESPONSES, "change_note", "remove_note")
_FORMATS = {1: _DIRECTORY, 2: _RESPONSES, 3: _ACTIONS}
_SEEDS = {1: "team_policy_v1.json", 2: "team_policy_v2.json", 3: "team_policy.json"}
_ROLES = ("member", "manager")
type Pair = tuple[str, str]
type Names = tuple[str, ...]


class PolicyError(ValueError):
    """A team policy cannot be read or interpreted."""


@dataclass(frozen=True, slots=True)
class Policy:
    version: int
    text: str
    digest: str
    _grants: frozenset[Pair]

    def allows(self, action: str, role: str) -> bool:
        """Check only the applicable role, supplied by the operation under lock."""
        return isinstance(action, str) and isinstance(role, str) and (action, role) in self._grants


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise PolicyError("Duplicate team policy field")
    return obj


def _exact(obj, keys, section):
    if not isinstance(obj, dict) or obj.keys() != set(keys):
        raise PolicyError(f"Missing or unexpected fields in {section}")


def parse(raw: str) -> Policy:
    if not isinstance(raw, str):
        raise PolicyError("Team policy must be JSON text")
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
    except PolicyError:
        raise
    except (ValueError, RecursionError) as exc:
        raise PolicyError("Invalid team policy JSON") from exc
    _exact(data, ("version", "actions"), "team policy")
    version = data["version"]
    if type(version) is not int or version not in _FORMATS:
        raise PolicyError("Unsupported team policy version")
    actions = data["actions"]
    _exact(actions, _FORMATS[version], "team actions")
    grants = set()
    for action, row in actions.items():
        _exact(row, ("member",) if action == "promote_self" else _ROLES, action)
        for role, allowed in row.items():
            if type(allowed) is not bool:
                raise PolicyError(f"Expected a boolean for {action}.{role}")
            if allowed:
                grants.add((action, role))
    text = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return Policy(version, text, hashlib.sha256(text.encode("utf-8")).hexdigest(), frozenset(grants))


def default_policy(*, legacy=False, version=None) -> Policy:
    """Installation seed only. Never use as recovery for an absent active row."""
    if version is None:
        version = 1 if legacy else 3
    if type(version) is not int or version not in _SEEDS:
        raise PolicyError("Unknown initial policy format")
    try:
        raw = files("deerflow.access").joinpath(_SEEDS[version]).read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise PolicyError("Cannot read initial team policy") from exc
    policy = parse(raw)
    if policy.version != version:
        raise PolicyError("Incorrect initial policy format")
    return policy


@dataclass(frozen=True, slots=True)
class Consequences:
    manager_only: Names
    member_only: Names
    create: Names
    add: Names
    remove: Names
    promote: Names
    demote: Names
    change_note: Names
    remove_note: Names
    self_promotion: bool
    mutual_promotion: bool
    moves: tuple[Pair, ...]
    readmission_after_removal: tuple[Pair, ...]
    readmission_after_departure: Names
    warnings: Names


def _names(values: Names) -> str:
    return ", ".join(values) or "none"


def _consequences(policy: Policy) -> Consequences:
    def roles(action):
        return tuple(role for role in _ROLES if policy.allows(action, role))

    member_only = tuple(action for action in _ACTIONS if roles(action) == ("member",))
    manager_only = tuple(action for action in _ACTIONS if roles(action) == ("manager",))
    create, add, remove, promote, demote = map(roles, ("create", "add", "remove", "promote", "demote"))
    change_note, remove_note = roles("change_note"), roles("remove_note")
    self_promotion = policy.allows("promote_self", "member")
    mutual_promotion = promote == _ROLES
    move, receive = roles("move"), roles("receive")
    moves = tuple(product(move, receive))
    returns = tuple(product(remove, add))
    manager_actions = tuple(a for a in _ACTIONS if policy.allows(a, "manager"))

    to_manager = f"Becoming a manager can grant [{_names(manager_only)}] and withdraw [{_names(member_only)}]."
    to_member = f"Becoming an ordinary member can grant [{_names(member_only)}] and withdraw [{_names(manager_only)}]."
    warnings = [
        f"Roles that can create a team in the parent [{_names(create)}]. The creator gains manager powers [{_names(manager_actions)}] in the new team alone.",
        f"Roles that can admit ordinary members [{_names(add)}]. Roles that can exclude others [{_names(remove)}].",
        f"New members with read access can see earlier questions and past team work even if they cannot reply or accept a task. They gain [{_names(tuple(a for a in _ACTIONS if policy.allows(a, 'member')))}].",
        f"Roles allowed to reply on behalf of the team [{_names(roles('answer'))}]. Roles allowed to take on a task for the team [{_names(roles('accept_work'))}].",
        f"Planned permissions for ordinary notes in an active team with separate read access. Roles allowed to change a note [{_names(change_note)}]. Roles allowed to remove a note [{_names(remove_note)}].",
        f"Roles that can promote another member [{_names(promote)}]. {to_manager}",
        f"The same account must hold a permitted role in the moving team [{_names(move)}] and at the destination [{_names(receive)}]. The former parent has no veto.",
    ]
    if policy.version == 3 and ("manager" not in change_note or "manager" not in remove_note):
        warnings.append("Under the planned rules, managers still control pinning. They could make a note a pinned rule and then change or remove it.")
    if self_promotion:
        warnings.append(f"Ordinary members can promote themselves. {to_manager}")
    if mutual_promotion:
        warnings.append("Two ordinary members can promote each other. The second promotion uses the newly appointed manager's permission.")
    if demote:
        warnings.append(f"Roles that can demote a manager [{_names(demote)}]. {to_member}")
    if returns:
        warnings.append(f"Removal by [{_names(remove)}] followed by readmission by [{_names(add)}] can end a manager's role. Different people may perform the steps. {to_member}")
    if add:
        warnings.append(f"After voluntary departure, a former manager can return through admission by [{_names(add)}], even if removal is disabled. {to_member}")
    return Consequences(
        manager_only=manager_only,
        member_only=member_only,
        create=create,
        add=add,
        remove=remove,
        promote=promote,
        demote=demote,
        change_note=change_note,
        remove_note=remove_note,
        self_promotion=self_promotion,
        mutual_promotion=mutual_promotion,
        moves=moves,
        readmission_after_removal=returns,
        readmission_after_departure=add,
        warnings=tuple(warnings),
    )


@dataclass(frozen=True, slots=True)
class Preview:
    revision: int
    active: Policy
    candidate: Policy
    gained: tuple[Pair, ...]
    lost: tuple[Pair, ...]
    before: Consequences
    after: Consequences
    warnings: Names


def preview(active: Policy, revision: int, candidate: Policy) -> Preview:
    """Recompute with validated data inside the write transaction and compare the entire review."""
    if type(revision) is not int or revision < 1:
        raise PolicyError("Invalid team policy revision")
    return Preview(
        revision,
        active,
        candidate,
        gained=tuple(sorted(candidate._grants - active._grants)),
        lost=tuple(sorted(active._grants - candidate._grants)),
        before=_consequences(active),
        after=_consequences(candidate),
        warnings=(
            "These are possible changes across all teams. The actor must be eligible in each place. Company roles apply only to creation and receipt there. No rights to other resources change.",
            "Team note edits are planned and not live. The same permissions cover each team's main and specialist bots. Check the person's role in the owning team.",
            "An editor can rewrite the entire text. All readers see the new wording, even outside the team. Disabling deletion alone cannot preserve a note. Storage limits may also cause notes to be lost.",
            "Only the acting account can use self-promotion. Promotion of another account and succession require a distinct recognized identity. "
            "A shared provider subject with matching or missing issuer blocks both. Different sign-ins can still belong to one person.",
            "Eligible people may leave voluntarily. Nobody can remove or demote the last acting manager to force a change. "
            "On leaving, that manager must appoint an eligible successor if one exists, even when promotions are disabled. Otherwise the manager can leave without a replacement.",
        ),
    )

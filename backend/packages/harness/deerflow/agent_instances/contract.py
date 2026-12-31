"""Instance authority and adopted definitions are independent of chat identity."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from deerflow.config.agents_config import AgentConfig
from deerflow.spaces.contract import PrincipalRef, validate_generation, validate_name


class AgentDenied(PermissionError):
    """Unknown, inaccessible or unauthorized persistent instance."""

    def __init__(self, *args, reason: str | None = None) -> None:
        super().__init__(*args)
        self.reason = reason


class AgentLifecycleChanged(AgentDenied):
    """A still-authorized reply observed a change to its instance."""

    def __init__(self, workspace_identity: object):
        super().__init__("Agent execution authority changed")
        self.workspace_identity = workspace_identity


class HumanIdentityUnavailable(AgentDenied):
    """The previously admitted person no longer resolves as an active caller."""


class AgentConflict(RuntimeError):
    """Stale instance generation or reused creation identity with another intent."""

    def __init__(self, *args, reason: str | None = None) -> None:
        super().__init__(*args)
        self.reason = reason


class Refusal(Exception):
    """A host refusal with a stable code, status and fallback sentence."""

    status = 409
    reason = ""

    def __init__(self, detail: str, *, status: int | None = None, reason: str | None = None, **extra):
        super().__init__(detail)
        self.detail = detail
        if status is not None:
            self.status = status
        if reason is not None:
            self.reason = reason
        self.extra = extra


WORKSPACE_OUTCOME_UNVERIFIED = "workspace-outcome-unverified"


# Why a saved choice gives nothing: the service sorts no tools any more, or nobody can read it.
CHOICE_PROBLEMS = frozenset({"choice-without-lists", "choice-unreadable"})
# Why nothing uses a connection that is kept as it is. They are worked out when it is read: it needs no repair.
KEPT_REASONS = frozenset({"app-unavailable", "private-not-allowed", *CHOICE_PROBLEMS})


class ExecutionUnavailable(Refusal):
    reason = "execution-unavailable"

    def __init__(self, execution_reason: str | None):
        detail = "Synths cannot run on this deployment right now."
        if execution_reason == WORKSPACE_OUTCOME_UNVERIFIED:
            detail = "Work in this workspace was interrupted and the command outcome is unknown. Check the saved files or the affected service before running it again."
        super().__init__(detail, execution_reason=execution_reason)


class ResidentUnavailable(Refusal):
    """The AI agent's workspace cannot admit this run now."""

    template = ""

    def __init__(self, name: str, **extra):
        super().__init__(self.template.format(name=name), **extra)


class ResidentBusy(ResidentUnavailable):
    reason = "busy"
    template = "Too much is running at once, so {name} could not start. Try again in a minute."


class ResidentWorkLimit(ResidentUnavailable):
    reason = "work-limit"
    template = "As many tasks of synths are running as this deployment runs at once. Start this one when one of them finishes."


class ResidentRunLimit(ResidentUnavailable):
    reason = "run-limit"
    template = "{name} is already working in two conversations. Try again when one of them finishes."


class ResidentRestarting(ResidentUnavailable):
    reason = "restarting"
    template = "{name}'s workspace restarts once another conversation finishes. Try again in a few minutes."


class ResidentStartingElsewhere(ResidentUnavailable):
    reason = "starting-elsewhere"
    template = "Another conversation is starting {name}. Try again in a moment."


class ResidentStartFailed(ResidentUnavailable):
    reason = "start-failed"
    template = "{name}'s workspace did not start. Try again."


class ResidentFilesFull(ResidentUnavailable):
    reason = "files-full"
    template = "{name}'s files are full, so {name} cannot start. Delete files or ask for more room."


class ResidentFilesBusy(ResidentUnavailable):
    reason = "storage-busy"
    template = "{name}'s files are being changed right now and cannot be used. Try again in a few minutes."


class LeftConversation(Refusal, AgentDenied):
    """The person a run answers is no longer in its conversation."""

    def __init__(self):
        super().__init__("You are no longer in this conversation, so this reply was stopped.", reason="not-participant")


RESIDENT_INTERRUPTED = "ResidentInterrupted"


PRIVATE, SHARED = "private", "shared"
OWNER_SET_HOW = frozenset({"created", "upgrade", "hand-over", "assigned", "changed", "returned"})


@dataclass(frozen=True)
class DefinitionSnapshot:
    owner_id: str
    config_json: str
    soul: str
    revision: str

    @classmethod
    def capture(cls, *, owner_id: str, config: dict, soul: str) -> DefinitionSnapshot:
        PrincipalRef("human", owner_id)
        parsed = AgentConfig.model_validate(config)
        if not re.fullmatch(r"[A-Za-z0-9-]{1,128}", parsed.name) or not isinstance(soul, str):
            raise ValueError("Invalid custom definition")
        # Keep the captured document exact. Adding an optional AgentConfig
        # default in a future binary must not rewrite a published revision.
        normalized = dict(config)
        config_json = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        document = json.dumps({"owner_id": owner_id, "config": normalized, "soul": soul}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(document) > 256 * 1024:
            raise ValueError("An adopted definition exceeds 256 KiB")
        return cls(owner_id, config_json, soul, hashlib.sha256(document).hexdigest())

    @property
    def config(self) -> dict:
        return json.loads(self.config_json)

    def validated(self) -> DefinitionSnapshot:
        result = self.capture(owner_id=self.owner_id, config=self.config, soul=self.soul)
        if result != self:
            raise ValueError("Adopted definition does not match its recorded revision")
        return result


def _moment(value: datetime | None) -> datetime | None:
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


@dataclass(frozen=True)
class InstanceIdentity:
    """One synth as its row says. A change of owner moves no generation and stops
    no work, so who owns it is not part of the identity two reads compare."""

    id: str
    principal: PrincipalRef
    name: str
    owner_id: str | None = field(compare=False)
    creator_id: str
    definition_revision: str
    home_id: str | None
    status: str
    generation: int
    sharing: str
    previous_owner_id: str | None = field(default=None, compare=False)
    ownerless_since: datetime | None = field(default=None, compare=False)
    ownerless_reason: str | None = field(default=None, compare=False)
    owner_since: datetime | None = field(default=None, compare=False)
    owner_set_by: str | None = field(default=None, compare=False)
    owner_set_how: str = field(default="created", compare=False)
    owner_seen_at: datetime | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not re.fullmatch(r"[0-9a-f]{32}", self.id) or self.principal != PrincipalRef("nonhuman", "agent:" + self.id):
            raise ValueError("Invalid persistent agent principal")
        validate_name(self.name)
        validate_generation(self.generation)
        PrincipalRef("human", self.creator_id)
        if self.sharing not in {PRIVATE, SHARED} or self.owner_set_how not in OWNER_SET_HOW:
            raise ValueError("Invalid synth sharing or owner record")
        if self.owner_id is not None:
            PrincipalRef("human", self.owner_id)
        if (self.owner_id is None) != (self.previous_owner_id is not None and self.ownerless_since is not None and self.ownerless_reason in {"account-off", "seat-released"}):
            raise ValueError("A synth has an owner or a record of why it has none")
        if self.owner_id is None and self.sharing == PRIVATE and self.status in {"active", "suspended"}:
            raise ValueError("A private synth always has its owner")
        if not isinstance(self.definition_revision, str) or not re.fullmatch(r"[0-9a-f]{64}", self.definition_revision):
            raise ValueError("Invalid adopted definition revision")
        if self.home_id is not None and not re.fullmatch(r"[0-9a-f]{32}", self.home_id):
            raise ValueError("Invalid persistent home reference")
        if self.status not in {"provisioning", "active", "suspended", "deleted"} or (self.status != "provisioning" and self.home_id is None):
            raise ValueError("Invalid persisted agent lifecycle")

    @classmethod
    def from_row(cls, row) -> InstanceIdentity:
        return cls(
            row.id,
            PrincipalRef("nonhuman", row.principal_id),
            row.name,
            row.owner_id,
            row.creator_id,
            row.definition_revision,
            row.home_id,
            row.status,
            row.generation,
            row.sharing,
            row.previous_owner_id,
            _moment(row.ownerless_since),
            row.ownerless_reason,
            _moment(row.owner_since),
            row.owner_set_by,
            row.owner_set_how,
            _moment(row.owner_seen_at),
        )


@dataclass(frozen=True)
class AgentInstance(InstanceIdentity):
    """A synth as one person with access sees it; ``access`` is their relation to it."""

    access: str = field(kw_only=True)

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.access not in {"owner", "shared"}:
            raise ValueError("Invalid access to a synth")


class MayNotDecide(Refusal):
    """Somebody else decides this, or nobody does now. Catch this one, whoever that is: the rule is the act's own."""


class NotGiver(MayNotDecide):
    """A person who reads a task asked for what only whoever has it in hand does."""

    def __init__(self):
        super().__init__("Only whoever gave the task can do this.", status=403, reason="not-giver")


class AlreadyAnswered(Refusal):
    """Somebody else was faster: of a question the first answer counts."""

    def __init__(self, answered_by: str):
        super().__init__("Somebody has already answered this.", reason="already-answered", answered_by=answered_by)


class NotOwner(MayNotDecide):
    """A person with access asked for what only the synth's owner does."""

    reason = "not-owner"
    status = 403

    sentence = "Only {owner}, who owns {name}, can do this."

    def __init__(self, name: str, owner_id: str, *, owner: str | None = None):
        super().__init__(self.sentence.format(owner=owner or "the owner", name=name), owner_id=owner_id)
        self.name = name

    def named(self, owner: str) -> str:
        """The fallback sentence naming the owner the way the people directory does."""
        return self.sentence.format(owner=owner, name=self.name)


class Ownerless(MayNotDecide):
    """Nothing about a synth without an owner changes until it has one."""

    reason = "ownerless"

    def __init__(self, name: str):
        super().__init__(f"{name} has no owner right now, so this cannot be changed. An administrator can assign an owner.")


class JobChanged(Refusal):
    """The list has another job under this id than the one the person read, or none."""

    reason = "job-changed"

    def __init__(self):
        super().__init__("This job has changed. Read it again before you create the synth.")


class NotPrivate(Refusal):
    reason = "not-private"

    def __init__(self, name: str):
        super().__init__(f"{name} is shared already. Only a private synth can be copied.")


class SynthPrivate(Refusal):
    """Raised after the owner check, so that only the owner learns a synth is private."""

    reason = "synth-private"

    def __init__(self):
        super().__init__("A private synth cannot be shared or handed to another person.")


class LifecyclePending(Refusal):
    reason = "lifecycle-pending"

    def __init__(self, name: str, operation_id: str):
        super().__init__(f"Something else is being done to {name} right now. Try again when it has finished.", operation_id=operation_id)


class PersonUnavailable(Refusal):
    reason = "person-unavailable"

    def __init__(self, person: str, user_id: str):
        super().__init__(f"{person} cannot be chosen, because their account is turned off or no longer exists.", user_id=user_id)


class IsOwner(Refusal):
    reason = "is-owner"

    def __init__(self, person: str, name: str, user_id: str):
        super().__init__(f"{person} owns {name}, so this does not apply to them.", user_id=user_id)


class SynthOwnerLimit(Refusal):
    """A person owns as many synths as one person may; ``person`` names them to somebody else."""

    reason = "synth-owner-limit"

    def __init__(self, user_id: str, *, per_user: int, mine: int, person: str | None = None):
        if person is not None:
            detail = f"{person} already owns as many synths as one person can own here ({per_user}), so they cannot receive another."
        else:
            detail = f"You own {mine} synths, and each person can own at most {per_user}. To create one, first delete synths, or hand over shared ones, until you own fewer than {per_user}."
        super().__init__(detail, per_user=per_user, mine=mine, user_id=user_id)


class SynthLimit(Refusal):
    """The company has as many synths as it may; ``mine`` and ``administrator`` say what the reader can do about it."""

    reason = "synth-limit"

    def __init__(self, *, allowed: int, in_use: int, mine: int, administrator: bool):
        super().__init__(
            f"The company has as many synths as are allowed ({allowed}). One must be deleted by its owner before a new one can be created.",
            allowed=allowed,
            in_use=in_use,
            mine=mine,
            administrator=administrator,
        )


class SynthNoneFree(Refusal):
    """The company may have another synth, and no prepared storage is free for it."""

    reason = "synth-none-free"

    def __init__(self, *, allowed: int, in_use: int):
        super().__init__(
            "No synth can be created right now: the storage for a new synth is not ready. If a synth was deleted a moment ago, try again in a few minutes. Otherwise ask your provider.",
            allowed=allowed,
            in_use=in_use,
        )


class WorkRefused(Refusal, AgentDenied):
    """An assignment cannot be started, or continued, as things stand now."""


class AssignmentConversation(Refusal):
    """Nobody types into an assignment's conversation, and nobody is added to it."""

    reason = "assignment-conversation"

    def __init__(self, work_id: str):
        super().__init__("This conversation belongs to a task. Use the task's actions on the Tasks tab instead.", work_id=work_id)

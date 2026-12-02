"""A synth's brief and settings, sent as text by its owner.

The host builds the configuration document of each revision from them. It keeps
the configuration name the synth has, because what a synth remembers is scoped by
that name, and it reads and writes nobody's custom agents. A revision's
``owner_id`` is the person who wrote it and gives them nothing.
"""

from deerflow.agent_instances.contract import AgentConflict, DefinitionSnapshot
from deerflow.config.agents_config import AgentConfig
from deerflow.persistence.agent_instances.model import AgentLifecycleRow

BRIEF_MAX = 65536
# What the owner chooses. The rest of a configuration document is the host's.
SETTINGS = (
    "description",
    "model",
    "model_settings",
    "thinking_enabled",
    "reasoning_effort",
    "tool_groups",
    "skills",
    "allowed_subagents",
    "knowledge_scope",
    "work_policy",
    "memory_enabled",
)


def validated_settings(sent: dict) -> dict:
    """The sent settings as a revision stores them, or ValueError."""
    if not isinstance(sent, dict):
        raise ValueError("Settings must be an object")
    unknown = sorted(str(name) for name in set(sent) - set(SETTINGS))
    if unknown:
        raise ValueError("Unknown settings: " + ", ".join(unknown))
    return AgentConfig.model_validate({"name": "synth", **sent}).model_dump(mode="json", include=set(sent))


def settings_of(snapshot: DefinitionSnapshot) -> dict:
    """The settings of a revision, each with its value or its default."""
    return AgentConfig.model_validate(snapshot.config).model_dump(mode="json", include=set(SETTINGS))


def document_of(snapshot: DefinitionSnapshot) -> dict:
    """What everyone with access reads of a synth's revision."""
    return {"revision": snapshot.revision, "brief": snapshot.soul, "settings": settings_of(snapshot)}


def first_revision(*, author, creation_id: str, brief: str, settings: dict) -> DefinitionSnapshot:
    """The revision a synth is created with: the brief exactly as it is sent, and each setting not sent at its default."""
    if not isinstance(brief, str) or len(brief) > BRIEF_MAX:
        raise ValueError(f"A brief holds at most {BRIEF_MAX} characters")
    document = AgentConfig.model_validate({**validated_settings(settings), "name": "synth-" + creation_id}).model_dump(mode="json")
    return DefinitionSnapshot.capture(owner_id=author.subject_id, config=document, soul=brief)


async def brief_revision(agents, session, *, author, instance, operation_id, brief: str, settings: dict) -> DefinitionSnapshot:
    """The revision this adoption asks for.

    An operation that began keeps the revision it recorded, whoever continues it;
    an earlier one sent again with another brief or setting is another request.
    """
    sent = validated_settings(settings)
    intent = await session.get(AgentLifecycleRow, (instance.id, operation_id))
    if intent is not None and intent.request.get("definition_revision"):
        recorded = await agents._stored_definition(session, intent.request["definition_revision"])
        kept = settings_of(recorded)
        if recorded.soul != brief or any(kept[name] != value for name, value in sent.items()):
            raise AgentConflict("Lifecycle identity belongs to another request")
        return recorded
    current = await agents._stored_definition(session, instance.definition_revision)
    return DefinitionSnapshot.capture(owner_id=author.subject_id, config={**current.config, **sent, "name": current.config["name"]}, soul=brief)

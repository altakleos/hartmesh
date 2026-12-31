"""A synth outlives its owner: no person is a foreign key here, and nothing cascades."""

from datetime import UTC, datetime

from sqlalchemy import JSON, BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from deerflow.persistence.base import Base
from deerflow.persistence.clock import UtcDateTime


class AgentDefinitionRevisionRow(Base):
    __tablename__ = "agent_definition_revisions"
    revision: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(128))
    config: Mapped[dict] = mapped_column(JSON)
    soul: Mapped[str] = mapped_column(Text)


class AgentInstanceRow(Base):
    __tablename__ = "agent_instances"
    __table_args__ = (
        UniqueConstraint("principal_id", name="uq_agent_instances_principal"),
        UniqueConstraint("home_id", name="uq_agent_instances_home"),
        UniqueConstraint("creator_id", "creation_id", name="uq_agent_instances_creation"),
        CheckConstraint("principal_id = 'agent:' || id", name="ck_agent_instances_principal"),
        CheckConstraint("generation >= 1 AND generation <= 2147483647", name="ck_agent_instances_generation"),
        CheckConstraint("status IN ('provisioning', 'active', 'suspended', 'deleted')", name="ck_agent_instances_status"),
        CheckConstraint("status = 'provisioning' OR home_id IS NOT NULL", name="ck_agent_instances_home"),
        CheckConstraint("sharing IN ('private', 'shared')", name="ck_agent_instances_sharing"),
        CheckConstraint(
            "(owner_id IS NOT NULL AND previous_owner_id IS NULL AND ownerless_since IS NULL AND ownerless_reason IS NULL) OR "
            "(owner_id IS NULL AND previous_owner_id IS NOT NULL AND ownerless_since IS NOT NULL AND ownerless_reason IN ('account-off', 'seat-released') "
            "AND (sharing = 'shared' OR status NOT IN ('active', 'suspended')))",
            name="ck_agent_instances_ownerless",
        ),
        CheckConstraint("owner_set_how IN ('created', 'upgrade', 'hand-over', 'assigned', 'changed', 'returned')", name="ck_agent_instances_owner_set_how"),
        Index("ix_agent_instances_owner", "owner_id", "status"),
        Index("ix_agent_instances_ownerless", "ownerless_since", "id"),
    )
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    principal_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(128))
    owner_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    creator_id: Mapped[str] = mapped_column(String(128))
    definition_revision: Mapped[str] = mapped_column(String(64), ForeignKey("agent_definition_revisions.revision"))
    brief_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    home_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("storage_spaces.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16))
    generation: Mapped[int] = mapped_column(Integer)
    creation_id: Mapped[str] = mapped_column(String(32))
    creation_request: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    # Written once, when the row is created: whoever else may ever use it.
    sharing: Mapped[str] = mapped_column(String(16))
    previous_owner_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ownerless_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ownerless_reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    owner_since: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    owner_set_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    owner_set_how: Mapped[str] = mapped_column(String(16))
    owner_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentInstanceGrantRow(Base):
    """One person a shared synth is shared with. The owner holds no row."""

    __tablename__ = "agent_instance_grants"
    __table_args__ = (Index("ix_agent_instance_grants_user", "user_id", "instance_id"),)
    instance_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_instances.id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    shared_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    shared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentConversationRow(Base):
    """Keep the binding after chat deletion so legacy missing-row access cannot win."""

    __tablename__ = "agent_conversations"
    __table_args__ = (
        UniqueConstraint("requester_id", "creation_id", name="uq_agent_conversations_creation"),
        UniqueConstraint("work_id", name="uq_agent_conversations_work"),
        CheckConstraint("kind IN ('conversation', 'telegram', 'assignment') AND ((kind = 'assignment') = (work_id IS NOT NULL))", name="ck_agent_conversations_kind"),
    )
    thread_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    instance_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_instances.id"), index=True)
    # Who started it. Reading is decided by the participants, never by this.
    requester_id: Mapped[str] = mapped_column(String(128))
    creation_id: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    work_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("agent_work.id"), nullable=True)
    # Whether it began with one person's words only, written when it is made and never
    # changed. Empty for an older one, where that can't be told; only true counts.
    # True covers the beginning alone: whoever relies on it also checks the
    # participants and the runs at that moment.
    begun_alone: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class AgentConversationParticipantRow(Base):
    """A person in a conversation. The row stays when they leave; ``left_at`` says so."""

    __tablename__ = "agent_conversation_participants"
    __table_args__ = (Index("ix_agent_conversation_participants_user", "user_id", "left_at", "thread_id"),)
    thread_id: Mapped[str] = mapped_column(String(64), ForeignKey("agent_conversations.thread_id"), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    added_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    participation_id: Mapped[str | None] = mapped_column(String(32))
    seen_message_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    colleague_version: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # Each person's own pin and archive of the conversation in their list.
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class SynthLibraryEntryRow(Base):
    """Who saved a file of a synth's library, and where it came from."""

    __tablename__ = "synth_library_entries"
    __table_args__ = (
        CheckConstraint(
            "source_kind IN ('conversation', 'assignment', 'upload', 'before-upgrade') AND ((source_kind IN ('conversation', 'assignment')) = (source_id IS NOT NULL))",
            name="ck_synth_library_entries_source",
        ),
    )
    instance_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_instances.id"), primary_key=True)
    path: Mapped[str] = mapped_column(String(1024), primary_key=True)
    saved_by: Mapped[str] = mapped_column(String(128))
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    source_kind: Mapped[str] = mapped_column(String(16))
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AgentInstanceJobRow(Base):
    """The job a synth was made from, as it was then; ``agent_instances/jobs.py`` says who reads which part."""

    __tablename__ = "agent_instance_jobs"
    instance_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_instances.id"), primary_key=True)
    # None, as title and text: made from its creator's own words.
    job_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    title: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    text: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    needs: Mapped[list] = mapped_column(JSON)
    first: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    skills: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    work_policy: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    # The owner's first conversation with it, the file each need got, and when they put the needs away.
    first_thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    given: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentMemoryRow(Base):
    """The state of an instance's memory; its facts are rows of ``memory_items``. It keeps no summary."""

    __tablename__ = "agent_instance_memory"
    __table_args__ = (CheckConstraint("epoch >= 1 AND epoch <= 2147483647", name="ck_agent_memory_epoch"),)
    instance_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_instances.id"), primary_key=True)
    epoch: Mapped[int] = mapped_column(Integer)
    # What was said up to then is forgotten; None: never cleared.
    cleared_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    # As in ``MemoryClearingRow``.
    revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    changed_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    deleted_said_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    dropped: Mapped[list | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    vectors_of: Mapped[str] = mapped_column(String(255), default="", server_default="")
    vectors_at: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class AgentMemoryMarkRow(Base):
    """An instance's place in one conversation it learns from; see ``memory_marks``.

    Not part of the document, which is bounded, replaced when cleared and exported.
    """

    __tablename__ = "agent_instance_memory_marks"
    __table_args__ = (Index("ix_agent_instance_memory_marks_thread", "thread_id"),)
    instance_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_instances.id"), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mark: Mapped[list] = mapped_column(JSON)
    handed_at: Mapped[datetime] = mapped_column(UtcDateTime)


class AgentLifecycleRow(Base):
    """Exact containment scope survives cancellation, adapter loss and restart."""

    __tablename__ = "agent_lifecycle_operations"
    __table_args__ = (
        CheckConstraint("generation >= 1 AND generation < 2147483647", name="ck_agent_lifecycle_generation"),
        CheckConstraint("phase IN ('pending', 'complete', 'abandoned')", name="ck_agent_lifecycle_phase"),
        CheckConstraint("prior_status IN ('active', 'suspended', 'deleted')", name="ck_agent_lifecycle_prior_status"),
    )
    instance_id: Mapped[str] = mapped_column(String(32), ForeignKey("agent_instances.id"), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(128))
    generation: Mapped[int] = mapped_column(Integer)
    home_generation: Mapped[int] = mapped_column(Integer)
    home_id: Mapped[str] = mapped_column(String(32), ForeignKey("storage_spaces.id"))
    request: Mapped[dict] = mapped_column(JSON)
    attachment_ids: Mapped[list] = mapped_column(JSON)
    phase: Mapped[str] = mapped_column(String(16))
    prior_status: Mapped[str] = mapped_column(String(16))
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)

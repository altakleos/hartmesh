"""Decides, for every table and every folder, what happens when an account is deleted.

This is plain data. ``selection.py`` turns it into conditions and an order, and
``chats.py`` deletes one conversation by them, ``removal.py`` all that is left of an
account whose deletion ``delete.py`` committed.

A new table, a new column or a new folder fails
``tests/test_personal_data_register.py`` until it is decided here. To decide:

* Nobody else uses the row: ``GOES``, with ``found`` saying which rows are meant.
* Others still use it, or it is the company's record: ``STAYS``.
* The row must stay but holds the person's own words: ``NAME_REMOVED``, with what
  each such column becomes in ``removed``.
* A file several people share: ``THEIR_PART``, with ``inside`` naming what in it
  says whose each part is.
* In doubt: ``STAYS``, with ``operator=True`` if a person has to look. Deleting
  cannot be undone.

``found`` maps a column to whose id it holds; a row is meant when any of them
matches. A string such as ``"runs.run_id"`` means the rows whose parent is meant.
A row ``found`` does not match is left alone, even where it names the person: a
conversation with others in it keeps what they wrote. A conversation or a synth
is therefore not found by the person; ``Whose`` says what is checked instead.

Every column is listed once: ``people`` can name a person or hold their words and
shares the fate of the row; ``removed`` is emptied; ``handed_over`` gets another
person or nobody; ``plain`` does neither.

Tables that a separately installed extension creates for itself are not covered.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from enum import StrEnum
from fnmatch import fnmatchcase

import sqlalchemy as sa

from app.gateway.auth.accounts import released_email_for
from deerflow.agent_instances.contract import DefinitionSnapshot
from deerflow.persistence.user.access import given_up_subject


class Decision(StrEnum):
    GOES = "goes"
    STAYS = "stays"
    HANDED_OVER = "is handed over"
    NAME_REMOVED = "name removed"
    THEIR_PART = "the person's part goes"


class Whose(StrEnum):
    PERSON = "the account"
    CHAT = "a conversation nobody else is in"
    LEFTOVER = "the person's rows of a conversation that was deleted earlier"
    SYNTH = "a synth nobody else uses"
    SPACE = "a Space nobody else uses"
    RECLAIMED = "such a Space, once its files are proved gone"


@dataclass(frozen=True)
class Gone:
    """The account, and the ids that may go with it. An id somebody else still uses is left out by ``selection.allowed``."""

    account_id: str
    thread_ids: Collection[str] = ()
    synth_ids: Collection[str] = ()
    space_ids: Collection[str] = ()
    # Of ``thread_ids``: those that have no row of their own any more, but were found by something of the person's.
    rowless: Collection[str] = ()
    # Seconds since 1970: what runs out later than this is still in use.
    now: float = field(default_factory=time.time)

    def blank_definition(self) -> DefinitionSnapshot:
        """What the emptied rows of a private synth point at instead of its instructions."""
        return DefinitionSnapshot.capture(owner_id=self.account_id, config={"name": "deleted"}, soul="")


# For ``Table.after``: every other table goes first, also one that is added later.
ALL_OTHERS = ("*",)


@dataclass(frozen=True)
class Table:
    name: str
    decision: Decision
    why: str
    found: dict[str, Whose | str] = field(default_factory=dict)
    people: str = ""
    # What each column becomes. NULL stays NULL, so that a rule about which columns
    # are filled still holds; None makes it NULL; a function gets the ``Gone``.
    removed: dict[str, str | dict | list | None | Callable[[Gone], object]] = field(default_factory=dict)
    handed_over: str = ""
    plain: str = ""
    # Tables that go first, besides those that lead to this one or point at it.
    after: tuple[str, ...] = ()
    # The primary key of a large table that is found in more than one way: each way then
    # asks for itself and by its own index, which PostgreSQL does not do for an OR.
    key: str = ""
    # Set for a table only one of the two databases has.
    only_on: str | None = None
    # Stays because no column says whose it is: the operator is told to look.
    operator: bool = False

    def columns(self) -> list[tuple[str, Decision | None]]:
        """Each listed column with what happens to it; None names nobody."""
        groups = ((self.people.split(), self.decision if self.decision is Decision.GOES else Decision.STAYS), (self.removed, Decision.NAME_REMOVED), (self.handed_over.split(), Decision.HANDED_OVER), (self.plain.split(), None))
        return [(column, decision) for listed, decision in groups for column in listed]


@dataclass(frozen=True)
class Folder:
    """A folder or file with all it holds. ``{person}``, ``{thread}`` and ``*`` stand for one name.

    ``{thread}`` is the name the conversation's folder has, which is not always its
    id. A folder that is not listed itself, only what is in it, may hold nothing else.
    """

    path: str
    decision: Decision
    why: str
    # Whose folder, or whose part of the file, goes; None for one that stays.
    whose: Whose | None = None
    # What in the file names the owner, where the path does not.
    inside: str = ""
    # Folders that go first, because this one says where they are.
    after: tuple[str, ...] = ()
    operator: bool = False

    def holds(self, path: str) -> bool:
        wanted, parts = self.path.split("/"), path.split("/")
        return len(parts) >= len(wanted) and all(_one_name(pattern, part) for pattern, part in zip(wanted, parts, strict=False))


@dataclass(frozen=True)
class Place:
    """Somewhere outside the database and the data folder."""

    path: str
    decision: Decision
    why: str
    whose: Whose | None = None
    # The file that writes it.
    written_by: str = ""
    operator: bool = False


def _one_name(pattern: str, name: str) -> bool:
    return fnmatchcase(name, pattern.replace("{person}", "*").replace("{thread}", "*"))


GOES, STAYS, HANDED_OVER, NAME_REMOVED, THEIR_PART = Decision
PERSON, CHAT, LEFTOVER, SYNTH, SPACE, RECLAIMED = Whose

_COMPANY = "The company's own setting; the name says which administrator made it."
_COMPANY_LOG = "The company's record of who changed what."
_NOBODY = "Holds nothing of a person."
_THREAD = "Part of one conversation. A conversation with others in it keeps it."
_SYNTH_PART = "Part of one synth. A synth others use keeps it."
_OWN = "The person's own."
# The rule of ``local_account``: a half-linked account signs in with its password.
_COMPANY_ACCOUNT = sa.and_(sa.func.coalesce(sa.column("oauth_provider"), "") != "", sa.func.coalesce(sa.column("oauth_id"), "") != "")
# Whoever turns an account off or on takes these first, and then writes what is held.
_BEFORE_HELD = ("service_connections", "scheduled_tasks", "channel_connections")
_TELEGRAM = "Belongs to the person's own Telegram connection."


def _listed_as_deleted(gone: Gone) -> sa.ColumnElement[bool]:
    """A company account, unless the person was let in again: then it is another account that has the address."""
    return sa.and_(_COMPANY_ACCOUNT, sa.column("oauth_id") != given_up_subject(gone.account_id))


TABLES: tuple[Table, ...] = (
    # --- The account ---------------------------------------------------------
    Table(
        "users",
        NAME_REMOVED,
        "Other rows point at the id, so the row stays. The address is replaced: it is unique and required. Only an account of the company's sign-in keeps the address it had, because that is how a returning sign-in is recognised.",
        found={"id": PERSON},
        people="id oauth_provider oauth_id oauth_issuer released_at",
        removed={
            "email": lambda gone: released_email_for(gone.account_id),
            "email_released_from": lambda gone: sa.case((_listed_as_deleted(gone), sa.func.coalesce(sa.column("email_released_from"), sa.column("email"))), else_=sa.null()),
            # Kept with that address, so that the list of deleted accounts can name them.
            "released_name": lambda gone: sa.case((_listed_as_deleted(gone), sa.func.coalesce(sa.column("released_name"), sa.column("display_name"))), else_=sa.null()),
            "display_name": None,
            "display_name_search": None,
            "password_hash": None,
            "last_sign_in_at": None,
        },
        plain="system_role created_at needs_setup token_version disabled sign_ins_recorded",
    ),
    Table(
        "account_acts",
        STAYS,
        "The company's record of what was done to accounts, and by whom. It holds ids and numbers, never a name or an address, and is made to outlive the account.",
        people="actor_id account_id issuer subject",
        plain="id act actor_kind at detail changed",
    ),
    Table(
        "account_work",
        GOES,
        "What the server still has to end, or to bring back, for this account; it goes by itself once nothing is left.",
        found={"account_id": PERSON},
        people="account_id",
        plain="kind act_id started_at asked_at deadline_at tries state can_retry possible_until step detail holder epoch lease_expires_at",
        after=ALL_OTHERS,
    ),
    Table("installation_facts", STAYS, _NOBODY, plain="name at"),
    Table("user_preferences", GOES, _OWN, found={"user_id": PERSON}, people="user_id key value"),
    Table("first_page_rows", GOES, _OWN, found={"user_id": PERSON}, people="user_id key days used_at settled_at"),
    Table("personal_access_tokens", GOES, _OWN, found={"user_id": PERSON}, people="id user_id name last_used_at", plain="token_digest scopes expires_at created_at revoked_at", after=(*_BEFORE_HELD, "identity_holds")),
    Table(
        "identity_holds",
        GOES,
        "What was paused while the account was off; nothing resumes after it.",
        found={"user_id": PERSON},
        people="issuer subject target_id user_id",
        plain="kind held_at",
        after=_BEFORE_HELD,
    ),
    Table(
        "held_connection_grants",
        GOES,
        "Which synths used the person's own connections when the account was turned off; nothing returns after it.",
        found={"account_id": PERSON, "instance_id": SYNTH, "connection_id": "service_connections.id"},
        people="issuer subject account_id",
        plain="instance_id connection_id granted_at choice",
        after=("synth_connection_grants",),
    ),
    Table("account_returned_work", GOES, "What came back when the account was turned on, told to this person.", found={"account_id": PERSON}, people="account_id", plain="act_id items told_at", after=_BEFORE_HELD),
    Table(
        "password_links",
        GOES,
        "The links this person chose their password with. Whom they made one for stays theirs.",
        found={"account_id": PERSON},
        people="account_id made_by_id",
        plain="id key_hash kind made_by_kind made_at last_day ends_at used_at ended_at session_version notice_due told_at",
        after=("identity_holds", "account_returned_work", "personal_access_tokens"),
    ),
    Table(
        "administrator_sources",
        GOES,
        "Why this person is an administrator. Whom they made one stays one.",
        found={"account_id": PERSON},
        people="account_id by_id",
        plain="source by_kind at",
        after=("password_links",),
    ),
    Table("teams", STAYS, "Teams and their hierarchy belong to the company.", people="name", plain="id parent_id"),
    Table("team_policy", STAYS, "The company sets the rules for team roles.", plain="id version revision rules digest"),
    Table("team_stays", GOES, "The person's current and past memberships.", found={"user_id": PERSON}, people="user_id", plain="n team_id joined_at left_at role"),
    Table("team_question_periods", STAYS, "Team activity belongs to the company.", plain="id team_id started_at ended_at is_current"),
    Table("team_questions", STAYS, "Submitted messages belong to the team.", people="words", plain="id period_id sent_at deadline closed_at"),
    Table("team_question_claims", GOES, "Private review and submission receipts.", found={"user_id": PERSON}, people="user_id account_created binding retry_key", plain="id question_id expires_at"),
    Table("team_responses", STAYS, "The response and its attribution belong to the exchange.", people="responder reply", plain="question_id first_task"),
    Table("team_tasks", STAYS, "The team keeps its work and who set it up.", people="setter stay instructions", plain="id team_id question_id created_at run_at zone revision"),
    Table("team_work_permissions", GOES, "Current task rights of this account.", found={"user_id": PERSON}, people="user_id account_created stay version", plain="team_id can_create can_read"),
    Table("team_response_claims", GOES, "Private response reviews and receipts.", found={"user_id": PERSON}, people="user_id account_created payload authority retry_key", plain="id question_id expires_at task_id"),
    Table("disabled_identities", STAYS, "Keeps the same sign-in from coming back.", people="issuer subject", plain="disabled_at"),
    Table("role_limits", STAYS, "The company's limit on a sign-in; it must hold if the sign-in returns.", people="issuer subject", plain="role limited_at"),
    Table("login_throttle", STAYS, "Holds a network address and no account; it runs out by itself.", people="ip", plain="fail_count locked_at lock_duration_seconds updated_at"),
    Table("im_notification_preferences", GOES, _OWN, found={"owner_user_id": PERSON}, people="owner_user_id", plain="provider enabled"),
    Table(
        "notification_deliveries",
        GOES,
        "Messages to this person.",
        found={"owner_user_id": PERSON},
        people="source_key task_id target owner_user_id payload_json last_error",
        plain="id source_kind task_run_id run_id event provider status claim_token attempts parked_attempts max_attempts available_at created_at updated_at sent_at",
    ),
    Table(
        "memory_clearings",
        GOES,
        "When the person cleared their memory. Stays until the memory itself is gone (``removal``).",
        found={"user_id": PERSON},
        people="user_id agent_name",
        plain="cleared_at number revision vectors_of vectors_at changed_at deleted_at deleted_said_at dropped one_cleared_at main_cleared_at files",
        after=("memory_clearings_pending",),
    ),
    Table("memory_clearings_pending", GOES, "The same, for a change that is under way.", found={"user_id": PERSON}, people="user_id agent_name", plain="token started_at renews"),
    Table(
        "memory_items",
        GOES,
        "One item of a memory: the person's own, what they have with a synth, or a private synth's. An item of a synth others use stays, without the person's id and name where it says who said or changed it (``removal``).",
        found={"user_id": PERSON, "instance_id": SYNTH},
        people="user_id agent_name text words same category earlier data",
        plain="n instance_id id cutter confidence revision made_at used_at by_hand held_since review_at expires_at",
        # As whoever changes an item takes them.
        after=("memory_clearings", "agent_instance_memory"),
        key="n",
    ),
    Table("memory_item_vectors", GOES, "Derived from a single memory item and removed with it.", found={"n": "memory_items.n"}, people="vector", plain="n model"),
    Table("person_memory_marks", GOES, "Where learning into this person's memory stands for a conversation; goes with either.", found={"user_id": PERSON, "thread_id": CHAT}, people="user_id agent_name thread_id", plain="mark handed_at"),
    Table("instance_memory_names_left", GOES, "What the memories of the person's private synths are called. Until the memory is gone (``removal``).", found={"account_id": PERSON}, people="account_id", plain="id instance_id epoch"),
    Table("thread_read_versions", GOES, _OWN, found={"user_id": PERSON}, people="user_id", plain="version"),
    Table("thread_model_choices", GOES, "The model and thinking time this person chose for a chat; others have their own rows.", found={"user_id": PERSON, "thread_id": CHAT}, people="thread_id user_id", plain="model_name mode changed_at"),
    Table("thread_read_markers", GOES, "How far this person has read; others have their own rows.", found={"user_id": PERSON, "thread_id": CHAT}, people="user_id thread_id", plain="seen_change_seq updated_at"),
    Table("feedback", GOES, "This person's own rating.", found={"user_id": PERSON, "thread_id": CHAT}, people="thread_id user_id rating comment", plain="feedback_id run_id message_id created_at"),
    Table(
        "extension_execution_leases",
        GOES,
        "The right to run something for this person. Only one that has run out goes: one still held is work that has not stopped.",
        found={"user_id": PERSON},
        people="resource_id user_id",
        plain="namespace holder_id epoch expires_at",
    ),
    # --- Conversations -------------------------------------------------------
    Table(
        "threads_meta",
        GOES,
        _THREAD + " It says that the conversation exists, so it goes after everything found by it.",
        found={"thread_id": CHAT},
        people="thread_id user_id display_name metadata_json",
        plain="incarnation assistant_id project_id status created_at updated_at began_at began_as created_for_schedule",
    ),
    Table("run_events", GOES, _THREAD, found={"thread_id": CHAT, "user_id": LEFTOVER}, people="thread_id user_id content event_metadata", plain="id run_id event_type category content_sha256 seq created_at contribution_key colleague_seq"),
    Table("conversation_walks", GOES, "Short-lived list positions for this account.", found={"user_id": PERSON}, people="user_id", plain="id scope expires secret"),
    Table("conversation_places", GOES, "Positions disappear with the list or conversation.", found={"walk": "conversation_walks.id", "thread_id": CHAT}, people="thread_id", plain="walk n incarnation participation"),
    Table("run_event_thread_seq", GOES, _THREAD, found={"thread_id": CHAT}, people="thread_id", plain="seq"),
    Table(
        "runs",
        GOES,
        _THREAD,
        found={"thread_id": CHAT, "user_id": LEFTOVER},
        people="thread_id user_id idempotency_request_json metadata_json kwargs_json run_inputs_json error goal_verdict first_human_message last_ai_message",
        plain="""run_id assistant_id status operation_kind idempotency_key model_name model_record multitask_strategy stop_reason token_usage_by_model follow_up_to_run_id
        owner_worker_id run_incarnation producer_epoch producer_state cancel_action cancel_actor_kind evidence_origin evidence_agent_id evidence_seal_state evidence_seal_error evidence_revision origin_kind
        message_count total_input_tokens total_output_tokens total_tokens llm_call_count lead_agent_tokens subagent_tokens middleware_tokens lease_expires_at cancel_requested_at created_at updated_at
        change_seq evidence_upper_seq evidence_event_count evidence_retention_revision""",
    ),
    Table("completed_run_snapshots", GOES, _THREAD, found={"run_id": "runs.run_id"}, people="snapshot_json", plain="snapshot_ref run_id scope_digest evidence_revision retention_revision"),
    Table("run_model_answers", GOES, _THREAD, found={"run_id": "runs.run_id"}, people="user_id", plain="id run_id row display_name message_id model_provider key_kind subagent at"),
    Table(
        "agent_conversation_participants",
        GOES,
        "That this person was in a conversation that is gone. In one that stays, the row stays too.",
        found={"user_id": LEFTOVER},
        people="thread_id user_id added_by added_at left_at pinned archived",
        plain="participation_id colleague_version seen_message_seq",
        after=("threads_meta",),
    ),
    Table("agent_conversations", STAYS, "Only ids and how it began. It keeps a deleted conversation's id from being used again.", people="thread_id requester_id", plain="instance_id creation_id kind work_id begun_alone"),
    Table(
        "thread_shares",
        GOES,
        "A link to one conversation. Found by the conversation: a link to one that stays is still in use.",
        found={"thread_id": CHAT},
        people="thread_id owner_id snapshot",
        plain="share_id token_hash incarnation checkpoint_id seq created_at expires_at revoked_at",
    ),
    Table("share_artifacts", GOES, "The files behind such a link.", found={"share_id": "thread_shares.share_id"}, people="path content", plain="share_id mime_type sha256 size"),
    Table(
        "tool_approvals",
        GOES,
        "A question only this person could answer.",
        found={"user_id": PERSON, "thread_id": CHAT},
        people="user_id thread_id payload response",
        plain="request_id incarnation run_id fingerprint kind status decision created_at expires_at",
    ),
    Table(
        "service_questions",
        GOES,
        "A question only this person could answer.",
        found={"requester_id": PERSON, "thread_id": CHAT},
        people="thread_id requester_id connection_binding arguments request_state form choice choice_label",
        plain="id incarnation run_id origin server service_id scope vendor tool remote_tool tool_call_id state claim_run_id choice_kind round created_at answered_at held_by",
    ),
    Table(
        "mcp_tasks",
        GOES,
        _THREAD,
        found={"thread_id": CHAT, "user_id": LEFTOVER},
        people="user_id thread_id task_name result result_preview result_artifact error input_required driver_data dispatch_event notification_error last_poll_error last_cancel_error",
        plain="""id thread_incarnation run_id tool_call_id server_name driver_name remote_task_id status notification_status event_fingerprint notification_run_id notification_lease_owner
        notification_lease_token lease_owner lease_token result_truncated event_version notified_version dispatch_version dispatch_attempt notification_attempt_count next_notification_at
        notification_lease_expires_at next_poll_at last_polled_at poll_attempt_count consecutive_poll_error_count lease_expires_at cancel_requested_at cancel_attempt_count next_cancel_at completed_at
        created_at updated_at""",
    ),
    Table(
        "subagent_batches",
        GOES,
        _THREAD,
        found={"thread_id": CHAT, "user_id": LEFTOVER},
        people="user_id thread_id title execution_spec continuation_json",
        plain="""id run_id tool_call_id submission_key subagent_type status continuation_status continuation_run_id total_items max_live_items max_running_items max_attempts
        created_at updated_at completed_at""",
    ),
    Table(
        "subagent_batch_items",
        GOES,
        _THREAD,
        found={"batch_id": "subagent_batches.id"},
        people="item_key prompt acceptance_criteria acceptance_verdict result result_artifact result_preview error",
        plain="""id batch_id status lease_owner model_name stop_reason token_usage position attempt not_before provider_retries retry_generation lease_expires_at cancel_requested_at result_truncated
        stop_owner stop_started_at stop_due_at stopped_at stop_others_due_at started_at completed_at created_at updated_at""",
    ),
    Table("subagent_batch_dependencies", GOES, _THREAD, found={"item_id": "subagent_batch_items.id"}, plain="item_id prerequisite_id"),
    Table("checkpoints", GOES, _THREAD, found={"thread_id": CHAT}, people="thread_id checkpoint metadata", plain="checkpoint_ns checkpoint_id parent_checkpoint_id type"),
    Table("checkpoint_blobs", GOES, _THREAD, found={"thread_id": CHAT}, people="thread_id blob", plain="checkpoint_ns channel version type", only_on="postgresql"),
    Table("checkpoint_writes", GOES, _THREAD, found={"thread_id": CHAT}, people="thread_id blob", plain="checkpoint_ns checkpoint_id task_id task_path idx channel type", only_on="postgresql"),
    Table("writes", GOES, _THREAD, found={"thread_id": CHAT}, people="thread_id value", plain="checkpoint_ns checkpoint_id task_id task_path idx channel type", only_on="sqlite"),
    Table("store", GOES, "Conversations kept here have their id as the key, under whatever prefix.", found={"key": CHAT}, people="key value", plain="prefix created_at updated_at expires_at ttl_minutes"),
    Table("hm_message_search_words", GOES, "Follows the messages it was made from.", found={"thread_id": CHAT}, people="thread_id normalized", plain="seq format message_id", only_on="postgresql"),
    Table("hm_message_search_threads", GOES, "Follows the messages it was made from.", found={"thread_id": CHAT}, people="thread_id", plain="format incarnation revision last_seq target_seq generation complete", only_on="postgresql"),
    # --- Scheduled tasks, projects, own helpers and skills ----------------------
    Table(
        "scheduled_tasks",
        GOES,
        "The person's own; nobody else can see or run it. One that a shared synth does has left them before: `timed_tasks.pass_on` gives it to nobody when the account is deleted.",
        found={"user_id": PERSON},
        people="user_id thread_id origin_thread_id goal_objective stop_condition notification_group_connection_id standing_notes title prompt instruction_sources "
        "schedule_spec timezone last_thread_id last_error web_notice unrecorded_scheduled_failure",
        plain="""id context_mode assistant_id schedule_type status overlap_policy last_run_id lease_owner max_runs end_at next_run_at last_run_at lease_expires_at run_count last_occurrence_seq
        unmet_streak_after_seq created_at updated_at instructions_edited_at prompt_changed_at goal_changed_at stop_condition_changed_at done_when_changed_at standing_notes_since""",
        after=("service_connections",),
    ),
    Table(
        "scheduled_task_runs",
        GOES,
        "One run of such a task.",
        found={"task_id": "scheduled_tasks.id"},
        people="thread_id error goal_objective goal_verdict",
        plain="id task_id run_id trigger status stop_requested_run_id lease_owner occurrence_seq launch_accounted scheduled_for lease_expires_at attempt_count started_at finished_at created_at",
        after=("service_connections",),
    ),
    Table(
        "scheduled_task_events",
        GOES,
        "What happened to such a task.",
        found={"user_id": PERSON, "thread_id": CHAT},
        people="user_id thread_id payload_json",
        plain="id task_id occurrence_id anchor event reason_code after_run_id created_at",
        after=("service_connections",),
    ),
    Table(
        "scheduled_task_details",
        GOES,
        "What such a task needs beside its clock when a synth does it. Where the task stays, `timed_tasks.forget_person` has taken the person's id out, here and in the two tables below.",
        found={"task_id": "scheduled_tasks.id"},
        people="done_when sources given_by previous_owner withdrawn_by opened_key opened_by",
        plain="task_id instance_id responsibility review own_name open_to_everyone given_at revision off_reason off_at withdrawn_at results_from opened_at",
        after=("service_connections",),
    ),
    Table(
        "scheduled_task_pieces",
        GOES,
        "What one run of such a task was for the synth.",
        found={"occurrence_id": "scheduled_task_runs.id", "task_id": "scheduled_tasks.id"},
        people="pressed_by detail",
        plain="occurrence_id task_id work_id repeats due_at activation_id starts held_by held_on skipped first_at last_at limit_at limit_seconds outcome ended_at",
        after=("service_connections",),
    ),
    Table(
        "scheduled_task_acts",
        GOES,
        "The first answer to what this person did with a synth's task, kept for a repeated request.",
        found={"task_id": "scheduled_tasks.id", "actor_id": PERSON},
        people="actor_id request result",
        plain="instance_id operation_id task_id action created_at",
        after=("service_connections",),
    ),
    Table("projects", GOES, "A project has one person. A conversation that stays may still name it.", found={"user_id": PERSON}, people="user_id name instructions memory presentation", plain="id status created_at updated_at"),
    Table(
        "project_documents",
        GOES,
        "Files of such a project.",
        found={"user_id": PERSON, "project_id": "projects.id"},
        people="user_id name stored_relpath summary source_thread_id source_name trash_origin",
        plain="id project_id sha256 source_kind size_bytes trashed_at created_at updated_at",
    ),
    Table("agents", GOES, _OWN, found={"user_id": PERSON}, people="user_id name config soul", plain="id created_at updated_at"),
    Table("skill_mutation_owners", GOES, _OWN, found={"owner_id": PERSON}, people="owner_id", plain="generation deleting"),
    Table("skill_mutation_assets", GOES, _OWN, found={"owner_id": PERSON}, people="owner_id name", plain="target_ref incarnation_id content_digest operation_id mutation_seq enabled deleted mutating"),
    Table(
        "skill_mutation_operations",
        GOES,
        _OWN,
        found={"owner_id": PERSON},
        people="owner_id name before_revision after_revision before_blob after_blob assessment",
        plain="""operation_id plugin_id target_ref method idempotency_key request_hash proposal_id reverts_operation_id before_operation_id publication views superseded_by_generation error_code
        generation created_at rollback_expires_at""",
    ),
    Table(
        "skill_mutation_proposals",
        GOES,
        _OWN,
        found={"owner_id": PERSON},
        people="owner_id name base_revision sources package_blob candidate_blob check_result",
        plain="proposal_id plugin_id target_ref candidate_hash state idempotency_key request_hash operation_id expires_at",
    ),
    Table("skill_mutation_scan_attempts", GOES, _OWN, found={"owner_id": PERSON}, people="owner_id subject", plain="token plugin_id started_at lease_until"),
    # --- Synths ----------------------------------------------------------------
    Table(
        "agent_instances",
        NAME_REMOVED,
        "Conversations and Spaces point at the id, so the row stays; a private synth loses its name and what it was made from. A synth others use keeps both and gets another owner or none.",
        found={"id": SYNTH},
        people="creator_id previous_owner_id owner_set_by owner_seen_at",
        removed={"name": "", "creation_request": {}, "definition_revision": lambda gone: gone.blank_definition().revision},
        handed_over="owner_id",
        plain="id principal_id home_id status creation_id sharing ownerless_reason owner_set_how brief_changed_at generation created_at updated_at ownerless_since owner_since",
    ),
    Table(
        "agent_definition_revisions",
        GOES,
        "What a synth was told to be. One that a synth, a task, a proposal or an unfinished change still refers to stays. A private synth and its tasks refer to an empty one before this.",
        found={"owner_id": PERSON},
        people="owner_id config soul",
        plain="revision",
    ),
    Table("agent_instance_grants", GOES, "This person's access. Access they gave to others stays.", found={"user_id": PERSON, "instance_id": SYNTH}, people="user_id shared_by seen_at", plain="instance_id shared_at"),
    Table("agent_instance_memory", GOES, _SYNTH_PART, found={"instance_id": SYNTH}, plain="instance_id epoch cleared_at revision vectors_of vectors_at changed_at deleted_at deleted_said_at dropped", after=("memory_clearings",)),
    Table("agent_instance_memory_marks", GOES, "Where learning into a synth's memory stands for a conversation; goes with either.", found={"thread_id": CHAT, "instance_id": SYNTH}, people="thread_id", plain="instance_id mark handed_at"),
    Table(
        "agent_lifecycle_operations",
        STAYS,
        "Only ids and the kind of change; it proves that a synth was closed.",
        people="actor_id resolved_by",
        plain="instance_id operation_id home_id request attachment_ids phase prior_status generation home_generation",
    ),
    Table(
        "agent_configuration_proposals",
        GOES,
        _SYNTH_PART,
        found={"instance_id": SYNTH},
        people="author_id requester_id thread_id decided_by",
        plain="id instance_id thread_incarnation run_id issuer_id call_id base_revision field candidate_digest operation_id base_generation proposed_value created_at decided_at",
    ),
    Table(
        "agent_work",
        NAME_REMOVED,
        "The conversation of a task points at it and stays, so the row stays; a private synth's task loses its words. A task of a synth others use keeps everything.",
        found={"instance_id": SYNTH},
        people="creator_id giver_id opened_by",
        removed={
            "objective": "",
            "success_criteria": "",
            "responsibility": None,
            "progress": "",
            "next_action": "",
            "sources": [],
            "blocker": None,
            "outcome": {},
            "review": {},
            "definition_revision": lambda gone: gone.blank_definition().revision,
        },
        plain="id instance_id priority status review_state outcome_id due_at assignment_revision revision review_required outcome_assignment_revision created_at updated_at open_to_everyone news_from opened_key began_at",
    ),
    Table(
        "agent_work_attempts",
        GOES,
        _SYNTH_PART,
        found={"work_id": "agent_work.id"},
        people="requester_id thread_id request candidate",
        plain="id work_id activation_id definition_revision status run_id incarnation contained_reason attachment_id assignment_revision instance_generation settled_at created_at workspace_ready_at",
    ),
    Table("agent_work_events", GOES, _SYNTH_PART, found={"instance_id": SYNTH}, people="actor_id request result", plain="id instance_id work_id actor_kind operation_id action revision assignment_revision created_at"),
    Table(
        "human_input_requests",
        GOES,
        _SYNTH_PART,
        found={"instance_id": SYNTH},
        people="creator_id recipient_id purpose question reason expected_response choices sources",
        plain="id source_kind instance_id work_id basis_id creator_kind state closed_reason assignment_revision basis_revision revision request_revision created_at updated_at",
    ),
    Table("human_input_responses", GOES, _SYNTH_PART, found={"request_id": "human_input_requests.id"}, people="actor_id text choice sources", plain="id request_id disposition request_revision assignment_revision created_at"),
    Table("human_input_events", GOES, _SYNTH_PART, found={"instance_id": SYNTH}, people="actor_id request receipt", plain="id instance_id request_id actor_kind operation_id action revision created_at"),
    Table("human_input_reads", GOES, "What this person has seen; others have their own rows.", found={"actor_id": PERSON, "request_id": "human_input_requests.id"}, people="actor_id", plain="request_id revision"),
    Table(
        "agent_instance_jobs",
        GOES,
        "What a private synth was made for, in its owner's words where they wrote it. Of a synth others use, first message, time and first conversation went when the person's seat was released.",
        found={"instance_id": SYNTH},
        people="needs first first_thread_id given hidden_at",
        plain="instance_id job_id title text skills work_policy",
    ),
    Table("synth_library_entries", GOES, _SYNTH_PART, found={"instance_id": SYNTH}, people="path saved_by source_id", plain="instance_id source_kind saved_at"),
    Table(
        "synth_connection_grants",
        GOES,
        "Lets a synth use a connection of this person. The company's connections have no such row.",
        found={"user_id": PERSON, "agent_instance_id": SYNTH, "connection_id": "service_connections.id"},
        people="user_id",
        plain="agent_instance_id connection_id granted_at choice",
    ),
    # --- Spaces ----------------------------------------------------------------
    Table(
        "storage_spaces",
        NAME_REMOVED,
        "Its history points at the id, so the row stays. The name can be a private synth's.",
        found={"id": SPACE},
        people="custodian_id",
        removed={"name": ""},
        plain="id backing_handle custody_kind custodian_kind mode status feature_namespace feature_controller generation feature_metadata_version created_at updated_at",
    ),
    Table("storage_space_grants", GOES, "This person's access to a Space. Others keep theirs.", found={"subject_id": PERSON, "space_id": SPACE}, people="subject_id", plain="space_id principal_kind permissions"),
    Table(
        "storage_space_file_operations",
        NAME_REMOVED,
        "Proves that a change was finished. Its file names are emptied once the Space is reclaimed; an unfinished change needs them until then. The row of the reclaiming itself is the proof of that, names no file and stays whole.",
        found={"space_id": RECLAIMED},
        people="actor_id",
        removed={"request": {}, "result": {}},
        plain="space_id operation_id actor_kind phase generation created_at",
    ),
    Table(
        "storage_space_events",
        NAME_REMOVED,
        "The reclaiming of a Space needs these rows. Only the row of a renaming holds words, the Space's name, and only that one is emptied.",
        found={"space_id": SPACE},
        people="actor_id",
        removed={"details": {}},
        plain="space_id action actor_kind generation created_at",
    ),
    Table("storage_space_backups", STAYS, "Only ids and sizes; the copies go with the Space.", people="actor_id", plain="space_id id sha256 consistency actor_kind generation size_bytes created_at"),
    Table("storage_space_attachments", STAYS, "Proves which container had the files; only ids.", people="actor_id fenced_by_id", plain="id incarnation actor_kind host_id container_id phase fenced_by_kind fence_reason created_at fenced_at"),
    Table("storage_space_backings", STAYS, "Leads to the volume of a Space; the reclaiming removes it.", plain="backing_handle space_id slot_id filesystem_uuid max_bytes max_inodes root_inode control_inode"),
    Table("storage_space_mounts", STAYS, _NOBODY, plain="attachment_id space_id alias generation writable"),
    Table("storage_host_replacements", STAYS, _NOBODY, plain="old_host_id new_host_id attachments_named created_at"),
    Table(
        "hm_storage_feature_links",
        GOES,
        "Leads to the Space of one person, synth or company. Without it nothing reclaims the Space and its files stay for ever, so it goes only after that. Found by the Space, so the company's stays.",
        found={"space_id": RECLAIMED},
        people="key",
        plain="namespace space_id",
    ),
    Table("shared_publications", STAYS, "Files shared with everyone; the others still use them.", people="path published_by from_thread_id from_path removed_by", plain="publication_id sha256 size published_at removed_at"),
    # --- Connections to other services -------------------------------------------
    Table(
        "service_connections",
        GOES,
        "The person's own connection. A company connection has no owner here, so it stays, also when this person made it.",
        found={"owner_user_id": PERSON},
        people="owner_user_id connected_by account_label state_reason",
        plain="""id service_id scope method client_id scopes_granted state access_token_enc refresh_token_enc refresh_lease_owner issued_hosts client_origin connected_at state_since access_expires_at
        last_ok_at last_error_at version refresh_lease_until private_account choice credential_sign_in credential_version account_binding""",
    ),
    Table(
        "service_sign_ins",
        GOES,
        "A sign-in this person began. One that may have added the chat app without leaving a token is the company's to know of, and stays until the operator was told, a month at most.",
        found={"user_id": PERSON},
        people="user_id outcome_detail outcome_account",
        plain="state_hash service_id scope client_id code_verifier_enc return_to outcome client_origin created_at expires_at consumed_at outcome_at outcome_seen_at choice switches_on switch_seen_at synth_id switched_on",
    ),
    Table(
        "mcp_oauth_tokens",
        GOES,
        _OWN,
        found={"owner_user_id": PERSON},
        people="owner_user_id",
        plain="""scope server_key config_fingerprint access_token_enc token_request_fingerprint token_type refresh_token_enc refresh_lease_owner access_expires_at version refresh_lease_until
        rotated_at updated_at""",
    ),
    Table("connection_clients", STAYS, _COMPANY, people="set_by", plain="client_key client_id client_secret_enc source redirect_uri issued_hosts refused_at set_at"),
    Table("connection_services", STAYS, _COMPANY, people="enabled_by", plain="service_id enabled enabled_at"),
    Table("provider_apps", STAYS, _COMPANY, people="in_use_by private_by", plain="app in_use state in_use_at private_allowed private_at state_at"),
    # --- Chat apps ---------------------------------------------------------------
    Table(
        "channel_connections",
        GOES,
        _OWN,
        found={"owner_user_id": PERSON},
        people="owner_user_id external_account_id external_account_name metadata_json last_seen_at",
        plain="id provider status workspace_id workspace_name bot_user_id scopes_json capabilities_json created_at updated_at last_error_at",
    ),
    Table(
        "channel_credentials",
        GOES,
        "The keys of such a connection.",
        found={"connection_id": "channel_connections.id"},
        people="encrypted_extra_json",
        plain="connection_id encrypted_access_token encrypted_refresh_token token_type expires_at refresh_expires_at version updated_at",
    ),
    Table(
        "channel_conversations",
        GOES,
        "Where such a connection writes to; the conversation itself is decided elsewhere.",
        found={"owner_user_id": PERSON, "connection_id": "channel_connections.id"},
        people="owner_user_id external_conversation_id thread_id",
        plain="id connection_id provider external_topic_id created_at updated_at",
    ),
    Table(
        "channel_oauth_states",
        GOES,
        "A sign-in this person began.",
        found={"owner_user_id": PERSON},
        people="owner_user_id metadata_json",
        plain="state_hash provider code_verifier_encrypted nonce_hash redirect_after requested_scopes_json expires_at consumed_at created_at",
    ),
    Table(
        "channel_thread_bindings",
        GOES,
        "Leads from a chat app to a conversation. One that stays keeps it.",
        found={"thread_id": CHAT, "user_id": LEFTOVER},
        people="key chat_id thread_id user_id",
        plain="channel_name topic_id created_at updated_at",
    ),
    Table("channel_leases", STAYS, _NOBODY, plain="provider owner_id epoch lease_expires_at transport_running updated_at"),
    Table("channel_runtime_configs", STAYS, "The company's own setting.", plain="provider config_ciphertext disconnected version updated_at"),
    Table("channel_switches", STAYS, _COMPANY, people="actor", plain="provider switched_on changed_at"),
    Table(
        "channel_app_tokens",
        STAYS,
        "The company's token, until its app has left the workspace; it runs out by itself. The name says which administrator signed in.",
        people="user_id",
        plain="id provider purpose team_id team_name bot_user_id token_enc created_at expires_at tried_at",
    ),
    Table(
        "webhook_deliveries",
        STAYS,
        "Keeps a message from being handled twice and runs out by itself. The id of a direct chat can stand for one person, but no column says whose it is.",
        people="chat_id",
        plain="channel workspace_id message_id first_seen",
        operator=True,
    ),
    Table("telegram_accounts", GOES, _TELEGRAM, found={"owner_user_id": PERSON}, people="telegram_user_id owner_user_id first_name username", plain="created_at"),
    Table(
        "telegram_bot_links",
        GOES,
        _TELEGRAM,
        found={"owner_user_id": PERSON},
        people="owner_user_id bot_username bot_name encrypted_token creator_telegram_user_id telegram_user_id chat_id connected_name notices last_error",
        plain="""id agent_kind agent_ref origin manager_link_id bind_mode connection_id state health webhook_host bot_id token_revision connect_conflict_epoch can_manage_bots connect_expires_at
        binding_generation work_baseline_generation conflict_since probe_until acts_paused_since limited_since topics_enabled profile_pending profile_version profile_synced_at last_error_at last_ok_at
        last_update_at connected_at created_at updated_at""",
        after=("scheduled_tasks",),
    ),
    Table(
        "telegram_bot_intents",
        GOES,
        _TELEGRAM,
        found={"owner_user_id": PERSON},
        people="owner_user_id suggested_username suggested_name",
        plain="id manager_link_id agent_kind agent_ref source add_id manager_binding_generation expires_at consumed_at cancelled_at bot_id created_at",
    ),
    Table(
        "telegram_bot_link_events",
        GOES,
        _TELEGRAM + " Removing the connection writes one more, so these go after it.",
        found={"owner_user_id": PERSON},
        people="owner_user_id actor_id detail",
        plain="id link_id operation_id request_digest action bot_id seen_at created_at",
        after=("telegram_bot_links",),
    ),
    Table("telegram_assistant_adds", GOES, _TELEGRAM, found={"owner_user_id": PERSON}, people="owner_user_id name definition_name", plain="id link_id role_id instance_id intent_id state reason created_at updated_at"),
    Table(
        "telegram_acts",
        GOES,
        _TELEGRAM + " What it did in a task stays with the task.",
        found={"owner_user_id": PERSON},
        people="owner_user_id telegram_user_id chat_id continuation body result",
        plain="""id link_id kind instance_id work_id request_id operation_ids stop_dispatch state reason bot_id binding_generation message_id cancel_requested_at attempts first_attempt_at
        created_at updated_at""",
    ),
    Table(
        "telegram_person_settings",
        GOES,
        _TELEGRAM,
        found={"owner_user_id": PERSON},
        people="owner_user_id timezone locale quiet_enabled quiet_start_minute quiet_end_minute summary_enabled summary_minute",
        plain="notify voice_agreed_for voice_agreed_at updated_at",
    ),
    Table(
        "telegram_outbox",
        GOES,
        _TELEGRAM,
        found={"owner_user_id": PERSON, "link_id": "telegram_bot_links.id"},
        people="owner_user_id payload parts chat_id",
        plain="""id link_id dedupe_key class instance_id work_id request_id event_id state skip_reason claim_owner claim_id failed_reason binding_generation not_before silent attempts claimed_at sent_at
        degraded_at closed_at message_id message_thread_id created_at""",
    ),
    Table(
        "telegram_callbacks",
        GOES,
        _TELEGRAM,
        found={"link_id": "telegram_bot_links.id"},
        people="chat_id payload",
        plain="id group_id link_id kind target_kind target_id closed_reason binding_generation message_id message_thread_id expires_at consumed_at created_at",
    ),
    Table(
        "telegram_inbound_marks",
        GOES,
        _TELEGRAM,
        found={"link_id": "telegram_bot_links.id"},
        people="chat_id route_basis sanitized_input thread_id",
        plain="""link_id route_kind route_target_id turn_id grouped_message_ids run_id assistant_message_id operation_ids outbox_id delivery_ids state message_id update_id message_thread_id
        binding_generation accepted_at route_complete closed_at""",
    ),
    Table(
        "telegram_pending_files",
        GOES,
        _TELEGRAM,
        found={"link_id": "telegram_bot_links.id"},
        people="chat_id filename agent_file_path",
        plain="link_id file_id file_unique_id mime_type message_id message_thread_id binding_generation size is_image created_at",
    ),
    Table("telegram_work_cursor", GOES, _TELEGRAM, found={"link_id": "telegram_bot_links.id"}, plain="link_id work_id instance_id binding_generation revision updated_at"),
    Table("telegram_work_topics", GOES, _TELEGRAM, found={"link_id": "telegram_bot_links.id"}, people="chat_id name", plain="link_id work_id creation_state binding_generation message_thread_id created_at closed_at"),
    Table("telegram_deployment", STAYS, _NOBODY, plain="id host_id polling_state adopted_at updated_at"),
    Table("telegram_instance_policy", STAYS, _COMPANY, people="updated_by", plain="instance_id policy updated_at"),
    # --- The company's models, keys and search -----------------------------------
    Table("company_model_checks", STAYS, _NOBODY, plain="sequence started"),
    Table("company_model_events", STAYS, _COMPANY_LOG, people="actor_id actor", plain="sequence occurred_at key_id action setting"),
    Table("company_model_keys", STAYS, _COMPANY, people="added_by_id added_by", plain="sequence purpose id provider address ciphertext last_four models reached setting added_at reached_at first version unreadable own_first"),
    Table("company_moved_models", STAYS, _NOBODY, plain="sequence name revision"),
    Table("model_choice_events", STAYS, _COMPANY_LOG, people="actor_id actor", plain="sequence at action name"),
    Table("model_default_choice", STAYS, _COMPANY, people="by_id by", plain="id name model_provider model_id listed kept at"),
    Table("model_key_notes", STAYS, _NOBODY, plain="id key_kind key_ref key_digest model provider code began_at status"),
    Table("model_key_state_events", STAYS, _COMPANY_LOG, people="by", plain="id at key_kind key_ref model kind action"),
    Table("model_key_states", STAYS, _NOBODY, plain="id key_kind key_ref key_digest model provider kind began_at due_at wait_minutes checked_at"),
    Table("model_row_switches", STAYS, _COMPANY, people="by_id by", plain="name model_provider model_id listed off at"),
    Table("provider_keys", STAYS, _COMPANY, people="changed_by", plain="variable ciphertext changed_at"),
    Table("provider_key_events", STAYS, _COMPANY_LOG, people="actor_id actor_email", plain="event_id variable action occurred_at"),
    Table("web_search_changes", STAYS, _COMPANY_LOG, people="actor_id actor", plain="sequence occurred_at action key_id provider source"),
    Table("web_search_health", STAYS, _NOBODY, plain="source generation kind since checked wait"),
    Table("managed_subagents", STAYS, "The company's helpers; everyone uses them.", plain="id name definition created_at updated_at"),
    # --- Bookkeeping -------------------------------------------------------------
    Table("run_change_clock", STAYS, _NOBODY, plain="id value"),
    Table("run_producer_policy", STAYS, _NOBODY, plain="id cutover_id strict"),
    Table("alembic_version", STAYS, _NOBODY, plain="version_num"),
    Table("checkpoint_migrations", STAYS, _NOBODY, plain="v", only_on="postgresql"),
    Table("store_migrations", STAYS, _NOBODY, plain="v"),
)

_CHAT_FILES = "Files of one conversation. Those of a conversation with others in it must be moved before the person's folder goes."
_OWN_COPY = "Made again from other files."
_CHAT_APP_FILE = "Leads from chats to conversations, of everybody. The entries of the conversations that go leave it; the file stays."
_SPACE_COPY = "A copy of the whole Space, or one being put back; it goes with the Space."
_WAITING = "A file of a message that waits to be sent; the waiting message says whose it is."

# Below the data folder (``DEER_FLOW_HOME``).
FOLDERS: tuple[Folder, ...] = (
    Folder("users/{person}/threads/{thread}", GOES, _CHAT_FILES, CHAT),
    Folder("users/{person}/USER.md", GOES, _OWN, PERSON),
    Folder("users/{person}/memory*.json", GOES, _OWN, PERSON),
    Folder("users/{person}/.memory*", GOES, _OWN, PERSON),
    Folder("users/{person}/.recovery", GOES, "Kept while the memory is changed.", PERSON),
    Folder("users/{person}/agents", GOES, _OWN, PERSON),
    Folder("users/{person}/files", GOES, "The person's own; a file shared with everyone is a copy in another folder.", PERSON),
    Folder("users/{person}/projects", GOES, _OWN, PERSON),
    Folder("users/{person}/skills", GOES, _OWN, PERSON),
    Folder("users/{person}/skills_view", GOES, _OWN_COPY, PERSON),
    Folder("users/{person}/.skills_view.*.lock", GOES, _OWN_COPY, PERSON),
    Folder("users/{person}/integrations", GOES, "The person's own sign-ins to other services.", PERSON),
    Folder(".lark-cli.{person}.*.lock", GOES, "Named after the person.", PERSON),
    Folder("chat-runtime/{person}/{thread}", GOES, "Made while a conversation runs. One with others in it still needs it.", CHAT),
    Folder("threads/{thread}", GOES, "Conversations from before accounts, and the message log when it is kept in files. Only the folder of a conversation that goes; the others say nothing about whose they are.", CHAT),
    Folder(
        "queued-inputs/*.json",
        GOES,
        "One message that waits to be sent. The folder holds everybody's, so only those that name this person. It leads to the files of the message, so those go first.",
        PERSON,
        inside="user_id",
        after=("users/{person}/threads/{thread}", "user/control/queued-input-*", "synth/control/queued-input-*"),
    ),
    Folder(".retrieval", THEIR_PART, "One search index over the memory of all people. The person's lines leave it; the file stays.", PERSON, inside="scope_user"),
    Folder("channels/store.json", THEIR_PART, _CHAT_APP_FILE, CHAT, inside="thread_id"),
    Folder("channels/store.json.migrated", THEIR_PART, _CHAT_APP_FILE + " Kept after its entries were moved to the database.", CHAT, inside="thread_id"),
    Folder("blobs", THEIR_PART, "Pictures and long answers, stored by content, so two conversations can share one. Only what a conversation that goes refers to and no remaining one does.", CHAT),
    Folder("openviking", THEIR_PART, "How far each conversation was read into this memory service. The name of a file is made from the person and the conversation (``_session_id``), so only theirs.", PERSON),
    Folder("exports", THEIR_PART, "Copies people asked for. Only the running Gateway knows whose each is, so it throws the person's away (``AccountExportService.discard``); the next start removes the rest.", PERSON),
    Folder("admin_initial_credentials.txt", GOES, "The first administrator's address and first password. Only if the address in it is this person's, so before the address is replaced.", PERSON, inside="email"),
    Folder("shared", STAYS, "Files shared with everyone; the others still use them."),
    Folder("memory.json", STAYS, "From before accounts; belongs to nobody."),
    Folder(".memory*", STAYS, "From before accounts; belongs to nobody."),
    Folder("agents", STAYS, "From before accounts; belongs to nobody."),
    Folder("acp-workspace", STAYS, "Work without a conversation from before accounts; the folder does not say whose it is.", operator=True),
    Folder("wechat", STAYS, "Keeps the files people sent through this chat app, without saying who sent them.", operator=True),
    Folder("agent-exports", STAYS, "Copies an operator made of synths; the operator decides how long they are kept.", operator=True),
    Folder("SOUL.md", STAYS, "Describes the assistant for everyone."),
    Folder("config.yaml", STAYS, "The company's own settings, kept here by the Compose installation."),
    Folder("config.effective.yaml", STAYS, "The company's own settings, kept here by the Compose installation."),
    Folder("extensions_config.json", STAYS, "The company's own settings, kept here by the Compose installation."),
    Folder(".extensions_config.json.*", STAYS, _NOBODY),
    Folder("managed-subagents", STAYS, "The company's helpers; everyone uses them."),
    Folder("managed-models", STAYS, "The company's models."),
    Folder("integrations", STAYS, "Installed for everyone."),
    Folder("skills", STAYS, "Installed for everyone."),
    Folder("skills_view", STAYS, _OWN_COPY),
    Folder(".skills*.lock", STAYS, _NOBODY),
    Folder(".skill-mutations-gateway.lock", STAYS, _NOBODY),
    Folder("channels/runtime-config.json", STAYS, "The company's own setting."),
    Folder("channels/.*.lock", STAYS, _NOBODY),
    Folder("channels/buzz_seen_events.json", STAYS, "Ids of messages that were handled already."),
    Folder("channels/discord_threads.json", STAYS, "Leads from a chat to its thread; only ids of the chat app."),
    Folder(".jwt_secret", STAYS, _NOBODY),
    Folder(".credentials_key", STAYS, _NOBODY),
    Folder(".gateway-runtime", STAYS, _NOBODY),
    Folder("sandbox-quarantine", STAYS, "Containers that could not be stopped; only ids."),
    Folder(".hartmesh-ordinary-storage-v1", STAYS, _NOBODY),
    Folder(".thread-storage*", STAYS, _NOBODY),
    Folder("data", STAYS, "The database; its rows are decided above."),
    Folder("db", STAYS, "The database; its rows are decided above."),
)

# Inside a Space on its own volume: the kind of Space, then "data" or "control".
# What else lies in "control" are locks and records of changes; they go when the Space is reclaimed.
SPACE_FOLDERS: tuple[Folder, ...] = (
    Folder("user/data/files", GOES, _OWN, PERSON),
    Folder("user/data/projects", GOES, _OWN, PERSON),
    Folder("user/data/conversations/{thread}", GOES, _CHAT_FILES, CHAT),
    Folder("user/control/my-files", GOES, "Unfinished changes of the person's own files.", PERSON),
    Folder("user/control/project-staging", GOES, "Unfinished uploads to the person's own projects.", PERSON),
    Folder("user/control/project-conversion", GOES, "Unfinished changes of the person's own projects.", PERSON),
    Folder("user/control/queued-input-*", GOES, _WAITING, PERSON),
    Folder("user/control/chat-branch-*", GOES, "An unfinished copy of a conversation's files.", PERSON),
    Folder("user/control/chat-upload-*", GOES, "An unfinished upload to a conversation.", PERSON),
    Folder("user/control/chat-delete-*", GOES, "Files of a conversation whose deletion was interrupted.", PERSON),
    Folder("user/control/stage-*", GOES, "A file that was being written.", PERSON),
    Folder("user/control/backup-*.tar", GOES, _SPACE_COPY, SPACE),
    Folder("user/control/restore-*", GOES, _SPACE_COPY, SPACE),
    Folder("company/data/shared", STAYS, "Files shared with everyone; the others still use them."),
    Folder("company/data/projects", STAYS, "The company's own."),
    Folder("company/control/shared", STAYS, "Unfinished changes of files shared with everyone."),
    Folder("company/control/stage-*", STAYS, "A file that was being written; nothing says by whom."),
    Folder("company/control/backup-*.tar", STAYS, "The company's own."),
    Folder("company/control/restore-*", STAYS, "The company's own."),
    Folder("synth/data/library", GOES, _SYNTH_PART, SYNTH),
    Folder("synth/data/conversations/{thread}", GOES, "Files of one conversation, also of the person's own conversation with a synth others use. The synth's other conversations stay.", CHAT),
    Folder("synth/data/assignments", GOES, _SYNTH_PART, SYNTH),
    Folder("synth/data/uploads", GOES, _SYNTH_PART, SYNTH),
    Folder("synth/data/outputs", GOES, _SYNTH_PART, SYNTH),
    Folder("synth/data/before-upgrade", GOES, _SYNTH_PART + " Holds the files from before each conversation had its own folder.", SYNTH),
    Folder("synth/data/.agent-skill-packages", GOES, _SYNTH_PART, SYNTH),
    Folder("synth/control/queued-input-*", GOES, _WAITING, PERSON),
    Folder("synth/control/chat-upload-*", GOES, "An unfinished upload. Nothing says whose, so it stays with a synth others use.", SYNTH),
    Folder("synth/control/stage-*", GOES, "A file that was being written. Nothing says by whom, so it stays with a synth others use.", SYNTH),
    Folder("synth/control/backup-*.tar", GOES, _SPACE_COPY, SPACE),
    Folder("synth/control/restore-*", GOES, _SPACE_COPY, SPACE),
)

# Neither in the database nor in the data folder.
ELSEWHERE: tuple[Place, ...] = (
    Place("Redis: *:stream_bridge:{run}", GOES, "What a run sent to the browser. Found by the runs that go, so before their rows; it runs out by itself too.", CHAT, "packages/harness/deerflow/runtime/stream_bridge/redis.py"),
    Place("Redis: the checkpoint cache", GOES, "Copies of a conversation's checkpoints; deleting the conversation there removes them, and they run out by themselves.", CHAT, "packages/harness/deerflow/runtime/checkpoint_cache/redis.py"),
    Place(
        "Redis: *:auth:login-throttle:*",
        GOES,
        "Failed sign-ins to one account hold its address. The deletion clears them by it (``clear_account``) while nobody else has it, and the wrong tries at an open session; those of a network address run out by themselves.",
        PERSON,
        "app/gateway/auth/login_throttle.py",
    ),
    Place("Redis: sandbox owners and places", STAYS, "Which Gateway holds a container; only ids, and it runs out by itself.", None, "packages/harness/deerflow/community/aio_sandbox/ownership/redis.py"),
    Place("The memory service (OpenViking)", STAYS, "Holds what it read of the conversations. Another service with its own rules for deleting.", operator=True),
    Place("Backups", STAYS, "Hold the state of their day; the operator decides how long they are kept.", operator=True),
)

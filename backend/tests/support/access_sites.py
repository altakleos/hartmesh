"""Source companion to task_readers. Print candidate entries with python tests/support/access_sites.py.

Each line belongs to one scope (including separate nested callbacks). SQL and model
names identify the data, calls identify the entry points, and ? marks an
identity comparison. Repeated uses count, even across alternative branches.
"""

import ast
import re
from collections import Counter, defaultdict

if __package__:
    from .task_readers import BACKEND, KEEPERS, MODELS, ROOTS
else:
    from task_readers import BACKEND, KEEPERS, MODELS, ROOTS

ROWS = {
    "AdditionRow": "chat_additions",
    "AdditionPersonRow": "chat_addition_people",
    "_ACTION_HEAD": "mcp_action_head",
    "_ACTION_HISTORY": "mcp_action_history",
    **MODELS,
    "AgentInstanceRow": "agent_instances",
    "AgentInstanceGrantRow": "agent_instance_grants",
    "AgentDefinitionRevisionRow": "agent_definition_revisions",
    "AgentRow": "agents",
    "SubagentBatchRow": "subagent_batches",
    "SubagentBatchItemRow": "subagent_batch_items",
    "SubagentBatchDependencyRow": "subagent_batch_dependencies",
    "ProjectRow": "projects",
    "TeamRow": "teams",
    "TeamStayRow": "team_stays",
    "TeamPolicyRow": "team_policy",
    "TeamQuestionClaimRow": "team_question_claims",
    "TeamQuestionPeriodRow": "team_question_periods",
    "TeamQuestionRow": "team_questions",
    "TeamTaskRow": "team_tasks",
    "TeamResponseRow": "team_responses",
    "TeamResponseClaimRow": "team_response_claims",
    "TeamWorkPermissionRow": "team_work_permissions",
    "ProjectDocumentRow": "project_documents",
    "AgentInstanceJobRow": "agent_instance_jobs",
    "AgentLifecycleRow": "agent_lifecycle_operations",
    "SynthConnectionGrantRow": "synth_connection_grants",
    "TelegramPendingFileRow": "telegram_pending_files",
    "AgentConversationParticipantRow": "agent_conversation_participants",
    "AgentProposalRow": "agent_configuration_proposals",
    "ChannelThreadBindingRow": "channel_thread_bindings",
    "ChannelConversationRow": "channel_conversations",
    "AgentMemoryRow": "agent_instance_memory",
    "AgentMemoryMarkRow": "agent_instance_memory_marks",
    "MemoryItemRow": "memory_items",
    "MemoryItemVectorRow": "memory_item_vectors",
    "PersonMemoryMarkRow": "person_memory_marks",
    "MemoryClearingRow": "memory_clearings",
    "MemoryClearingPendingRow": "memory_clearings_pending",
    "ScheduledTaskRow": "scheduled_tasks",
    "ScheduledTaskRunRow": "scheduled_task_runs",
    "ScheduledTaskEventRow": "scheduled_task_events",
    "ThreadReadMarkerRow": "thread_read_markers",
    "ThreadModelChoiceRow": "thread_model_choices",
    "McpTaskRow": "mcp_tasks",
    "ThreadReadVersionRow": "thread_read_versions",
    "HumanInputReadRow": "human_input_reads",
    "ShareArtifactRow": "share_artifacts",
    "SharedPublicationRow": "shared_publications",
    "SpaceRow": "storage_spaces",
    "SpaceGrantRow": "storage_space_grants",
    "SpaceFileOperationRow": "storage_space_file_operations",
    "SynthLibraryEntryRow": "synth_library_entries",
    "StorageFeatureLinkRow": "hm_storage_feature_links",
}
TABLES = frozenset(ROWS.values())
SQL = re.compile(r'\b(from|join|into|update)\s+(?:["`]?\w+["`]?\s*\.\s*)?["`]?(\w+)', re.I)
PREDICATE = re.compile(r"\b(?:\w+\.)?(?:owner|user|subject|actor)_id\s*(?:=|!=|<>|in\b|is(?: not)?\b)\s*[\w.:]+", re.I)
STORES = KEEPERS | frozenset(
    """
    shared_publications_repo thread_share_repo thread_shares_repo thread_meta_store
    thread_reads_repo thread_read_repo scheduled_task_service scheduled_task_store
    project_repo project_document_repo scheduled_task_event_repo
    ProjectRepository ProjectDocumentRepository ScheduledTaskEventRepository
    project_backend project_document_repository project_memory_repository ProjectRepositoryFacade ProjectMemoryRepository
    memory_manager memory_service instance_memory_service memory_store
    mcp_task_repo McpTaskRepository
    ActionStore action_store
    Additions
    space_files space_registry agent_instances agent_conversations agent_files instance_authority
    SpaceFiles SpaceRegistry ThreadShareRepository SharedPublicationRepository
    AgentInstances AgentConversations InstanceMemory SqlMemoryStorage
    """.split()
)
RULES = {"task_relations", "agent_access", "task_access", "person_memory", "reach", "unowned_chats", "owner_gate", "access"}
CHECKS = frozenset(
    """
    _reads _readable _read_rule _may_go_on _validate_authority inspection open_threads open_to readable_threads
    _nobody_elses in_it_alone is_told has_in_hand require_sent_by require_own_turn _require_own_turns
    require_own_changes _still_theirs _owned_batch list_items get_batch read_browser_batch_item
    clause allowed mutation_allowed require_owner creator_or_owner owned _require_administrator administers
    _may_change _may_save _saving _resolve_memory_user_id memory_of_person _check_agent_name
    _require_project _require_active_project check_departure may_lose_manager
    able_to_act _current_account _require_eligible _question_actor _question_message
    storage_feature member_record _live_publication _snapshot_in_session _hold_owner _scope
    _is_theirs _owns _exist _numbers_with _require_member require_alone may_use owned_by _without_a_row_of_theirs
    admit_agent_presented_source require_presented_file admit_file_export evidence_user_id
    _is_a_synths _has_words _wrote_it anything_saved _enter _of_the_owner _unredacted _holds _eligible
    _may_remove_snapshot _readable_by _acting _actor _require_access _owned _parent _require_owner
    _refresh_scope channel_read_scope _admission _admit_creation_count _creation_admission
    _conversation_admission require_orphaned get_trusted_internal_owner_user_id
    locked_permission still_allowed synth_read_by usable_by check_access _check_ownership _usable_by
    may_read may_read_task may_be_told may_answer admits admission admit admitted admit_in_session
    _admitted controller_admission _admit_source _host_grant _grant _closed _mutation _check_shared
    _is_own _is_theirs_with _may_remove may_remove_snapshot _reads_task _human _owner
    require_conversation inspection_for_read conversation_scope require_scope authorize_owned_thread_stream
    open_area conversation_area synth_area share_scope acting_user_id
    """.split()
)
# Project document readers often receive a local `repo`. Record the operation
# even when it inherits the current person, and pin any explicit override.
DOCUMENT_OPERATIONS = frozenset(
    """
    insert_active find_active_by_sha256 list_active count_active shelf_snapshot set_summary
    trash trash_all_for_project stage_live_copy publish_under_live_lock list_trashed count_trashed
    list_all_trashed list_all_for_sweep purge_candidates purge
    """.split()
)
USER_SCOPED = DOCUMENT_OPERATIONS | {"get", "create", "list", "search", "delete", "update", "patch", "set_status", "restore", "list_by_thread", "list_for_thread", "list_events", "list_messages"}
OPERATIONS = DOCUMENT_OPERATIONS | frozenset(
    """
    list_user_files delete_user_file resolve_user_file keep_file user_files_dir ensure_user_files_dir
    shared_dir ensure_shared_dir host_shared_dir host_user_files_dir user_memory_file user_agent_memory_file
    thread_dir sandbox_uploads_dir sandbox_outputs_dir sandbox_work_dir sandbox_user_data_dir resolve_virtual_path
    delete_thread_dir ensure_thread_dirs existing_thread_dirs list_area read_area stat_area
    _existing_regular_file _keepable_source _list_uploaded_files_for_thread _load_editable_artifact
    _capture_member _manifest_document _open_shared _published_file SnapshotMemberResponse SpaceFileResponse
    _read_own_snapshot_rows _own_snapshot_rows _read_output _reader _shown _get_memory_or_501 _read_of_person
    _delete_thread_data _delete_thread_data_impl _delete_thread_data_with_reservation _member_bytes_match
    _commit_artifact_update _get_viewed_image_blob_response _publish _by_name _personal_capture _shared_capture
    _conversation_capture live_by_source _own_file_source get_output_snapshot _read_owned _found _stored_definition
    host_delete repair_home_directories cleanup_abandoned_queued_uploads discard_input_files backfill_binding_markers
    read_presented read_agent_presented_file presented_root capture_source prepare_feature_source
    read_conversation read_snapshot read_collection publish_snapshot own_snapshots remove_snapshot
    live_publication live_publications live_by_publisher list_messages_by_run
    list_by_user list_by_user_with_synths list_by_user_and_thread list_manageable_from_thread list_by_origin_thread list_for_thread get_internal
    aget_tuple get_tuple list_events list_runs get_memory reload_memory create_fact update_fact delete_fact
    search_memories clear_memory import_memory for_run_sync to_learn to_learn_sync read_then_admit
    list_directory read_regular export_file set_grant host_grant
    """.split()
)
IDENTITY = re.compile(r"(?:(?:\w+_)?(?:owner|user|person|actor|subject|giver|publisher|participant|creator|reader|member|requester|holder)_id|owner|user|actor|person|reader|giver|requester|publisher|saved_by|created_by|published_by)")


def _name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        if _name(node.func) == "getattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            return str(node.args[1].value)
        return _name(node.func)
    return ""


def _imports(tree):
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                name = item.name.split(".")[-1]
                if item.name.startswith("deerflow.access."):
                    name = item.name.removeprefix("deerflow.")
                if isinstance(node, ast.ImportFrom) and node.module:
                    module = node.module.split(".")[-1]
                    if node.module == "deerflow.access" or node.module.startswith("deerflow.access."):
                        name = f"{node.module.removeprefix('deerflow.')}.{name}"
                    elif module in RULES - {"access"}:
                        name = f"{module}.{name}"
                names[item.asname or item.name] = name
    return names


def _store(name):
    return name.lstrip("_").removeprefix("get_") in STORES


def _identity(node):
    if isinstance(node, ast.Subscript):
        node = node.slice
    if isinstance(node, ast.Call) and _name(node.func) in {"get", "getattr"}:
        index = int(_name(node.func) == "getattr")
        if len(node.args) > index:
            node = node.args[index]
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and IDENTITY.fullmatch(node.value)
    if isinstance(node, (ast.Tuple, ast.List)):
        return any(map(_identity, node.elts))
    if isinstance(node, ast.Attribute) and node.attr == "id":
        return _identity(node.value)
    if isinstance(node, ast.Call) and _name(node.func) in {"str", "int", "coalesce"}:
        return any(map(_identity, node.args))
    return IDENTITY.fullmatch(_name(node))


class _Sites(ast.NodeVisitor):
    def __init__(self, tree):
        self.aliases = _imports(tree)
        self.stack = []
        self.entries = defaultdict(Counter)

    def record(self, value):
        self.entries[".".join(self.stack) or "<module>"][value] += 1

    def visit_ClassDef(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef = visit_ClassDef

    def visit_Expr(self, node):
        if not isinstance(node.value, ast.Constant):
            self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            queries = SQL.findall(node.value.lower())
            for action, table in queries:
                if table in TABLES:
                    self.record(f"{action}:{table}")
            if queries:
                for predicate in PREDICATE.findall(node.value):
                    self.record("?SQL " + " ".join(predicate.split()))

    def visit_Name(self, node):
        if not isinstance(node.ctx, ast.Load):
            return
        name = self.aliases.get(node.id, node.id)
        if name in ROWS:
            self.record(ROWS[name])
        elif name in OPERATIONS or _store(name):
            self.record(name)

    def visit_Attribute(self, node):
        if node.attr == "permissions":
            self.record(ast.unparse(node))
        elif node.attr in ROWS:
            self.record(ROWS[node.attr])
        elif _store(node.attr) or node.attr in OPERATIONS:
            self.record(node.attr)
        self.generic_visit(node)

    def visit_Compare(self, node):
        if _identity(node.left) or any(map(_identity, node.comparators)):
            self.record("?" + ast.unparse(node))
        self.generic_visit(node)

    def visit_Call(self, node):
        name = _name(node.func)
        receiver = ""
        if isinstance(node.func, ast.Attribute):
            obj = _name(node.func.value)
            receiver = self.aliases.get(obj, obj)
        else:
            name = self.aliases.get(name, name)
        if name in {"is_", "is_not", "in_", "not_in", "notin_"} and isinstance(node.func, ast.Attribute) and _identity(node.func.value):
            self.record("?" + ast.unparse(node))
        elif name == "require_permission" and (any(arg.arg == "owner_check" for arg in node.keywords) or node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value in {"threads", "memory", "runs"}):
            self.record(ast.unparse(node))
        elif receiver in {"Teams", "teams", "Deployment", "team_history", "TeamQuestions", "team_questions", "TeamResponses", "team_responses", "TeamNotes", "team_notes"} or name in {
            "Teams",
            "TeamNotes",
            "Deployment",
            "TeamQuestions",
            "TeamResponses",
            "roster",
            "stays",
            "team_stays_export_document",
            "allows",
        }:
            self.record(ast.unparse(node))
        elif name == "authorize" and receiver in {"roster", "view"}:
            self.record(ast.unparse(node))
        elif receiver.startswith("access.") or name.startswith("access."):
            target = f"{receiver}.{name}" if receiver else name
            self.record(f"{target} <- {ast.unparse(node)}")
        elif receiver in RULES or name in CHECKS or name.partition(".")[0] in RULES:
            self.record(ast.unparse(node))
        elif _store(receiver) or (receiver in {"files", "registry", "instances", "conversations"} and name not in {"append", "add", "sort", "extend", "items", "values", "keys", "register"}):
            self.record(f"{receiver}.{name}")
        elif name == "publication":
            self.record(name)
        elif name == "getattr" and _store(_name(node)):
            self.record(_name(node))
        if any(arg.arg in {"space_id", "instance_id", "destination_id", "controller_admission", "admission"} for arg in node.keywords):
            params = [ast.unparse(arg) for arg in node.keywords if arg.arg in {"actor", "owner", "admission", "controller_admission", "permission"}]
            if params:
                self.record(f"{name}({', '.join(params)})")
        if name in USER_SCOPED:
            for arg in node.keywords:
                if arg.arg == "user_id":
                    self.record(f"{name}({ast.unparse(arg)})")
        self.generic_visit(node)


def sites(tree):
    visitor = _Sites(tree)
    visitor.visit(tree)
    return {key: " | ".join(f"{name} x{n}" if n > 1 else name for name, n in sorted(counts.items())) for key, counts in visitor.entries.items()}


def inventory():
    lines = []
    for root in ROOTS:
        for path in sorted((BACKEND / root).rglob("*.py")):
            module = path.relative_to(BACKEND).as_posix()
            if "/persistence/migrations/" in module:
                continue
            found = sites(ast.parse(path.read_text(encoding="utf-8")))
            if found:
                lines.append(f"[{module}]")
                lines.extend(f"{key}: {value}" for key, value in sorted(found.items()))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(inventory(), end="")

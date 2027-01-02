"""Pin the data entrances and each individual permission check in the server."""

import ast
from difflib import unified_diff
from itertools import islice
from pathlib import Path

import pytest
from support.access_sites import BACKEND, inventory, sites

EXPECTED = Path(__file__).parent / "support" / "access_sites.txt"


def test_access_sites():
    expected = EXPECTED.read_text(encoding="utf-8").splitlines()
    changes = unified_diff(expected, inventory().splitlines(), fromfile="listed", tofile="found", lineterm="")
    diff = "\n".join(islice(changes, 50))
    if diff:
        pytest.fail(diff)


@pytest.mark.parametrize(
    "body",
    [
        "from x import MemoryItemRow as Note\nreturn select(Note)",
        "return session.get(models.AgentInstanceRow, key)",
        "return select(McpTaskRow)",
        "return _ACTION_HEAD.select()",
        "return select(_ACTION_HISTORY)",
        "return text('SELECT * FROM mcp_action_history')",
        "return text('SELECT * FROM mcp_action_head')",
        "return ActionStore.create(engine, installation, secret)",
        "return app.state.action_store.write()",
        "return select(TeamRow)",
        "return select(TeamStayRow)",
        "return select(TeamPolicyRow)",
        "return select(TeamQuestionRow)",
        "return select(TeamTaskRow)",
        "return select(TeamResponseRow)",
        "return select(TeamWorkPermissionRow)",
        "return select(TeamResponseClaimRow)",
        "return TeamResponses(s).task(u, q)",
        "return select(TeamQuestionClaimRow)",
        "return select(TeamQuestionPeriodRow)",
        "return TeamQuestions(s).read(u, q)",
        "return TeamNotes(s, source).recover(u, collection, item)",
        "return team_notes.review(actor, collection, item, action)",
        "return Teams(s).roster(u)",
        "return stays(s, u)",
        "return policy.allows(action, role)",
        "return Deployment(s).preview(raw)",
        "return team_history.stays(s, u)",
        "return teams.history(person)",
        "return roster.authorize(policy, subject, 'create')",
        "return view.authorize(actor, key, 'move')",
        "return roster.check_departure(person, successor, users)",
        "return text('SELECT * FROM mcp_tasks')",
        "return app.state.mcp_task_repo.get(key)",
        "return select(ThreadModelChoiceRow)",
        "return text('SELECT * FROM thread_model_choices')",
        "return home.permissions & (Permission.READ | Permission.WRITE) != Permission.READ | Permission.WRITE",
        "from deerflow.access import may_read as visible\nreturn visible(session, key, user)",
        "from deerflow import access as questions\nreturn questions.allowed(actor=user, thread_id=key)",
        "return store.execute('SELECT * FROM public.\"THREADS_META\"')",
        "return session.execute('UPDATE scheduled_tasks SET title = NULL')",
        "return session.execute('delete from share_artifacts')",
        "return select(SpaceGrantRow)",
        "return session.get(ProjectRow, key)",
        "return session.get(ProjectDocumentRow, key)",
        "return session.execute('select memory from projects')",
        "return get_project_document_repo(request).get(key)",
        "return get_project_repo(request).get(project_id)",
        "return get_project_memory_repository().read(project_id, who)",
        "return ProjectRepositoryFacade(service).get(project_id)",
        "return _project_backend(request).get(project_id)",
        "return get_scheduled_task_event_repo(request).list_for_thread(user_id=who, thread_id=key)",
        "return app.state.project_document_repo.get(key)",
        "return app.state.project_repo.get(key)",
        "return app.state.scheduled_task_event_repo.get(key)",
        "from x import ProjectRepository as Projects\nreturn Projects(sf).get(key)",
        "from x import ProjectDocumentRepository as Documents\nreturn Documents(sf).get(key)",
        "from x import ScheduledTaskEventRepository as Events\nreturn Events(sf).get(key)",
        "return await self._nobody_elses(session, key, person)",
        "return await in_it_alone(session, key, person)",
        "return is_told(holder, person)",
        "return has_in_hand(holder, person)",
        "return await require_sent_by(message, requester)",
        "return await _still_theirs(item)",
        "return await repo.list_items(key)",
        "return row.holder_id == key",
        "return await _owned_batch(key)",
        "return service.read_browser_batch_item(item)",
        "return session.get(SynthLibraryEntryRow, key)",
        "return app.state.thread_store.get(key)",
        "return getattr(state, 'scheduled_task_repo').get_internal(key)",
        "return getattr(state, 'thread_store').get(key)",
        "from x import get_shared_publications_repo as copies\nreturn copies(request).get(key)",
        "from x import get_shared_publications_repo as copies\nreturn copies(request).publication(key)",
        "return files.registry.list(actor=user)",
        "return list_user_files(user)",
        "return agent_access.access(session, key, user)",
        "return memory_service.bind(actor=user, instance_id=key)",
        "return row['owner_id'] == user",
        "return row.user_id.in_(people)",
        "return _list_uploaded_files_for_thread(key, user)",
        "return _reader(request, key, allow_folder=True)",
    ],
)
def test_unlisted_reader(body):
    source = "def extra():\n    " + body.replace("\n", "\n    ")
    assert "extra" in sites(ast.parse(source))


def test_a_second_read_or_an_unscoped_read_in_an_existing_caller_is_visible():
    source = "def read():\n    return thread_store.get(key, user_id=user)"
    before = sites(ast.parse(source))
    assert sites(ast.parse(source.replace("return", "thread_store.get(key, user_id=user)\n    return"))) != before
    assert sites(ast.parse(source.replace("user_id=user", "user_id=None"))) != before


def test_scheduled_event_caller_pins_the_person():
    source = (BACKEND / "app/gateway/routers/scheduled_tasks.py").read_text(encoding="utf-8")
    caller = "list_thread_scheduled_task_events"
    before = sites(ast.parse(source))[caller]
    assert "list_for_thread(user_id=str(user.id))" in before
    changed = source.replace("list_for_thread(user_id=str(user.id)", "list_for_thread(user_id=None")
    assert sites(ast.parse(changed))[caller] != before


@pytest.mark.parametrize("caller, store", [("_require_project", "get_project_repo"), ("get_project_document_content", "get_project_document_repo")])
def test_project_store_reads_in_document_routes(caller, store):
    source = (BACKEND / "app/gateway/routers/project_documents.py").read_text(encoding="utf-8")
    before = sites(ast.parse(source))[caller]
    assert f"{store}.get" in before
    assert sites(ast.parse(source.replace(store, "other_source"))).get(caller) != before


@pytest.mark.parametrize(
    "caller, check",
    [
        ("list_project_documents", "_require_project"),
        ("upload_project_document", "_require_active_project"),
        ("promote_thread_file_to_shelf", "_require_active_project"),
        ("attach_project_document_to_thread", "_require_project"),
        ("get_project_document_content", "_require_project"),
        ("delete_project_document", "_require_project"),
    ],
)
def test_each_project_document_route_keeps_its_admission(caller, check):
    tree = ast.parse((BACKEND / "app/gateway/routers/project_documents.py").read_text(encoding="utf-8"))
    before = sites(tree)[caller]
    route = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == caller)
    statement = next(node for node in route.body if isinstance(node, ast.Expr) and ast.unparse(node) == f"await {check}(request, project_id)")
    route.body.remove(statement)
    assert sites(tree).get(caller) != before


@pytest.mark.parametrize(
    "module, caller, method",
    [
        ("app/gateway/routers/project_documents", "list_project_documents", "list_active"),
        ("app/gateway/routers/project_documents", "list_project_documents", "count_active"),
        ("packages/harness/deerflow/projects/context", "resolve_project_context", "shelf_snapshot"),
        ("app/gateway/routers/trash", "list_trash_documents", "list_trashed"),
        ("app/gateway/routers/trash", "list_trash_documents", "count_trashed"),
        ("app/gateway/routers/project_documents", "delete_project_document", "trash"),
    ],
)
def test_project_reader_cannot_drop_the_implicit_owner(module, caller, method):
    tree = ast.parse((BACKEND / f"{module}.py").read_text(encoding="utf-8"))
    before = sites(tree)[caller]
    function = next(node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == caller)
    call = next(node for node in ast.walk(function) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == method)
    assert not any(arg.arg == "user_id" for arg in call.keywords)
    call.keywords.append(ast.keyword(arg="user_id", value=ast.Constant(None)))
    assert sites(tree)[caller] != before


def test_every_project_store_method_with_a_user_scope_pins_the_argument_on_local_receivers():
    tree = ast.parse((BACKEND / "packages/harness/deerflow/persistence/projects/sql.py").read_text(encoding="utf-8"))
    methods = {
        method.name
        for cls in tree.body
        if isinstance(cls, ast.ClassDef) and cls.name in {"ProjectRepository", "ProjectDocumentRepository"}
        for method in cls.body
        if isinstance(method, ast.AsyncFunctionDef) and any(arg.arg == "user_id" for arg in method.args.kwonlyargs)
    }
    assert {"find_active_by_sha256", "set_summary", "trash"} <= methods
    for method in sorted(methods):
        code = f"async def read(): return await repo.{method}(user_id=owner)"
        scoped = sites(ast.parse(code))
        assert scoped != sites(ast.parse(code.replace("owner", "None"))), method
        assert scoped != sites(ast.parse(code.replace("user_id=owner", ""))), method


@pytest.mark.parametrize(
    "module, caller, question",
    [
        ("app/gateway/chat_storage", "prepare_chat_storage", "access.files.bound_owner"),
        ("app/gateway/account_export", "AccountExportService.start", "access.files.bound_owner"),
        ("app/gateway/account_export", "_telegram_synths", "access.synths.granted_to"),
        ("packages/harness/deerflow/agent_instances/service", "AgentInstances.get", "access.synths.granted_to"),
        ("packages/harness/deerflow/agent_instances/service", "AgentInstances.list", "access.synths.granted_to"),
        ("packages/harness/deerflow/agent_instances/work", "AgentWork.attempt_for_stop.read", "access.synths.granted_to"),
        ("packages/harness/deerflow/agent_instances/runtime", "validate_bound_job", "conversations.owned_by(bound, execution.requester.subject_id)"),
        ("packages/harness/deerflow/persistence/run/sql", "RunRepository._finalize_owned", "access.conversations.requested_by"),
    ],
)
def test_shared_owner_checks(module, caller, question):
    source = (BACKEND / f"{module}.py").read_text(encoding="utf-8")
    assert question in sites(ast.parse(source)).get(caller, "")


def test_a_local_owner_check_is_visible_even_beside_the_real_check():
    source = "def read():\n    return agent_access.access(session, key, person)"
    assert sites(ast.parse(source)) != sites(ast.parse(source + " and row.owner_id == person"))


def test_calls_are_pinned_to_the_imported_rule_even_under_the_same_local_name():
    code = "from deerflow.access import schedules as rules\ndef read():\n    return rules.owned_by(row, person)"
    assert sites(ast.parse(code)) != sites(ast.parse(code.replace("schedules", "conversations")))
    code = "from deerflow.access.files import may_remove as check\ndef read():\n    return check(row, person)"
    assert sites(ast.parse(code)) != sites(ast.parse(code.replace("may_remove", "may_read")))


def test_a_file_helper_keeps_the_callers_admission():
    module = BACKEND / "app/gateway/routers/files.py"
    source = module.read_text(encoding="utf-8")
    before = sites(ast.parse(source))["keep_thread_file"]
    assert f"keep_thread_file: {before}\n" in EXPECTED.read_text(encoding="utf-8")
    after = sites(ast.parse(source.replace("owner_check=True", "owner_check=False")))["keep_thread_file"]
    assert "_keepable_source" in before and "_keepable_source" in after
    assert before != after


def test_a_local_owner_comparison_cannot_replace_the_synth_check():
    module = BACKEND / "packages/harness/deerflow/agent_instances/others_tasks.py"
    source = module.read_text(encoding="utf-8")
    before = sites(ast.parse(source))["OthersTasks._owned"]
    assert f"OthersTasks._owned: {before}\n" in EXPECTED.read_text(encoding="utf-8")
    changed = source.replace("not agent_access.manages(view.access)", "_synth.owner_id != actor.subject_id")
    after = sites(ast.parse(changed))["OthersTasks._owned"]
    assert "?_synth.owner_id != actor.subject_id" in after
    assert before != after


@pytest.mark.parametrize("removed", ["may_read", "_reads", "access"])
def test_each_file_check_is_independent(removed):
    module = "packages/harness/deerflow/agent_instances/areas.py"
    tree = ast.parse((BACKEND / module).read_text(encoding="utf-8"))
    before = sites(tree)["Area.admit"]
    assert f"Area.admit: {before}\n" in EXPECTED.read_text(encoding="utf-8")
    area = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Area")
    admit = next(node for node in area.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "admit")
    checks = {node.value.func.attr: node for node in ast.walk(admit) if isinstance(node, ast.Await) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute)}
    assert {"access", "may_read", "_reads"} <= checks.keys()
    replacement = ast.parse("row.owner_id == self.person.subject_id" if removed == "access" else "True", mode="eval").body
    for parent in ast.walk(admit):
        for field, value in ast.iter_fields(parent):
            if value is checks[removed]:
                setattr(parent, field, replacement)
    assert sites(tree)["Area.admit"] != before

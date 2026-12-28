"""Inspect CI qualification contracts without importing or invoking the live suite."""

import ast
import inspect
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from deerflow.community.aio_sandbox.ownership.factory import compute_lease_ttl
from deerflow.config.sandbox_config import SandboxOwnershipConfig

ROOT = Path(__file__).resolve().parents[2]
STORAGE_TESTS = (
    "test_pool_verifies_inside_the_gateway_container_without_host_image_path",
    "test_ordinary_chat_works_with_storage_spaces_on",
    "test_my_files_shared_and_projects_work_with_storage_spaces_on",
    "test_chat_without_files_mounts_nothing_of_the_user",
    "test_chat_without_shared_mounts_the_users_space_alone",
    "test_seat_is_taken_at_the_three_creation_paths_and_refused_past_the_count",
    "test_release_seat_frees_the_seat_and_empties_the_users_space",
    "test_company_grant_is_written_for_an_account_that_had_none",
    "test_publication_records_the_member_and_by_host",
    "test_full_user_space_refuses_upload_and_new_conversation_with_files_full",
    "test_bundle_runs_an_agent_and_its_space_survives_gateway_restart_and_workspace_loss",
    "test_runtime_alias_is_on_the_workspace_and_the_chat_sandbox_and_not_on_the_relay_and_the_probe",
    "test_work_activation_on_a_real_workspace_settles_succeeded_and_submits_the_outcome",
    "test_attempt_in_flight_leaves_a_slot_for_an_ordinary_chat",
    "test_graceful_gateway_restart_leaves_no_unresolved_attempt",
    "test_killed_gateway_settles_the_attempt_failed_with_an_attempt_contained_event",
    "test_new_activation_is_admitted_after_a_contained_attempt",
    "test_file_given_while_the_workspace_runs_is_read_by_the_running_agent",
    "test_file_given_while_no_workspace_runs_is_present_at_the_next_run",
    "test_forty_mebibyte_file_arrives_with_the_same_sha256",
    "test_stop_ends_a_held_attempt_and_leaves_the_assignment_open",
    "test_creation_past_the_count_is_refused_for_each_kind",
    "test_deleted_agents_slot_is_reused_by_the_same_kind_at_once",
    "test_assignment_that_meets_a_blocked_host_finishes_and_records_the_denial",
    "test_a_question_in_an_assignment_blocks_it_and_reaches_the_supervisor",
    "test_closing_the_workspace_under_a_held_attempt_ends_its_run_with_the_reason_operator",
    "test_a_killed_workspace_ends_its_run_with_the_reason_container_absent",
)
# The lanes that split the acceptance cases on pull requests and in the queue.
SOURCE_LANES = ("storage-agent", "storage-seats", "storage-files", "agents-work", "agents-control")
RECOVERY_LANES = ("shared-recovery", "home-recovery", "chat-recovery", "manager-recovery")
# Each case that reads what earlier cases leave in compose.state, and those cases.
LEFT_BY = {
    "test_my_files_shared_and_projects_work_with_storage_spaces_on": ("test_ordinary_chat_works_with_storage_spaces_on",),
    "test_release_seat_frees_the_seat_and_empties_the_users_space": ("test_seat_is_taken_at_the_three_creation_paths_and_refused_past_the_count",),
    "test_publication_records_the_member_and_by_host": ("test_ordinary_chat_works_with_storage_spaces_on",),
    "test_full_user_space_refuses_upload_and_new_conversation_with_files_full": ("test_publication_records_the_member_and_by_host",),
    "test_graceful_gateway_restart_leaves_no_unresolved_attempt": ("test_attempt_in_flight_leaves_a_slot_for_an_ordinary_chat",),
    "test_new_activation_is_admitted_after_a_contained_attempt": ("test_killed_gateway_settles_the_attempt_failed_with_an_attempt_contained_event",),
    "test_file_given_while_the_workspace_runs_is_read_by_the_running_agent": ("test_ordinary_chat_works_with_storage_spaces_on",),
    "test_deleted_agents_slot_is_reused_by_the_same_kind_at_once": ("test_creation_past_the_count_is_refused_for_each_kind",),
}
# The cases that run the synth themselves and so start its workspace. Making the
# synth starts nothing, and the runtime case reads the workspace an earlier run left.
STARTS_WORKSPACE = (
    "test_bundle_runs_an_agent_and_its_space_survives_gateway_restart_and_workspace_loss",
    "test_work_activation_on_a_real_workspace_settles_succeeded_and_submits_the_outcome",
)


def test_shipped_gateway_launcher_preserves_helper_argv_and_drops_privileges():
    launcher = ROOT / "deploy/compose/gateway/as-user.sh"
    bootstrap = launcher.read_text(encoding="utf-8")
    assert 'test -S "$SOCKET"' in bootstrap and 'test "$(id -u)" = 0' in bootstrap and 'test "$docker_gid" != 0' in bootstrap
    assert 'stat -c %g "$SOCKET"' in bootstrap
    assert '--reuid=1000 --regid=1000 --groups="$docker_gid" --inh-caps=-all --no-new-privs' in bootstrap
    assert "cd /app/backend" in bootstrap and "export PYTHONPATH=." in bootstrap
    assert "export HOME=/tmp/gateway-home" in bootstrap and 'export DOCKER_CONFIG="$HOME/.docker"' in bootstrap
    assert bootstrap.index("exec setpriv") < bootstrap.index('mkdir -p -m 0700 "$HOME"') < bootstrap.index('exec "$@"')
    assert subprocess.run(["sh", "-n", str(launcher)], capture_output=True).returncode == 0


def test_documented_offline_check_and_hosted_helpers_use_the_shipped_gateway_launcher():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    bundle = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Bundle")
    cleanup = next(node for node in bundle.body if isinstance(node, ast.FunctionDef) and node.name == "cleanup_orphan")
    constants = {node.value for node in ast.walk(cleanup) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert {"--name", "--label", "com.docker.compose.oneoff", "hartmesh.acceptance.cleanup"} <= constants
    assert any(isinstance(node, ast.Try) and node.finalbody for node in ast.walk(cleanup))
    home = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == STORAGE_TESTS[10])
    launcher = "/opt/hartmesh/gateway/as-user.sh"
    prefix = ["--entrypoint", "sh", "gateway", launcher, "/app/backend/.venv/bin/python"]
    for helper in (cleanup, home):
        (call,) = (node for node in ast.walk(helper) if isinstance(node, ast.Call) and any(isinstance(arg, ast.Constant) and arg.value == launcher for arg in node.args))
        args = [arg.value if isinstance(arg, ast.Constant) else None for arg in call.args]
        start = args.index("--entrypoint")
        assert args[start : start + len(prefix)] == prefix
    compose = yaml.safe_load((ROOT / "deploy/compose/compose.yaml").read_text(encoding="utf-8"))
    assert "./gateway:/opt/hartmesh/gateway:ro" in compose["services"]["gateway"]["volumes"]


def test_helpers_use_the_image_environment_and_fault_case_has_an_assignment_barrier():
    source = (ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    bundle = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Bundle")
    for name in ("gateway", "accounts"):
        helper = next(node for node in bundle.body if isinstance(node, ast.FunctionDef) and node.name == name)
        constants = {node.value for node in ast.walk(helper) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        assert {"/app/backend", "PYTHONPATH=.", "/app/backend/.venv/bin/python"} <= constants
    fault = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == STORAGE_TESTS[3])
    barrier = next(node for node in ast.walk(fault) if isinstance(node, ast.With) and any(isinstance(item.context_expr, ast.Name) and item.context_expr.id == "barrier" for item in node.items))
    assert any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "sandbox" for node in ast.walk(barrier))
    assert "pg_advisory_lock(hashtext('hartmesh-space-assignment'))" in source
    released = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == STORAGE_TESTS[6])
    enable = next(
        node for node in ast.walk(released) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "accounts" and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "enable"
    )
    assert any(keyword.arg == "account_id" for keyword in enable.keywords)


def test_gateway_restart_requires_confirmed_container_and_pg_session_drainage():
    source = (ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    fault = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == STORAGE_TESTS[3])
    restarts = [node for node in ast.walk(fault) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "run" and node.args and isinstance(node.args[0], ast.Constant) and node.args[0].value == "up"]
    assert len(restarts) == 1
    guards = [node for node in ast.walk(fault) if isinstance(node, ast.If) and restarts[0] in list(ast.walk(ast.Module(body=node.body, type_ignores=[])))]
    assert any("cleanup_drained" in ast.unparse(node.test) for node in guards)
    assert "assert barrier.drained" in source
    assert "PGAPPNAME=" in source and "pg_terminate_backend" in source
    assert "backend_start" in source and "self.identity" in source


def test_backend_runtime_provisions_and_checks_bundle_host_tools():
    # Builder packages do not survive the independent final Python slim stage.
    runtime = (ROOT / "backend/Dockerfile").read_text(encoding="utf-8").rsplit("\nFROM ", 1)[1]
    instructions = runtime.replace("\\\n", " ")
    assert any(line.startswith("RUN ") and "apt-get install" in line and "util-linux" in line for line in instructions.splitlines())
    assert "ARG APT_MIRROR" in runtime
    assert 'if [ -n "${APT_MIRROR}" ]' in runtime
    assert "/etc/apt/sources.list.d/debian.sources" in runtime and "/etc/apt/sources.list" in runtime
    document = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    probe = next(step["run"] for step in document["jobs"]["bundle-instances"]["steps"] if step.get("name") == "7 Give the image a digest reference")
    assert "command -v nsenter; command -v setpriv" in probe
    assert "wc -l" not in probe


def test_startup_failures_keep_readable_evidence_and_report_service_logs():
    document = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    steps = {step.get("name"): step.get("run", "") for step in document["jobs"]["bundle-instances"]["steps"]}
    startup = steps["11 Start the bundle, whose first start prepares every Space"]
    assert "trap '" in startup and "gateway storage-init >&2" in startup and " ERR" in startup
    assert startup.index("trap '") < startup.index("$C up -d --wait")
    collection = steps["Collect logs"]
    assert 'sudo cat /srv/hartmesh/spaces/inventory.v2.json > "$EVIDENCE/inventory.v2.json"' in collection
    assert 'sudo cat /etc/fstab > "$EVIDENCE/fstab.txt"' in collection
    assert "journalctl --unit=fstrim.service --no-pager -n 50" in collection
    assert "systemctl show fstrim.timer fstrim.service" in collection
    assert "ExecMainStartTimestamp" in collection and "LastTriggerUSec" in collection
    assert "sudo cp" not in collection


def test_bundle_prefetches_every_pinned_image_before_the_gateway_starts():
    document = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    steps = document["jobs"]["bundle-instances"]["steps"]
    by_name = {step.get("name"): step.get("run", "") for step in steps}
    prefetch = by_name["Prefetch every pinned bundle image"]
    assert "mapfile -t images < /opt/hartmesh/images.txt" in prefetch and 'bash scripts/pull_pinned_images.sh "${images[@]}"' in prefetch
    names = [step.get("name") for step in steps]
    assert names.index("Prefetch every pinned bundle image") < names.index("11 Start the bundle, whose first start prepares every Space")
    install = by_name["8 Install the bundle at /opt/hartmesh with the built image"]
    assert "/opt/hartmesh/compose.yaml /opt/hartmesh/images.txt" in install
    assert 'docker image ls --digests --no-trunc > "$EVIDENCE/images.txt"' in by_name["Collect logs"]


def test_bundle_login_uses_the_public_form_contract():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    fixture = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "session")
    login = next(node for node in ast.walk(fixture) if isinstance(node, ast.Call) and any(isinstance(argument, ast.Constant) and argument.value == "/api/v1/auth/login/local" for argument in node.args))
    assert not any(keyword.arg == "json" for keyword in login.keywords)
    form = next(keyword.value for keyword in login.keywords if keyword.arg == "data")
    assert {ast.literal_eval(key) for key in form.keys} == {"username", "password"}


def test_chat_mount_proof_includes_managed_and_configured_binds():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    chat = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == STORAGE_TESTS[1])
    assignments = {target.id: node.value for node in ast.walk(chat) if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name)}
    assert ast.literal_eval(assignments["managed"]) == {"/mnt/user-data/workspace", "/mnt/user-data/uploads", "/mnt/user-data/outputs", "/mnt/user-data/files", "/mnt/user-data/shared", "/mnt/acp-workspace"}
    assert "configured" in assignments
    source = ast.unparse(chat)
    assert "read_only" in source and "container_path" in source and "host_path" in source
    assert "len(binds) == 7" not in source
    assert "skills" in assignments and "integrations" in assignments
    assert all(category in source for category in ("public", "custom", "legacy", "integrations"))
    assert "chat-runtime" in source and "operational_root" in assignments


def test_synthetic_run_evidence_precedes_terminal_success_assertions():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    person = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Person")
    run = next(node for node in person.body if isinstance(node, ast.FunctionDef) and node.name == "run")
    source = ast.unparse(run)
    assert source.index(".sse") < source.index("eventually(terminal")
    assert source.index(".json") < source.index("if success:")
    assert "TRUNCATED" in source and "1048576" in source
    assert "response.headers)" not in source and "self.client.cookies)" not in source


def test_bundle_interrupts_an_admitted_upload_and_checks_it_without_resubmission():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    killed = functions[STORAGE_TESTS[15]]
    held = next(node for node in ast.walk(killed) if isinstance(node, ast.With) and "attachment_awaiting_commit" in ast.unparse(node.items[0].context_expr))
    assert "'kill', '-s', 'KILL', 'gateway'" in ast.unparse(held)
    barrier = ast.unparse(functions["attachment_awaiting_commit"])
    assert "BEFORE UPDATE OF phase" in barrier and "pg_blocking_pids" in barrier and "expected=502" in barrier
    verify = ast.unparse(functions["check_recovered_attachment"])
    assert "'GET'" in verify and "'POST'" not in verify and "'PUT'" not in verify
    assert "|complete|host-settled" in verify and "interrupted-conversation-upload.json" in verify


def test_maintenance_proof_waits_for_logs_after_sql_commit():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    for name in (STORAGE_TESTS[3], STORAGE_TESTS[6], STORAGE_TESTS[7]):
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
        assert any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "eventually"
            and any(isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr == "logs" for child in ast.walk(node))
            for node in ast.walk(function)
        )


def test_bundle_acceptance_is_opt_in_and_keeps_the_prescribed_file_order():
    source = (ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    names = tuple(node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"))
    assert names == STORAGE_TESTS
    assert "HARTMESH_REQUIRE_BUNDLE_INSTANCES" in source
    assert "allow_module_level=True" in source
    assert "pytest.mark.live" in source
    for name in ("HARTMESH_BUNDLE_URL", "HARTMESH_BUNDLE_PROJECT_DIR", "HARTMESH_BUNDLE_ENV_FILE", "HARTMESH_BUNDLE_ADMIN_EMAIL", "HARTMESH_BUNDLE_ADMIN_PASSWORD", "HARTMESH_BUNDLE_RUNTIME"):
        assert name in source
    helper = next(node for node in tree.body if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "ISOLATED_RELEASE" for target in node.targets))
    # Compile embedded Python as data; never import or run the opt-in suite.
    cleanup = ast.parse(ast.literal_eval(helper.value))
    assert any(isinstance(node, ast.AsyncFunctionDef) and node.name == "prove_absent" for node in ast.walk(cleanup))


def test_bundle_gate_requires_disk_backed_fixtures_and_exact_named_cases():
    document = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    job = document["jobs"]["bundle-instances"]
    assert job["runs-on"] == "ubuntu-26.04"
    # Runner context is unavailable in job-level env; use the step environment.
    assert "TMPDIR" not in job["env"]
    steps = {step.get("name"): step.get("run", "") for step in job["steps"]}
    preflight = steps["2 Free disk space and check the data directory"]
    assert 'TMPDIR="${RUNNER_TEMP}/hartmesh-bundle-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"' in preflight
    assert 'echo "TMPDIR=$TMPDIR" >> "$GITHUB_ENV"' in preflight
    assert 'findmnt -no FSTYPE --target "$TMPDIR"' in preflight
    assert "tmpfs|ramfs)" in preflight and "exit 1" in preflight
    acceptance = steps["13 Run the acceptance tests"]
    assert "tests/test_compose_queued_files.py" in acceptance
    browser = steps["Observe a lost conversation attachment in the product UI"]
    assert "HARTMESH_VERIFY_QUEUED_COMPOSER=1" in browser and "tests/test_compose_queued_files.py" in browser
    assert "queued-files.xml" in acceptance
    for kind in ("ordinary", "synth"):
        assert f"test_queued_followups_read_their_own_file[{kind}]" in acceptance
    assert "HARTMESH_REQUIRE_BUNDLE_INSTANCES=1" in acceptance
    assert '--basetemp="$TMPDIR/fixtures"' in acceptance
    assert "-p no:randomly" in acceptance
    for name in STORAGE_TESTS:
        assert repr(name) in acceptance
    assert 'tree.findall(".//skipped")' in acceptance
    assert 'tree.findall(".//failure")' in acceptance
    assert 'tree.findall(".//error")' in acceptance
    shutdown = steps["14 Check that the stack stops cleanly"]
    assert shutdown.index("compose-before-down.log") < shutdown.index("$C down")
    assert "storage-init quiesce" in shutdown


def test_source_lanes_run_on_separate_stacks_and_release_keeps_one_evidence_bundle():
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    assert set(workflow[True]) == {"workflow_call", "workflow_dispatch", "push"}
    jobs = workflow["jobs"]
    job = jobs["bundle-instances"]
    strategy = job["strategy"]
    assert strategy["fail-fast"] is False
    split = json.dumps([*SOURCE_LANES, *RECOVERY_LANES], separators=(",", ":"))
    assert strategy["matrix"]["lane"] == "${{ fromJSON((github.event_name == 'pull_request' || github.event_name == 'merge_group') && '" + split + "' || '[\"full\"]') }}"
    steps = {step["name"]: step for step in job["steps"] if "name" in step}
    bootstrap = "11 Start the bundle, whose first start prepares every Space"
    shutdown = "14 Check that the stack stops cleanly"
    assert "if" not in steps[bootstrap] and "if" not in steps[shutdown]
    core = steps["13 Run the acceptance tests"]
    shared = steps["Qualify interrupted Shared operations"]
    home = steps["Measure Home settlement and the first fresh answer"]
    manager = steps["Observe manager acceptance during the last model call"]

    def lanes(step):
        chosen, _, rest = step["if"].partition(", matrix.lane) && ")
        assert rest == "(github.event_name != 'workflow_dispatch' || (inputs.connections == 'skip' && !inputs.verify_file_browser && !inputs.verify_shared_snapshots && !inputs.verify_agent_jobs))"
        return json.loads(chosen.removeprefix("contains(fromJSON('").removesuffix("')"))

    assert lanes(core) == ["full", *SOURCE_LANES]
    assert lanes(home) == ["full", "home-recovery", "chat-recovery"]
    assert lanes(shared) == ["full", "shared-recovery"]
    assert lanes(manager) == ["full", "manager-recovery"]
    assert steps[shutdown]["env"]["SHARED_MEASURED"] == "${{ steps.shared.outcome == 'success' }}"
    assert shared["id"] == "shared"
    seed = steps["Prepare the synth for recovery on a fresh stack"]
    order = list(steps)
    assert order.index(bootstrap) < order.index(seed["name"]) < order.index(shared["name"]) < order.index(home["name"]) < order.index(manager["name"]) < order.index(shutdown)
    assert seed["if"] == "endsWith(matrix.lane, '-recovery')"
    assert seed["run"].index("::" + STORAGE_TESTS[0]) < seed["run"].index("::" + STORAGE_TESTS[12])
    # The manager cases copy from the administrator's own Space. Their lane
    # first runs the ordinary chat case, which waits until that Space exists,
    # as the Shared case's chat does before them in the release run.
    assert seed["env"]["LANE"] == "${{ matrix.lane }}"
    chat = seed["run"].index("::" + STORAGE_TESTS[1])
    assert seed["run"].index('if [ "$LANE" = manager-recovery ]; then') < chat < seed["run"].index("::" + STORAGE_TESTS[12])
    assert '= "${#seed[@]}"' in seed["run"]
    assert "-p no:randomly" in seed["run"] and "recovery-setup.xml" in seed["run"]
    assert steps["Upload evidence"]["with"]["name"] == """bundle-instances-${{ github.run_attempt }}${{ matrix.lane != 'full' && format('-{0}', matrix.lane) || '' }}"""


def test_the_source_lanes_together_run_every_case_once_in_the_release_order(tmp_path):
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    steps = {step.get("name"): step for step in workflow["jobs"]["bundle-instances"]["steps"]}
    core = steps["13 Run the acceptance tests"]
    assert core["env"] == {"LANE": "${{ matrix.lane }}"}
    program = tmp_path / "cases.py"
    program.write_text(core["run"].partition("<<'CASES'\n")[2].partition("\nCASES\n")[0], encoding="utf-8")

    def cases(lane, *report):
        return subprocess.run([sys.executable, str(program), *map(str, report)], env={"LANE": lane}, capture_output=True, text=True, check=False)

    prefix = "tests/test_compose_instance_acceptance.py::"
    chosen = {lane: tuple(line.removeprefix(prefix) for line in cases(lane).stdout.splitlines()) for lane in ("full", *SOURCE_LANES)}
    assert chosen["full"] == STORAGE_TESTS
    order = {name: index for index, name in enumerate(STORAGE_TESTS)}
    # Every lane keeps the release order, and together they run every case.
    assert all(list(names) == sorted(names, key=order.__getitem__) for names in chosen.values())
    assert set().union(*(chosen[lane] for lane in SOURCE_LANES)) == set(STORAGE_TESTS)
    # Each lane starts with the two cases that read the pool and make the
    # administrator's chat, and each agents lane then settles one assignment,
    # as the recovery lanes do, so its first assignment case is not its first run.
    for lane in SOURCE_LANES:
        assert chosen[lane][:2] == STORAGE_TESTS[:2]
        if lane.startswith("agents-"):
            assert chosen[lane][2] == STORAGE_TESTS[12]
    # A case that reads what another case leaves runs after that case in its lane.
    for lane in SOURCE_LANES:
        for case, needed in LEFT_BY.items():
            if case in chosen[lane]:
                assert set(needed) <= set(chosen[lane]), f"{lane} runs {case} without {needed}"
    # In every lane the first case given the synth starts its workspace.
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    given = {node.name for node in tree.body if isinstance(node, ast.FunctionDef) and "employee" in [argument.arg for argument in node.args.args]}
    assert set(STARTS_WORKSPACE) <= given
    for lane, names in chosen.items():
        first = next((name for name in names if name in given), None)
        assert first is None or first in STARTS_WORKSPACE, f"{lane} gives the synth first to {first}"
    # The cases that are not the two starters or the settled assignment run once.
    repeated = {STORAGE_TESTS[0], STORAGE_TESTS[1], STORAGE_TESTS[12]}
    rest = [name for lane in SOURCE_LANES for name in chosen[lane] if name not in repeated]
    assert len(rest) == len(set(rest)) == len(STORAGE_TESTS) - len(repeated)
    assert cases("recovery").returncode != 0

    # The same program accepts only a report of exactly the lane's cases, all passed.
    def report(names, outcome=""):
        path = tmp_path / "report.xml"
        path.write_text("<testsuites><testsuite>" + "".join(f'<testcase name="{name}">{outcome if index == 0 else ""}</testcase>' for index, name in enumerate(names)) + "</testsuite></testsuites>", encoding="utf-8")
        return path

    for lane, names in chosen.items():
        assert cases(lane, report(names)).returncode == 0
        for wrong in (names[:-1], names[::-1], (*names, names[-1])):
            assert cases(lane, report(wrong)).returncode != 0
        for outcome in ("<skipped/>", "<failure/>", "<error/>"):
            assert cases(lane, report(names, outcome)).returncode != 0

    # An empty selection would make pytest collect every test of the repository.
    assert 'test "${#cases[@]}" -gt 1' in core["run"] and core["run"].index('test "${#cases[@]}" -gt 1') < core["run"].index('qualify "${cases[@]}"')
    # Queued files use the synth, so they follow the agent cases of one lane.
    skip = 'case "$LANE" in full | agents-control) ;; *) exit 0 ;; esac'
    assert skip in core["run"]
    assert core["run"].index(skip) < core["run"].index("tests/test_compose_queued_files.py")


def test_the_lane_hand_overs_are_the_ones_the_acceptance_cases_make():
    # LEFT_BY lists, for each case that reads compose.state, the case that wrote it.
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    cases = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]
    assert tuple(case.name for case in cases) == STORAGE_TESTS

    def keys(case, stored):
        found = set()
        for node in ast.walk(case):
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) == stored and isinstance(node.value, ast.Attribute) and node.value.attr == "state":
                found.add(ast.literal_eval(node.slice))
        return found

    # The inventory every fixture reads is the first case's; the rest are hand-overs.
    writers = {key: case.name for case in cases for key in keys(case, True)}
    assert writers.pop("inventory") == STORAGE_TESTS[0]
    expected = {}
    for case in cases:
        read = keys(case, False) - {"inventory"} - keys(case, True)
        if read:
            expected[case.name] = tuple(sorted({writers[key] for key in read}, key=STORAGE_TESTS.index))
    assert expected == LEFT_BY


def test_the_recovery_lanes_together_measure_every_home_case_once():
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    home = next(step for step in workflow["jobs"]["bundle-instances"]["steps"] if step.get("name") == "Measure Home settlement and the first fresh answer")
    choice = home["env"]["HOME_WORKLOADS"]
    parts = re.fullmatch(r"\$\{\{ matrix\.lane == 'home-recovery' && '([a-z ]+)' \|\| matrix\.lane == 'chat-recovery' && '([a-z ]+)' \|\| '([a-z ]+)' \}\}", choice)
    first, last, full = (text.split() for text in parts.groups())
    # The chat lane runs the release order's last two cases, so restart still follows the chat.
    assert last == full[-2:]
    tree = ast.parse((ROOT / "backend/tests/test_compose_home_settlement.py").read_text(encoding="utf-8"))
    # The step names its cases, so a second test in the file would run nowhere.
    (case,) = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_")]
    assert case.name == "test_idle_workspace_releases_interrupted_write"
    assert ast.literal_eval(case.decorator_list[0].args[1]) == full == first + last
    script = home["run"]
    assert f'"tests/test_compose_home_settlement.py::{case.name}[$workload]"' in script
    assert script.count("for workload in $HOME_WORKLOADS; do") == 2 and 'test "${#cases[@]}" -gt 0' in script
    # The count makes a case that did not run fail the lane, and the live chat is checked where it ran.
    assert '''test "$(grep -o '<testcase ' "$EVIDENCE/settlement.xml" | wc -l)" = "${#cases[@]}"''' in script
    assert 'if [ -e "$EVIDENCE/workspace-settlement-chat.json" ]; then' in script


def test_only_the_runs_that_split_the_recovery_lanes_shorten_the_storage_interval():
    job = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))["jobs"]["bundle-instances"]
    split = "github.event_name == 'pull_request' || github.event_name == 'merge_group'"
    step = next(step for step in job["steps"] if step.get("name") == "9 Write the data directory, the model file and the .env contract")
    # The same condition picks the nine lanes and the 15 s interval; a push or scheduled run keeps the production 60 s and so its coverage.
    assert split in job["strategy"]["matrix"]["lane"]
    assert re.fullmatch(r"\$\{\{ \((.+)\) && '15' \|\| '' \}\}", step["env"]["RECHECK_SECONDS"]).group(1) == split
    run = step["run"]
    heredoc = re.search(r"<<'ENV'\n(.*?)\nENV\n", run, re.S).group(1)
    # Appended after the contract's own lines, so an unset value leaves the env file as it was.
    assert "RECHECK" not in heredoc
    assert 'if [ -n "$RECHECK_SECONDS" ]; then' in run and 'echo "HARTMESH_STORAGE_RECHECK_SECONDS=$RECHECK_SECONDS" | sudo tee -a /srv/hartmesh/.env' in run
    assert run.index("\nENV\n") < run.index("HARTMESH_STORAGE_RECHECK_SECONDS") < run.index("sudo chmod 0644 /srv/hartmesh/.env")


def test_only_the_shared_recovery_lane_shortens_the_sandbox_claim():
    job = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))["jobs"]["bundle-instances"]
    step = next(step for step in job["steps"] if step.get("name") == "9 Write the data directory, the model file and the .env contract")
    # That lane exists only where the lanes are split, so a full push or scheduled run keeps the shipped 120 s.
    assert step["env"]["SHORT_CLAIM"] == "${{ matrix.lane == 'shared-recovery' && 'yes' || '' }}"
    assert 'if [ -n "$SHORT_CLAIM" ]; then\n  sudo backend/.venv/bin/python docker/acceptance/short_sandbox_claim.py /opt/hartmesh/config.yaml\n' in step["run"]
    assert job["env"]["EXPECTED_LEASE_SECONDS"] == "${{ matrix.lane == 'shared-recovery' && '20' || '120' }}"


def test_the_short_sandbox_claim_changes_only_the_claims_timing(tmp_path):
    shipped = (ROOT / "deploy/compose/config.yaml").read_text(encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text(shipped, encoding="utf-8")
    subprocess.run([sys.executable, str(ROOT / "docker/acceptance/short_sandbox_claim.py"), str(config)], check=True)
    before, after = yaml.safe_load(shipped), yaml.safe_load(config.read_text(encoding="utf-8"))
    # The store the Gateway infers from the Redis stream bridge today, named so that the timing can be given.
    assert before["stream_bridge"]["type"] == "redis"
    ownership = SandboxOwnershipConfig(**after["sandbox"].pop("ownership"))
    assert (ownership.type, ownership.redis_url, compute_lease_ttl(ownership)) == ("redis", None, 20)
    assert after == before
    assert compute_lease_ttl(SandboxOwnershipConfig()) == 120


def test_settlement_bounds_come_from_the_interval_not_from_a_number_of_seconds():
    steps = {step.get("name"): step["run"] for step in yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))["jobs"]["bundle-instances"]["steps"] if "run" in step}
    home, shared = steps["Measure Home settlement and the first fresh answer"], steps["Qualify interrupted Shared operations"]
    # The receipt records the bound the test ran under, so the lane's own check is the test's check.
    assert '< .settlement_bound_seconds\' "$EVIDENCE/workspace-settlement-$workload.json"' in home
    assert ".settlement_bound_seconds as $bound" in shared and ".reader_release_to_terminal_seconds < $bound" in shared
    assert "< 150" not in home and "< 150" not in shared
    for name in ("test_compose_home_settlement.py", "test_compose_shared_settlement.py"):
        assert not re.search(r"\b(125|150)\b", (ROOT / "backend/tests" / name).read_text(encoding="utf-8")), name


@pytest.mark.parametrize("interval", [15, 60])
@pytest.mark.parametrize("shared", [False, True], ids=["home", "shared"])
def test_settlement_receipts_must_match_the_lane_and_its_deadline(interval, shared):
    job = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))["jobs"]["bundle-instances"]
    assert job["env"]["EXPECTED_RECHECK_SECONDS"] == "${{ matrix.lane == 'full' && '60' || '15' }}"
    name = "Qualify interrupted Shared operations" if shared else "Measure Home settlement and the first fresh answer"
    script = next(step["run"] for step in job["steps"] if step.get("name") == name)
    command = shlex.split(re.search(r"jq -e --arg image .*? '\S.*?' \"\$EVIDENCE/[^\n]+", script, re.S).group(0))
    params = {"$BACKEND_REF": "image", "$workload": "restart", "$EXPECTED_RECHECK_SECONDS": str(interval), "$EXPECTED_LEASE_SECONDS": "20"}
    args = [params.get(token, token) for token in command[:-1]]
    bound = 2 * interval + 30
    receipt = {"backend": "image", "recheck_seconds": interval, "settlement_bound_seconds": bound}
    if shared:
        operations = [
            {"settled": "complete|host-reconciled", "publication_order": "fact-before-name", "settlement_retained_publication_facts": True, "publication_id": "initial"},
            {"settled": "failed|host-settled", "sibling_read_during_pending_removal": True},
        ]
        for op in operations:
            op.update(reader_release_to_terminal_seconds=bound - 1, restart_to_terminal_seconds=bound)
        receipt.update(
            pending_after=0,
            operations=operations,
            subsequent_remove_seconds=1,
            subsequent_publish_seconds=2,
            subsequent_publication="next",
            reader_retirement={"policy": {"lease_seconds": 20}, "container_absent": True, "execution_after": "ready"},
        )
    else:
        receipt.update(workload="restart", eligible_to_settlement_seconds=bound - 1, cutoff_to_settlement_seconds=bound - 1)

    def accepted(**changes):
        result = subprocess.run(args, input=json.dumps(receipt | changes), capture_output=True, text=True, check=False)
        assert result.returncode in (0, 1), result.stderr
        return result.returncode == 0

    assert accepted()
    assert not accepted(settlement_bound_seconds=str(bound))
    assert not accepted(settlement_bound_seconds=bound + 1)
    assert not accepted(recheck_seconds=str(interval))
    assert not accepted(recheck_seconds=2 * interval, settlement_bound_seconds=4 * interval + 30)
    if shared:
        for field in ("reader_release_to_terminal_seconds", "restart_to_terminal_seconds"):
            assert not accepted(operations=[operations[0], operations[1] | {field: "1"}])
        assert not accepted(operations=[operations[0], operations[1] | {"reader_release_to_terminal_seconds": bound}])
        # The lane's claim lifetime has to have reached the running Gateway.
        assert not accepted(reader_retirement=receipt["reader_retirement"] | {"policy": {"lease_seconds": 120}})
    else:
        assert accepted(cutoff_to_settlement_seconds=bound) is (interval == 15)
        assert not accepted(cutoff_to_settlement_seconds="1")
        assert not accepted(eligible_to_settlement_seconds=None)
        assert not accepted(eligible_to_settlement_seconds=bound)


def test_setup_fetches_images_while_the_backend_image_builds():
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    steps = {step["name"]: step for step in workflow["jobs"]["bundle-instances"]["steps"] if "name" in step}
    order = list(steps)
    fetch, prefetch = steps["Fetch the pinned images during the build"], steps["Prefetch every pinned bundle image"]
    # Docker restarts for the runtime alias, which would end a pull.
    places = [order.index(name) for name in ("3 Register the runtime alias hartmesh-ci", fetch["name"], "6 Build the backend image from this commit", prefetch["name"])]
    assert places == sorted(places)
    # In the background, and without the backend image, which this job builds itself.
    assert re.search(r"grep -vE '\^ghcr\\\.io/altakleos/hartmesh-backend@' deploy/compose/images\.txt \| nohup xargs -n 1 -P 3 bash scripts/pull_pinned_images\.sh > \S+ 2>&1 &\n\s*echo \"FETCH_PID=\$!\" >> \"\$GITHUB_ENV\"", fetch["run"])
    # The early pulls only save time. The step that checks and pulls every image runs after them, and does not wait for ever.
    assert prefetch["run"].index('timeout 600 tail --pid="$FETCH_PID" -f /dev/null || true') < prefetch["run"].index("bash scripts/pull_pinned_images.sh")
    assert "if" not in fetch and "if" not in prefetch


@pytest.mark.parametrize(("free", "removes"), [("86G", False), ("60G", False), ("59G", True), ("14G", True)])
def test_setup_removes_the_runners_tools_only_when_space_is_short(tmp_path, free, removes):
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    run = next(step["run"] for step in workflow["jobs"]["bundle-instances"]["steps"] if step.get("name") == "2 Free disk space and check the data directory")
    head, _, rest = run.partition('TMPDIR="')
    # It answers only for the root disk in whole gigabytes.
    (tmp_path / "df").write_text(f"#!/bin/sh\ncase \"$*\" in '-h /') ;; '--output=avail -BG /') printf 'Avail\\n {free}\\n' ;; *) exit 1 ;; esac\n", encoding="utf-8")
    (tmp_path / "sudo").write_text('#!/bin/sh\necho "$@" >> "$CALLS"\n', encoding="utf-8")
    for name in ("df", "sudo"):
        (tmp_path / name).chmod(0o755)
    calls = tmp_path / "calls"
    subprocess.run(["bash", "-e", "-c", head], env={"PATH": f"{tmp_path}:/usr/bin:/bin", "CALLS": str(calls)}, check=True, capture_output=True)
    assert (calls.read_text(encoding="utf-8").startswith("rm -rf /usr/share/dotnet ") if calls.exists() else False) is removes
    # The bundle's own requirement is checked after it, whether or not anything was removed.
    assert """test "$(df --output=avail -BG /srv/hartmesh | tail -n 1 | tr -dc 0-9)" -ge 30""" in rest


def test_compose_result_rejects_every_incomplete_matrix():
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    gate = workflow["jobs"]["compose-result"]
    assert gate["if"] == "always()" and gate["needs"] == ["bundle-instances"]
    (step,) = gate["steps"]
    assert step["env"]["RESULT"] == "${{ needs.bundle-instances.result }}"
    for status in ("success", "failure", "skipped", "cancelled", ""):
        result = subprocess.run(["bash", "-eu", "-c", step["run"]], env={"RESULT": status}, capture_output=True)
        assert (result.returncode == 0) == (status == "success")


def test_no_manual_mode_starts_an_older_bundle_on_the_pool_of_synth_slots():
    """The older releases refuse a synth slot, so no qualification starts one on this data: the way back is the snapshot."""
    text = (ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    assert "verify_home_rollback" not in workflow[True]["workflow_dispatch"]["inputs"]
    for step in workflow["jobs"]["bundle-instances"]["steps"]:
        assert "hartmesh-rollback-" not in step.get("run", "") and "git archive" not in step.get("run", ""), step["name"]
    for older in ("hartmesh-rollback-", "hartmesh-conversation-reader", "SNAPSHOT_FLOOR_DIR", "test_compose_home_rollback.py"):
        assert older not in text
    assert not (ROOT / "backend/tests/test_compose_home_rollback.py").exists()


def test_rollback_reloads_the_shipped_nginx_master_and_checks_the_public_route():
    compose = yaml.safe_load((ROOT / "deploy/compose/compose.yaml").read_text(encoding="utf-8"))
    assert compose["services"]["nginx"]["command"] == ["sh", "/opt/hartmesh/nginx/render.sh"]
    render = (ROOT / "deploy/compose/nginx/render.sh").read_text(encoding="utf-8")
    assert 'TARGET="${HARTMESH_NGINX_TARGET:-/tmp/nginx.conf}"' in render and 'exec nginx -c "$TARGET"' in render
    config = (ROOT / "deploy/compose/nginx/nginx.conf").read_text(encoding="utf-8")
    assert "pid /tmp/nginx.pid;" in config and "location /health {" in config
    tree = ast.parse((ROOT / "backend/tests/_compose_gateway_restart.py").read_text(encoding="utf-8"))
    start = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "start_gateway")
    commands = [tuple(ast.literal_eval(arg) for arg in call.args) for call in ast.walk(start) if isinstance(call, ast.Call) and ast.unparse(call.func) == "bundle.run"]
    assert commands[:2] == [("up", "-d", "--wait", "--no-deps", "gateway"), ("exec", "-T", "nginx", "nginx", "-c", "/tmp/nginx.conf", "-s", "reload")]
    assert "'GET', '/health/ready'" in ast.unparse(start)
    assert "eventually(through_proxy" in ast.unparse(start)


def test_candidate_browser_rehearsal_uses_the_built_product_ui_and_real_file_action():
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["bundle-instances"]["steps"]
    build = next(step for step in steps if "frontend-hm/Dockerfile" in step.get("run", ""))
    assert build["if"] == "github.event_name == 'workflow_dispatch' && (inputs.verify_file_browser || inputs.verify_agent_jobs || inputs.connections != 'skip') && inputs.backend_image == ''"
    # A connection rehearsal checks signed candidates only when they are given.
    verification = next(step for step in steps if step.get("name") == "Verify connection candidate images")
    assert verification["if"] == "github.event_name == 'workflow_dispatch' && inputs.connections != 'skip' && inputs.backend_image != ''"
    assert 'echo "HARTMESH_BROWSER_FRONTEND=$frontend_ref" >> "$GITHUB_ENV"' in build["run"]
    assert "uv sync --frozen --group dev --extra browser" in build["run"]
    source = (ROOT / "backend/tests/_compose_attachment_browser.py").read_text(encoding="utf-8")
    assert ".expect_file_chooser()" in source and ".set_files(" in source
    assert ".route(" not in source and ".fulfill(" not in source
    # The browser mode, source-built or signed, sends the attachment from the product UI under a killed Gateway.
    attachment = next(step for step in steps if step.get("name") == "Observe a lost conversation attachment in the product UI")
    assert attachment["if"] == "github.event_name == 'workflow_dispatch' && inputs.verify_file_browser"
    assert STORAGE_TESTS[0] in attachment["run"] and STORAGE_TESTS[15] in attachment["run"] and "-p no:randomly" in attachment["run"]
    assert "attachment-browser.json" in attachment["run"] and "interrupted-conversation-upload.json" in attachment["run"]


def test_operator_helper_uses_the_image_environment_and_actual_socket_group():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    bundle = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Bundle")
    helper = next(node for node in bundle.body if isinstance(node, ast.FunctionDef) and node.name == "ai")
    constants = {node.value for node in ast.walk(helper) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    bootstrap = next(value for value in constants if "setpriv" in value)
    assert "cd /app/backend" in bootstrap
    assert '--reuid=1000 --regid=1000 --groups="$(stat -c %g /var/run/docker.sock)"' in bootstrap
    assert "--inh-caps=-all --no-new-privs" in bootstrap
    assert "HOME=/tmp/gateway-home DOCKER_CONFIG=/tmp/gateway-home/.docker PYTHONPATH=." in bootstrap
    assert '/app/backend/.venv/bin/python -m app.gateway.agent_instances "$@"' in bootstrap
    assert subprocess.run(["sh", "-n"], input=bootstrap, text=True, capture_output=True).returncode == 0


def test_work_qualification_uses_one_shared_assistant_and_exact_recovery_evidence():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    fixture = ast.unparse(functions["employee"])
    assert "scope='module'" in fixture and "work_policy" in fixture and "'sharing': 'private'" in fixture
    killed = ast.unparse(functions[STORAGE_TESTS[15]])
    assert "'kill', '-s', 'KILL', 'gateway'" in killed
    assert "'run-orphaned'" in killed and "'attempt_contained'" in killed
    assert "attachment_id" in killed and "'host'" in killed
    assert "startup" in killed and "container_absent" in killed
    runtime = ast.unparse(functions[STORAGE_TESTS[11]])
    assert "ProbeObserver" in runtime and "DefaultRuntime" in runtime
    assert any(isinstance(node, ast.With) for node in ast.walk(functions[STORAGE_TESTS[11]]))


def test_native_storage_gate_requires_resident_and_trim_cases():
    document = yaml.safe_load((ROOT / ".github/workflows/docker-acceptance.yml").read_text(encoding="utf-8"))
    source = next(step["run"] for step in document["jobs"]["managed-storage"]["steps"] if "native.xml" in step.get("run", ""))
    for name in (
        "test_agent_two_chats_use_one_qualified_home_with_real_aio_protocol",
        "test_host_containment_removes_the_real_container_and_the_next_run_attaches_afresh",
        "test_compose_aio_recovers_stored_chat_without_replaying_interrupted_command[open]",
        "test_compose_aio_recovers_stored_chat_without_replaying_interrupted_command[managed-allowlist]",
        "test_scheduled_trim_preserves_reserved_images_and_unprotected_control_loses_allocation",
        "test_prepare_restores_a_trimmed_image_and_keeps_its_files",
        "test_a_real_partial_set_goes_and_the_owner_can_start_again",
        "test_a_real_leftover_is_removed_by_the_census[networks]",
        "test_a_real_leftover_is_removed_by_the_census[relay-and-networks]",
    ):
        assert repr(name) in source
    assert "tests/test_compose_sandbox_recovery_docker.py" in source
    assert "len(names) == len(set(names))" in source
    assert 'tree.findall(".//skipped")' in source


def test_workspace_loss_journey_waits_for_public_execution_qualification():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    helper = functions["await_execution_ready"]
    assert ast.literal_eval(helper.args.kw_defaults[0]) == 90
    requests = [node for node in ast.walk(helper) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "request"]
    assert len(requests) == 1
    assert [ast.literal_eval(arg) for arg in requests[0].args] == ["GET", "/api/features"]
    request_timeout = next(keyword.value for keyword in requests[0].keywords if keyword.arg == "timeout")
    assert ast.unparse(request_timeout) == "min(10, remaining)"
    assert not any(isinstance(node, ast.Try) for node in ast.walk(helper))
    source = ast.unparse(helper)
    assert "deadline = time.monotonic() + timeout" in source
    assert "remaining > 0" in source and "time.monotonic() < deadline" in source
    assert "['agent_instances']" in source
    assert "['enabled'] is True" in source and "['execution'] == 'ready'" in source and "['reason'] is None" in source
    # The barrier belongs after the workspace-kill loop and its runtime proof,
    # not before the fault or around effectful activation retries.
    journey = functions[STORAGE_TESTS[11]]
    last = journey.body[-1]
    assert isinstance(last, ast.Expr) and isinstance(last.value, ast.Call)
    assert isinstance(last.value.func, ast.Name) and last.value.func.id == "await_execution_ready"
    assert "activate(" not in source
    killed = functions[STORAGE_TESTS[-1]]
    first = killed.body[0]
    assert isinstance(first, ast.Expr) and isinstance(first.value, ast.Call)
    assert isinstance(first.value.func, ast.Name) and first.value.func.id == "await_execution_ready"


def test_scripted_model_host_port_stays_outside_the_container_port_allocator_range():
    from deerflow.utils.network import PortAllocator

    document = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    steps = {step.get("name"): step.get("run", "") for step in document["jobs"]["bundle-instances"]["steps"]}
    start = steps["5 Start the scripted model"]
    tokens = shlex.split(next(line for line in start.splitlines() if line.strip().startswith("nohup python3 -c ")))
    assert tokens[:3] == ["nohup", "python3", "-c"], "Use the existing Handler at a separate runner-host port"
    tree = ast.parse(tokens[3])
    server = next(node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "ThreadingHTTPServer")
    host, port = ast.literal_eval(server.args[0])
    assert host == "0.0.0.0"
    handler = server.args[1]
    assert isinstance(handler, ast.Subscript) and ast.literal_eval(handler.slice) == "Handler"
    assert isinstance(handler.value, ast.Call) and isinstance(handler.value.func, ast.Name) and handler.value.func.id == "run_path"
    assert ast.literal_eval(handler.value.args[0]) == "docker/acceptance/provider.py"
    profile = yaml.safe_load((ROOT / "deploy/compose/config.yaml").read_text(encoding="utf-8"))
    first = profile["sandbox"]["port"]
    count = inspect.signature(PortAllocator.allocate).parameters["max_range"].default
    assert port not in range(first, first + count), "Gateway-container socket checks cannot observe runner-host listeners"
    assert start.count(f"http://127.0.0.1:{port}/health") == 2
    assert f"base_url: http://host.docker.internal:{port}/v1" in steps["9 Write the data directory, the model file and the .env contract"]


def test_failure_evidence_captures_physical_image_facts_and_role_bindings():
    document = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    step = next(step for step in document["jobs"]["bundle-instances"]["steps"] if step.get("name") == "Collect logs")
    assert step["if"] == "always()"
    source = step["run"]
    assert "sudo python3 - <<'PY' > \"$EVIDENCE/storage-facts.json\"" in source
    diagnostic = source.split("sudo python3 - <<'PY'", 1)[1].split("\n", 1)[1].split("\nPY\n", 1)[0]
    tree = ast.parse(diagnostic)
    compile(tree, "<CI storage facts>", "exec")
    constants = {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert {"st_mode", "st_dev", "st_nlink", "st_size", "st_blocks", "st_uid", "st_gid", "data", "control"} <= constants
    assert "256" in diagnostic and "islice" in diagnostic and "follow_symlinks=False" in diagnostic
    assert "storage_space_backings" in source and "hm_storage_feature_links" in source
    assert "timeout 30 $C exec -T postgres psql" in source


def test_full_files_proof_reads_the_central_refusal_envelope():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    full = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == STORAGE_TESTS[9])
    assignments = {target.id: node.value for node in ast.walk(full) if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name)}
    reason_reads = set()
    for node in ast.walk(full):
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and isinstance(node.slice, ast.Constant) and node.slice.value == "reason":
            reason_reads.add(node.value.id)
    for name in ("refusal", "denied", "denied_create"):
        value = assignments[name]
        assert isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "json", "The central refusal body is the root JSON object"
        assert name in reason_reads


def test_full_files_application_refusal_has_a_reason_and_fallback_sentence():
    import asyncio
    import json

    from starlette.requests import Request

    from app.gateway.refusals import refusal_handler
    from deerflow.spaces.chat_paths import ChatFilesFull

    response = asyncio.run(refusal_handler(Request({"type": "http", "headers": []}), ChatFilesFull()))
    body = json.loads(response.body)
    assert response.status_code == 507 and body["reason"] == "files-full"
    assert isinstance(body["detail"], str) and body["detail"]


def test_released_account_proof_uses_authenticated_allowlist_chats_and_actual_paired_identities():
    tree = ast.parse((ROOT / "backend/tests/test_compose_instance_acceptance.py").read_text(encoding="utf-8"))
    release = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == STORAGE_TESTS[6])
    calls = [node for node in ast.walk(release) if isinstance(node, ast.Call)]
    attributes = {node.func.attr for node in calls if isinstance(node.func, ast.Attribute)}
    assert {"thread", "upload", "run", "sandbox", "invoke"} <= attributes
    constants = {node.value for node in ast.walk(release) if isinstance(node, ast.Constant) and isinstance(node.value, str)}
    assert {"/api/v1/auth/links/choose", "allowlist", "NetworkSettings", "Networks", "Containers", "network-proxy", "resource_members"} <= constants
    source = ast.unparse(release)
    assert source.index("person.run(") < source.index("compose.accounts('disable'")
    assert "paired_absent" in source and "paired_resources" in source
    assert any(isinstance(node, ast.Try) and node.finalbody for node in ast.walk(release))


def test_browser_notice_receipt_requires_the_final_checkpoint_and_its_exact_run_event():
    from _compose_connection_evidence import confirmed_browser_notice

    text = "Notice from notices-a."
    answer = {"type": "ai", "id": "final", "content": text}
    event = {"thread_id": "thread", "run_id": "run", "category": "message", "event_type": "llm.ai.response", "content": answer}

    def confirm(messages, row):
        return confirmed_browser_notice("thread", "run", text, messages, [row])

    assert confirm([answer], event) == "final"
    assert confirm([{**answer, "content": [{"type": "text", "text": text}]}], event) == "final"
    assert confirm([{**answer, "type": "tool"}], event) is None
    assert confirm([answer, {**answer, "id": "later", "content": "Still working."}], event) is None
    assert confirm([answer], {**event, "run_id": "other"}) is None
    assert confirm([answer], {**event, "thread_id": "other"}) is None
    assert confirm([answer], {**event, "content": {**answer, "id": "different"}}) is None


def test_initial_browser_read_evidence_survives_timeout_and_keeps_only_expected_reads(monkeypatch):
    from unittest.mock import Mock

    import _compose_connection_evidence as receipt
    import pytest

    now = 5
    monkeypatch.setattr(receipt, "monotonic", lambda: now)
    page = Mock()
    handlers = {}
    page.on.side_effect = handlers.__setitem__
    evidence = {}
    url = "http://localhost:2026/api/langgraph/threads/existing"

    def start(method, address):
        request = Mock(method=method, url=address)
        handlers["request"](request)
        return request

    with pytest.raises(TimeoutError), receipt.observe_initial_thread_reads(page, url, evidence):
        start("GET", url.replace("localhost", "other.test"))
        start("GET", url + "/elsewhere")
        start("GET", url + "/history")
        now = 6
        first = start("GET", url)
        first.failure = "net::ERR_ABORTED"
        now = 8
        handlers["requestfailed"](first)
        now = 9
        second = start("GET", url)
        handlers["response"](Mock(request=second, status=503))
        now = 12
        handlers["requestfinished"](second)
        pending = start("GET", url + "?value=fixture")
        handlers["response"](Mock(request=pending, status=200))
        now = 15
        raise TimeoutError

    assert evidence == {
        "initial_reads": {
            "observation_ms": 10000,
            "metadata": {
                "state": "pending",
                "attempts": [
                    {"started_ms": 1000, "elapsed_ms": 2000, "state": "failed", "failure_kind": "aborted"},
                    {"started_ms": 4000, "elapsed_ms": 3000, "state": "completed", "http_status": 503},
                    {"started_ms": 7000, "elapsed_ms": 3000, "state": "pending", "http_status": 200},
                ],
            },
            "history": {"state": "not-issued", "attempts": []},
            "page": {"state": "not-issued", "attempts": []},
        }
    }
    for event, handler in handlers.items():
        page.remove_listener.assert_any_call(event, handler)

    with receipt.observe_initial_thread_reads(page, url, evidence):
        history = start("POST", url + "/history")
        history.response.return_value.json.return_value = []
        handlers["response"](Mock(request=history, status=200))
        handlers["requestfinished"](history)
    assert evidence["initial_reads"]["history"] == {"state": "completed", "attempts": [{"state": "completed", "http_status": 200, "valid_body": True, "started_ms": 0, "elapsed_ms": 0}]}

    with receipt.observe_initial_thread_reads(page, url, evidence):
        for failure in (
            "net::ERR_FAILED",
            "net::ERR_EMPTY_RESPONSE",
            "net::ERR_CONNECTION_RESET",
            "net::ERR_CACHE_MISS",
            "net::ERR_NETWORK_CHANGED",
            "net::ERR_INTERNET_DISCONNECTED",
            "net::ERR_BLOCKED_BY_CSP",
            "net::ERR_ABORTED at https://private.invalid/?secret=value",
            None,
        ):
            attempt = start("POST", url + "/history")
            attempt.failure = failure
            handlers["response"](Mock(request=attempt, status=200))
            handlers["requestfailed"](attempt)
    assert evidence["initial_reads"]["history"]["attempts"] == [
        {"started_ms": 0, "elapsed_ms": 0, "state": "failed", "http_status": 200, "failure_kind": kind}
        for kind in ("failed", "empty-response", "connection-reset", "cache-miss", "network-changed", "disconnected", "blocked-by-policy", "other", "other")
    ]


@pytest.mark.parametrize(
    "history",
    [
        [],
        [{"state": "pending"}],
        [{"state": "completed", "http_status": 403}],
        [{"state": "failed", "http_status": 200, "failure_kind": "aborted"}],
        [{"state": "failed", "failure_kind": "other"}],
        [{"state": "failed", "failure_kind": "blocked-by-client"}],
        [{"state": "completed", "http_status": 503}, {"state": "failed", "failure_kind": "connection-reset"}],
    ],
)
def test_browser_conversation_reload_requires_exclusively_pre_response_transport_failures(history):
    from _compose_connection_evidence import opening_read_state

    failures = [{"state": "failed", "failure_kind": "failed"}, {"state": "failed", "failure_kind": "connection-reset"}]
    assert opening_read_state({"metadata": failures, "history": failures}, editable=False) == "interrupted"
    assert opening_read_state({"metadata": failures, "history": history}, editable=False) != "interrupted"
    assert opening_read_state({"metadata": history, "history": failures}, editable=False) != "interrupted"


def test_confirmed_history_allows_reloading_a_conversation_with_only_its_metadata_interrupted():
    from _compose_connection_evidence import opening_read_state

    failures = [{"state": "failed", "failure_kind": "failed"}] * 2
    successful = [{"state": "completed", "http_status": 200, "valid_body": True}]
    assert opening_read_state({"metadata": failures, "history": successful}, editable=False) == "interrupted"
    assert opening_read_state({"metadata": successful, "history": failures}, editable=False) == "refused"


def test_a_lost_message_page_read_is_what_the_reload_button_answers():
    from _compose_connection_evidence import opening_read_state

    lost = [{"state": "failed", "failure_kind": "network-changed"}]
    successful = [{"state": "completed", "http_status": 200, "valid_body": True}]

    def state(metadata, history, page, *, editable=False):
        return opening_read_state({"metadata": metadata, "history": history, "page": page}, editable=editable)

    assert state(successful, successful, lost) == "interrupted"
    assert state(lost, successful, lost) == "interrupted"
    # The button stands before the other reads end; they are waited for.
    assert state([{"state": "pending"}], successful, lost) == "pending"
    assert state(successful, [{"state": "pending"}], lost) == "pending"
    assert state(successful, lost, successful) == "refused"
    assert state(successful, successful, successful) == "refused"
    assert state(successful, successful, [{"state": "completed", "http_status": 503}]) == "refused"
    assert state(successful, successful, [{"state": "failed", "failure_kind": "blocked-by-client"}]) == "refused"
    # A page that was not asked for says nothing either way.
    assert state(successful, successful, [], editable=True) == "confirmed"
    assert state(successful, successful, lost, editable=True) == "pending"


def test_the_message_page_read_is_observed_beside_the_thread_reads():
    from unittest.mock import Mock

    import _compose_connection_evidence as receipt

    page = Mock()
    handlers = {}
    page.on.side_effect = handlers.__setitem__
    evidence = {}
    with receipt.observe_initial_thread_reads(page, "http://localhost:2026/api/langgraph/threads/existing", evidence):
        request = Mock(method="GET", url="http://localhost:2026/api/threads/existing/messages/page?limit=50")
        handlers["request"](request)
        request.response.return_value.json.return_value = {"data": [], "has_more": False}
        handlers["response"](Mock(request=request, status=200))
        handlers["requestfinished"](request)
    assert [(row["state"], row["valid_body"]) for row in evidence["initial_reads"]["page"]["attempts"]] == [("completed", True)]


def test_registry_assignment_receipt_accepts_only_the_issued_company_connection():
    from _compose_connection_evidence import registry_assignment_call

    expected = {"instance_id": "employee", "connection_id": "issued", "name": "notices"}
    call = {"call_id": "read", "instance_id": "employee", "connection_id": "issued", "connection_name": "notices", "origin": "assignment", "scope": "company", "outcome": "refused", "reason": "not-given"}
    assert registry_assignment_call(call, **expected)
    assert registry_assignment_call({**call, "outcome": "made", "reason": None}, **expected)
    assert not registry_assignment_call({**call, "package": "reports"}, **expected)
    for key in call:
        assert not registry_assignment_call({k: v for k, v in call.items() if k != key}, **expected)
    for extra in (
        {"scope": "personal"},
        {"scope": None},
        {"instance_id": "another"},
        {"connection_id": "replaced"},
        {"connection_name": "other"},
        {"origin": "message"},
        {"owner_user_id": "someone"},
        {"service_id": "sample-mail"},
        {"payload": "result"},
    ):
        assert not registry_assignment_call({**call, **extra}, **expected)


def test_mounted_qualification_keeps_distinct_shared_and_device_receipts():
    workflow = yaml.safe_load((ROOT / ".github/workflows/compose-instances.yml").read_text(encoding="utf-8"))
    steps = next(iter(workflow["jobs"].values()))["steps"]
    measure = next(step for step in steps if step.get("name") == "Qualify interrupted Shared operations")
    assert "tests/test_compose_shared_settlement.py" in measure["run"] and "shared-settlement.json" in measure["run"]
    assert "mounted-devices-before.json" in measure["run"] and "mounted-devices-after-gateway.json" in measure["run"]
    assert all(field in measure["run"] for field in ("restart_to_terminal_seconds", "reader_release_to_terminal_seconds", "subsequent_remove_seconds", "subsequent_publish_seconds"))
    assert 'publication_order == "fact-before-name"' in measure["run"] and "settlement_retained_publication_facts" in measure["run"]
    stop = next(step for step in steps if step.get("name") == "14 Check that the stack stops cleanly")["run"]
    assert stop.index("storage-init quiesce") < stop.index("storage-init mount-all") < stop.index("mounted-devices-after-remount.json")
    assert stop.rindex("storage-init quiesce") > stop.index("mounted-devices-after-remount.json")


def test_mounted_device_evidence_preserves_volume_identity_when_kernel_numbers_change():
    from runpy import run_path

    import pytest

    compare = run_path(str(ROOT / "docker/acceptance/mounted_devices.py"))["compare"]
    previous = {"slot": {"kind": "company", "filesystem_uuid": "one", "data_inode": 10, "control_inode": 20, "device": 50}}
    same = {"slot": dict(previous["slot"])}
    changed = {"slot": dict(previous["slot"], device=51)}
    assert compare(previous, same, remounted=False) == []
    assert compare(previous, same, remounted=True) == []
    assert compare(previous, changed, remounted=True) == ["slot"]
    with pytest.raises(AssertionError, match="restart"):
        compare(previous, changed, remounted=False)
    for field in ("filesystem_uuid", "data_inode", "control_inode"):
        with pytest.raises(AssertionError):
            compare(previous, {"slot": dict(changed["slot"], **{field: "another"})}, remounted=True)

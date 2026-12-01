"""Check the upgrade rehearsal without Docker: its workflow, its phase order and its rules.

The rehearsal itself (``test_compose_upgrade_rehearsal.py``) runs only in the
dispatched workflow. Everything it decides that can be decided without a stack
is decided here, in the ordinary suite.
"""

import ast
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from _compose_upgrade_rehearsal import (
    HOLDER_LABEL_FILTER,
    HOLDER_NAME_FILTERS,
    PHASE_TESTS,
    RUNTIME_INSTANCE_FIELDS,
    SPACE_COUNT,
    WAY_BACK_CHOICES,
    DataDisk,
    Evidence,
    NotApplicable,
    agent_identities,
    bundle_images,
    document_problems,
    fstab_block,
    junit_problems,
    main,
    message_digest,
    message_problems,
    mounts_below,
    observation_gaps,
    observation_problems,
    quiesce_problems,
    receipt_problems,
    receipts,
    run_upgrade_checks,
    stored_agents,
)

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/upgrade-rehearsal.yml"
STANDING = ROOT / ".github/workflows/compose-instances.yml"
LIVE_MODULE = ROOT / "backend/tests/test_compose_upgrade_rehearsal.py"
RELEASE = "v2.2.0+hartmesh.87"
BACKEND = "ghcr.io/altakleos/hartmesh-backend@sha256:" + "a" * 64
FRONTEND = "ghcr.io/altakleos/hartmesh-frontend@sha256:" + "b" * 64


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def steps(path=WORKFLOW, job="rehearsal"):
    return load(path)["jobs"][job]["steps"]


def script(name, path=WORKFLOW, job="rehearsal"):
    (found,) = [step for step in steps(path, job) if step.get("name") == name]
    return found["run"]


def heredoc(text, tag):
    found = re.search(rf"<<'{tag}'\n(.*?)\n{tag}\n", text, re.S)
    assert found, f"no {tag} heredoc"
    return found.group(1)


def run_input_check(**overrides):
    environment = {
        "PATH": os.environ["PATH"],
        "REHEARSAL_FROM_RELEASE": RELEASE,
        "REHEARSAL_BACKEND_IMAGE": BACKEND,
        "REHEARSAL_FRONTEND_IMAGE": FRONTEND,
        "REHEARSAL_WAY_BACK": "snapshot",
        "REHEARSAL_CANDIDATE_COMMIT": "",
        **overrides,
    }
    return subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script("Check the inputs")], env=environment, capture_output=True, text=True)


# The workflow ------------------------------------------------------------------------------------------------------


def test_workflow_runs_on_dispatch_only_and_asks_for_its_inputs():
    document = load(WORKFLOW)
    triggers = document[True]  # YAML reads the key `on` as true
    assert list(triggers) == ["workflow_dispatch"]
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert list(inputs) == ["from_release", "backend_image", "frontend_image", "way_back", "candidate_commit"]
    assert [name for name, entry in inputs.items() if entry["required"] is not True] == ["candidate_commit"] and inputs["candidate_commit"]["default"] == ""
    assert inputs["way_back"]["type"] == "choice" and tuple(inputs["way_back"]["options"]) == WAY_BACK_CHOICES
    assert inputs["way_back"]["default"] in WAY_BACK_CHOICES
    assert all(inputs[name]["type"] == "string" for name in ("from_release", "backend_image", "frontend_image"))


def test_workflow_holds_the_permissions_of_the_standing_bundle_job_and_no_more():
    assert load(WORKFLOW)["permissions"] == load(STANDING)["permissions"] == {"contents": "read", "packages": "read", "attestations": "read"}
    assert "permissions" not in load(WORKFLOW)["jobs"]["rehearsal"]


def test_inputs_reach_scripts_only_through_the_job_environment():
    text = WORKFLOW.read_text(encoding="utf-8")
    for line in text.splitlines():
        if "inputs." in line and not line.lstrip().startswith(("#", "description:")):
            assert re.fullmatch(r"\s+REHEARSAL_[A-Z_]+: \$\{\{ inputs\.[a-z_]+ \}\}", line), line
    for step in steps():
        assert "${{" not in step.get("run", ""), step.get("name")
    assert "github.event.inputs" not in text


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"REHEARSAL_WAY_BACK": "bundle"},
        {"REHEARSAL_FROM_RELEASE": "v10.20.30+hartmesh.1"},
        {"REHEARSAL_CANDIDATE_COMMIT": "c" * 40},
    ],
)
def test_input_check_accepts_a_release_tag_two_digests_and_either_way_back(overrides):
    assert run_input_check(**overrides).returncode == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"REHEARSAL_FROM_RELEASE": "v2.2.0+hartmesh.87; touch /tmp/never"},
        {"REHEARSAL_FROM_RELEASE": RELEASE + "\nextra"},
        {"REHEARSAL_FROM_RELEASE": "main"},
        {"REHEARSAL_FROM_RELEASE": "2.2.0+hartmesh.87"},
        {"REHEARSAL_FROM_RELEASE": "v2.2.0-hartmesh.87"},
        {"REHEARSAL_FROM_RELEASE": ""},
        {"REHEARSAL_BACKEND_IMAGE": BACKEND.upper()},
        {"REHEARSAL_BACKEND_IMAGE": BACKEND[:-1]},
        {"REHEARSAL_BACKEND_IMAGE": BACKEND + "\n"},
        {"REHEARSAL_BACKEND_IMAGE": FRONTEND},
        {"REHEARSAL_BACKEND_IMAGE": "ghcr.io/other/hartmesh-backend@sha256:" + "a" * 64},
        {"REHEARSAL_BACKEND_IMAGE": "ghcr.io/altakleos/hartmesh-backend:latest"},
        {"REHEARSAL_FRONTEND_IMAGE": BACKEND},
        {"REHEARSAL_FRONTEND_IMAGE": FRONTEND + " $(id)"},
        {"REHEARSAL_WAY_BACK": "both"},
        {"REHEARSAL_WAY_BACK": "bundle; id"},
        {"REHEARSAL_WAY_BACK": ""},
        {"REHEARSAL_CANDIDATE_COMMIT": "main"},
        {"REHEARSAL_CANDIDATE_COMMIT": "c" * 39},
        {"REHEARSAL_CANDIDATE_COMMIT": "c" * 40 + "\n"},
        {"REHEARSAL_CANDIDATE_COMMIT": "--upload-pack=id"},
    ],
)
def test_input_check_refuses_anything_that_is_not_one_of_the_expected_shapes(overrides):
    result = run_input_check(**overrides)
    assert result.returncode != 0, overrides
    assert not Path("/tmp/never").exists()


def test_input_check_runs_before_anything_else_in_the_job():
    first = steps()[0]
    assert first["name"] == "Check the inputs"
    assert "uses" not in first


def test_every_script_block_is_valid_bash():
    for step in steps():
        if "run" in step:
            result = subprocess.run(["bash", "-n"], input=step["run"], capture_output=True, text=True)
            assert result.returncode == 0, (step["name"], result.stderr)


def test_job_orders_disk_bundles_images_and_rehearsal_so_each_has_what_it_needs():
    names = [step.get("name") or step.get("uses") for step in steps()]

    def at(prefix):
        (index,) = [position for position, name in enumerate(names) if name.startswith(prefix)]
        return index

    assert at("Check the inputs") < at("actions/checkout")
    assert at("actions/checkout") < at("Create the data disk") < at("Register the runtime alias")
    assert at("Register the runtime alias") < at("Prefetch every pinned image")
    assert at("Install crane") < at("Install the older release's bundle") < at("Install the candidate bundle") < at("Prefetch every pinned image")
    assert at("Prefetch every pinned image") < at("Write the data directory") < at("Rehearse the upgrade") < at("Check the evidence")
    assert at("Start the scripted model") < at("Rehearse the upgrade")
    assert at("Prepare the backend test environment") < at("Rehearse the upgrade")
    for name in ("Collect logs", "Upload evidence"):
        (kept,) = [step for step in steps() if step.get("name") == name]
        assert kept["if"] == "always()"


def test_every_setup_uv_step_pins_the_version_the_other_workflows_pin():
    pinned = {step["with"]["version"] for step in steps() if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")}
    standing = {step["with"]["version"] for step in steps(STANDING, "bundle-instances") if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")}
    assert pinned == standing and len(pinned) == 1


def test_data_directory_model_file_and_env_are_those_of_the_standing_bundle_job():
    ours = script("Write the data directory, the model file and the .env contract")
    theirs = script("9 Write the data directory, the model file and the .env contract", STANDING, "bundle-instances")
    assert heredoc(ours, "YAML") == heredoc(theirs, "YAML")
    assert "install -d -o 1000 -g 1000 -m 0750 /srv/hartmesh/postgres /srv/hartmesh/redis /srv/hartmesh/home /srv/hartmesh/uploads /srv/hartmesh/artifacts" in ours
    settings = dict(line.split("=", 1) for line in heredoc(ours, "ENV").splitlines())
    standing = dict(line.split("=", 1) for line in heredoc(theirs, "ENV").splitlines())
    # The rehearsal's one .env also feeds the older release, which reads the four older agent keys; the candidate ignores them.
    older = {key: settings[key] for key in settings if key.startswith("HARTMESH_AI_")}
    assert set(older) == {"HARTMESH_AI_ASSISTANTS_PER_USER", "HARTMESH_AI_ASSISTANT_STORAGE_GIB", "HARTMESH_AI_EMPLOYEES", "HARTMESH_AI_EMPLOYEE_STORAGE_GIB"}
    assert settings == {**standing, **older}
    # Both releases prepare the same pool from it, so the upgrade relabels slots and prepares none.
    users = int(settings["HARTMESH_USERS"])
    assert users * (1 + int(older["HARTMESH_AI_ASSISTANTS_PER_USER"])) + int(older["HARTMESH_AI_EMPLOYEES"]) + 1 == SPACE_COUNT
    assert users + int(settings["HARTMESH_SYNTHS"]) + 1 == SPACE_COUNT


def test_older_release_is_installed_unmodified_from_its_tag_and_its_images_are_verified():
    text = script("Install the older release's bundle and verify its published images")
    assert 'git fetch --no-tags origin "refs/tags/$REHEARSAL_FROM_RELEASE:refs/tags/$REHEARSAL_FROM_RELEASE"' in text
    assert 'git archive "$commit:deploy/compose"' in text
    assert "sed" not in text and "cp -R" not in text
    assert '--version "${REHEARSAL_FROM_RELEASE#v}"' in text and '--revision "$commit"' in text
    assert "for component in backend frontend" in text
    assert load(WORKFLOW)["jobs"]["rehearsal"]["steps"][[step.get("name") for step in steps()].index("Install the older release's bundle and verify its published images")]["env"] == {"GH_TOKEN": "${{ github.token }}"}


def test_candidate_bundle_takes_the_requested_pair_after_each_image_is_verified_against_its_commit():
    text = script("Install the candidate bundle with the requested images")
    assert text.index("verify-candidate") < text.index('git archive "$candidate:deploy/compose"') < text.index("sed -i -E")
    assert 'candidate="${REHEARSAL_CANDIDATE_COMMIT:-$GITHUB_SHA}"' in text
    assert '--revision "$candidate"' in text and '--version "$version"' in text
    assert 'test "$revision" = "$common"' in text
    assert 'test "$(grep -c -F "$image" "$REHEARSAL_CANDIDATE_DIR/compose.yaml")" = "$expected"' in text


def test_the_rehearsal_step_gets_the_standing_bundle_environment_and_pins_no_randomness():
    (step,) = [step for step in steps() if step.get("name") == "Rehearse the upgrade and the way back"]
    assert step["working-directory"] == "backend"
    environment = step["env"]
    assert environment["HARTMESH_BUNDLE_PROJECT_DIR"] == load(WORKFLOW)["jobs"]["rehearsal"]["env"]["REHEARSAL_OLDER_DIR"]
    assert environment["HARTMESH_VERIFY_UPGRADE_REHEARSAL"] == environment["HARTMESH_REQUIRE_BUNDLE_INSTANCES"] == "1"
    assert environment["HARTMESH_BUNDLE_ENV_FILE"] == "/srv/hartmesh/.env"
    assert "tests/test_compose_upgrade_rehearsal.py" in step["run"] and "-p no:randomly" in step["run"] and "--maxfail=1" in step["run"]
    assert '--junitxml="$EVIDENCE/upgrade-rehearsal.xml"' in step["run"]
    evidence = script("Check the evidence")
    assert "_compose_upgrade_rehearsal junit" in evidence and '_compose_upgrade_rehearsal document "$EVIDENCE/upgrade-rehearsal.json" "$REHEARSAL_WAY_BACK"' in evidence


def test_data_disk_is_an_ext4_volume_mounted_shared_at_the_data_directory():
    text = script("Create the data disk as its own ext4 volume, shared, at /srv/hartmesh")
    assert text.index("mkfs.ext4") < text.index("mount -o loop") < text.index("mount --make-shared")
    assert "truncate -s" in text and "fallocate" not in text
    assert "REHEARSAL_DISK_IMAGE=" in text and "REHEARSAL_DISK_COPY=" in text


# The phases --------------------------------------------------------------------------------------------------------


def module_tree():
    return ast.parse(LIVE_MODULE.read_text(encoding="utf-8"))


def test_phases_run_in_file_order_as_four_tests_with_the_names_the_workflow_checks():
    tree = module_tree()
    tests = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]
    assert [node.name for node in tests] == list(PHASE_TESTS)
    assert all([argument.arg for argument in node.args.args] == ["rehearsal"] for node in tests)
    assert [node.lineno for node in tests] == sorted(node.lineno for node in tests)


def test_the_way_back_is_one_phase_that_dispatches_on_the_choice():
    tree = module_tree()
    assigned = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name)}
    table = assigned["WAY_BACK"]
    assert [key.value for key in table.keys] == list(WAY_BACK_CHOICES)
    functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert {value.id for value in table.values} <= functions
    phase_four = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == PHASE_TESTS[3])
    assert "WAY_BACK[r.way_back]" in ast.unparse(phase_four)


def test_upgrade_checks_form_a_table_of_named_one_argument_functions():
    tree = module_tree()
    table = next(node.value for node in tree.body if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "UPGRADE_CHECKS" for target in node.targets))
    assert isinstance(table, ast.Dict) and table.keys
    names = [key.value for key in table.keys]
    assert len(names) == len(set(names)) and all(re.fullmatch(r"[a-z]+(-[a-z]+)*", name) for name in names)
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    for value in table.values:
        assert len(functions[value.id].args.args) == 1 and ast.get_docstring(functions[value.id])


def test_live_module_is_gated_before_it_imports_the_acceptance_module():
    tree = module_tree()
    gate = next(index for index, node in enumerate(tree.body) if isinstance(node, ast.If) and "HARTMESH_VERIFY_UPGRADE_REHEARSAL" in ast.unparse(node))
    acceptance = next(index for index, node in enumerate(tree.body) if isinstance(node, ast.ImportFrom) and node.module == "test_compose_instance_acceptance")
    assert gate < acceptance
    assert "GITHUB_ACTIONS" in ast.unparse(tree.body[gate]) and "allow_module_level=True" in ast.unparse(tree.body[gate])


def test_phase_one_reaches_the_older_gateway_only_through_routes_and_the_operator_command():
    tree = module_tree()
    phase = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == PHASE_TESTS[0])
    source = ast.unparse(phase)
    called = {node.func.attr for node in ast.walk(phase) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
    assert {"request", "ai"} <= called and not called & {"gateway", "accounts", "sandbox", "containers", "invoke"}
    assert "/mnt/spaces" not in source
    assert source.index("share(") < source.index("give_file(") < source.index("run_each(") < source.index("'ai-list-before.json'")
    # The agents are ready again after the grant before the second person opens a conversation.
    shared = source.index("share(")
    assert shared < source.index("await_execution_ready(r.admin, timeout=180)", shared) < source.index("'shared-assistant'")
    # The operator's lists are the last reads before the stack stops: close, read the files, close again, sync, list.
    first_close = source.index("close_workspaces(r, r.older)")
    observed = source.index("observe(r)")
    second_close = source.index("close_workspaces(r, r.older)", observed)
    assert first_close < observed < second_close < source.index("os.sync()") < source.index("r.older.ai('list')") < source.index("'ai-list-before.json'")


def test_the_data_saved_for_the_way_back_is_read_with_every_workspace_closed():
    source = ast.unparse(next(node for node in module_tree().body if isinstance(node, ast.FunctionDef) and node.name == PHASE_TESTS[2]))
    assert source.index("run_each(r)") < source.index("close_workspaces(r, r.candidate)") < source.index("os.sync()") < source.index("r.saved['phase_3'] = observe(r)")


def test_every_observation_is_refused_when_it_shows_nothing():
    source = ast.unparse(next(node for node in module_tree().body if isinstance(node, ast.FunctionDef) and node.name == "observe"))
    assert "observation_gaps(observed)" in source and "assert not gaps" in source
    assert "item['available']" in source, "the links must cover every available presented file, not only the thread's stored ones"


def test_old_files_are_checked_before_the_first_new_run_of_each_phase():
    tree = module_tree()
    for name, comparison in ((PHASE_TESTS[2], "observation_problems(r.saved['phase_1'], observe(r)"),):
        source = ast.unparse(next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name))
        assert source.index(comparison) < source.index("run_each(r)")
    for name in ("way_back_by_bundle", "way_back_by_snapshot"):
        source = ast.unparse(next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name))
        assert "run_each" not in source and "observation_problems" in source


def test_the_running_images_are_asserted_after_every_start():
    tree = module_tree()
    functions = {node.name: ast.unparse(node) for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert functions[PHASE_TESTS[0]].count("running_images(r.older)") == 1
    assert "running_images(r.candidate)" in functions[PHASE_TESTS[1]]
    for name in ("way_back_by_bundle", "way_back_by_snapshot"):
        assert "running_images(r.older) == r.images['older']" in functions[name]


def test_snapshot_way_back_compares_the_exact_saved_state_and_the_env_file():
    source = ast.unparse(next(node for node in module_tree().body if isinstance(node, ast.FunctionDef) and node.name == "way_back_by_snapshot"))
    assert "observation_problems(r.saved['phase_1'], observe(r), exact=True)" in source
    assert "stored_agents(listing) == stored_agents(r.saved['ai_list'])" in source
    assert "r.saved['env_sha256']" in source and source.index("r.disk.restore()") < source.index("bring_up(")


def test_bundle_way_back_names_the_refusal_of_a_gateway_that_does_not_know_the_head():
    source = ast.unparse(next(node for node in module_tree().body if isinstance(node, ast.FunctionDef) and node.name == "way_back_by_bundle"))
    assert "is not known to this build" in source and "way_back=bundle is not open for this upgrade" in source
    assert "database_head(r.older) == heads['after']" in source


def test_the_refusal_text_is_the_one_the_database_bootstrap_writes():
    bootstrap = (ROOT / "backend/packages/harness/deerflow/persistence/bootstrap.py").read_text(encoding="utf-8")
    assert "is not known to this build" in bootstrap
    assert "bootstrap: branch=versioned revision=%s -> upgrade head (%s)" in bootstrap


# What the rehearsal decides ----------------------------------------------------------------------------------------


def test_a_bundle_names_exactly_one_backend_and_one_frontend_image():
    listing = f"{BACKEND}\n{FRONTEND}\nredis@sha256:{'c' * 64}\n"
    assert bundle_images(listing) == {"backend": BACKEND, "frontend": FRONTEND}
    with pytest.raises(ValueError):
        bundle_images(f"{BACKEND}\n{BACKEND}\n{FRONTEND}\n")
    with pytest.raises(ValueError):
        bundle_images(f"{BACKEND}\n")


def listing(**overrides):
    instance = {
        "id": "a" * 32,
        "name": "Assistant",
        "custody": "personal",
        "kind": "assistant",
        "status": "active",
        "created_at": "2026-12-01T10:00:00Z",
        "owner_id": "owner",
        "owner_live": True,
        "supervisor": {"id": "owner", "email": "owner@example.com", "live": True},
        "space": {"space_id": "space", "slot_id": "slot", "max_bytes": 1, "used_bytes": 100, "verified": True, "reason": None, "release": None, "space_status": "active", "space_generation": 3},
        "workspace": {"attachment_id": "x", "container": "running"},
        "execution": "ready",
        "execution_reason": None,
        "runs_in_flight": 1,
        "attempts_unresolved": 0,
        "last_run_at": "2026-12-01T10:05:00Z",
        **overrides,
    }
    return {"command": "list", "returncode": 0, "instances": [instance]}


def test_ai_list_comparison_keeps_every_stored_fact_and_drops_only_what_is_observed():
    saved = listing()
    assert stored_agents(saved) == stored_agents(listing(workspace=None, runs_in_flight=0, execution="unavailable", execution_reason="storage-unavailable", space={**saved["instances"][0]["space"], "used_bytes": 7}))
    for changed in ({"name": "Other"}, {"last_run_at": "2026-12-01T11:00:00Z"}, {"status": "suspended"}, {"attempts_unresolved": 1}, {"owner_live": False}, {"supervisor": {"id": "x", "email": None, "live": True}}):
        assert stored_agents(saved) != stored_agents(listing(**changed)), changed
    assert stored_agents(saved) != stored_agents(listing(space={**saved["instances"][0]["space"], "slot_id": "other"}))
    assert set(RUNTIME_INSTANCE_FIELDS) == {"workspace", "runs_in_flight", "execution", "execution_reason"}
    assert "workspace" not in stored_agents(saved)[0] and "used_bytes" not in stored_agents(saved)[0]["space"]


def test_agent_identity_is_who_the_agent_is_who_owns_it_and_which_space_it_holds():
    first, second = agent_identities(listing()), agent_identities(listing(last_run_at=None, runs_in_flight=3, workspace=None))
    assert first == second and first[0]["supervisor"] == "owner" and first[0]["space_id"] == "space" and first[0]["slot_id"] == "slot"
    assert agent_identities(listing(owner_id="other")) != first
    assert agent_identities(listing(space=None))[0]["space_id"] is None


def receipt(run="r1", path="/mnt/user-data/outputs/acceptance.txt", size=63, modified=1.5, available=True):
    return {"run_id": run, "path": path, "size": size, "modified": modified, "available": available}


def test_receipts_must_survive_unchanged_and_a_restored_disk_holds_no_others():
    saved = receipts([receipt("r2"), receipt("r1")])
    assert [item["run_id"] for item in saved] == ["r1", "r2"]
    extra = [*saved, receipt("r3")]
    assert receipt_problems(saved, extra, exact=False) == []
    assert receipt_problems(saved, extra, exact=True) == ["run r3 lists /mnt/user-data/outputs/acceptance.txt, which the saved state never held"]
    assert "no longer lists" in receipt_problems(saved, [receipt("r1")], exact=False)[0]
    assert "changed" in receipt_problems(saved, [receipt("r1"), receipt("r2", modified=2.5)], exact=False)[0]
    assert "changed" in receipt_problems(saved, [receipt("r1"), receipt("r2", size=64)], exact=False)[0]
    assert "changed" in receipt_problems(saved, [receipt("r1"), receipt("r2", available=False)], exact=False)[0]


def test_a_saved_conversation_is_the_start_of_the_stored_one_or_all_of_it():
    saved = [message_digest({"type": "human", "content": "a"}), message_digest({"type": "ai", "content": "b"})]
    more = [*saved, message_digest({"type": "human", "content": "c"})]
    assert message_problems(saved, more, exact=False) == [] and message_problems(saved, saved, exact=True) == []
    assert message_problems(saved, more, exact=True) and message_problems(saved, saved[:1], exact=False)
    assert message_problems(saved, [saved[1], saved[0]], exact=False)
    assert message_digest({"type": "ai", "content": "b", "id": "ignored"}) == saved[1]
    assert message_digest({"type": "ai", "content": ["a", {"text": "b"}]}) != saved[1]


def observation(**changes):
    state = {
        "conversations": {
            "assistant": {"messages": ["m1", "m2"], "artifacts": ["/mnt/user-data/outputs/acceptance.txt"], "receipts": [receipt("r1")], "links": {"/mnt/user-data/outputs/acceptance.txt": "h1"}},
        },
        "homes": {"assistant": {"uploads/input.txt": "g1", "outputs/acceptance.txt": "h1"}},
    }
    for key, value in changes.items():
        state["conversations"]["assistant"][key] = value
    return state


def test_an_observation_that_shows_nothing_is_a_gap_and_never_equal_to_unchanged_data():
    assert observation_gaps(observation()) == []
    assert observation_gaps({"conversations": {}, "homes": {}})
    for emptied in ({"messages": []}, {"artifacts": []}, {"receipts": []}):
        assert observation_gaps(observation(**emptied)), emptied
    for unusable in (receipt(available=False), receipt(size=0), receipt(size=None), receipt(modified=0), receipt(modified=None)):
        assert observation_gaps(observation(receipts=[unusable])), unusable
    assert observation_gaps(observation(links={})), "a presented file without a link that serves it"
    unserved = observation(receipts=[receipt("r1"), receipt("r2", path="/mnt/user-data/outputs/other.txt")])
    assert any("other.txt" in gap for gap in observation_gaps(unserved))
    no_file = observation()
    no_file["homes"]["assistant"]["uploads/input.txt"] = ""
    assert observation_gaps(no_file) == ["assistant Home: uploads/input.txt is not stored"]
    empty = observation(messages=[], artifacts=[], receipts=[], links={})
    assert observation_problems(empty, empty, exact=True) == [], "the comparison alone cannot tell empty from unchanged"
    assert observation_gaps(empty)


def test_an_observation_must_hold_the_saved_data_and_may_hold_more_unless_exact():
    saved = observation()
    assert observation_problems(saved, observation(), exact=True) == []
    later = observation(messages=["m1", "m2", "m3"], receipts=[receipt("r1"), receipt("r2")])
    assert observation_problems(saved, later, exact=False) == []
    assert observation_problems(saved, later, exact=True)
    assert any("serves another file" in problem for problem in observation_problems(saved, observation(links={"/mnt/user-data/outputs/acceptance.txt": "other"}), exact=False))
    assert any("is gone" in problem for problem in observation_problems(saved, observation(artifacts=[]), exact=False))
    assert any("no longer lists" in problem for problem in observation_problems(saved, observation(receipts=[]), exact=False))
    assert any("no longer begins" in problem for problem in observation_problems(saved, observation(messages=["m2"]), exact=False))
    moved = observation()
    moved["homes"]["assistant"]["uploads/input.txt"] = "g2"
    assert any("holds another file" in problem for problem in observation_problems(saved, moved, exact=False))
    dropped = observation()
    del dropped["conversations"]["assistant"]
    dropped["conversations"]["other"] = {}
    assert observation_problems(saved, dropped, exact=False) == ["the conversations or agents differ from the saved observation"]


def test_quiesce_must_unmount_every_space_and_leave_nothing_busy():
    document = {"command": "quiesce", "returncode": 0, "unmounted": ["s"] * SPACE_COUNT, "busy": [], "holders": []}
    assert quiesce_problems(document) == []
    assert quiesce_problems({**document, "returncode": 2})
    assert quiesce_problems({**document, "unmounted": ["s"]})
    assert quiesce_problems({**document, "busy": ["s"]}) and quiesce_problems({**document, "holders": ["c"]})
    assert quiesce_problems({})


def test_mounts_below_the_pool_are_found_and_a_longer_name_is_not_one():
    listing_ = "/\n/srv/hartmesh\n/srv/hartmesh/spaces/a.volume\n/srv/hartmesh/spaces-old/b\n/srv/hartmesh/spaces\n"
    assert mounts_below(listing_, Path("/srv/hartmesh/spaces")) == ["/srv/hartmesh/spaces/a.volume"]


def test_holders_are_removed_by_two_commands_because_docker_ands_filters_of_different_keys():
    assert all(entry.startswith("name=") for entry in HOLDER_NAME_FILTERS) and HOLDER_LABEL_FILTER.startswith("label=")
    standing = script("14 Check that the stack stops cleanly", STANDING, "bundle-instances")
    for entry in (*HOLDER_NAME_FILTERS, HOLDER_LABEL_FILTER):
        assert f"--filter {entry}" in standing


def test_fstab_block_is_the_storage_init_section_only():
    text = "UUID=x / ext4 defaults 0 1\n# hartmesh-storage begin\n/srv/hartmesh/spaces/a.img /srv/hartmesh/spaces/a.volume ext4 loop 0 0\n# hartmesh-storage end\nUUID=y /boot ext4 defaults 0 2\n"
    assert fstab_block(text) == "# hartmesh-storage begin\n/srv/hartmesh/spaces/a.img /srv/hartmesh/spaces/a.volume ext4 loop 0 0\n# hartmesh-storage end"
    assert fstab_block("UUID=x / ext4 defaults 0 1\n") == ""


def test_upgrade_checks_run_by_name_and_a_failure_names_the_check():
    seen = []

    def passes(context):
        seen.append(("passes", context))

    def declines(context):
        raise NotApplicable

    def fails(context):
        assert context == "ctx", "the head did not move"

    assert run_upgrade_checks({"passes": passes, "declines": declines}, "ctx") == {"passes": "passed", "declines": "not-applicable"}
    assert seen == [("passes", "ctx")]
    with pytest.raises(AssertionError, match="upgrade check 'later' failed"):
        run_upgrade_checks({"first": passes, "later": lambda context: fails("another")}, "ctx")
    assert run_upgrade_checks({}, "ctx") == {}


# The data disk -----------------------------------------------------------------------------------------------------


class Host:
    """A host that records the commands the data disk gives it and answers like one."""

    def __init__(self, *, mounted=True, nested="", fail=None):
        self.commands, self.mounted, self.nested, self.fail = [], mounted, nested, fail

    def __call__(self, command, *, check=True, timeout=900):
        command = list(command)
        self.commands.append(command)
        if self.fail and command[: len(self.fail)] == self.fail:
            raise AssertionError("host command failed: " + " ".join(command))
        out = ""
        if command[:2] == ["findmnt", "-rn"] and "--mountpoint" in command:
            return subprocess.CompletedProcess(command, 0 if self.mounted else 1, "/srv/hartmesh\n" if self.mounted else "", "")
        if command[:3] == ["findmnt", "-rn", "-o"]:
            out = "/\n/srv/hartmesh\n" + self.nested
        if command[:2] == ["findmnt", "-no"]:
            out = "ext4 shared\n"
        if command[:2] == ["sudo", "mount"] and "--make-shared" not in command:
            self.mounted = True
        if command[:2] == ["sudo", "umount"]:
            self.mounted = False
        if command[0] == "stat":
            out = "42949672960\n"
        return subprocess.CompletedProcess(command, 0, out, "")

    def words(self):
        return [" ".join(command) for command in self.commands]


def disk(host, tmp_path):
    return DataDisk(tmp_path / "disk.img", tmp_path / "copy.img", Path("/srv/hartmesh"), run=host)


def test_snapshot_syncs_unmounts_checks_the_disk_copies_it_sparsely_and_mounts_it_shared(tmp_path):
    host = Host()
    disk(host, tmp_path).snapshot()
    words = host.words()
    order = [
        "sync",
        "sudo umount /srv/hartmesh",
        f"sudo e2fsck -fn {tmp_path}/disk.img",
        f"sudo cp --sparse=always -- {tmp_path}/disk.img {tmp_path}/copy.img",
        f"sudo mount -o loop,noatime {tmp_path}/disk.img /srv/hartmesh",
        "sudo mount --make-shared /srv/hartmesh",
    ]
    positions = [words.index(entry) for entry in order]
    assert positions == sorted(positions)
    assert host.mounted


def test_snapshot_refuses_to_take_the_disk_while_a_space_is_still_mounted(tmp_path):
    host = Host(nested="/srv/hartmesh/spaces/a.volume\n")
    with pytest.raises(AssertionError, match="quiesce the Spaces"):
        disk(host, tmp_path).snapshot()
    assert not any(word.startswith(("sudo umount", "sudo cp")) for word in host.words())


def test_snapshot_puts_the_disk_back_even_when_the_copy_fails(tmp_path):
    host = Host(fail=["sudo", "cp"])
    with pytest.raises(AssertionError, match="host command failed"):
        disk(host, tmp_path).snapshot()
    assert host.mounted
    assert host.words()[-3:] == [f"sudo mount -o loop,noatime {tmp_path}/disk.img /srv/hartmesh", "sudo mount --make-shared /srv/hartmesh", "findmnt -no FSTYPE,PROPAGATION --target /srv/hartmesh"]


def test_restore_copies_the_saved_image_back_over_the_unmounted_disk_and_checks_it_before_mounting(tmp_path):
    host = Host()
    disk(host, tmp_path).restore()
    words = host.words()
    order = [
        f"test -f {tmp_path}/copy.img",
        "sudo umount /srv/hartmesh",
        f"sudo cp --sparse=always -- {tmp_path}/copy.img {tmp_path}/disk.img",
        f"sudo e2fsck -fn {tmp_path}/disk.img",
        f"sudo mount -o loop,noatime {tmp_path}/disk.img /srv/hartmesh",
    ]
    positions = [words.index(entry) for entry in order]
    assert positions == sorted(positions)
    assert not [word for word in words if word.startswith("sudo cp") and word.endswith("copy.img")]


def test_restore_refuses_while_a_space_is_mounted_and_when_there_is_no_copy(tmp_path):
    host = Host(nested="/srv/hartmesh/spaces/a.volume\n")
    with pytest.raises(AssertionError, match="quiesce the Spaces"):
        disk(host, tmp_path).restore()
    assert not any(word.startswith("sudo cp") for word in host.words())
    missing = Host(fail=["test", "-f"])
    with pytest.raises(AssertionError):
        disk(missing, tmp_path).restore()
    assert not any(word.startswith("sudo cp") for word in missing.words())


# The evidence ------------------------------------------------------------------------------------------------------


def junit(*names, extra=""):
    cases = "".join(f'<testcase classname="t" name="{name}"/>' for name in names)
    return f'<testsuites><testsuite name="pytest" tests="{len(names)}">{cases}{extra}</testsuite></testsuites>'


def test_junit_must_hold_the_four_phases_in_order_and_nothing_skipped_or_failed():
    assert junit_problems(junit(*PHASE_TESTS)) == []
    assert junit_problems(junit(*reversed(PHASE_TESTS)))
    assert junit_problems(junit(*PHASE_TESTS[:3]))
    assert junit_problems(junit(*PHASE_TESTS, "test_extra"))
    assert junit_problems(junit(*PHASE_TESTS, extra="<skipped/>"))
    assert junit_problems(junit(*PHASE_TESTS, extra="<failure/>")) and junit_problems(junit(*PHASE_TESTS, extra="<error/>"))


def finished(**changes):
    return {"schema": 1, "complete": True, "way_back": "snapshot", "phases": {str(number): {"passed": True} for number in range(1, 5)}, "checks": {"a": "passed", "b": "not-applicable"}, **changes}


def test_evidence_document_must_be_complete_for_the_dispatched_way_back():
    assert document_problems(finished(), way_back="snapshot") == []
    assert document_problems(finished(), way_back="bundle")
    assert document_problems(finished(complete=False), way_back="snapshot")
    assert document_problems(finished(phases={"1": {"passed": True}}), way_back="snapshot")
    assert document_problems(finished(phases={**finished()["phases"], "4": {"passed": False}}), way_back="snapshot")
    assert document_problems(finished(checks={"a": "failed"}), way_back="snapshot")


def test_the_final_check_exits_nonzero_for_a_problem_and_zero_for_a_clean_run(tmp_path, capsys):
    good, bad, document = tmp_path / "good.xml", tmp_path / "bad.xml", tmp_path / "evidence.json"
    good.write_text(junit(*PHASE_TESTS), encoding="utf-8")
    bad.write_text(junit(*PHASE_TESTS[:2]), encoding="utf-8")
    document.write_text(json.dumps(finished()), encoding="utf-8")
    assert main(["junit", str(good)]) == 0 and main(["junit", str(bad)]) == 1
    assert main(["document", str(document), "snapshot"]) == 0 and main(["document", str(document), "bundle"]) == 1
    assert main(["document", str(document), "other"]) == 2 and main([]) == 2
    assert "expected" in capsys.readouterr().err


def test_evidence_is_replaced_whole_and_records_each_phase_once(tmp_path):
    evidence = Evidence(tmp_path / "upgrade-rehearsal.json", from_release=RELEASE, way_back="bundle")
    evidence.phase(1)["images"] = {"backend": BACKEND}
    assert evidence.phase(1) is evidence.phase(1) and evidence.phase(2) == {"passed": False}
    evidence.save()
    stored = json.loads((tmp_path / "upgrade-rehearsal.json").read_text(encoding="utf-8"))
    assert stored["from_release"] == RELEASE and stored["way_back"] == "bundle" and stored["complete"] is False and sorted(stored["phases"]) == ["1", "2"]
    assert not (tmp_path / "upgrade-rehearsal.json.tmp").exists()

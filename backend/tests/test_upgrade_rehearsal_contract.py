"""Check the upgrade rehearsal without Docker: its workflow, its phases, its data and its rules.

The rehearsal itself (``test_compose_upgrade_rehearsal.py``) runs only in the
dispatched workflow, about an hour per run. Everything it decides that can be
decided without a stack is decided here, in the ordinary suite, and every line,
field and route it expects is pinned to the code that produces it, or listed as
awaiting that code.
"""

import ast
import errno
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from _compose_upgrade_rehearsal import (
    ACCESS,
    AGENTS,
    ASSIGNMENTS,
    BASE_ENV,
    CHECKS,
    DEFAULT_MODEL,
    FIRST_PAGE_CHECKS,
    HOLDER_LABEL_FILTER,
    HOLDER_NAME_FILTERS,
    KEPT_MODEL,
    MODEL_CHECKS,
    OFF_MODEL,
    OPEN,
    PHASE_TESTS,
    RUNTIME_INSTANCE_FIELDS,
    SCENARIOS,
    SUPPORTED_PAIRS,
    SYNTH_START_CHECKS,
    TENANT_ROLES,
    TENANT_ROLES_PATH,
    TENANT_STARTERS,
    TENANT_STARTERS_PATH,
    WAIT_REASONS,
    WAY_BACK_CHOICES,
    Checks,
    DataDisk,
    Evidence,
    NotExercised,
    Pair,
    access_problems,
    agent_identities,
    applicable,
    assignments_given,
    bundle_images,
    document_problems,
    expected_listing,
    expected_status_counts,
    fill,
    fstab_block,
    junit_problems,
    listed_product,
    listing_problems,
    live,
    main,
    message_digest,
    message_observation,
    message_problems,
    migration_line,
    mounts_below,
    move_problems,
    moved,
    moved_line,
    observation_gaps,
    observation_problems,
    over_limit_line,
    owner_over_limit_line,
    ownerless_line,
    owners_over,
    pair_refusal,
    pending_lifecycle_sql,
    pending_space_operation_sql,
    planned_spaces,
    probe,
    protected_mark_sql,
    quiesce_problems,
    reading_problems,
    receipt_problems,
    receipts,
    refused_readings,
    relabel_line,
    release_product,
    removed_keys_warning,
    scenario_env,
    schedule_problems,
    starter_row,
    storage_init_keys,
    stored_agents,
    stored_assignment_problems,
    surplus_line,
    telegram_thread_sql,
    top_entries,
    tree,
    tree_problems,
    unpaired_refusals,
    waiting_for,
    waiting_line,
    with_more_models,
)

from app.gateway import first_page
from deerflow.config.job_catalog import load_jobs
from deerflow.config.starter_catalog import load_starters
from deerflow.config.ui_config import RoleConfig
from deerflow.mcp.service_catalog import ServiceCatalog

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/upgrade-rehearsal.yml"
STANDING = ROOT / ".github/workflows/compose-instances.yml"
LIVE_MODULE = ROOT / "backend/tests/test_compose_upgrade_rehearsal.py"
HELPER = ROOT / "backend/tests/_compose_upgrade_rehearsal.py"
RELEASE = "v2.2.0+hartmesh.87"
BACKEND = "ghcr.io/altakleos/hartmesh-backend@sha256:" + "a" * 64
FRONTEND = "ghcr.io/altakleos/hartmesh-frontend@sha256:" + "b" * 64
ID = "4f1c2d7e9a0b4c6d8e1f3a5b7c9d0e2f"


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
        "REHEARSAL_SCENARIO": "agents",
        **overrides,
    }
    return subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script("Check the inputs")], env=environment, capture_output=True, text=True)


def module_tree():
    return ast.parse(LIVE_MODULE.read_text(encoding="utf-8"))


def function(name):
    return next(node for node in module_tree().body if isinstance(node, ast.FunctionDef) and node.name == name)


def source_of(name):
    return ast.unparse(function(name))


def product_source(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


# The workflow ------------------------------------------------------------------------------------------------------


def test_workflow_runs_on_dispatch_only_and_asks_for_its_inputs():
    document = load(WORKFLOW)
    triggers = document[True]  # YAML reads the key `on` as true
    assert list(triggers) == ["workflow_dispatch"]
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert list(inputs) == ["from_release", "backend_image", "frontend_image", "way_back", "candidate_commit"]
    assert [name for name, entry in inputs.items() if entry["required"] is not True] == ["candidate_commit"] and inputs["candidate_commit"]["default"] == ""
    assert inputs["way_back"]["type"] == "choice" and tuple(inputs["way_back"]["options"]) == WAY_BACK_CHOICES
    assert inputs["way_back"]["default"] == "snapshot", "an upgrade that turns agents into synths can only go back by the disk copy"
    assert all(inputs[name]["type"] == "string" for name in ("from_release", "backend_image", "frontend_image"))


def test_every_scenario_runs_as_its_own_job_and_keeps_its_own_evidence():
    job = load(WORKFLOW)["jobs"]["rehearsal"]
    assert job["strategy"] == {"fail-fast": False, "matrix": {"scenario": list(SCENARIOS)}}
    assert job["env"]["REHEARSAL_SCENARIO"] == "${{ matrix.scenario }}"
    (upload,) = [step for step in steps() if step.get("name") == "Upload evidence"]
    assert "${{ matrix.scenario }}" in upload["with"]["name"]
    assert job["timeout-minutes"] >= 180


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
        {"REHEARSAL_SCENARIO": "no-agents"},
    ],
)
def test_input_check_accepts_a_release_tag_two_digests_either_way_back_and_each_scenario(overrides):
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
        {"REHEARSAL_SCENARIO": "agents; id"},
        {"REHEARSAL_SCENARIO": ""},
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
    for name in ("Check the evidence", "Collect logs", "Upload evidence"):
        (kept,) = [step for step in steps() if step.get("name") == name]
        assert kept["if"] == "always()"


def test_every_setup_uv_step_pins_the_version_the_other_workflows_pin():
    pinned = {step["with"]["version"] for step in steps() if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")}
    standing = {step["with"]["version"] for step in steps(STANDING, "bundle-instances") if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")}
    assert pinned == standing and len(pinned) == 1


def test_the_env_is_written_by_the_module_and_shares_the_standing_bundle_jobs_contract():
    ours = script("Write the data directory, the model file and the .env contract")
    theirs = script("9 Write the data directory, the model file and the .env contract", STANDING, "bundle-instances")
    assert heredoc(ours, "YAML") == heredoc(theirs, "YAML")
    assert "install -d -o 1000 -g 1000 -m 0750 /srv/hartmesh/postgres /srv/hartmesh/redis /srv/hartmesh/home /srv/hartmesh/uploads /srv/hartmesh/artifacts" in ours
    assert 'python3 -I backend/tests/_compose_upgrade_rehearsal.py env "$REHEARSAL_SCENARIO" | sudo tee /srv/hartmesh/.env' in ours
    standing = dict(line.split("=", 1) for line in heredoc(theirs, "ENV").splitlines())
    counts = {key for key in standing if key.startswith(("HARTMESH_USER", "HARTMESH_SYNTH", "HARTMESH_AI_", "HARTMESH_COMPANY"))}
    assert {key: value for key, value in standing.items() if key not in counts} == BASE_ENV


def test_the_env_printed_on_the_host_is_the_scenarios_env(capsys):
    for scenario in SCENARIOS:
        assert main(["env", scenario]) == 0
        printed = capsys.readouterr().out
        assert dict(line.split("=", 1) for line in printed.splitlines()) == scenario_env(scenario)
    assert main(["env", "other"]) == 2


def test_each_scenario_prepares_what_the_rehearsal_and_the_runner_disk_allow():
    agents, empty = scenario_env("agents"), scenario_env("no-agents")
    older = planned_spaces(agents, "agents")
    # The older release prepares one assistant slot for each person and an employee slot for each employee.
    assert older["assistant"] == sum(agent.kind == "assistant" for agent in AGENTS.values()) == len({agent.creator for agent in AGENTS.values() if agent.kind == "assistant"})
    assert older["employee"] == sum(agent.kind == "employee" for agent in AGENTS.values())
    assert older["user"] == len({agent.creator for agent in AGENTS.values()} | {"member"}) == 4
    # The candidate's key is below both what is relabelled and what is in use, so it prepares nothing and says so.
    assert int(agents["HARTMESH_SYNTHS"]) < len(live()) <= older["assistant"] + older["employee"]
    assert owners_over(AGENTS, int(agents["HARTMESH_SYNTHS_PER_USER"])) == {"admin": 3}
    assert sum(older.values()) == 14
    assert planned_spaces(empty, "agents") == {"user": 3, "assistant": 0, "employee": 0, "company": 1}
    assert planned_spaces(empty, "synths") == {"user": 3, "synth": 10, "company": 1}
    assert "truncate -s 40G" in script("Create the data disk as its own ext4 volume, shared, at /srv/hartmesh")


def load_renderer():
    name = "hartmesh_render_config_rehearsal_test"
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy/compose/gateway/render_config.py")
    module = importlib.util.module_from_spec(spec)
    # Its dataclasses look their module up while the module loads.
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_expected_renderer_warning_is_the_renderers_own(scenario):
    values = scenario_env(scenario)
    assert removed_keys_warning(values) == "render_config: warning: " + load_renderer().removed_keys_warning(values)
    assert 'print(f"render_config: warning: {removed}", file=sys.stderr)' in product_source("deploy/compose/gateway/render_config.py")


def test_older_release_is_installed_unmodified_from_its_tag_and_its_images_are_verified():
    text = script("Install the older release's bundle and verify its published images")
    assert 'git fetch --no-tags origin "refs/tags/$REHEARSAL_FROM_RELEASE:refs/tags/$REHEARSAL_FROM_RELEASE"' in text
    assert 'git archive "$commit:deploy/compose"' in text
    assert "sed" not in text and "cp -R" not in text
    assert '--version "${REHEARSAL_FROM_RELEASE#v}"' in text and '--revision "$commit"' in text
    assert "for component in backend frontend" in text
    # The files an image is built from can change between two releases, so each release is checked by its own list.
    assert text.index('git archive "$commit" scripts | tar -x -C "$older_rules"') < text.index("verify-candidate")
    assert re.findall(r"python3 (\S+) verify-candidate", text) == ['"$older_rules/scripts/release_artifacts.py"']
    assert load(WORKFLOW)["jobs"]["rehearsal"]["steps"][[step.get("name") for step in steps()].index("Install the older release's bundle and verify its published images")]["env"] == {"GH_TOKEN": "${{ github.token }}"}


def test_candidate_bundle_takes_the_requested_pair_after_each_image_is_verified_against_its_commit():
    text = script("Install the candidate bundle with the requested images")
    assert text.index("verify-candidate") < text.index('git archive "$candidate:deploy/compose"') < text.index("sed -i -E")
    assert 'candidate="${REHEARSAL_CANDIDATE_COMMIT:-$GITHUB_SHA}"' in text
    assert '--revision "$candidate" --inputs-of-revision' in text and '--version "$version"' in text
    # A candidate older than a change of the input list is counted by its own list, and checked by the dispatched script.
    assert re.findall(r"python3 (\S+) verify-candidate", text) == ["scripts/release_artifacts.py"]
    assert 'test "$revision" = "$common"' in text
    assert 'test "$(grep -c -F "$image" "$REHEARSAL_CANDIDATE_DIR/compose.yaml")" = "$expected"' in text


def test_the_rehearsal_step_runs_every_phase_and_the_evidence_names_the_way_back_and_scenario():
    (step,) = [step for step in steps() if step.get("name") == "Rehearse the upgrade and the way back"]
    assert step["working-directory"] == "backend"
    environment = step["env"]
    assert environment["HARTMESH_BUNDLE_PROJECT_DIR"] == load(WORKFLOW)["jobs"]["rehearsal"]["env"]["REHEARSAL_OLDER_DIR"]
    assert environment["HARTMESH_VERIFY_UPGRADE_REHEARSAL"] == environment["HARTMESH_REQUIRE_BUNDLE_INSTANCES"] == "1"
    assert environment["HARTMESH_BUNDLE_ENV_FILE"] == "/srv/hartmesh/.env"
    assert "tests/test_compose_upgrade_rehearsal.py" in step["run"] and "-p no:randomly" in step["run"]
    # A failed check fails its phase but must not stop the later phases from rehearsing.
    assert "--maxfail" not in step["run"]
    assert '--junitxml="$EVIDENCE/upgrade-rehearsal.xml"' in step["run"]
    evidence = script("Check the evidence")
    assert "_compose_upgrade_rehearsal junit" in evidence
    assert '_compose_upgrade_rehearsal document "$EVIDENCE/upgrade-rehearsal.json" "$REHEARSAL_WAY_BACK" "$REHEARSAL_SCENARIO"' in evidence


def test_data_disk_is_an_ext4_volume_mounted_shared_at_the_data_directory():
    text = script("Create the data disk as its own ext4 volume, shared, at /srv/hartmesh")
    assert text.index("mkfs.ext4") < text.index("mount -o loop") < text.index("mount --make-shared")
    assert "truncate -s" in text and "fallocate" not in text
    assert "REHEARSAL_DISK_IMAGE=" in text and "REHEARSAL_DISK_COPY=" in text


# Which releases these are ------------------------------------------------------------------------------------------


def test_what_a_bundle_prepares_is_read_from_its_storage_init_keys():
    current = product_source("deploy/compose/compose.yaml")
    assert release_product(current) == "synths"
    assert {"HARTMESH_SYNTHS", "HARTMESH_SYNTH_STORAGE_GIB"} <= storage_init_keys(current)
    older = "services:\n  storage-init:\n    environment:\n      HARTMESH_USERS: ${HARTMESH_USERS:-}\n      HARTMESH_AI_EMPLOYEES: ${HARTMESH_AI_EMPLOYEES:-}\n  gateway:\n    environment:\n      HARTMESH_SYNTHS: x\n"
    assert release_product(older) == "agents"
    with pytest.raises(ValueError):
        release_product("services:\n  storage-init:\n    environment:\n      HARTMESH_USERS: x\n")


def test_a_one_way_upgrade_refuses_the_bundle_way_back_before_anything_starts():
    upgrade, later = Pair("agents", "synths"), Pair("synths", "synths")
    assert upgrade.kind == "agents-to-synths" and upgrade.one_way and not later.one_way
    assert "dispatch way_back=snapshot" in pair_refusal(upgrade, "bundle")
    assert pair_refusal(upgrade, "snapshot") is None and pair_refusal(later, "bundle") is None and pair_refusal(later, "snapshot") is None
    assert "upgrades to a release with synths" in pair_refusal(Pair("agents", "agents"), "snapshot")
    source = source_of(PHASE_TESTS[0])
    assert source.index("pair_refusal(r.pair, r.way_back)") < source.index("bring_up(")


def test_an_ai_list_shows_which_product_it_is():
    assert listed_product({"instances": []}) is None
    assert listed_product({"instances": [{"custody": "personal"}]}) == "agents"
    assert listed_product({"instances": [{"sharing": "private"}]}) == "synths"
    with pytest.raises(ValueError):
        listed_product({"instances": [{"custody": "personal"}, {"sharing": "shared"}]})


# The data and what it becomes --------------------------------------------------------------------------------------


def test_the_data_holds_every_case_the_upgrade_must_carry():
    actions = {agent.pending.action for agent in AGENTS.values() if agent.pending}
    assert actions == {"grant", "archive", "supervise", "adopt", "suspend", "restore", "delete"}
    assert {agent.kind for agent in AGENTS.values()} == {"assistant", "employee"}
    assert {agent.lifecycle for agent in AGENTS.values()} >= {"archive", "delete"}
    assert {agent.space_operation for agent in AGENTS.values()} >= {"copy", "backup"}
    assert {agent.expect.waits for agent in AGENTS.values()} >= set(WAIT_REASONS)
    conversations = [conversation for agent in AGENTS.values() for conversation in agent.conversations]
    assert any(conversation.telegram for conversation in conversations) and any(conversation.protected for conversation in conversations)
    assert {agent.expect.reason for agent in AGENTS.values()} >= {"account-off", "seat-released"}
    assert any(agent.kind == "assistant" and agent.grants for agent in AGENTS.values()), "an AI assistant a colleague has access to"
    files = {path.split("/", 1)[0] for agent in AGENTS.values() for path in agent.files}
    assert {"library", "before-upgrade"} <= files
    assert any(agent.full for agent in AGENTS.values()) and max(agent.bulk for agent in AGENTS.values()) >= 200
    # One cause per agent: a pending Space operation refuses even reads, and a kept lifecycle change keeps the synth
    # paused, so neither may touch what the readers' check opens.
    readers = {target if isinstance(target, str) else target[0] for _person, what, target, _expected in ACCESS if what.startswith(("before-upgrade", "library"))}
    readers |= {name for name, agent in AGENTS.items() for conversation in agent.conversations if any(target == conversation.label for _p, _w, target, _e in ACCESS)}
    assert all(AGENTS[name].expect.waits is None and AGENTS[name].space_operation is None and AGENTS[name].expect.pending != "kept" for name in readers)


def test_the_expected_line_names_every_count_of_the_data():
    assert migration_line() == (
        "agents: upgrade to synths applied (0059_synths): 7 synths, 2 private and 5 shared; 5 with an owner, 2 without; "
        "1 synth without an owner is shared with nobody (give it an owner with ai assign-owner, or remove it with ai delete); "
        "4 people kept access; 7 conversations given participants, 1 of them Telegram; pending changes: 2 completed, 4 abandoned, 1 kept"
    )
    assert migration_line({}).startswith("agents: upgrade to synths applied (0059_synths): 0 synths, 0 private and 0 shared; 0 with an owner, 0 without; 0 synths without an owner")


def test_the_expected_listing_and_counts_follow_the_data():
    ids = {name: f"{index:032x}" for index, name in enumerate(AGENTS)}
    people = {label: "user-" + label for label in ("admin", "member", "leaver", "departed")}
    expected = expected_listing(AGENTS, ids, people)
    assert expected[ids["leaver-employee"]] == {"sharing": "shared", "owner_id": None, "previous_owner_id": "user-leaver", "ownerless_reason": "account-off", "status": "active", "shared_with": 1}
    document = {"instances": [{"id": key, **value, "name": "x"} for key, value in expected.items()]}
    assert listing_problems(expected, document) == []
    document["instances"][0]["sharing"] = "shared"
    assert listing_problems(expected, document) == [f"{ids['private']}: sharing is 'shared', expected 'private'"]
    del document["instances"][1]["shared_with"]
    assert any("has no field 'shared_with'" in problem for problem in listing_problems(expected, document))
    assert listing_problems(expected, {"instances": []})[0].endswith("is not listed")
    assert expected_status_counts() == {"provisioning": 0, "active": 5, "suspended": 2, "deleted": 2, "ownerless": 2, "private": 2, "shared": 5}


# The lines, against the code that writes them -----------------------------------------------------------------------


def test_relabel_line_is_the_one_storage_preparation_prints():
    assert "f\"storage-init: relabelled {len(older)} {'space' if len(older) == 1 else 'spaces'} as synth ({counts['assistant']} assistant, {counts['employee']} employee)\"" in product_source("backend/app/gateway/storage_init.py")
    assert relabel_line(4, 5) == "storage-init: relabelled 9 spaces as synth (4 assistant, 5 employee)"
    assert relabel_line(1, 0) == "storage-init: relabelled 1 space as synth (1 assistant, 0 employee)"
    assert relabel_line(0, 0) is None


def test_over_limit_and_surplus_lines_are_the_ones_the_gateway_logs():
    source = product_source("backend/app/gateway/storage_spaces.py")
    below = "storage: %s=%s is below the %s %s in use; no synth can be added until %s"
    beyond = "storage: %s free synth %s beyond the larger of %s=%s and the %s %s in use %s kept; remove one with forget <slot> when it is free"
    assert below in source and beyond in source and 'f"the key is raised or {used - count.allowed_key + 1} are deleted"' in source
    assert "surplus = min(count.prepared - max(count.allowed_key, used), free)" in source
    assert over_limit_line(5, 7) == below % ("HARTMESH_SYNTHS", 5, 7, "synths", "the key is raised or 3 are deleted")
    assert over_limit_line(0, 1) == below % ("HARTMESH_SYNTHS", 0, 1, "synth", "the key is raised")
    assert over_limit_line(7, 7) is None
    assert surplus_line(5, 7, 9, 2) == beyond % (2, "spaces", "HARTMESH_SYNTHS", 5, 7, "synths", "are")
    assert surplus_line(5, 7, 9, 1) == beyond % (1, "space", "HARTMESH_SYNTHS", 5, 7, "synths", "is")
    assert surplus_line(5, 7, 7, 3) is None


def test_bootstrap_lines_are_the_ones_the_database_bootstrap_writes():
    bootstrap = product_source("backend/packages/harness/deerflow/persistence/bootstrap.py")
    assert "is not known to this build" in bootstrap
    assert "bootstrap: branch=versioned revision=%s -> upgrade head (%s)" in bootstrap


def test_synth_upgrade_lines_have_the_documented_form():
    assert moved_line(ID, 6) == f"agents: files of synth {ID} moved into its before-upgrade folder (6 entries)"
    assert waiting_line(ID, "full") == f"agents: file move of synth {ID} waits (its space is full; grow it with si resize --kind synth <GiB>)"
    assert owner_over_limit_line("acct", 3, 2) == "agents: account acct owns 3 synths, above HARTMESH_SYNTHS_PER_USER=2; they keep them all and can create one or receive one by hand-over only once they own fewer than 2"
    assert ownerless_line(2) == "agents: 2 synths have no owner; an administrator assigns their owners in the product, or the provider runs ai assign-owner when no administrator can sign in"


# Each expected line, field or route and the file that emits it.
PINS = (
    ("file-move-lines", "backend/app/gateway/earlier_files.py", "agents: files of synth %s moved into its before-upgrade folder (%s entries)"),
    ("file-move-lines", "backend/app/gateway/earlier_files.py", "agents: file move of synth %s waits (%s)"),
    *(("file-move-lines", "backend/packages/harness/deerflow/agent_instances/upgrade_move.py", reason) for reason in WAIT_REASONS.values()),
    ("moved-files-keep-their-bytes", "backend/packages/harness/deerflow/spaces/upgrade_record.py", 'NAME = "synth-upgrade-move.json"'),
    ("owner-over-limit-line", "backend/app/gateway/synth_owner_lines.py", "above HARTMESH_SYNTHS_PER_USER="),
    ("ownerless-line", "backend/app/gateway/synth_owner_lines.py", "agents: %s %s no owner;"),
    ("ai-list-upgrade-moved", "backend/app/gateway/agent_operator_services.py", "upgrade_moved"),
    ("ai-status-moves-pending", "backend/app/gateway/agent_operator_services.py", "upgrade_moves_pending"),
    ("conversation-and-file-readers", "backend/app/gateway/routers/synth_files.py", '"/{instance_id}/before-upgrade/files"'),
    ("waiting-moves-finish", "backend/app/gateway/earlier_files.py", "move_earlier_files"),
    ("ai-list-owner-and-sharing", "backend/app/gateway/agent_operator_services.py", "ownerless_reason"),
    ("ai-list-owner-and-sharing", "backend/app/gateway/agent_operator_services.py", "shared_with"),
    ("ai-status-counts", "backend/app/gateway/agent_operator_services.py", '"shared"'),
    ("start-without-storage-init", "backend/packages/harness/deerflow/spaces/backings.py", "LEGACY_SLOT_KINDS"),
    ("migration-line", "backend/packages/harness/deerflow/persistence/migrations/versions/0059_synths.py", "agents: upgrade to synths applied"),
    ("renderer-old-keys-warning", "deploy/compose/gateway/render_config.py", "no longer read and"),
    ("accounts-through-upgrade", "backend/packages/harness/deerflow/persistence/migrations/versions/0085_account_work.py", '"account_work"'),
    ("assignments-through-upgrade", "backend/app/gateway/routers/synth_tasks.py", '"/api/attention"'),
    ("assignments-go-on", "backend/packages/harness/deerflow/agent_instances/contract.py", 'reason="not-giver"'),
    ("assignments-go-on", "backend/app/gateway/answer_starts.py", '{"started": True}'),
    ("task-at-a-set-time", "backend/app/gateway/routers/synth_tasks.py", 'prefix="/api/synth-tasks"'),
    ("first-page-through-upgrade", "backend/app/gateway/routers/first_page.py", 'prefix="/api/first-page"'),
    ("model-switches-and-chat-choices", "backend/app/gateway/routers/chat_model_choice.py", '"/api/model-choices/from-browser"'),
    ("model-switches-and-chat-choices", "backend/app/gateway/routers/ai_models.py", '"/switch"'),
    ("synths-and-jobs-through-upgrade", "backend/app/gateway/routers/agent_instances.py", '@router.get("/roles")'),
    ("first-page-through-upgrade", "backend/packages/harness/deerflow/persistence/migrations/versions/0098_first_page_marks.py", '"key": "before"'),
)


@pytest.mark.parametrize(("check", "relative", "literal"), PINS, ids=[f"{check}:{index}" for index, (check, _relative, _literal) in enumerate(PINS)])
def test_every_expected_literal_is_in_its_code(check, relative, literal):
    assert check in CHECKS
    assert literal in product_source(relative)


def test_every_check_is_declared_once_and_run_by_name_in_the_hosted_module():
    names = set()
    for node in ast.walk(module_tree()):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "run" and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            names.add(node.args[0].value)
    assert {name for name in names if name in CHECKS or "-" in name} == set(CHECKS)


def test_the_old_form_of_the_tenants_starters_is_the_row_the_rehearsal_expects(tmp_path):
    (tmp_path / TENANT_STARTERS_PATH.name).write_text(json.dumps(TENANT_STARTERS), encoding="utf-8")
    found = load_starters(None, tmp_path)
    assert (found.source, found.problems) == ("customer", ())
    assert [first_page._shown(row) for row in found.rows] == [starter_row()]


# Who reads what -----------------------------------------------------------------------------------------------------


def test_every_refusal_is_paired_with_a_person_the_same_request_opens_for():
    assert unpaired_refusals() == []
    assert unpaired_refusals([("a", "conversation", "x", ("refused", 404, "unavailable"))]) == [("a", "conversation", "x")]


def test_access_answers_must_match_their_status_and_their_reason():
    rows = [
        ("admin", "conversation", "t", OPEN, 200, {}),
        ("member", "conversation", "t", ("refused", 404, "unavailable"), 404, {"detail": "This synth is not available.", "reason": "unavailable"}),
        ("member", "before-upgrade", "s", ("refused", 403, "not-owner"), 403, {"detail": "x", "reason": "not-owner"}),
        ("member", "library", "s", ("refused", 409, "storage-busy"), 409, {"detail": {"code": "storage-busy"}}),
    ]
    assert access_problems(rows) == []
    assert access_problems([("member", "conversation", "t", ("refused", 404, "unavailable"), 404, {"detail": "Not Found"})])
    assert access_problems([("member", "conversation", "t", ("refused", 404, "unavailable"), 200, {})])
    assert access_problems([("admin", "conversation", "t", OPEN, 404, {"reason": "unavailable"})])


def test_the_readers_check_runs_after_the_moves_and_before_any_new_run():
    source = source_of(PHASE_TESTS[2])
    assert source.index("wait_for_moves(") < source.index("'conversation-and-file-readers'") < source.index("'waiting-moves-finish'") < source.index("'new-runs-work'")
    assert source.index("'existing-data-unchanged'") < source.index("'new-runs-work'")


# The files of a Home ------------------------------------------------------------------------------------------------


def volume_at(root, files=(), dirs=(), record=None):
    data = root / "data"
    data.mkdir(parents=True)
    (root / "control").mkdir()
    for path in dirs:
        (data / path).mkdir(parents=True, exist_ok=True)
    for path, content in files:
        (data / path).parent.mkdir(parents=True, exist_ok=True)
        (data / path).write_bytes(content)
    if record is not None:
        (root / "control" / "synth-upgrade-move.json").write_text(json.dumps(record), encoding="utf-8")
    return root


def test_a_tree_lists_files_folders_and_the_record_and_a_probe_reads_the_phase(tmp_path):
    volume = volume_at(tmp_path / "v", files=(("uploads/input.txt", b"in"), (".agent-skill-packages/p/SKILL.md", b"s")), dirs=("outputs",), record={"phase": "moving"})
    (volume / "data" / ".before-upgrade-moving").mkdir()
    listing_ = tree(volume)
    assert listing_["files"]["uploads/input.txt"] == [2, hashlib.sha256(b"in").hexdigest()]
    assert listing_["dirs"] == sorted([".agent-skill-packages", ".agent-skill-packages/p", ".before-upgrade-moving", "outputs", "uploads"])
    assert listing_["record"] == {"phase": "moving"}
    assert probe(volume) == {"phase": "moving", "staging": [".before-upgrade-moving"], "staged_entries": 0}
    (volume / "data" / ".before-upgrade-moving" / "already-moved.txt").write_text("moved", encoding="utf-8")
    assert probe(volume) == {"phase": "moving", "staging": [".before-upgrade-moving"], "staged_entries": 1}
    assert probe(volume_at(tmp_path / "w")) == {"phase": None, "staging": [], "staged_entries": 0}
    (tmp_path / "w" / "control" / "synth-upgrade-move.json").write_text("{", encoding="utf-8")
    assert probe(tmp_path / "w")["phase"] == "unreadable" and tree(tmp_path / "w")["record"] == "unreadable"


def test_the_host_runs_the_module_as_a_script_with_only_the_standard_library(tmp_path):
    volume = volume_at(tmp_path / "v", files=(("a.txt", b"a"),))
    result = subprocess.run([sys.executable, "-I", str(HELPER), "tree", str(volume)], capture_output=True, text=True, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["files"] == {"a.txt": [1, hashlib.sha256(b"a").hexdigest()]}
    result = subprocess.run([sys.executable, "-I", str(HELPER), "probe", str(volume)], capture_output=True, text=True, cwd=tmp_path)
    assert json.loads(result.stdout) == {"phase": None, "staging": [], "staged_entries": 0}


def test_fill_writes_until_no_block_is_left_and_keeps_the_owner_of_the_data(tmp_path, monkeypatch):
    volume = volume_at(tmp_path / "v")
    budget = {"left": (3 << 20) + 4096 + 7}
    real_write = os.write

    def write(descriptor, block):
        if budget["left"] <= 0:
            raise OSError(errno.ENOSPC, "No space left on device")
        count = min(len(block), budget["left"])
        budget["left"] -= count
        return real_write(descriptor, bytes(block[:count]))

    owners = []
    monkeypatch.setattr(os, "write", write)
    monkeypatch.setattr(os, "chown", lambda path, uid, gid: owners.append((Path(path).name, uid, gid)))
    filled = fill(volume)
    assert filled["path"] == "rehearsal-fill.bin" and filled["bytes"] == (3 << 20) + 4096 + 7
    assert (volume / "data" / "rehearsal-fill.bin").stat().st_size == filled["bytes"]
    data = (volume / "data").stat()
    assert owners == [("rehearsal-fill.bin", data.st_uid, data.st_gid)]
    with pytest.raises(FileExistsError):
        fill(volume)


def listing_of(files, dirs, links=None, record=None):
    return {"files": files, "dirs": sorted(dirs), "links": links or {}, "record": record}


def test_a_moved_home_holds_every_file_under_before_upgrade_and_three_empty_folders():
    before = listing_of(
        {"uploads/input.txt": [2, "u"], "library/kept.txt": [4, "l"], "before-upgrade/kept.txt": [4, "b"], ".agent-skill-packages/p/SKILL.md": [1, "s"], "bulk-0001.txt": [2, "x"]},
        ["uploads", "library", "before-upgrade", ".agent-skill-packages", ".agent-skill-packages/p"],
    )
    entries = ["before-upgrade", "bulk-0001.txt", "library", "uploads"]
    assert top_entries(before) == entries
    expected = moved(before)
    record = {"phase": "complete", "entries": entries, "landed": {name: f"before-upgrade/{name}" for name in entries}, "started_at": "t", "completed_at": "t"}
    after = listing_of(expected["files"], expected["dirs"], record=record)
    assert "before-upgrade/before-upgrade/kept.txt" in after["files"] and "before-upgrade/library/kept.txt" in after["files"]
    assert {"library", "conversations", "assignments", "before-upgrade"} <= set(after["dirs"])
    assert move_problems(before, after) == []
    for broken in (
        listing_of({**expected["files"], "library/new.txt": [1, "n"]}, expected["dirs"], record=record),
        listing_of({key: value for key, value in expected["files"].items() if key != "before-upgrade/uploads/input.txt"}, expected["dirs"], record=record),
        listing_of({**expected["files"], "before-upgrade/uploads/input.txt": [2, "other"]}, expected["dirs"], record=record),
        listing_of(expected["files"], [*expected["dirs"], ".before-upgrade-moving"], record=record),
        listing_of(expected["files"], expected["dirs"], record={**record, "phase": "placing"}),
        listing_of(expected["files"], expected["dirs"], record={**record, "entries": entries[:2]}),
        listing_of(expected["files"], expected["dirs"], record=None),
    ):
        assert move_problems(before, broken), broken
    # The skill packages are never moved, and their content may change.
    changed = listing_of({**expected["files"], ".agent-skill-packages/p/SKILL.md": [9, "z"]}, expected["dirs"], record=record)
    assert move_problems(before, changed) == []


def test_a_home_that_held_nothing_gets_only_the_three_folders():
    empty = listing_of({}, [])
    assert top_entries(empty) == [] and moved(empty)["dirs"] == ["assignments", "conversations", "library"]


def test_a_restored_home_must_hold_exactly_what_it_held():
    saved = listing_of({"a": [1, "x"]}, ["d"])
    assert tree_problems(saved, saved) == []
    assert tree_problems(saved, listing_of({"a": [1, "y"]}, ["d"]))
    assert tree_problems(saved, listing_of({"a": [1, "x"]}, ["d", "e"]))
    assert tree_problems(saved, listing_of({"a": [1, "x"]}, ["d"], record={"phase": "complete"}))


# SQL for what no route leaves behind --------------------------------------------------------------------------------


def test_a_pending_lifecycle_row_is_written_as_the_product_writes_one():
    statement = pending_lifecycle_sql("agent", "a" * 32, "user", {"action": "grant", "member_id": "o'neil", "permissions": 1}, paused=True)
    assert "INSERT INTO agent_lifecycle_operations (instance_id, operation_id, actor_id, generation, home_generation, home_id, request, attachment_ids, phase, prior_status, resolved_by) VALUES" in statement
    assert '\'{"action":"grant","member_id":"o\'\'neil","permissions":1}\'' in statement
    assert "(SELECT status FROM agent_instances WHERE id = 'agent')" in statement and "'pending'" in statement and "'[]'" in statement
    assert "SET status = 'suspended', generation = generation + 1" in statement and "AND true" in statement
    later = pending_lifecycle_sql("agent", "a" * 32, "user", {"action": "delete"}, paused=False)
    assert "AND false" in later and "'active', NULL)" in later
    with pytest.raises(ValueError):
        pending_lifecycle_sql("agent", "not-an-id", "user", {"action": "delete"}, paused=False)


def test_pending_space_operations_protected_marks_and_telegram_threads_are_one_row_each():
    statement = pending_space_operation_sql("space", "b" * 32, "user", {"action": "backup", "backup_id": "c" * 32})
    assert "INSERT INTO storage_space_file_operations (space_id, operation_id, actor_kind, actor_id, generation, phase, request, result, created_at)" in statement
    assert "(SELECT generation FROM storage_spaces WHERE id = 'space')" in statement and statement.endswith("SELECT count(*) FROM added")
    assert protected_mark_sql("thread") == (
        "WITH added AS (INSERT INTO agent_protected_contexts (thread_id) VALUES ('thread') "
        "ON CONFLICT (thread_id) DO NOTHING RETURNING thread_id) SELECT count(*) FROM "
        "(SELECT thread_id FROM added UNION SELECT thread_id FROM agent_protected_contexts WHERE thread_id = 'thread') AS marks"
    )
    marked = telegram_thread_sql("thread", "json")
    assert '\'{"channel_source": {"provider": "telegram"}}\'::jsonb)::json WHERE thread_id = \'thread\'' in marked
    assert telegram_thread_sql("thread", "jsonb").count("::jsonb)::jsonb") == 1
    with pytest.raises(ValueError):
        telegram_thread_sql("thread", "text")


def test_the_product_reads_a_telegram_thread_and_leaves_pending_copies_and_backups_the_way_the_sql_writes_them():
    migration = product_source("backend/packages/harness/deerflow/persistence/migrations/versions/0059_synths.py")
    assert 'source.get("provider") == "telegram"' in migration and '.get("channel_source")' in migration
    maintenance = product_source("backend/packages/harness/deerflow/spaces/maintenance.py")
    assert '_ACTIONS = _DIRECT_ACTIONS | {"feature-workflow"}' in maintenance
    assert '_DIRECT_ACTIONS = frozenset(("write", "put", "mkdir", "rename", "remove"))' in maintenance


def test_the_sql_seeds_come_after_the_last_observation_of_the_older_release():
    source = source_of("seed_old_agents")
    observed = source.index("r.saved['phase_1'] = observe(r)")
    # Files and runs come while every agent is active; retiring, deleting and revoking come after them.
    assert source.index("give_file(") < source.index("permissions=0)") < source.index("agent.lifecycle)") < observed
    assert observed < source.index("pending_lifecycle_sql(") < source.index("pending_space_operation_sql(") < source.index("host('fill'")
    assert source.index("accounts('disable'") < source.index("accounts('release-seat'") < observed


# The phases --------------------------------------------------------------------------------------------------------


def test_phases_run_in_file_order_as_four_tests_with_the_names_the_workflow_checks():
    tests = [node for node in module_tree().body if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]
    assert [node.name for node in tests] == list(PHASE_TESTS)
    assert all([argument.arg for argument in node.args.args] == ["rehearsal"] for node in tests)
    assert [node.lineno for node in tests] == sorted(node.lineno for node in tests)


def test_each_phase_needs_the_one_before_it_and_fails_for_any_check_that_did_not_pass():
    for number, name in enumerate(PHASE_TESTS, start=1):
        source = source_of(name)
        if 1 < number < 4:
            assert f"r.require_phase({number - 1})" in source
        if number == 4:
            # The restore of the disk copy needs phase 2 only, so a phase 3 that stopped early still rehearses it.
            assert "r.require_phase(2 if r.way_back == 'snapshot' else 3)" in source
        assert source.index("phase['completed'] = True") < source.index("r.checks.require_none_failed(failed)") < source.index("phase['passed'] = True")


def test_the_way_back_is_one_phase_that_dispatches_on_the_choice():
    tree_ = module_tree()
    assigned = {target.id: node.value for node in tree_.body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name)}
    table = assigned["WAY_BACK"]
    assert [key.value for key in table.keys] == list(WAY_BACK_CHOICES)
    functions = {node.name for node in tree_.body if isinstance(node, ast.FunctionDef)}
    assert {value.id for value in table.values} <= functions
    assert "WAY_BACK[r.way_back]" in source_of(PHASE_TESTS[3])


def test_live_module_is_gated_before_it_imports_the_acceptance_module():
    tree_ = module_tree()
    gate = next(index for index, node in enumerate(tree_.body) if isinstance(node, ast.If) and "HARTMESH_VERIFY_UPGRADE_REHEARSAL" in ast.unparse(node))
    acceptance = next(index for index, node in enumerate(tree_.body) if isinstance(node, ast.ImportFrom) and node.module == "test_compose_instance_acceptance")
    assert gate < acceptance
    assert "GITHUB_ACTIONS" in ast.unparse(tree_.body[gate]) and "allow_module_level=True" in ast.unparse(tree_.body[gate])


def test_interrupted_first_starts_come_before_the_upgrade_that_is_kept_and_each_puts_the_copy_back():
    source = source_of(PHASE_TESTS[1])
    snapshot = source.index("r.disk.snapshot()")
    without = source.index("'start-without-storage-init'")
    killed = source.index("'gateway-killed-during-file-move'")
    kept = source.index("bring_up(r, r.candidate, 'candidate-first-start')")
    assert snapshot < without < source.index("back_to_the_copy(r, 'candidate-without-storage-init')") < killed < source.index("back_to_the_copy(r, 'candidate-after-kill')") < kept
    assert source.index("r.saved['trees'] = trees(r)") < source.index("quiesce(r.older)") < snapshot
    assert "'--scale', 'storage-init=0'" in source_of("start_without_storage_init")
    killing = source_of("gateway_killed_during_file_move")
    assert "'kill', '-s', 'SIGKILL', 'gateway'" in killing and "raise NotExercised" in killing
    assert "'up', '-d', 'gateway'" in killing, "starting the proxy waits for a healthy Gateway"
    assert "at_kill['staged_entries']" in killing, "the post-kill probe must find a partially moved Home"


def test_the_running_images_are_asserted_after_every_start_of_a_phase():
    assert source_of(PHASE_TESTS[0]).count("running_images(r.older)") == 1
    assert "running_images(r.candidate)" in source_of(PHASE_TESTS[1])
    for name in ("way_back_by_bundle", "way_back_by_snapshot"):
        assert "running_images(r.older) == r.images['older']" in source_of(name)


def test_snapshot_way_back_compares_the_exact_saved_state_and_the_env_file():
    source = source_of("way_back_by_snapshot")
    assert "observation_problems(r.saved['phase_1'], observe(r), exact=True)" in source
    assert "[without(agent, observed) for agent in stored_agents(listing)] != [without(agent, observed) for agent in stored_agents(r.saved['ai_list'])]" in source
    assert "observed = ('verified', 'reason')" in source and "Homes not verified after the restore" in source
    assert "pending_operations(r.older) != r.saved['pending']" in source and "tree_problems(saved, current[name])" in source
    assert "r.saved['env_sha256']" in source and source.index("r.disk.restore()") < source.index("bring_up(")


def test_bundle_way_back_names_the_refusal_of_a_gateway_that_does_not_know_the_head():
    source = source_of("way_back_by_bundle")
    assert "is not known to this build" in source and "rehearse way_back=snapshot" in source
    assert "database_head(r.older) == heads['after']" in source
    assert source.index("check_bundle_rollback(r)") < source.index("stop_and_quiesce(") < source.index("bring_up(")


def test_bundle_way_back_checks_rollback_on_the_stopped_candidate_before_quiescing_the_mounts():
    source = source_of("check_bundle_rollback")
    assert source.index("stop_gateway(bundle)") < source.index("start_gateway(") < source.index("agents_ready(r)") < source.rindex("stop_gateway(bundle)")
    assert source.rindex("stop_gateway(bundle)") < source.index("'run', '--rm', '--no-deps', '-T'")
    assert "'/opt/hartmesh/gateway/as-user.sh'" in source and "'check-rollback'" in source
    assert "document['blocked'] == 0" in source
    restored = source_of(PHASE_TESTS[3])
    assert "synth_path(thread, 'outputs', 'acceptance.txt') if r.data == 'synths' else PRESENTED" in restored
    assert "presented=presented" in restored


def test_only_a_run_waits_for_agent_execution_and_an_installation_without_agents_never_does():
    callers = {node.name for node in module_tree().body if isinstance(node, ast.FunctionDef) and "await_execution_ready(" in ast.unparse(node)}
    assert callers == {"agents_ready", "seed_old_agents"}
    assert "if r.data != 'no-agents':" in source_of("agents_ready")
    assert "agents_ready(r)" in source_of("new_runs") and "agents_ready(r)" in source_of(PHASE_TESTS[3])
    assert "await_execution_ready" not in source_of("sign_in_again")


def test_what_the_older_release_finishes_itself_is_waited_for_and_not_expected_again():
    planted, checked = source_of("seed_accounts"), source_of("check_accounts")
    assert "table_name = 'account_work'" in planted and "conversations_of(left['departed'])" in planted
    assert planted.index("'release-seat'") < planted.index("['conversations_kept'] =") < planted.index("pending_operations(bundle)")
    assert "found == departed['conversations_kept']" in checked
    assert "Rehearsal stuck" not in planted, "a release that finds it itself would run it before the upgrade"


def test_what_the_candidate_must_finish_is_left_in_its_database_while_its_gateway_is_stopped():
    source = source_of("left_unfinished")
    assert source.index("found = bundle.psql(") < source.index("stop_gateway(bundle)") < source.index("status = 'running'") < source.index("finally:") < source.index("start_gateway(")
    assert "bundle, member, departed = (r.candidate," in source
    assert all("left_unfinished(r)" in source_of(name) for name in ("check_accounts", "check_stuck_schedule"))
    phase = source_of(PHASE_TESTS[2])
    assert phase.index("'new-runs-work'") < phase.index("'accounts-through-upgrade'") < phase.index("'administrators-made-here'") < phase.index("'stuck-schedule-runs-again'")
    assert '"acceptance:timing"' in (ROOT / "docker/acceptance/provider.py").read_text(encoding="utf-8") and "'acceptance:timing'" in source_of("schedule")


def test_a_schedule_must_have_run_once_to_its_end_and_have_a_date_to_come():
    now = datetime(2026, 12, 24, 9, tzinfo=UTC)
    task, run = {"status": "enabled", "run_count": 1, "next_run_at": "2027-01-01T09:00:00+00:00"}, {"status": "success"}
    assert schedule_problems(task, [run], now) == []
    for wrong in ({"status": "running"}, {"run_count": 2}, {"run_count": 0}, {"next_run_at": None}, {"next_run_at": "2026-12-24T08:00:00+00:00"}):
        assert schedule_problems({**task, **wrong}, [run], now), wrong
    for runs in ([], [run, run], [{"status": "running"}, run], [{"status": "failed", "error": "x"}]):
        assert schedule_problems(task, runs, now), runs


# Assignments --------------------------------------------------------------------------------------------------------


def test_the_assignments_hold_every_case_the_upgrade_must_carry():
    assert {(given.synth, given.giver, given.status) for given in ASSIGNMENTS.values()} == {
        ("shared", "admin", "completed"),
        ("shared", "member", "completed"),
        ("shared", "member", "submitted"),
        ("shared", "member", "blocked"),
        ("private", "admin", "completed"),
    }
    assert any(given.status == "completed" and not given.accepted for given in ASSIGNMENTS.values()), "what was accepted is news to nobody in any release"
    provider = product_source("docker/acceptance/provider.py")
    assert all(f'"{given.objective}" in objective' in provider for given in ASSIGNMENTS.values())


def test_what_was_read_before_must_be_read_again_and_may_have_more_beside_it():
    before = {"work": {"status": "submitted", "execution_available": True, "attempt": {"id": "a"}}, "history": [{"action": "delegate"}], "file": "proof"}
    after = {"work": {"status": "submitted", "execution_available": False, "attempt": {"id": "a", "by_schedule": True}, "mine": None}, "history": [{"action": "delegate"}], "file": "proof"}
    assert reading_problems(before, before) == reading_problems(before, after) == []
    assert reading_problems({"can_answer": True}, {"can_answer": False}) == []
    for wrong in (
        404,
        after | {"file": "other"},
        after | {"history": []},
        after | {"history": [{"action": "delegate"}, {"action": "accept"}]},
        after | {"work": after["work"] | {"status": "completed"}},
        after | {"work": after["work"] | {"attempt": None}},
        {key: value for key, value in after.items() if key != "file"},
    ):
        assert reading_problems(before, wrong), wrong
    assert reading_problems(404, 404) == [] and reading_problems(404, after)


def test_an_upgraded_assignment_says_since_when_it_is_news_and_only_a_shared_one_is_open():
    ids = {"shared-one": "a", "private-one": "b"}
    given = {"shared-one": ASSIGNMENTS["member-asks"], "private-one": ASSIGNMENTS["private-finished"]}
    shared, private = {"id": "a", "news_from": "2026-12-26T09:00:00+00:00", "open_to_everyone": True}, {"id": "b", "news_from": "2026-12-26T09:00:00+00:00", "open_to_everyone": None}
    assert stored_assignment_problems([private, shared], ids, given) == []
    for wrong in ([shared | {"news_from": None}, private], [shared, private | {"news_from": None}], [shared, private | {"open_to_everyone": True}], [shared | {"open_to_everyone": None}, private], [shared]):
        assert len(stored_assignment_problems(wrong, ids, given)) == 1, wrong
    closed = {"shared-one": ASSIGNMENTS["member-keeps-closed"]}
    assert stored_assignment_problems([shared | {"open_to_everyone": False}], {"shared-one": "a"}, closed) == []
    assert len(stored_assignment_problems([shared], {"shared-one": "a"}, closed)) == 1
    assert "stored_assignment_problems(assignment_rows(r.candidate)['agent_work'], r.assignments)" in source_of("check_assignments")


def test_only_an_older_release_whose_tasks_start_closed_leaves_a_closed_one():
    without, beside = assignments_given(False), assignments_given(True)
    assert beside == ASSIGNMENTS and beside.keys() - without.keys() == {"member-keeps-closed"}
    closed = ASSIGNMENTS["member-keeps-closed"]
    assert (closed.synth, closed.giver, closed.closed) == ("shared", "member", True)
    assert refused_readings(without) == ["private-finished read by member"]
    assert refused_readings(beside) == ["member-keeps-closed read by admin", "private-finished read by member"]
    # The release says so itself, and whoever gave the others opens them.
    seeded = source_of("seed_assignments")
    assert "request('GET', '/api/features').json().get('synth_tasks') is True" in seeded
    assert seeded.index("/open-to-everyone") < seeded.index("activate(") and "{'open': True}" in seeded


def test_what_waits_for_each_person_follows_from_what_the_older_release_left():
    asks, review, closed, result = ("information", "member-asks"), ("review", "member-to-accept"), ("review", "member-keeps-closed"), ("result", "private-finished")
    without, beside = assignments_given(False), assignments_given(True)
    assert (waiting_for("admin", without), waiting_for("member", without)) == ([asks], [asks, review])
    # That release told its owner of the result already, and nobody has opened it since.
    assert (waiting_for("admin", beside), waiting_for("member", beside)) == ([asks, result], [asks, closed, review])
    used = {"member-to-accept": replace(ASSIGNMENTS["member-to-accept"], status="completed", accepted=True), "member-asks": replace(ASSIGNMENTS["member-asks"], status="submitted")}
    assert (waiting_for("admin", without | used), waiting_for("member", without | used)) == ([], [("review", "member-asks")])
    assert (waiting_for("admin", beside | used), waiting_for("member", beside | used)) == ([result], [("review", "member-asks"), closed])


def test_assignments_are_read_before_anything_runs_and_used_once_their_stranger_is_back():
    phase = source_of(PHASE_TESTS[2])
    assert phase.index("'assignments-through-upgrade'") < phase.index("'connection-data-through-upgrade'") < phase.index("'new-runs-work'")
    assert phase.index("'accounts-through-upgrade'") < phase.index("'assignments-go-on'") < phase.index("'task-at-a-set-time'") < phase.index("'stuck-schedule-runs-again'")
    seeded = source_of(PHASE_TESTS[0])
    assert seeded.index("seed_accounts(") < seeded.index("r.saved['assignments'] =") < seeded.index("r.saved['ai_list']")
    assert "seed_assignments(" in source_of("seed_synths")
    assert "'assignments-after-restore'" in source_of("way_back_by_snapshot")


def test_a_resize_that_fails_still_brings_the_stack_back():
    source = source_of("finish_waiting_moves")
    assert source.index("try:") < source.index("'resize'") < source.index("finally:") < source.index("bring_up(r, r.candidate, 'candidate-after-resize')")
    assert source.index("'after-settle'") < source.index("stop(r, r.candidate")


def test_every_observation_is_refused_when_it_shows_nothing():
    source = source_of("observe")
    assert "observation_gaps(observed)" in source and "assert not gaps" in source
    assert "item['available']" in source, "the links must cover every available presented file, not only the thread's stored ones"


# What the rehearsal decides ----------------------------------------------------------------------------------------


def test_a_bundle_names_exactly_one_backend_and_one_frontend_image():
    listing_ = f"{BACKEND}\n{FRONTEND}\nredis@sha256:{'c' * 64}\n"
    assert bundle_images(listing_) == {"backend": BACKEND, "frontend": FRONTEND}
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


def test_agent_identity_is_who_the_agent_is_who_owns_it_and_which_space_it_holds_in_either_product():
    first, second = agent_identities(listing()), agent_identities(listing(last_run_at=None, runs_in_flight=3, workspace=None))
    assert first == second and first[0]["supervisor"] == "owner" and first[0]["space_id"] == "space" and first[0]["slot_id"] == "slot"
    assert agent_identities(listing(owner_id="other")) != first
    assert agent_identities(listing(space=None))[0]["space_id"] is None
    synth = {"id": "s", "name": "S", "sharing": "shared", "status": "active", "created_at": "t", "owner_id": None, "previous_owner_id": "p", "space": {"space_id": "x", "slot_id": "y"}}
    (identity,) = agent_identities({"instances": [synth]})
    assert identity == {"id": "s", "name": "S", "sharing": "shared", "status": "active", "created_at": "t", "owner_id": None, "previous_owner_id": "p", "space_id": "x", "slot_id": "y"}
    assert agent_identities({"instances": [{**synth, "sharing": "private"}]}) != [identity]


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
    assert observation_gaps({**observation(), "homes": {}}) == [], "an upgraded Home is compared on the host, not through the routes"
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
    moved_ = observation()
    moved_["homes"]["assistant"]["uploads/input.txt"] = "g2"
    assert any("holds another file" in problem for problem in observation_problems(saved, moved_, exact=False))
    dropped = observation()
    del dropped["conversations"]["assistant"]
    dropped["conversations"]["other"] = {}
    assert observation_problems(saved, dropped, exact=False) == ["the conversations or agents differ from the saved observation"]


def test_synth_upgrade_compares_every_public_message_and_restore_keeps_host_context():
    reminder = {"type": "system", "content": "date", "additional_kwargs": {"dynamic_context_reminder": True}}
    public = [
        {"type": "human", "content": "a", "additional_kwargs": {"hide_from_ui": True}},
        {"type": "system", "content": "ordinary system message"},
    ]
    before = observation(**message_observation([public[0], reminder, public[1]]))
    current = observation(**message_observation(public))
    assert before["conversations"]["assistant"]["hidden_context"] == [1]
    assert observation_problems(before, current, exact=False, hide_legacy_context=True) == []
    assert observation_problems(before, current, exact=True)
    assert observation_problems(before, before, exact=True) == []
    assert observation_problems(before, before, exact=False, hide_legacy_context=True)
    for changed in (public[1:], list(reversed(public)), [*public, public[0]]):
        assert observation_problems(before, observation(**message_observation(changed)), exact=False, hide_legacy_context=True)


def test_quiesce_must_unmount_every_space_of_the_inventory_and_leave_nothing_busy():
    document = {"command": "quiesce", "returncode": 0, "unmounted": ["s"] * 14, "busy": [], "holders": []}
    assert quiesce_problems(document, spaces=14) == []
    assert quiesce_problems(document, spaces=9)
    assert quiesce_problems({**document, "returncode": 2}, spaces=14)
    assert quiesce_problems({**document, "busy": ["s"]}, spaces=14) and quiesce_problems({**document, "holders": ["c"]}, spaces=14)
    assert quiesce_problems({}, spaces=14)
    assert "spaces = len(inventory())" in source_of("quiesce")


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


def finished(pair="agents-to-synths", scenario="agents", way_back="snapshot", **changes):
    evidence = Evidence(Path("/nonexistent/evidence.json"), way_back=way_back)
    evidence.declare(pair, scenario, way_back)
    for check in evidence.document["checks"].values():
        if check["outcome"] == "not-run":
            check.update(outcome="passed", detail=None)
    return {**evidence.document, "complete": True, "phases": {str(number): {"completed": True, "passed": True} for number in range(1, 5)}, **changes}


def test_every_check_applies_to_some_rehearsal_and_the_restore_is_rehearsed_for_every_pair():
    for name in CHECKS:
        assert any(applicable(name, pair, scenario, way_back) for pair in SUPPORTED_PAIRS for scenario in SCENARIOS for way_back in WAY_BACK_CHOICES), name
    assert all(applicable("restored-older-release", pair, scenario, "snapshot") for pair in SUPPORTED_PAIRS for scenario in SCENARIOS)
    assert not applicable("restored-older-release", "synths-to-synths", "agents", "bundle")
    assert applicable("start-without-storage-init", "agents-to-synths", "agents", "snapshot")
    assert not applicable("start-without-storage-init", "synths-to-synths", "agents", "snapshot")


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_evidence_document_must_record_every_check_of_the_dispatch_as_passed(scenario):
    assert document_problems(finished(scenario=scenario), way_back="snapshot", scenario=scenario) == []
    assert document_problems(finished(scenario=scenario), way_back="bundle", scenario=scenario)
    assert document_problems(finished(scenario=scenario), way_back="snapshot", scenario=next(other for other in SCENARIOS if other != scenario))
    assert document_problems(finished(scenario=scenario, complete=False), way_back="snapshot", scenario=scenario)
    assert document_problems(finished(scenario=scenario, phases={"1": {"passed": True}}), way_back="snapshot", scenario=scenario)
    document = finished(scenario=scenario)
    document["phases"]["4"]["passed"] = False
    assert document_problems(document, way_back="snapshot", scenario=scenario)
    for outcome in ("failed", "not-run", "not-applicable"):
        document = finished(scenario=scenario)
        document["checks"]["migration-line"] = {**document["checks"]["migration-line"], "outcome": outcome, "detail": "why"}
        assert any("migration-line" in problem and "why" in problem for problem in document_problems(document, way_back="snapshot", scenario=scenario)), outcome
    document = finished(scenario=scenario)
    del document["checks"]["migration-line"]
    assert document_problems(document, way_back="snapshot", scenario=scenario)


@pytest.mark.parametrize("names", [FIRST_PAGE_CHECKS, MODEL_CHECKS, SYNTH_START_CHECKS])
def test_checks_of_what_the_older_release_already_has_do_not_apply(names, tmp_path):
    evidence = Evidence(tmp_path / "evidence.json", way_back="snapshot")
    evidence.declare("synths-to-synths", "agents", "snapshot")
    evidence.already_in_older_release(names, "why")
    assert [evidence.document["checks"][name]["outcome"] for name in names] == ["not-applicable"] * len(names)
    document = finished(pair="synths-to-synths")
    document["already_in_older_release"] = list(names)
    assert len(document_problems(document, way_back="snapshot", scenario="agents")) == len(names)
    for name in names:
        document["checks"][name]["outcome"] = "not-applicable"
    assert document_problems(document, way_back="snapshot", scenario="agents") == []
    # Without that fact they have to pass.
    del document["already_in_older_release"]
    assert len(document_problems(document, way_back="snapshot", scenario="agents")) == len(names)


def test_the_old_list_of_roles_is_the_job_the_rehearsal_expects(tmp_path):
    (tmp_path / TENANT_ROLES_PATH.name).write_text(json.dumps(TENANT_ROLES), encoding="utf-8")
    found = load_jobs(None, tmp_path, (), ServiceCatalog([], (), verification=False))
    assert [(job.id, job.instructions["en"]) for job in found.jobs] == [(role["id"], role["soul"]) for role in TENANT_ROLES]
    assert found.problems == ()
    # And the form the release before reads.
    assert [RoleConfig.model_validate(role).id for role in TENANT_ROLES] == ["rehearsal-role"]


def test_the_added_models_follow_the_default_in_the_list_the_workflow_writes():
    listed = {"models": [{"name": DEFAULT_MODEL, "model": DEFAULT_MODEL}]}
    written = with_more_models(listed)
    assert [model["name"] for model in written["models"]] == [DEFAULT_MODEL, OFF_MODEL, KEPT_MODEL]
    assert len({model["model"] for model in written["models"]}) == 3 and len(listed["models"]) == 1
    # The earlier form, the only one a row for the scripted model is taken in; it is not read for marks.
    assert "format" not in written and not any("starts_off" in model for model in written["models"])


def test_a_check_of_another_pair_must_stay_not_applicable():
    document = finished()
    document["checks"]["agents-keep-their-identity"]["outcome"] = "passed"
    assert any("agents-keep-their-identity" in problem for problem in document_problems(document, way_back="snapshot", scenario="agents"))
    later = finished(pair="synths-to-synths", way_back="bundle")
    assert document_problems(later, way_back="bundle", scenario="agents") == []
    assert later["checks"]["migration-line"]["outcome"] == "not-applicable" and later["checks"]["older-bundle-on-upgraded-data"]["outcome"] == "passed"


def test_the_final_check_exits_nonzero_for_a_problem_and_zero_for_a_clean_run(tmp_path, capsys):
    good, bad, document = tmp_path / "good.xml", tmp_path / "bad.xml", tmp_path / "evidence.json"
    good.write_text(junit(*PHASE_TESTS), encoding="utf-8")
    bad.write_text(junit(*PHASE_TESTS[:2]), encoding="utf-8")
    document.write_text(json.dumps(finished()), encoding="utf-8")
    assert main(["junit", str(good)]) == 0 and main(["junit", str(bad)]) == 1
    assert main(["document", str(document), "snapshot", "agents"]) == 0 and main(["document", str(document), "bundle", "agents"]) == 1
    assert main(["document", str(document), "snapshot", "no-agents"]) == 1
    assert main(["document", str(document), "other", "agents"]) == 2 and main(["document", str(document), "snapshot"]) == 2 and main([]) == 2
    assert "expected" in capsys.readouterr().err


def test_evidence_declares_every_check_and_records_each_outcome_once(tmp_path):
    evidence = Evidence(tmp_path / "upgrade-rehearsal.json", from_release=RELEASE, way_back="snapshot")
    evidence.declare("agents-to-synths", "agents", "snapshot")
    assert set(evidence.document["checks"]) == set(CHECKS)
    assert evidence.document["checks"]["migration-line"]["outcome"] == "not-run"
    assert evidence.document["checks"]["agents-keep-their-identity"]["outcome"] == "not-applicable"
    evidence.phase(1)["images"] = {"backend": BACKEND}
    assert evidence.phase(1) is evidence.phase(1) and evidence.phase(2) == {"completed": False, "passed": False}
    with pytest.raises(ValueError):
        evidence.record("agents-keep-their-identity", "passed", None)
    with pytest.raises(ValueError):
        evidence.record("no-such-check", "passed", None)
    evidence.record("migration-line", "passed", "line")
    stored = json.loads((tmp_path / "upgrade-rehearsal.json").read_text(encoding="utf-8"))
    assert stored["from_release"] == RELEASE and stored["way_back"] == "snapshot" and stored["complete"] is False and stored["checks"]["migration-line"]["outcome"] == "passed"
    assert not (tmp_path / "upgrade-rehearsal.json.tmp").exists()


def test_checks_run_to_the_end_record_each_outcome_and_a_phase_fails_for_every_check_that_did_not_pass(tmp_path):
    evidence = Evidence(tmp_path / "evidence.json", way_back="snapshot")
    evidence.declare("agents-to-synths", "agents", "snapshot")
    checks = Checks(evidence)

    def fails():
        raise AssertionError("no line")

    def breaks():
        return {}["missing"]

    def missed():
        raise NotExercised("the move had finished")

    assert checks.run("migration-line", lambda: "the line") is True
    assert checks.run("storage-init-relabel-line", fails) is False
    assert checks.run("renderer-old-keys-warning", breaks) is False
    assert checks.run("gateway-killed-during-file-move", missed) is False
    outcomes = {name: (check["outcome"], check["detail"]) for name, check in evidence.document["checks"].items()}
    assert outcomes["migration-line"] == ("passed", "the line")
    assert outcomes["storage-init-relabel-line"] == ("failed", "no line")
    assert outcomes["renderer-old-keys-warning"][0] == "failed" and "KeyError" in outcomes["renderer-old-keys-warning"][1]
    assert outcomes["gateway-killed-during-file-move"] == ("not-run", "the move had finished")
    assert checks.failed == ["storage-init-relabel-line", "renderer-old-keys-warning", "gateway-killed-during-file-move"]
    checks.require_none_failed(len(checks.failed))
    with pytest.raises(AssertionError, match="storage-init-relabel-line"):
        checks.require_none_failed(0)

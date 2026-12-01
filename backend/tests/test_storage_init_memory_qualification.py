"""Memory admission requires the real preparation verdict and external counters."""

import copy
import errno
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("storage_memory_qualification", Path(__file__).resolve().parents[2] / "scripts/qualify_storage_init_memory.py")
qualification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualification)


def prepared_sample():
    return {
        "exit_code": 0,
        "oom_killed": False,
        "memory_events": {"oom_kill": 0},
        "limit_bytes": 256 << 20,
        "peak_bytes": 192 << 20,
        "observed_peak_bytes": 191 << 20,
        "reported_memory": {"limit_bytes": 256 << 20, "peak_bytes": 192 << 20},
        "document": {"command": "prepare", "returncode": 0, "verdict": "complete", "prepared": {"user": 10, "synth": 20, "company": 1}, "spaces": [{"mounted": True} for _ in range(31)]},
    }


def test_margin_boundary_and_external_peak():
    sample = prepared_sample()
    qualification.validate_sample(sample)
    sample["peak_bytes"] += 1
    with pytest.raises(ValueError, match="75 percent"):
        qualification.validate_sample(sample)


@pytest.mark.parametrize("mutation", ["child-refusal", "incomplete", "short-pool", "unmounted", "oom", "missing-peak", "wrong-limit", "underreported"])
def test_process_exit_zero_cannot_qualify_bad_preparation_or_memory(mutation):
    sample = prepared_sample()
    if mutation == "child-refusal":
        sample["document"]["returncode"] = 1
    elif mutation == "incomplete":
        sample["document"]["verdict"] = "incomplete"
    elif mutation == "short-pool":
        sample["document"]["spaces"].pop()
    elif mutation == "unmounted":
        sample["document"]["spaces"][0]["mounted"] = False
    elif mutation == "oom":
        sample["memory_events"]["oom_kill"] = 1
    elif mutation == "missing-peak":
        sample["peak_bytes"] = 0
    elif mutation == "wrong-limit":
        sample["reported_memory"]["limit_bytes"] *= 2
    else:
        sample["reported_memory"]["peak_bytes"] = 190 << 20
    with pytest.raises(ValueError):
        qualification.validate_sample(sample)


def test_baseline_admission_removes_only_new_telemetry_and_margin_requirements():
    sample = prepared_sample()
    sample["document"]["prepared"] = qualification.BASELINE_COUNTS
    sample["reported_memory"] = None
    sample["peak_bytes"] = 128 << 20
    sample["limit_bytes"] = 128 << 20
    qualification.validate_sample(sample, require_telemetry=False, require_margin=False, expected_limit=128 << 20, expected_counts=qualification.BASELINE_COUNTS)
    sample["document"]["returncode"] = 1
    with pytest.raises(ValueError, match="did not complete"):
        qualification.validate_sample(sample, require_telemetry=False, require_margin=False, expected_limit=128 << 20, expected_counts=qualification.BASELINE_COUNTS)


def test_each_image_must_prepare_the_pool_its_own_keys_call_for():
    """The image under test prepares synth slots and the baseline the older agent kinds; neither passes for the other."""
    synth, older = prepared_sample(), prepared_sample()
    older["document"]["prepared"] = {"user": 10, "assistant": 10, "employee": 10, "company": 1}
    qualification.validate_sample(synth)
    with pytest.raises(ValueError, match="all 31 spaces"):
        qualification.validate_sample(older)
    with pytest.raises(ValueError, match="all 31 spaces"):
        qualification.validate_sample(synth, expected_counts=qualification.BASELINE_COUNTS)


def test_the_fixture_gives_both_images_a_pool_of_the_same_size_and_the_image_under_test_ignores_the_older_keys():
    """One .env feeds both images, so the memory readings compare like with like."""
    from pathlib import Path

    from app.gateway import storage_init
    from deerflow.spaces.provision import plan_counts

    environ = dict(line.split("=", 1) for line in qualification.fixture_env(Path("/srv/hartmesh-memory")))
    assert plan_counts(storage_init.parse_plan(environ)) == qualification.COUNTS
    older = {key: value for key, value in environ.items() if key.startswith("HARTMESH_AI_")}
    assert set(older) == {"HARTMESH_AI_ASSISTANTS_PER_USER", "HARTMESH_AI_EMPLOYEES", "HARTMESH_AI_ASSISTANT_STORAGE_GIB", "HARTMESH_AI_EMPLOYEE_STORAGE_GIB"}
    users = int(environ["HARTMESH_USERS"])
    assert sum(qualification.COUNTS.values()) == sum(qualification.BASELINE_COUNTS.values()) == users + users * int(older["HARTMESH_AI_ASSISTANTS_PER_USER"]) + int(older["HARTMESH_AI_EMPLOYEES"]) + 1 == 31
    # The image under test is unmoved by the older keys: the same plan with them removed.
    assert storage_init.parse_plan({key: value for key, value in environ.items() if key not in older}) == storage_init.parse_plan(environ)


@pytest.mark.parametrize("limit", [256 << 20, 384 << 20])
def test_service_extraction_retains_production_command_and_containment(tmp_path, monkeypatch, limit):
    import json

    service = {
        "privileged": True,
        "pid": "host",
        "network_mode": "none",
        "pids_limit": 64,
        "restart": "no",
        "command": ["prepare", "--at-start"],
        "entrypoint": ["uv", "run", "--no-sync", "python", "-m", "app.storage_init"],
        "mem_limit": str(limit),
        "memswap_limit": str(limit),
        "image": "old-image",
        "environment": {"PYTHONDONTWRITEBYTECODE": "1"},
    }
    expected = copy.deepcopy(service)
    expected["image"] = "new-image@sha256:" + "a" * 64
    monkeypatch.setenv("HARTMESH_USERS", "2")

    def render(*args, **kwargs):
        assert kwargs["env"]["HARTMESH_USERS"] == "10"
        return json.dumps({"services": {"storage-init": service}})

    monkeypatch.setattr(qualification, "command", render)
    (tmp_path / "env").write_text("HARTMESH_USERS=10\n", encoding="utf-8")
    if limit != 256 << 20:
        with pytest.raises(ValueError, match="memory limits differ"):
            qualification.profile_service(tmp_path / "compose.yaml", expected["image"], tmp_path / "env", "test-project")
    else:
        result = qualification.profile_service(tmp_path / "compose.yaml", expected["image"], tmp_path / "env", "test-project")
        assert result == {"name": "test-project", "services": {"storage-init": expected}}


def test_qualification_refuses_an_existing_deployment(monkeypatch, tmp_path):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(SystemExit):
        qualification.main(["--image", "unused", "--baseline-image", "unused", "--artifacts", str(tmp_path / "result")])


def test_command_failure_keeps_the_actual_tool_diagnostic(monkeypatch, capsys):
    failure = subprocess.CalledProcessError(1, ["docker", "compose", "create"], stderr="bind source path does not exist\n")

    def refused(*args, **kwargs):
        raise failure

    monkeypatch.setattr(qualification.subprocess, "check_output", refused)
    with pytest.raises(subprocess.CalledProcessError) as caught:
        qualification.command("docker", "compose", "create")
    assert caught.value is failure
    assert capsys.readouterr().err == "bind source path does not exist\n"


def test_recreation_arguments_are_accepted_by_actual_compose_cli(monkeypatch, tmp_path):
    if shutil.which("docker") is None or subprocess.run(["docker", "compose", "version"], capture_output=True).returncode:
        pytest.skip("Docker Compose CLI unavailable")

    class Parsed(Exception):
        pass

    def parse_without_creating(*args):
        # --help invokes the real option parser, without a daemon, container,
        # mount or storage effect. It rejects the former up-only --no-deps flag.
        result = subprocess.run([*args, "--help"], capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        raise Parsed

    monkeypatch.setattr(qualification, "command", parse_without_creating)
    with pytest.raises(Parsed):
        qualification.measure(tmp_path / "service.json", tmp_path, "fixture", recreate=True)


@pytest.mark.parametrize("mismatched", [False, True])
def test_mount_evidence_reads_protected_pool_and_checks_real_identity(monkeypatch, tmp_path, mismatched):
    import json

    slots = [{"mount_path": f"/protected/spaces/{index}.volume", "filesystem_uuid": f"fixture-uuid-{index}"} for index in range(31)]
    by_target = {row["mount_path"]: row["filesystem_uuid"] for row in slots}
    reads = []

    def protected_read(*args):
        if args[0] != "sudo":
            raise PermissionError("pool and loop metadata require host-root read authority")
        if args[1] == "cat":
            return json.dumps({"volumes": slots})
        target = args[args.index("--mountpoint") + 1]
        reads.append(target)
        return json.dumps({"filesystems": [{"target": target, "fstype": "ext4", "uuid": "another-filesystem" if mismatched else by_target[target]}]})

    monkeypatch.setattr(qualification, "command", protected_read)
    if mismatched:
        with pytest.raises(ValueError, match="does not match"):
            qualification.verify_mounts(tmp_path)
    else:
        qualification.verify_mounts(tmp_path)
        assert set(reads) == set(by_target) and len(reads) == 31


def test_failed_margin_retains_all_readings_and_never_passes_run(monkeypatch, tmp_path):
    import json

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("RUNNER_ENVIRONMENT", "github-hosted")
    exists, read_text = Path.exists, Path.read_text
    monkeypatch.setattr(Path, "exists", lambda path: False if path == Path("/srv/hartmesh-memory") else exists(path))
    monkeypatch.setattr(Path, "read_text", lambda path, *args, **kwargs: "always" if str(path) == "/sys/kernel/mm/transparent_hugepage/enabled" else read_text(path, *args, **kwargs))
    # No Docker, mounts or host writes: exercise admission/collection with
    # independent structured inputs. Only actual CI supplies native evidence.
    monkeypatch.setattr(qualification, "command", lambda *args: "fixture-source")
    monkeypatch.setattr(qualification, "profile_service", lambda *args, **kwargs: {"fixture": True})
    monkeypatch.setattr(qualification, "verify_mounts", lambda *args: None)
    events = []
    monkeypatch.setattr(qualification, "use_older_kinds", lambda data: events.append(("older-kinds", data)))

    def measured(compose_file, directory, name, **kwargs):
        events.append(("sample", name))
        sample = prepared_sample()
        sample["name"] = name
        if name == "candidate-empty-pool":
            sample["peak_bytes"] = 256 << 20
        elif name.startswith("baseline-"):
            sample["limit_bytes"] = 128 << 20
            sample["peak_bytes"] = 128 << 20
            sample["document"]["prepared"] = qualification.BASELINE_COUNTS
        return sample

    monkeypatch.setattr(qualification, "measure", measured)
    image = "example.invalid/backend@sha256:" + "a" * 64
    directory = tmp_path / "evidence"
    with pytest.raises(qualification.MemoryMarginExceeded, match="candidate-empty-pool"):
        qualification.main(["--image", image, "--baseline-image", image, "--artifacts", str(directory)])
    result = json.loads((directory / "result.json").read_text())
    assert result["passed"] is False
    assert result["margin_failures"] == ["candidate-empty-pool"]
    assert len(result["samples"]) == 16
    assert {row["name"] for row in result["samples"]} >= {"candidate-fresh-5", "candidate-restart-5", "baseline-fresh-5"}
    # The baseline leg starts from the older kinds, once, after every candidate sample, so no restart reads a rewritten pool.
    names = [value for kind, value in events if kind == "sample"]
    assert [kind for kind, _ in events].count("older-kinds") == 1
    turn = [kind for kind, _ in events].index("older-kinds")
    assert all(name.startswith("candidate-") for name in names[:turn]) and len(names[:turn]) == 11
    assert all(name.startswith("baseline-") for name in names[turn:])


def synth_inventory(synths=20):
    import json

    slots = [{"slot_id": f"{index:032x}", "kind": "user", "max_bytes": 1 << 30} for index in range(10)]
    slots += [{"slot_id": f"{100 + index:032x}", "kind": "synth", "max_bytes": 1 << 30} for index in range(synths)]
    slots.append({"slot_id": f"{900:032x}", "kind": "company", "max_bytes": 1 << 30})
    return json.dumps({"schema_version": 2, "volumes": slots}, sort_keys=True)


def test_the_baseline_reads_the_inventory_with_only_the_older_kinds_and_nothing_else_changed():
    import json

    document = json.loads(qualification.older_inventory_text(synth_inventory()))
    original = json.loads(synth_inventory())
    kinds = [entry["kind"] for entry in document["volumes"]]
    assert "synth" not in kinds and set(kinds) == {"user", "assistant", "employee", "company"}
    assert {kind: kinds.count(kind) for kind in set(kinds)} == qualification.BASELINE_COUNTS
    # Only the kind moves: identities, sizes and order are those the candidate prepared.
    assert [{**entry, "kind": None} for entry in document["volumes"]] == [{**entry, "kind": None} for entry in original["volumes"]]
    assert document["schema_version"] == 2


@pytest.mark.parametrize("synths", [0, 19, 21])
def test_an_inventory_without_the_candidates_twenty_synth_slots_is_not_passed_to_the_baseline(synths):
    with pytest.raises(ValueError, match="synth slots"):
        qualification.older_inventory_text(synth_inventory(synths))


def test_the_pool_is_rewritten_in_place_and_read_back(monkeypatch, tmp_path):
    written = []
    state = {"text": synth_inventory()}

    def read(*args):
        assert args[:2] == ("sudo", "cat") and args[2] == str(tmp_path / "spaces/inventory.v2.json")
        return state["text"].strip()

    def tee(argv, *, input, **kwargs):
        # In place through the host's root, so the file keeps its owner and mode.
        assert argv == ["sudo", "tee", str(tmp_path / "spaces/inventory.v2.json")] and kwargs["check"] is True
        written.append(input)
        state["text"] = input

    monkeypatch.setattr(qualification, "command", read)
    monkeypatch.setattr(qualification.subprocess, "run", tee)
    qualification.use_older_kinds(tmp_path)
    assert len(written) == 1 and '"synth"' not in written[0] and written[0].endswith("\n")
    # A write that did not land is a failed qualification, not a baseline that refuses its pool.
    state["text"] = synth_inventory()
    monkeypatch.setattr(qualification.subprocess, "run", lambda *a, **k: None)
    with pytest.raises(ValueError, match="was not rewritten"):
        qualification.use_older_kinds(tmp_path)


@pytest.mark.parametrize("code", [errno.ENOENT, errno.ENODEV])
@pytest.mark.parametrize("lifetime", ["running", "never-started", "different-container", "finished"])
def test_cgroup_retirement_requires_exact_completed_container(monkeypatch, code, lifetime):
    import json

    facts = {"Id": "owned-container", "State": {"Running": False, "FinishedAt": "2026-11-16T10:36:18Z"}}
    if lifetime == "running":
        facts["State"]["Running"] = True
    elif lifetime == "never-started":
        facts["State"]["FinishedAt"] = "0001-01-01T00:00:00Z"
    elif lifetime == "different-container":
        facts["Id"] = "another-container"
    monkeypatch.setattr(qualification, "command", lambda *args: json.dumps([facts]))
    assert qualification.cgroup_retired_after_exit("owned-container", OSError(code, "cgroup read raced exit")) is (lifetime == "finished")


def test_unrelated_cgroup_read_error_cannot_be_dismissed(monkeypatch):
    monkeypatch.setattr(qualification, "command", lambda *args: pytest.fail("permission failure is not teardown evidence"))
    assert qualification.cgroup_retired_after_exit("owned-container", PermissionError(errno.EACCES, "denied")) is False


@pytest.mark.skipif(not hasattr(os, "pidfd_open"), reason="Linux process identity handles")
def test_cgroup_retirement_uses_kernel_lifetime_before_docker_status():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    pidfd = None
    try:
        pidfd = os.pidfd_open(child.pid)
        for code in (errno.ENOENT, errno.ENODEV):
            assert not qualification.cgroup_disappeared_after_process_exit(pidfd, OSError(code, "cgroup disappeared"))
        child.terminate()
        child.wait(timeout=10)
        for code in (errno.ENOENT, errno.ENODEV):
            assert qualification.cgroup_disappeared_after_process_exit(pidfd, OSError(code, "cgroup disappeared"))
        assert not qualification.cgroup_disappeared_after_process_exit(pidfd, PermissionError(errno.EACCES, "not retirement"))
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=10)
        if pidfd is not None:
            os.close(pidfd)

"""The installed learning instructions and the operator's independent file checks."""

import hashlib
import json
import logging
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_app_config_reload import _reset_config_singletons, _stage_singleton_configs, _write_config_with_sections
from test_compose_tenant_bundle import CATALOG, TEMPLATE
from test_compose_tenant_bundle import render_config as render_config
from test_service_pack import pack as pack
from test_service_pack_routes import build, config
from test_service_pack_routes import fresh_snapshot as fresh_snapshot

from app.connections import cli, pack_report
from deerflow.config import app_config, prompt_pack
from deerflow.mcp.service_catalog import load_service_pack

LITERAL = " \n $TEST_PROMPT {tag} 指南 👩‍💻\n  "


def document(value=LITERAL, **extra):
    return json.dumps({"format": 1, "synth_memory_update": value, **extra}).encode()


def write(root, body):
    area = root / "prompts"
    area.mkdir(exist_ok=True)
    path = area / "prompts.json"
    path.write_bytes(body)
    return path


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b"\xff",
        b"[]",
        b'{"format":1}',
        b'{"format":1,"format":1,"synth_memory_update":"SECRET"}',
        document(42),
        document(format=True),
        document(format=1.0),
        document(format=2),
        document(SECRET=float("nan")),
        pytest.param(document(" " * 65536 + "SECRET"), id="oversized"),
        document(" \n "),
        document("\ud800"),
        document("\u2800"),
        document("\tSECRET"),
        document("SECRET\u0085"),
        document("SE\ue012CRET"),
        document("SECRET\u202e"),
        document("SE\u200bCRET"),
        document("SECRET\u2028"),
        document("SECRET" + "\u0300" * 9),
    ],
)
def test_bad_file_never_replaces_instructions(tmp_path, body, caplog):
    write(tmp_path, body)
    record = prompt_pack.read_prompts(tmp_path)
    assert record.invalid and not record.digest and record.problems
    assert "SECRET" not in str(record.lines()) + caplog.text
    for legacy in (True, False):
        assert prompt_pack.select_synth_prompt(config(tmp_path), legacy=legacy) == (None if legacy else "")


@pytest.mark.parametrize("kind", ["file", "folder", "external-file", "external-folder", "hard", "fifo", "unreadable", "closed", "directory"])
def test_unsafe_files_do_not_affect_connections(pack, tmp_path, kind):
    before = load_service_pack(pack).report
    path = write(pack, document())
    if kind in {"file", "folder", "external-file", "external-folder"}:
        link = path if kind.endswith("file") else path.parent
        base = tmp_path if kind.startswith("external") else pack
        link.symlink_to(link.rename(base / ".SECRET"))
    elif kind == "hard":
        (tmp_path / "SECRET").hardlink_to(path)
    elif kind == "fifo":
        path.unlink()
        os.mkfifo(path)
    elif kind == "unreadable":
        path.chmod(0)
    elif kind == "closed":
        path.parent.chmod(0o100)
    else:
        path.unlink()
        path.mkdir()
    try:
        record = prompt_pack.read_prompts(pack)
        assert record.invalid and not record.digest and record.problems
        assert "SECRET" not in str(record.lines())
        assert load_service_pack(pack).report == before
    finally:
        if kind == "closed":
            path.parent.chmod(0o700)


def test_absence(tmp_path):
    (tmp_path / "empty/prompts").mkdir(parents=True)
    for root in (None, tmp_path / "missing", tmp_path, tmp_path / "empty"):
        record = prompt_pack.read_prompts(root)
        assert "absent" in record.lines()[0] and not record.invalid and not record.problems
        assert prompt_pack.select_synth_prompt(config(root), legacy=False) == ""
        assert prompt_pack.select_synth_prompt(config(root), legacy=True) is None


def test_documented_example(tmp_path):
    guide = Path(__file__).resolve().parents[2] / "docs/guide/synth-memory-prompt.md"
    example = guide.read_text(encoding="utf-8").split("```json\n", 1)[1].split("\n```", 1)[0]
    write(tmp_path, example.encode())
    assert "Follow the saved brief first" in prompt_pack.select_synth_prompt(config(tmp_path), legacy=True)


def test_renderer_resolves_only_the_configured_root(pack, render_config, monkeypatch):
    monkeypatch.setenv("EXAMPLE_PACK", str(pack))
    monkeypatch.setenv("TEST_PROMPT", "UNRELATED")
    file = write(pack, document("$TEST_PROMPT"))
    lines = render_config.pack_report({"product_pack": {"path": "$EXAMPLE_PACK"}})[2]
    assert hashlib.sha256(file.read_bytes()).hexdigest() in str(lines)
    assert "UNRELATED" not in str(lines)


@pytest.fixture
def installation(tmp_path, monkeypatch):
    _stage_singleton_configs(tmp_path, monkeypatch, middlewares=[])
    try:
        yield tmp_path / "config.yaml"
    finally:
        _reset_config_singletons()


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("missing", ["O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK", "supports_dir_fd", "supports_follow_symlinks", "not_implemented"])
def test_startup_without_safe_file_access(tmp_path, caplog, monkeypatch, installation, legacy, missing):
    platform = SimpleNamespace(**vars(os))
    monkeypatch.setattr(prompt_pack, "os", platform)
    if missing == "not_implemented":

        def unsupported(*args, **kwargs):
            raise NotImplementedError("SECRET")

        platform.open = unsupported
        platform.supports_dir_fd = {unsupported, os.stat}
    elif missing.startswith("supports_"):
        setattr(platform, missing, set())
    else:
        monkeypatch.delattr(platform, missing, raising=False)
    monkeypatch.setattr(prompt_pack, "_read", lambda *args: pytest.fail("unsafe read"))
    assert not prompt_pack.read_prompts(tmp_path).problems
    (tmp_path / "prompts").mkdir()
    assert not prompt_pack.read_prompts(tmp_path).problems
    write(tmp_path, document("SECRET"))
    memory = {"backend_config": {"prompts_dir": "SECRET"} if legacy else {}}
    _write_config_with_sections(installation, {"product_pack": {"path": str(tmp_path)}, "memory": memory})
    caplog.set_level(logging.INFO, logger=prompt_pack.__name__)
    settings = app_config.get_app_config()
    assert prompt_pack.select_synth_prompt(settings, legacy=legacy) == (None if legacy else "")
    record = prompt_pack.installed(str(tmp_path))
    assert record.invalid and not record.digest
    log = "\n".join(r.message for r in caplog.records if r.name == prompt_pack.__name__)
    assert record.problems[0] in log
    assert ("migration" in log) == legacy
    assert all(secret not in log + str(record.lines()) for secret in ("SECRET", str(tmp_path)))


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("manager", ["deermem", "deerflow.agents.memory.backends.deermem.deer_mem:DeerMem"])
def test_startup_freezes_selection_until_restart(tmp_path, caplog, monkeypatch, legacy, manager, installation):
    monkeypatch.setenv("TEST_PROMPT", "EXPANDED")
    caplog.set_level(logging.INFO, logger=prompt_pack.__name__)
    memory = {"manager_class": manager, "backend_config": {"prompts_dir": "SECRET"} if legacy else {}}
    _write_config_with_sections(installation, {"product_pack": {"path": str(tmp_path)}, "memory": memory})
    for original, next_body, expected, source in [
        (b"{", document(), None if legacy else "", "legacy" if legacy else "bundled"),
        (document(), b"{", LITERAL, "pack"),
        (b"{", document(), None if legacy else "", "legacy" if legacy else "bundled"),
    ]:
        prompt_pack.installed.cache_clear()
        caplog.clear()
        write(tmp_path, original)
        app_config.get_app_config()
        write(tmp_path, next_body)
        settings = app_config.reload_app_config()
        assert prompt_pack.select_synth_prompt(settings, legacy=legacy) == expected
        log = "\n".join(r.message for r in caplog.records if r.name == prompt_pack.__name__)
        assert log.count(f"selected {source}") == 1
        assert ("migration" in log) == (expected is None)
        assert all(secret not in log for secret in ("SECRET", "EXPANDED", "TEST_PROMPT", str(tmp_path)))
        app_config.reset_app_config()


@pytest.mark.parametrize("installed_valid", [True, False])
def test_same_report_for_installed_and_candidate(pack, tmp_path, render_config, capsys, monkeypatch, installed_valid):
    candidate = shutil.copytree(pack, tmp_path / "next")
    baseline = load_service_pack(pack, verification=True).report
    valid, invalid = (pack, candidate) if installed_valid else (candidate, pack)
    file = write(valid, document(PRIVATE_FIELD="undisclosed"))
    write(invalid, document("\tPRIVATE_TEXT"))
    service = build(None, pack)
    assert service.catalog.report == baseline
    monkeypatch.setattr(cli, "_load_service", lambda: service)
    monkeypatch.setattr(cli, "_OPERATOR_DIRECTORY", tmp_path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://deerflow:x@postgres:5432/deerflow")
    monkeypatch.setenv("DEER_FLOW_STREAM_BRIDGE_REDIS_URL", "redis://:x@redis:6379/0")
    monkeypatch.setenv("HARTMESH_LOCAL_PASSWORDS", "allowed")
    monkeypatch.setenv("HARTMESH_LOCAL_REGISTRATION", "closed")
    template = tmp_path / "sample.yaml"
    doc = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))

    def check(root, *, broken=False):
        capsys.readouterr()
        args = ["--candidate", str(root)] if root == candidate else []
        assert cli.main(["pack", *args]) == 0
        cn = capsys.readouterr().out
        report = json.loads(cn)["pack"]
        assert report["verdict"] == ("attention" if broken or root == invalid else "clean")
        lines = report["prompts"]
        if root == valid:
            assert hashlib.sha256(file.read_bytes()).hexdigest() in lines[0]
            assert "valid" in lines[0] and "unknown field" in str(lines)
        else:
            assert "invalid" in lines[0] and "sha256" not in str(lines)
        assert "prompts_dir" in str(lines) and "bundled" in str(lines)
        assert pack_report.main([str(root), "--name-today", "Example Assist"]) == int(broken or root == invalid)
        standalone = capsys.readouterr().out
        doc["product_pack"] = {"path": str(root)}
        template.write_text(yaml.safe_dump(doc), encoding="utf-8")
        assert render_config.main(["--template", str(template), "--catalog", str(CATALOG), "--check"]) == 0
        rendered = capsys.readouterr().out
        for line in lines:
            assert line in standalone.splitlines() and line in rendered.splitlines()
        for secret in ("PRIVATE_FIELD", "PRIVATE_TEXT", "undisclosed", "TEST_PROMPT"):
            assert secret not in cn + standalone + rendered
        return report

    first = check(pack)
    second = check(candidate)
    assert first["digest"] == second["digest"] == baseline.digest
    if valid == candidate:
        file.write_bytes(document("SECOND", PRIVATE_FIELD="undisclosed"))
        changed = check(candidate)
        assert changed["prompts"] != second["prompts"]
        assert dict(changed, prompts=second["prompts"]) == second
        (candidate / "connections/connections.json").write_text("{", encoding="utf-8")
        assert check(candidate, broken=True)["prompts"] == changed["prompts"]
        assert prompt_pack.select_synth_prompt(config(candidate), legacy=True) == "SECOND"

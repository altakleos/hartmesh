"""The offline report checks just the proposed policy in this directory."""

import hashlib
import json
import logging
import os

import pytest
from test_service_pack import pack as pack
from test_team_policy import table, with_notes, with_responses

from app.connections import pack_report
from deerflow.mcp.service_catalog import load_service_pack


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def install(pack, data):
    path = pack / "access" / "teams.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=4), encoding="utf-8")
    return path


def check(pack, capsys, expected, status=0, *args):
    assert pack_report.main([str(pack), "--name-today", "Example Assist", *args]) == status
    out, err = capsys.readouterr()
    assert "PRIVATE" not in out + err
    assert f"access/teams.json: {expected}" in out
    assert "permissions unchanged" in out
    return out


@pytest.mark.skipif(os.name != "posix", reason="Descriptor-relative reads required")
def test_complete_third_format(pack, capsys):
    data = with_notes(change_note={"member": True}, remove_note={"manager": False})
    install(pack, data)
    check(pack, capsys, f"valid format 3, sha256 {digest(data)}")
    del data["actions"]["remove_note"]["manager"]
    install(pack, data)
    check(pack, capsys, "invalid", 1)


@pytest.mark.skipif(os.name != "posix", reason="Descriptor-relative reads required")
def test_complete_second_format(pack, capsys):
    data = with_responses(accept_work={"member": False})
    install(pack, data)
    check(pack, capsys, f"valid format 2, sha256 {digest(data)}")
    del data["actions"]["answer"]
    install(pack, data)
    check(pack, capsys, "invalid", 1)


@pytest.mark.skipif(os.name != "posix", reason="Descriptor-relative reads required")
def test_independent_of_label_and_service_catalogue(pack, tmp_path, capsys):
    old = load_service_pack(pack).report
    check(pack, capsys, "absent")
    data = table(add={"member": True})
    file = install(pack, data)
    file.with_name("PRIVATE.json").write_text("{}", encoding="utf-8")
    expected = f"valid format 1, sha256 {digest(data)}"
    out = check(pack, capsys, expected)
    assert "unexpected" in out and "ignored" in out
    assert load_service_pack(pack).report == old
    file.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    (pack / "pack.json").write_text('{"format":2,"revision":"later"}', encoding="utf-8")
    out = check(pack, capsys, expected)
    assert old.digest in out
    (pack / "connections/connections.json").write_text("{", encoding="utf-8")
    assert "connections/connections.json" in check(pack, capsys, expected, 1)
    assert "incomplete" in check(pack / "absent", capsys, "invalid", 1)


def test_absence_is_harmless_without_safe_open(tmp_path, monkeypatch):
    from deerflow.access.team_pack import read_proposal

    monkeypatch.setattr(os, "supports_dir_fd", set())
    assert not read_proposal(tmp_path).fault
    install(tmp_path, table())
    report = read_proposal(tmp_path)
    assert report.fault and not report.policy


def test_bad_configuration_stays_private(tmp_path, monkeypatch, capsys, caplog):
    from app import team_policy

    path = tmp_path / "PRIVATE.yaml"
    path.write_text("database: {backend: PRIVATE}", encoding="utf-8")
    monkeypatch.setenv("DEER_FLOW_CONFIG_PATH", str(path))
    level = logging.root.manager.disable
    try:
        assert team_policy.main([]) == 1
        output = capsys.readouterr()
        assert "database" in output.err and "PRIVATE" not in output.out + output.err + caplog.text
        assert logging.root.manager.disable == level
    finally:
        logging.disable(level)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"PRIVATE",
        b"\xff",
        b'{"version":1,"version":1}',
        json.dumps({**table(), "version": 2}).encode(),
        json.dumps(table(rename={"member": "PRIVATE"})).encode(),
        json.dumps(table(add={"PRIVATE": True})).encode(),
        json.dumps(table()).replace(', "member": false', "", 1).encode(),
        pytest.param(json.dumps(table()).encode().ljust(16385), id="oversize"),
    ],
    ids=["empty", "bad-json", "utf8", "duplicate", "version", "string", "extra", "missing", "oversize"],
)
def test_unusable_policy_stays_local(pack, capsys, body):
    before = load_service_pack(pack).report
    file = install(pack, table())
    file.write_bytes(body)
    assert before.digest in check(pack, capsys, "invalid", 1)
    assert load_service_pack(pack).report == before


@pytest.mark.skipif(os.name != "posix", reason="POSIX file types")
@pytest.mark.parametrize("kind", ["missing", "directory", "fifo", "file", "area", "root", "parent", "hard", "unreadable", "closed"])
def test_present_area_must_be_readable_and_complete(pack, capsys, tmp_path, kind):
    path = install(pack, table())
    if kind in {"missing", "directory", "fifo"}:
        path.unlink()
        if kind == "directory":
            path.mkdir()
        elif kind == "fifo":
            os.mkfifo(path)
    elif kind in {"file", "area", "root", "parent"}:
        if kind == "parent":
            link = tmp_path / "alias"
            link.symlink_to(pack.parent, target_is_directory=True)
            pack = link / pack.name
        else:
            entry = {"file": path, "area": path.parent, "root": pack}[kind]
            moved = tmp_path / "saved"
            entry.rename(moved)
            entry.symlink_to(moved, target_is_directory=kind != "file")
    elif kind == "hard":
        os.link(path, tmp_path / "saved")
    else:
        entry = path if kind == "unreadable" else path.parent
        mode = entry.stat().st_mode
        entry.chmod(0)
    try:
        check(pack, capsys, "invalid", 1)
    finally:
        if kind in {"unreadable", "closed"}:
            entry.chmod(mode)

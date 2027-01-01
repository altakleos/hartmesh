"""Exercise provider rules without making network requests."""

import json

import pytest
from _recovery_fields import arguments, pack
from support.provider_app import build, write_pack
from test_service_actions import sessions  # noqa: F401

from app.connections import pack_report
from deerflow.mcp.recovery_fields import values
from deerflow.mcp.tool_descriptions import classify, parse_descriptions


def operation(raw):
    return classify(parse_descriptions(raw, "post"), "send", arguments()).operation


def test_legacy_hash_and_qualified_comparison():
    raw = pack()
    send = raw["tools"]["send"]
    recovery = send.pop("recovery")
    assert parse_descriptions(raw, "post").coverage == "5a3b69447cf52da9f782d8f5266a4fb193fc04b3c6b9cfd8d1867ac75cdbaafc"
    send.update(recovery=recovery, trust="internal")
    first = parse_descriptions(raw, "post")
    recovery["retry"]["seconds"] = 1
    second = parse_descriptions(raw, "post")
    assert first.coverage != second.coverage and first.trust != second.trust
    del recovery["status"], recovery["targets"], recovery["work"]
    assert operation(raw).recovery.retry.seconds == 1


def test_pack_reload(tmp_path, sessions, capsys):  # noqa: F811
    service = "fern-calendar"
    raw = pack(service)
    root = write_pack(tmp_path / "pack")
    path = root / "connections/tool-descriptions" / f"{service}.json"
    path.parent.mkdir()

    def reload():
        path.write_text(json.dumps(raw), encoding="utf-8")
        return build(root, sessions)

    def read(app):
        return classify(app.catalog.descriptions[service], "send", arguments()).operation

    tool = raw["tools"]["send"]
    rule = tool.pop("recovery")
    old = reload()
    assert read(old).recovery is None
    tool["recovery"] = rule
    first = reload()
    assert first.pack()["verdict"] == "clean"
    assert first.catalog.report.digest != old.catalog.report.digest
    assert old.pack(first.catalog)["description_changes"] == [f"{service}: tool coverage changed"]
    rule["retry"]["field"] = "other"
    second = reload()
    assert first.pack(second.catalog)["description_changes"] == [f"{service}: tool coverage changed"]
    assert read(second).recovery.retry.field == "other" and read(first).recovery.retry.field == "key"
    del rule["work"]
    assert read(reload()).recovery.work == ()
    rule["status"]["field"] = "private-marker"
    bad = reload()
    assert bad.pack()["verdict"] == first.pack(bad.catalog)["verdict"] == "attention"
    assert pack_report.main([str(root)]) != 0
    assert "private-marker" not in capsys.readouterr().out
    del tool["recovery"]
    assert reload().catalog.report.digest == old.catalog.report.digest
    assert pack_report.main([str(root)]) == 0


def test_only_complete_terminal_results():
    raw = pack()
    status = operation(raw).recovery.status
    assert status.settle("id", {"state": "done", "attempt": "id"}) == "success"
    failure = {"attempt": "id", "state": "void"}
    assert status.settle("id", failure) == "failure"
    for response in [None, {}, {"attempt": "id"}, {"state": "void"}, {**failure, "more": True}, {**failure, "attempt": "other"}, {**failure, "state": "pending"}]:
        assert status.settle("id", response) == "unknown"
    spec = raw["tools"]["send"]["recovery"]
    spec["status"]["failure"] = {"state": 1}
    current = operation(raw).recovery.status
    assert current.settle("id", failure) == "unknown"
    assert current.settle("id", {**failure, "state": True}) == "unknown"
    assert current.settle("id", {**failure, "state": 1}) == "failure"
    del spec["status"]
    assert operation(raw).recovery.status is None
    assert status.settle("id", failure) == "failure"


def test_nested_paths_and_independent_rules():
    raw = pack()
    send = raw["tools"]["send"]
    recovery = send["recovery"]
    del recovery["retry"]
    send["fields"]["work"]["items"] = {"type": "object", "role": "data", "fields": {"ids": {"type": "array", "role": "data", "items": {"type": "string", "role": "reference"}}}}
    recovery["work"] = ["work.ids"]
    args = {**arguments(), "cc": ["a", "a"], "work": [{"ids": ["one", "two"]}, {"ids": ["three"]}]}
    rule = classify(parse_descriptions(raw, "post"), "send", args).operation.recovery
    assert rule.retry is None and rule.status.tool == "status"
    assert values(args, rule.work) == ("one", "two", "three")
    assert values(args, rule.targets) == ("reader", "a", "a")
    for missing in [None, [{}], [{"ids": ["one", ""]}], [{"ids": [True]}]]:
        with pytest.raises(ValueError):
            values({**args, "work": missing}, rule.work)
    for overflow in [["x"] * 256, ["x" * 1025]]:
        with pytest.raises(ValueError):
            values({**args, "bcc": overflow}, rule.targets)


@pytest.mark.parametrize(
    "change",
    [
        {"effect": ""},
        {"work": ["work", "work"]},
        {"work": ["text"]},
        {"work": ["work.missing"]},
        {"targets": ["to", "cc"]},
        {"retry": {"field": "text", "seconds": 1}},
        {"retry": {"field": "key", "seconds": True}},
        {"retry": {"field": "other", "seconds": 0}},
        {"allow": True},
        {"status": None},
    ],
)
def test_faults_are_local(change):
    raw = pack()
    raw["tools"]["send"]["recovery"].update(change)
    rules = parse_descriptions(raw, "post")
    assert classify(rules, "send", arguments()).status == "faulty"
    assert list(rules.tools) == ["inspect", "status"]


@pytest.mark.parametrize("change", [{"tool": "send"}, {"tool": "missing"}, {"tool": "inspect"}, {"failure": {"state": "done"}}, {"success": {"attempt": "x"}}, {"success": {}}])
def test_unusable_check(change):
    raw = pack()
    raw["tools"]["send"]["recovery"]["status"].update(change)
    assert operation(raw) is None


def test_incompatible_status_discards_sibling_variants_only():
    raw = pack()
    tools = raw["tools"]
    tools["send"] = {"selector": "mode", "variants": [{"value": 0, "effect": "send", "fields": {}}, {"value": 1, **tools["send"]}]}
    tools["status"]["fields"]["attempt"]["required"] = False
    rules = parse_descriptions(raw, "post")
    assert rules.faults[0].field == "variants[1].recovery.status"
    assert classify(rules, "send", {"mode": 0}).status == "faulty"
    assert classify(rules, "status", {}).status == "matched"

"""Offline catalogue reloads and structural checks against final inputs."""

import json

import pytest
from _attachment_fields import arguments, inline, pack, revision
from support.provider_app import build, write_pack
from test_service_actions import sessions  # noqa: F401

from app.connections import pack_report
from deerflow.mcp.attachment_fields import extract
from deerflow.mcp.tool_descriptions import classify, parse_descriptions


def part(raw):
    return raw["tools"]["send"]["fields"]["files"]["items"]


def test_reload_and_compare(tmp_path, sessions, capsys):  # noqa: F811
    service = "fern-calendar"
    root = write_pack(tmp_path / "pack")
    raw = pack(service)
    path = root / "connections/tool-descriptions" / f"{service}.json"
    path.parent.mkdir()

    def reload():
        path.write_text(json.dumps(raw), encoding="utf-8")
        return build(root, sessions)

    def read(app):
        args = arguments(revision())
        return extract(classify(app.catalog.descriptions[service], "send", args).operation, args)

    delivery = part(raw).pop("delivery")
    old = reload()
    assert old.pack()["verdict"] == "clean"
    with pytest.raises(ValueError):
        read(old)
    part(raw)["delivery"] = delivery
    pinned = reload()
    assert pinned.pack()["verdict"] == "clean"
    assert read(pinned)[0].contract == "pinned-v1"
    assert pinned.catalog.report.digest != old.catalog.report.digest
    assert old.pack(pinned.catalog)["description_changes"] == [f"{service}: tool coverage changed"]
    delivery.pop("contract")
    delivery["metadata"].append(delivery.pop("revision"))
    moving = reload()
    assert read(moving)[0].kind == "mutable"
    assert read(pinned)[0].kind == "revision"
    assert moving.pack(pinned.catalog)["description_changes"] == [f"{service}: tool coverage changed"]
    delivery["encoding"] = "unsupported-secret"
    bad = reload()
    assert bad.pack()["verdict"] == pinned.pack(bad.catalog)["verdict"] == "attention"
    assert pack_report.main([str(root)]) != 0
    assert "unsupported-secret" not in capsys.readouterr().out
    assert classify(bad.catalog.descriptions[service], "inspect", {}).status == "matched"
    del part(raw)["delivery"]
    assert reload().catalog.report.digest == old.catalog.report.digest
    assert pack_report.main([str(root)]) == 0


@pytest.mark.parametrize("patch", [{"name": "item"}, {"metadata": []}, {"content": "unknown"}, {"contract": None}, {"encoding": "hex"}, {"metadata": [{}]}, {"safe": True}])
def test_invalid_mapping(patch):
    raw = pack()
    part(raw)["delivery"].update(patch)
    rules = parse_descriptions(raw, "post")
    assert classify(rules, "send", arguments()).status == "faulty"
    assert list(rules.tools) == ["inspect"]


def test_lists_and_links():
    raw = pack()
    fields = raw["tools"]["send"]["fields"]
    fields["groups"] = {"role": "data", "type": "array", "items": {"role": "data", "type": "object", "fields": {"files": fields.pop("files")}}}
    rules = parse_descriptions(raw, "post")
    args = {"text": "https://example.org/item", "to": "reader", "groups": []}
    operation = classify(rules, "send", args).operation
    assert extract(operation, args) == ()
    args["groups"] = [{"files": [inline(b""), revision()]}, {"files": [inline(b"\xff"), revision(revision=None)]}]
    parts = extract(operation, args)
    assert [p.kind for p in parts] == ["inline", "revision", "inline", "mutable"]
    assert parts[0].content == b"" and parts[2].content == b"\xff"
    assert "doc" not in repr(parts)
    args["groups"][1]["files"][0]["extra"] = True
    assert classify(rules, "send", args).status == "malformed"
    with pytest.raises(ValueError):
        extract(operation, args)


def test_empty_list_needs_one_known_path_and_explicit_default():
    raw = pack()
    fields = raw["tools"]["send"]["fields"]
    files = fields["files"]
    files.update(required=False, nullable=True)
    args = {"to": "reader", "text": "hello"}

    def read(inputs):
        return extract(classify(parse_descriptions(raw, "post"), "send", inputs).operation, inputs)

    with pytest.raises(ValueError):
        read(args)
    files["default"] = []
    assert read(args) == ()
    with pytest.raises(ValueError):
        read({**args, "files": None})
    fields["other"] = files
    with pytest.raises(ValueError):
        read(args)
    del fields["other"], files["items"]["delivery"]
    with pytest.raises(ValueError):
        read(arguments())
    del fields["files"]
    with pytest.raises(ValueError):
        read(args)


def test_exact_variant_and_mapping_coverage():
    raw = pack()
    send = raw["tools"]["send"]
    send.update(value=True, trust="internal")
    raw["tools"]["send"] = {"selector": "mode", "variants": [send]}
    rules = parse_descriptions(raw, "post")
    args = {**arguments(revision()), "mode": True}
    assert extract(classify(rules, "send", args).operation, args)[0].revision == "a"
    assert classify(rules, "send", {**args, "mode": 1}).status == "malformed"
    with pytest.raises(ValueError):
        extract(classify(rules, "send", args).operation, {**args, "mode": 1})
    send["fields"]["files"]["items"]["delivery"]["contract"] = "new"
    changed = parse_descriptions(raw, "post")
    assert rules.coverage != changed.coverage and rules.trust != changed.trust


@pytest.mark.parametrize("value", [{**revision(), **inline(b"a")}, {**revision(), "item": ""}, {**inline(b"a"), "revision": "a"}, {**inline(b"a"), "name": ""}])
def test_no_ambiguous_source(value):
    assert classify(parse_descriptions(pack(), "post"), "send", arguments(value)).status == "malformed"


@pytest.mark.parametrize("data", ["AA", "AA=== ", "AA==\n", "AB==", "-_8=", "éAAA", "A==="])
def test_only_canonical_base64(data):
    args = arguments({**inline(b"a"), "data": data})
    with pytest.raises(ValueError):
        extract(classify(parse_descriptions(pack(), "post"), "send", args).operation, args)


def test_limits(monkeypatch):
    from deerflow.mcp import attachment_fields

    monkeypatch.setattr(attachment_fields, "MAX_BYTES", 2)
    rules = parse_descriptions(pack(), "post")
    operation = classify(rules, "send", arguments()).operation
    assert len(extract(operation, arguments(inline(b"ab")))) == 1
    for args in [arguments(inline(b"a"), inline(b"ab")), arguments(inline(b"abc")), arguments(*[revision()] * 65)]:
        with pytest.raises(ValueError):
            extract(operation, args)

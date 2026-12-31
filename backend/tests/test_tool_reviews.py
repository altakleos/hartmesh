"""Review declarations only change presentation and evidence."""

import json
from copy import deepcopy

import pytest
from support.provider_app import build, write_pack
from test_service_actions import sessions  # noqa: F401

from app.connections import pack_report
from deerflow.mcp.service_catalog import load_service_pack

SERVICE = "fern-calendar"
TOOL = {"name": "inspect", "description": "search", "inputSchema": {"type": "object", "properties": {"description": {"type": "string", "description": "nested"}}}}
NEW = {**TOOL, "description": "different"}


def record(root, tools=None):
    from deerflow.mcp.tool_reviews import service_identity

    identity = service_identity(load_service_pack(root).entry(SERVICE))
    return {"version": 1, "service": SERVICE, "identity": identity, "tools": tools if tools is not None else {"inspect": {"approved": [TOOL, NEW]}}}


def write(root, data):
    path = root / "connections" / "tool-reviews" / (SERVICE + ".json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_installed_candidate_and_offline(tmp_path, sessions, capsys):  # noqa: F811
    from deerflow.mcp.tool_reviews import version

    root = write_pack(tmp_path / "pack")
    old = build(root, sessions)
    data = record(root)
    path = write(root, data)
    new = build(root, sessions)
    assert new.catalog.report.digest != old.catalog.report.digest
    assert new.catalog.entries() == old.catalog.entries()
    assert new.pack()["verdict"] == "clean"
    assert pack_report.main([str(root)]) == 0
    assert set(new.catalog.reviews[SERVICE]["inspect"].approved) == {version(TOOL), version(NEW)}
    data["tools"]["inspect"]["approved"].pop()
    write(root, data)
    assert "withdrawn" in str(new.pack(load_service_pack(root))["review_changes"])
    data["tools"]["other"] = {"approved": [TOOL], "use": "secret-invalid-selection"}
    write(root, data)
    bad = build(root, sessions)
    assert bad.pack()["verdict"] == new.pack(bad.catalog)["verdict"] == "attention"
    assert set(bad.catalog.reviews[SERVICE]) == {"inspect"}
    assert pack_report.main([str(root)]) == 1
    assert "secret-invalid-selection" not in capsys.readouterr().out
    path.unlink()
    assert load_service_pack(root).report.digest == old.catalog.report.digest


@pytest.mark.parametrize("fault", ["identity", "service", "version", "path", "large", "duplicate", "double", "missing", "bad"])
def test_bad_data_keeps_service(tmp_path, fault):
    root = write_pack(tmp_path / "pack")
    control = load_service_pack(root)
    data = record(root)
    if fault in data:
        data[fault] = True
    if fault == "double":
        data["tools"]["inspect"]["approved"].append(TOOL)
    if fault == "missing":
        data["tools"]["inspect"]["use"] = "0" * 64
    if fault == "bad":
        data["tools"]["inspect"]["approved"] = [{"name": "inspect"}]
    path = write(root, data)
    if fault == "path":
        path.unlink()
        path.symlink_to(tmp_path / "outside")
    if fault == "large":
        path.write_bytes(b" " * (4 * 1024**2) + b"{}")
    if fault == "duplicate":
        path.write_text('{"extra":0,"extra":1}', encoding="utf-8")
    current = load_service_pack(root)
    assert current.review_faults and current.report.problems
    assert not current.reviews.get(SERVICE)
    assert control.entries() == current.entries()


def test_only_schema_prose():
    from deerflow.mcp.tool_reviews import version, wording_only

    approved = deepcopy(TOOL)
    schema = approved["inputSchema"]
    schema["properties"]["description"]["default"] = {"description": 0}
    schema["items"] = {"properties": {"a": {"description": "retired"}}}
    offered = deepcopy(approved)
    offered.pop("description")
    offered["inputSchema"]["items"]["properties"]["a"].pop("description")
    offered["inputSchema"]["description"] = "added"
    assert version(approved) != version(offered)
    assert wording_only(approved, offered)
    for change in [{"required": ["description"]}, {"extra": {"description": "text"}}, {"enum": [{"description": "text"}]}, {"properties": {}}, {"properties": {"description": {"description": "text"}}}]:
        assert not wording_only(approved, {**offered, "inputSchema": {**offered["inputSchema"], **change}})
    for field in ("outputSchema", "permissions", "annotations", "operation", "_meta"):
        assert not wording_only(approved, {**offered, field: {"description": "text"}})
    for value in (False, 0.0, None):
        offered["inputSchema"]["properties"]["description"]["default"]["description"] = value
        assert not wording_only(approved, offered)


def test_large_catalogue_and_destination_change(tmp_path):
    from deerflow.mcp.tool_reviews import presentations, version

    root = write_pack(tmp_path / "pack")
    definitions = [{**TOOL, "name": f"inspect{i}"} for i in range(400)]
    tools = {item["name"]: {"approved": [item], "use": version(item)} for item in definitions}
    data = record(root, tools)
    path = write(root, data)
    catalog = load_service_pack(root)
    assert not catalog.review_faults and len(catalog.reviews[SERVICE]) == 400
    offered = [{**item, "description": "revised"} for item in definitions]
    updates = presentations(catalog, catalog.entry(SERVICE), offered, True, None)
    assert len(updates) == 400 and all(p.replacement["description"] == "search" for p in updates.values())
    address = path.parents[1] / "services" / path.name
    changed = json.loads(address.read_bytes())
    changed["mcp_url"] = "https://changed.example.test/mcp"
    address.write_text(json.dumps(changed), encoding="utf-8")
    restored = load_service_pack(root)
    assert restored.entry(SERVICE) and restored.review_faults and not restored.reviews


def test_listing_budget_is_shared_by_pages():
    from deerflow.mcp.tool_reviews import MAX_BYTES, Listing

    listing = Listing()
    assert listing.extend([TOOL]) and listing.tools == [TOOL]
    assert not listing.extend([{**TOOL, "other": "." * MAX_BYTES}])
    assert not listing.tools
    assert not listing.extend([NEW]) and not listing.tools

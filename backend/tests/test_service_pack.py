"""Contract checks for operator-supplied service catalogue snapshots."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from deerflow.mcp.service_catalog import load_service_pack

EXAMPLE = Path(__file__).resolve().parents[2] / "deploy" / "compose" / "examples" / "product"


@pytest.fixture
def pack(tmp_path):
    return shutil.copytree(EXAMPLE, tmp_path / "product")


def test_example_pack_and_digest(pack):
    catalogue = load_service_pack(pack)
    assert catalogue.report.state == "ready"
    assert catalogue.report.revision == "fixture-1"
    assert [entry.id for entry in catalogue.entries()] == ["sample-mail"]
    assert len(catalogue.valid_entries()) == 9
    assert catalogue.report.problems == (
        "product pack: 1 file is not part of the pack",
        "product pack: connections/clients/sample-board.json: guide: missing for a client set up by hand",
    )
    files = sorted(path for path in pack.rglob("*") if path.relative_to(pack).parts[0] == "connections" and path.suffix in {".json", ".png"})
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(pack).as_posix().encode() + b"\x00")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    assert catalogue.report.digest == digest.hexdigest()[:12]
    picture = catalogue.picture("sample-mail")
    assert picture.media_type == "image/png"
    assert picture.token == hashlib.sha256(picture.path.read_bytes()).hexdigest()[:8]
    assert catalogue.picture("sample-desk") is None
    assert load_service_pack(pack, verification=True).picture("sample-desk") is not None


@pytest.mark.parametrize("content", ['{"format":2}', '{"format":1,"format":1}', "[]", '{"format":1,}'])
def test_unreadable_index(pack, content):
    (pack / "connections/connections.json").write_text(content, encoding="utf-8")
    catalogue = load_service_pack(pack, verification=True)
    assert catalogue.report.state == "unreadable"
    assert len(catalogue.report.problems) == 1
    assert catalogue.valid_entries() == ()


def test_a_broken_entry_and_a_bad_text_are_isolated(pack):
    pay = pack / "connections" / "services" / "sample-pay.json"
    service = json.loads(pay.read_text(encoding="utf-8"))
    service["future_top_level"] = "a value"
    pay.write_text(json.dumps(service), encoding="utf-8")
    calendar = pack / "connections" / "services" / "sample-calendar.json"
    service = json.loads(calendar.read_text(encoding="utf-8"))
    service["display"]["note"]["en"] = "Contact {provider}."
    calendar.write_text(json.dumps(service), encoding="utf-8")
    catalogue = load_service_pack(pack, verification=True)
    assert catalogue.report.left_out == (("connections/services/sample-pay.json", "entry"),)
    assert catalogue.entry("sample-pay") is None
    assert catalogue.entry("sample-calendar").display.note is None
    assert catalogue.entry("sample-mail") is not None
    assert not any("a value" in problem or "future_top_level" in problem for problem in catalogue.report.problems)


def edit(pack, filename, fields, value):
    path = pack / filename
    document = json.loads(path.read_text(encoding="utf-8"))
    target = document
    for field in fields[:-1]:
        target = target[field]
    target[fields[-1]] = value
    path.write_text(json.dumps(document), encoding="utf-8")


@pytest.mark.parametrize(
    ("filename", "fields", "value", "problem", "removed"),
    [
        ("connections/services/sample-pay.json", ("id",), "different", "id: does not match the file's name", {"sample-pay"}),
        ("connections/services/sample-pay.json", ("tools", "future"), None, "tools: a field this release does not know", {"sample-pay"}),
        ("connections/services/sample-pay.json", ("mcp_url",), "http://sample.example.com", "mcp_url: not a fixed HTTPS address", {"sample-pay"}),
        ("connections/services/sample-pay.json", ("mcp_url",), "https://192.0.2.10", "mcp_url: not a DNS name", {"sample-pay"}),
        ("connections/services/sample-pay.json", ("description", "en"), "One\nTwo", "description.en: more than one line, or a control or reordering character", {"sample-pay"}),
        ("connections/services/sample-pay.json", ("description", "zh"), "One\u202eTwo", "description.zh: more than one line, or a control or reordering character", {"sample-pay"}),
        ("connections/services/sample-pay.json", ("verified",), "2026-02-30", "verified: not a calendar date", {"sample-pay"}),
        ("connections/services/sample-pay.json", ("token_endpoint",), "https://sample.example.com/token", "token_endpoint: must be null for a service without sign-in", {"sample-pay"}),
        ("connections/services/sample-notes.json", ("token_endpoint",), "https://sample.example.com/token?arg=1", "token_endpoint: has a query", {"sample-notes"}),
        ("connections/services/sample-mail.json", ("tools",), {"company": []}, "tools.personal: missing", {"sample-mail"}),
        ("connections/services/sample-mail.json", ("tools", "company"), [], "tools.company: empty", {"sample-mail"}),
        ("connections/services/sample-mail.json", ("authorize_params",), {"redirect_uri": "private test value"}, "authorize_params: names a protected parameter", {"sample-mail"}),
        ("connections/services/sample-calendar.json", ("token_endpoint",), "https://sample.example.com/token", "token_endpoint: differs among the services of one client_key", {"sample-calendar", "sample-mail"}),
    ],
)
def test_connection_errors_leave_out_only_affected_entries(pack, filename, fields, value, problem, removed):
    initial = load_service_pack(pack, verification=True)
    edit(pack, filename, fields, value)
    catalogue = load_service_pack(pack, verification=True)
    assert catalogue.report.state == "ready"
    assert {entry.id for entry in initial.entries()} - {entry.id for entry in catalogue.entries()} == removed
    assert any(line.startswith(f"product pack: {filename}: {problem}; service left out") for line in catalogue.report.problems)
    assert "private test value" not in str(catalogue.report.problems)


@pytest.mark.parametrize(
    ("field", "value", "problem"),
    [
        ("note", {"en": "One\nTwo", "zh": "说明"}, "display.note.en: more than one line, or a control or reordering character"),
        ("note", {"en": "Only one language"}, "display.note: both en and zh are needed"),
        ("note", {"en": "x" * 601, "zh": "说明"}, "display.note.en: longer than 600 characters"),
        ("category", "unlisted", "display.category: is not a category of connections.json"),
        ("glyph", "unlisted", "display.glyph: is not a glyph this release draws"),
    ],
)
def test_a_bad_display_value_is_removed_without_removing_its_service(pack, field, value, problem):
    filename = "connections/services/sample-pay.json"
    edit(pack, filename, ("display", field), value)
    catalogue = load_service_pack(pack, verification=True)
    assert getattr(catalogue.entry("sample-pay").display, field) is None
    assert any(line.startswith(f"product pack: {filename}: {problem};") for line in catalogue.report.problems)


def test_extra_display_client_step_index_and_language_keys_are_counted(pack):
    for filename, fields in (
        ("connections/connections.json", ("unused_key",)),
        ("connections/services/sample-pay.json", ("display", "unused_key")),
        ("connections/services/sample-pay.json", ("description", "fr")),
        ("connections/clients/sample-suite.json", ("unused_key",)),
        ("connections/clients/sample-suite.json", ("guide", "steps", 0, "unused_key")),
    ):
        edit(pack, filename, fields, "private test value")
    catalogue = load_service_pack(pack, verification=True)
    assert len(catalogue.entries()) == 9
    assert catalogue.client_display("sample-suite").guide.steps[0].link.startswith("https://")
    ignored = [line for line in catalogue.report.problems if line.endswith("1 field this release does not know was ignored")]
    assert len(ignored) == 5
    assert "unused_key" not in str(catalogue.report.problems)
    assert "private test value" not in str(catalogue.report.problems)


@pytest.mark.parametrize(
    ("fields", "value", "problem"),
    [
        (("steps", 0, "text", "en"), "Choose **Setup", "guide.steps.1.text.en: unbalanced bold mark"),
        (("steps", 0, "text", "en"), "Choose **Set*up**", "guide.steps.1.text.en: unbalanced bold mark"),
        (("steps", 0, "text", "en"), "Ask {provider}", "guide.steps.1.text.en: unknown placeholder or stray brace"),
        (("steps", 2, "return_address"), True, "guide.steps.3.return_address: marked on more than one step"),
        (("steps",), [{"text": {"en": "Step", "zh": "步骤"}}] * 13, "guide.steps: more than 12 steps"),
    ],
)
def test_bad_steps_drop_the_guide_but_keep_disconnect_notes(pack, fields, value, problem):
    filename = "connections/clients/sample-suite.json"
    edit(pack, filename, ("guide", *fields), value)
    catalogue = load_service_pack(pack, verification=True)
    client = catalogue.client_display("sample-suite")
    assert client.guide is None
    assert set(client.disconnect_note) == {"personal", "company"}
    assert catalogue.entry("sample-mail") and catalogue.entry("sample-calendar")
    assert f"product pack: {filename}: {problem}; the guide is not shown" in catalogue.report.problems


@pytest.mark.parametrize("link", ["http://example.com/settings", "javascript:void(0)", "https://user:pass@example.com/settings", "https://example.com/settings#tab", "https://example.com/" + "x" * 181])
def test_bad_link_is_the_only_part_of_the_step_dropped(pack, link):
    filename = "connections/clients/sample-suite.json"
    edit(pack, filename, ("guide", "steps", 0, "link"), link)
    catalogue = load_service_pack(pack, verification=True)
    step = catalogue.client_display("sample-suite").guide.steps[0]
    assert step.link is None and "**" in step.text.en
    assert f"product pack: {filename}: guide.steps.1.link: not an HTTPS address this release accepts; the link is not shown" in catalogue.report.problems
    assert link not in str(catalogue.report.problems)


@pytest.mark.parametrize(
    ("where", "fields", "value", "notice"),
    [
        ("connections/services/sample-mail.json", ("display", "limit_notes", "company", "en"), "Ask {vendor}", "display.limit_notes.company.en: unknown placeholder or stray brace"),
        ("connections/services/sample-mail.json", ("display", "limit_notes", "shared_synth", "zh"), "Ask {nmae}", "display.limit_notes.shared_synth.zh: unknown placeholder or stray brace"),
        ("connections/services/sample-pay.json", ("display", "limit_notes"), {"company": {"en": "Limited", "zh": "有限"}}, "display.limit_notes.company: no such limit in tools"),
        ("connections/services/sample-pay.json", ("display", "key_help", "api_key", "en"), "Copy {", "display.key_help.api_key.en: unknown placeholder or stray brace"),
        ("connections/services/sample-pay.json", ("display", "key_help", "unused"), {"en": "Help", "zh": "帮助"}, "display.key_help: names no key field"),
        ("connections/clients/sample-suite.json", ("guide", "note", "en"), "Call {provider}", "guide.note.en: unknown placeholder or stray brace"),
    ],
)
def test_bad_optional_help_keeps_entries_and_other_texts(pack, where, fields, value, notice):
    edit(pack, where, fields, value)
    catalogue = load_service_pack(pack, verification=True)
    assert len(catalogue.entries()) == 9
    assert catalogue.client_display("sample-suite").guide is not None
    assert any(line.startswith(f"product pack: {where}: {notice};") for line in catalogue.report.problems)
    assert str(value) not in str(catalogue.report.problems)


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (None, "connections/services/sample-mail.json: display.picture: names no usable file in connections/pictures/; the glyph or the first letter is shown"),
        (b"plain text", "connections/pictures/sample-mail.png: not a PNG or JPEG picture; not used"),
        (b"\xff\xd8", "connections/pictures/sample-mail.png: not a PNG or JPEG picture; not used"),
        (b"\0" * (1024 * 1024 + 1), "connections/pictures/sample-mail.png: larger than 1 MiB; not used"),
    ],
)
def test_bad_picture_falls_back_to_the_glyph(pack, content, problem):
    picture = pack / "connections" / "pictures" / "sample-mail.png"
    if content is None:
        picture.unlink()
    else:
        picture.write_bytes(content)
    catalogue = load_service_pack(pack)
    assert catalogue.entry("sample-mail").display.glyph == "mail"
    assert catalogue.picture("sample-mail") is None
    assert f"product pack: {problem}" in catalogue.report.problems


def test_picture_must_be_named_by_a_service_and_fit_its_bounds(pack, tmp_path):
    directory = pack / "connections" / "pictures"
    source = directory / "sample-mail.png"
    original = source.read_bytes()
    outside = tmp_path / "outside.png"
    outside.write_bytes(original)
    source.unlink()
    source.symlink_to(outside)
    catalogue = load_service_pack(pack)
    assert catalogue.picture("sample-mail") is None
    assert "product pack: connections/pictures/sample-mail.png: resolves outside the pack; not used" in catalogue.report.problems
    source.unlink()
    source.write_bytes(original[:16] + (32).to_bytes(4, "big") * 2 + original[24:])
    unused = directory / "unused.png"
    unused.write_bytes(original)
    catalogue = load_service_pack(pack)
    assert catalogue.picture("sample-mail") is None and catalogue.picture("unused") is None
    assert "product pack: connections/pictures/sample-mail.png: smaller than 64 px; not used" in catalogue.report.problems
    assert not any("unused" in line for line in catalogue.report.problems)
    edit(pack, "connections/services/sample-mail.json", ("display", "picture"), "sample-mail.svg")
    catalogue = load_service_pack(pack)
    assert catalogue.picture("sample-mail") is None
    assert "product pack: connections/services/sample-mail.json: display.picture: names no usable file in connections/pictures/; the glyph or the first letter is shown" in catalogue.report.problems

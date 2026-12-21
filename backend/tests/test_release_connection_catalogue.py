"""Pack comparison works without a shipped catalogue."""

import json
import shutil
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parents[2] / "deploy/compose/examples/product"


def test_report_lists_removals_endpoint_and_key_name_changes(tmp_path, capsys):
    from app.connections.pack_report import main

    previous = tmp_path / "previous"
    candidate = tmp_path / "candidate"
    shutil.copytree(EXAMPLE, previous)
    shutil.copytree(EXAMPLE, candidate)
    (candidate / "connections/services/sample-notes.json").unlink()
    mail = candidate / "connections/services/sample-mail.json"
    value = json.loads(mail.read_text(encoding="utf-8"))
    value["mcp_url"] = "https://new-mail.example.com/mcp"
    mail.write_text(json.dumps(value), encoding="utf-8")
    pay = candidate / "connections/services/sample-pay.json"
    value = json.loads(pay.read_text(encoding="utf-8"))
    value["key_fields"][0]["name"] = "secret_key"
    help_text = value["display"]["key_help"]
    help_text["secret_key"] = help_text.pop("api_key")
    pay.write_text(json.dumps(value), encoding="utf-8")
    notes = tmp_path / "changes.md"
    notes.write_text("Remove sample-notes. Adjust sample-mail and sample-pay.\n", encoding="utf-8")

    assert main([str(candidate), "--name-today", "Example Assist", "--previous", str(previous), "--notes", str(notes)]) == 0
    report = capsys.readouterr().out
    assert "removed: sample-notes" in report
    assert "sample-mail: mcp_url" in report
    assert "sample-mail: hosts changed" in report
    assert "sample-pay: key_fields" in report
    assert "sample-pay: key field names changed" in report
    assert "sample-mail" in report and "2026-01-01" in report

    notes.write_text("The pack was updated.\n", encoding="utf-8")
    assert main([str(candidate), "--name-today", "Example Assist", "--previous", str(previous), "--notes", str(notes)]) == 1
    assert "sample-notes" in capsys.readouterr().err


def test_report_accepts_an_explicit_earlier_format(tmp_path, capsys):
    from app.connections.pack_report import main

    legacy = tmp_path / "catalogue.json"
    value = json.loads((EXAMPLE / "connections/services/sample-mail.json").read_text(encoding="utf-8"))
    value.pop("display")
    value.pop("omitted")  # The earlier format predates this field too.
    value["icon"] = "mail"
    legacy.write_text(json.dumps({"version": 1, "services": [value]}), encoding="utf-8")
    assert main([str(EXAMPLE), "--name-today", "Example Assist", "--previous", str(legacy)]) == 0
    assert "removed:" not in capsys.readouterr().out


ROOT = Path(__file__).resolve().parents[2]


def test_published_operator_guide_covers_setup_and_restoring_authority():
    runbook = (ROOT / "deploy/compose/README.md").read_text(encoding="utf-8")
    section = runbook.split("## Connections by sign-in\n", 1)[1].split("### Large jobs in conversations", 1)[0]
    for text in (
        "HARTMESH_CONNECTION_VERIFY",
        "Never set it at a customer",
        "connections: not offered until tested:",
        "connections: VERIFICATION MODE",
        "no-secret",
        "no-database",
        "no-public-host",
        "cn set-client",
        "cn clear-client",
        "values.previous",
        "connections.cancelled",
    ):
        assert text in section
    for first, second in (("Sample Mail", "Sample Calendar"), ("Sample Calendar", "Sample Mail")):
        assert f"Disconnect {first} and renew {second}" in section if first == "Sample Mail" else f"disconnect {first}, and renew {second}" in section
    assert "#HARTMESH_CONNECTION_VERIFY=on" in (ROOT / "deploy/compose/.env.example").read_text(encoding="utf-8")
    for document in (section, (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split("### Connections\n\n", 1)[1]):
        first_paragraph = document.strip().split("\n\n")[0]
        assert "upgrad" in first_paragraph and "saved" in first_paragraph
        assert "operator/product" in first_paragraph and "cn pack --candidate" in first_paragraph

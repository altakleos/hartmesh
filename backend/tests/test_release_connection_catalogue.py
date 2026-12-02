"""A release lists every shipped service, including services awaiting verification."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_release_report_lists_offered_dates_and_unverified_ids(tmp_path):
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({"version": 1, "services": [{"id": "dated", "verified": "2026-06-01"}, {"id": "pending", "verified": None}]}), encoding="utf-8")
    result = subprocess.run([sys.executable, ROOT / "scripts/report_connection_catalogue.py", catalog], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["Offered services: dated (2026-06-01)", "Awaiting verification: pending"]
    assert "scripts/report_connection_catalogue.py" in (ROOT / ".github/workflows/verify-versions.yml").read_text(encoding="utf-8")


def test_published_operator_guide_covers_setup_and_restoring_authority():
    runbook = (ROOT / "deploy/compose/README.md").read_text(encoding="utf-8")
    section = runbook.split("## Connections by sign-in\n", 1)[1].split("### Large jobs in conversations", 1)[0]
    for text in (
        "HARTMESH_CONNECTION_VERIFY",
        "Never set it at a customer",
        "connections: not offered until verified:",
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
    for removed, remaining in (("Gmail", "Google Calendar"), ("Google Calendar", "Gmail")):
        assert any(f"Disconnect {removed}" in step and f"renew {remaining}" in step for step in section.splitlines())
    assert "#HARTMESH_CONNECTION_VERIFY=on" in (ROOT / "deploy/compose/.env.example").read_text(encoding="utf-8")


def test_packaged_release_report_matches_the_gateways_catalogue():
    from deerflow.mcp.service_catalog import load_service_catalog

    catalog = load_service_catalog()
    assert not catalog.invalid_ids
    offered = ", ".join(f"{entry.id} ({entry.verified})" for entry in catalog.entries()) or "none"
    pending = ", ".join(entry.id for entry in catalog.valid_entries() if not entry.verified) or "none"
    report = subprocess.check_output([sys.executable, ROOT / "scripts/report_connection_catalogue.py"], text=True)
    assert report.splitlines() == [f"Offered services: {offered}", f"Awaiting verification: {pending}"]

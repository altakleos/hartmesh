"""The catalogue pins remote service definitions and isolates invalid entries."""

import json
import logging
from pathlib import Path

import pytest

from deerflow.mcp.service_catalog import load_service_catalog

PACKAGED = Path(__file__).resolve().parents[1] / "packages/harness/deerflow/mcp/service_catalog.json"


def catalogue_fixture(tmp_path, *entries):
    path = tmp_path / "catalogue.json"
    path.write_text(json.dumps({"version": 1, "services": entries}), encoding="utf-8")
    return path


def service(name):
    return next(entry for entry in json.loads(PACKAGED.read_text(encoding="utf-8"))["services"] if entry["id"] == name)


def test_every_shipped_entry_is_valid_and_only_dated_entries_are_offered(monkeypatch, tmp_path):
    """Runtime configuration and working directory cannot replace the packaged entries."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HARTMESH_CONNECTION_VERIFY", "on")
    catalogue = load_service_catalog(verification=True)
    assert not catalogue.invalid_ids
    assert {entry.id for entry in catalogue.entries()} == {"gmail", "google-calendar", "hubspot", "notion", "atlassian", "linear", "canva", "stripe", "highlevel"}
    assert load_service_catalog().entries() == tuple(entry for entry in catalogue.entries() if entry.verified)
    gmail = catalogue.entry("gmail")
    assert gmail.tools.personal is None
    assert "create_draft" in gmail.tools.company
    assert {"send_message", "reply", "forward", "create_filter"}.isdisjoint(gmail.tools.company)
    assert gmail.tools.company == gmail.tools.shared_synth


def test_verification_exposes_only_valid_undated_entries_in_addition_to_dated_ones(tmp_path):
    """A verified service remains visible in either mode."""
    path = catalogue_fixture(tmp_path, dict(service("notion"), verified="2024-04-05"), dict(service("stripe"), verified=None))
    assert [item.id for item in load_service_catalog(path=path).entries()] == ["notion"]
    assert [item.id for item in load_service_catalog(path=path, verification=True).entries()] == ["notion", "stripe"]


def test_atlassian_uses_the_v2_resource_and_its_separate_authorization_server():
    entry = load_service_catalog(verification=True).entry("atlassian")
    assert entry.mcp_url == entry.resource == "https://mcp.atlassian.com/v2/mcp"
    assert entry.issuer == "https://auth.atlassian.com/VCeDsk8ZHncYF1g234fKtc4lNipbBhu3"
    assert entry.registration_endpoint == entry.issuer + "/dcr/register"
    assert entry.authorization_endpoint == "https://auth.atlassian.com/authorize"
    assert entry.token_endpoint == "https://auth.atlassian.com/oauth/token"
    assert entry.revocation_endpoint == "https://auth.atlassian.com/oauth/revoke"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mcp_url", "http://calendar.example/test"),
        ("mcp_url", "https://127.0.0.1/test"),
        ("mcp_url", "https://0x7f.0x0.0x0.0x1/test"),
        ("mcp_url", "https://localhost/test"),
        ("mcp_url", "https://untrusted@calendar.example/test"),
        ("mcp_url", "https://calendar.example/test#fragment"),
        ("mcp_url", "https://calendar.example/test?changed"),
        ("transport", "sse"),
        ("token_endpoint_auth_method", "none"),
        ("token_endpoint_auth_method", "client_secret_basic"),
        ("account_label", {"from": "user-info", "claim": "name"}),
        ("kinds", {"personal": "key", "company": "sign-in"}),
        ("tools", {"personal": None, "company": [], "shared_synth": None}),
        ("verified", "2024-02-31"),
        ("authorize_params", {"state": "replace"}),
        ("description", {"en": "two\nlines", "zh": "说明"}),
    ],
)
def test_invalid_field_is_omitted_without_logging_the_value(tmp_path, caplog, field, value):
    """One invalid definition cannot break another or disclose the offending value."""
    path = catalogue_fixture(tmp_path, dict(service("gmail"), **{field: value}), service("stripe"))
    with caplog.at_level(logging.WARNING):
        result = load_service_catalog(path=path, verification=True)
    assert [e.id for e in result.entries()] == ["stripe"]
    assert result.invalid_ids == ("gmail",)
    assert len(caplog.records) == 1
    assert "gmail" in caplog.text and field in caplog.text
    assert str(value) not in caplog.text


def test_shared_registration_disagreement_excludes_both_services(tmp_path):
    """Reject every sibling of an inconsistent registration, including undated entries."""
    path = catalogue_fixture(tmp_path, service("gmail"), dict(service("google-calendar"), token_endpoint="https://example.test/token"), service("linear"))
    result = load_service_catalog(path=path, verification=True)
    assert {e.id for e in result.entries()} == {"linear"}
    assert set(result.invalid_ids) == {"gmail", "google-calendar"}


def test_malformed_shared_registration_also_withholds_the_verified_sibling(tmp_path):
    """A shared client must have exactly one consistent registration in the shipped file."""
    path = catalogue_fixture(tmp_path, dict(service("gmail"), verified="2024-04-05"), dict(service("google-calendar"), token_endpoint_auth_method="unsupported"))
    assert not load_service_catalog(path=path).entries()


@pytest.mark.parametrize(
    ("service_id", "field", "value"),
    [
        ("notion", "token_endpoint_auth_method", "client_secret_post"),
        ("stripe", "tools", {"company": None, "personal": ["list"], "shared_synth": None}),
        ("stripe", "key_fields", []),
        ("highlevel", "key_fields", [{"name": "token", "label": {"en": "Key", "zh": "密钥"}, "header": "bad header", "prefix": "", "secret": True}]),
        ("notion", "registration_endpoint", None),
    ],
)
def test_registration_and_typed_key_contracts_are_checked(tmp_path, service_id, field, value):
    """Invalid registrations, credential fields and limits never reach discovery."""
    path = catalogue_fixture(tmp_path, dict(service(service_id), **{field: value}))
    assert load_service_catalog(path=path, verification=True).entry(service_id) is None


def test_duplicate_service_ids_are_all_omitted(tmp_path):
    """No service can take another entry's identity by appearing later in the file."""
    path = catalogue_fixture(tmp_path, service("notion"), dict(service("notion"), name="Other"), service("stripe"))
    result = load_service_catalog(path=path, verification=True)
    assert [entry.id for entry in result.entries()] == ["stripe"]


def test_a_consumer_cannot_change_sign_in_parameters_for_the_next_lookup():
    """The loader keeps the release's sign-in parameters across request boundaries."""
    catalogue = load_service_catalog(verification=True)
    for item in (catalogue.entry("gmail"), *catalogue.entries(), *catalogue.valid_entries()):
        item.authorize_params["state"] = "override"
    assert catalogue.entry("gmail").authorize_params == {"access_type": "offline", "prompt": "consent"}

"""The catalogue pins remote service definitions and isolates invalid entries."""

import json
import logging

import pytest
from support.service_examples import EXAMPLE_PACK, example_catalogue

from deerflow.mcp.service_catalog import load_service_pack


def catalogue_fixture(tmp_path, *entries):
    root = tmp_path / "product"
    services = root / "connections" / "services"
    services.mkdir(parents=True)
    (root / "pack.json").write_bytes((EXAMPLE_PACK / "pack.json").read_bytes())
    (root / "connections/connections.json").write_bytes((EXAMPLE_PACK / "connections/connections.json").read_bytes())
    for index, entry in enumerate(entries):
        file = services / f"{entry['id']}.json"
        if file.exists():
            file = services / f"repeated-{index}.json"
        file.write_text(json.dumps(entry), encoding="utf-8")
    return root


def service(name):
    return json.loads((EXAMPLE_PACK / "connections" / "services" / (name + ".json")).read_text(encoding="utf-8"))


def test_every_example_entry_is_valid_and_only_dated_entries_are_offered(monkeypatch, tmp_path):
    """The loaded example catalogue is independent of the working directory."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HARTMESH_CONNECTION_VERIFY", "on")
    catalogue = example_catalogue()
    assert not catalogue.invalid_ids
    assert {entry.id for entry in catalogue.entries()} == {file.stem for file in (EXAMPLE_PACK / "connections" / "services").glob("*.json")}
    assert example_catalogue(verification=False).entries() == tuple(entry for entry in catalogue.entries() if entry.verified)
    mail = catalogue.entry("sample-mail")
    assert mail.tools.personal is None
    assert "write_draft" in mail.tools.company
    assert {"send_message", "reply", "forward", "create_filter"}.isdisjoint(mail.tools.company)
    assert set(mail.tools.shared_synth) < set(mail.tools.company)


def test_verification_exposes_only_valid_undated_entries_in_addition_to_dated_ones(tmp_path):
    """A verified service remains visible in either mode."""
    path = catalogue_fixture(tmp_path, dict(service("sample-notes"), verified="2024-04-05"), dict(service("sample-pay"), verified=None))
    assert [item.id for item in load_service_pack(path).entries()] == ["sample-notes"]
    assert [item.id for item in load_service_pack(path, verification=True).entries()] == ["sample-notes", "sample-pay"]


def test_registered_service_keeps_its_resource_and_separate_authorization_server(tmp_path):
    raw = service("sample-notes")
    for field in ("issuer", "authorization_endpoint", "token_endpoint", "registration_endpoint"):
        raw[field] = raw[field].replace("https://notes.example.com", "https://id.notes.example.com")
    entry = load_service_pack(catalogue_fixture(tmp_path, raw), verification=True).entry("sample-notes")
    assert entry.mcp_url == entry.resource == "https://notes.example.com/mcp"
    assert entry.authorization_endpoint.startswith("https://id.notes.example.com/")
    assert entry.token_endpoint.startswith("https://id.notes.example.com/")
    assert entry.registration_endpoint.startswith("https://id.notes.example.com/")
    assert entry.revocation_endpoint == "https://notes.example.com/revoke"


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
    path = catalogue_fixture(tmp_path, dict(service("sample-mail"), **{field: value}), service("sample-pay"))
    with caplog.at_level(logging.WARNING):
        result = load_service_pack(path, verification=True)
    assert [e.id for e in result.entries()] == ["sample-pay"]
    assert result.invalid_ids == ("sample-mail",)
    assert any("sample-mail" in line and field in line for line in result.report.problems)
    assert str(value) not in "\n".join(result.report.problems)
    assert str(value) not in caplog.text


def test_shared_registration_disagreement_excludes_both_services(tmp_path):
    """Reject every sibling of an inconsistent registration, including undated entries."""
    path = catalogue_fixture(tmp_path, service("sample-mail"), dict(service("sample-calendar"), token_endpoint="https://example.test/token"), service("sample-board"))
    result = load_service_pack(path, verification=True)
    assert {e.id for e in result.entries()} == {"sample-board"}
    assert set(result.invalid_ids) == {"sample-mail", "sample-calendar"}


def test_malformed_shared_registration_leaves_the_valid_sibling(tmp_path):
    """A malformed entry is withheld before comparing the usable registration data."""
    path = catalogue_fixture(tmp_path, dict(service("sample-mail"), verified="2024-04-05"), dict(service("sample-calendar"), token_endpoint_auth_method="unsupported"))
    result = load_service_pack(path)
    assert [entry.id for entry in result.entries()] == ["sample-mail"]
    assert result.report.left_out == (("connections/services/sample-calendar.json", "token_endpoint_auth_method"),)


@pytest.mark.parametrize(
    ("service_id", "field", "value"),
    [
        ("sample-notes", "token_endpoint_auth_method", "client_secret_post"),
        ("sample-pay", "tools", {"company": None, "personal": ["list"], "shared_synth": None}),
        ("sample-pay", "key_fields", []),
        ("sample-reach", "key_fields", [{"name": "token", "label": {"en": "Key", "zh": "密钥"}, "header": "bad header", "prefix": "", "secret": True}]),
        ("sample-notes", "registration_endpoint", None),
    ],
)
def test_registration_and_typed_key_contracts_are_checked(tmp_path, service_id, field, value):
    """Invalid registrations, credential fields and limits never reach discovery."""
    path = catalogue_fixture(tmp_path, dict(service(service_id), **{field: value}))
    assert load_service_pack(path, verification=True).entry(service_id) is None


def test_a_file_with_a_different_id_cannot_replace_the_existing_service(tmp_path):
    """No service can take another entry's identity by arriving in a different file."""
    path = catalogue_fixture(tmp_path, service("sample-notes"), dict(service("sample-notes"), name="Other"), service("sample-pay"))
    result = load_service_pack(path, verification=True)
    assert {entry.id for entry in result.entries()} == {"sample-notes", "sample-pay"}
    assert result.entry("sample-notes").name == "Sample Notes"
    assert result.report.left_out == (("connections/services/repeated-1.json", "id"),)


def test_a_consumer_cannot_change_sign_in_parameters_for_the_next_lookup():
    """The loader keeps the release's sign-in parameters across request boundaries."""
    catalogue = example_catalogue()
    for item in (catalogue.entry("sample-mail"), *catalogue.entries(), *catalogue.valid_entries()):
        item.authorize_params["state"] = "override"
    assert catalogue.entry("sample-mail").authorize_params == {"access_type": "offline"}

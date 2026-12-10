"""The local Connections command prints one redacted JSON document per invocation."""

import json
import sys
from io import StringIO
from unittest.mock import Mock

import pytest

from app.connections import cli


def invoke(arguments, capsys):
    status = cli.main(arguments)
    captured = capsys.readouterr()
    assert captured.err == ""
    document = json.loads(captured.out)
    assert captured.out == json.dumps(document, sort_keys=True) + "\n"
    assert document["returncode"] == status
    return document


@pytest.fixture
def service(monkeypatch):
    stub = Mock()
    monkeypatch.setattr(cli, "_load_service", lambda: stub)
    return stub


@pytest.mark.parametrize(
    ("command", "payload"),
    [
        ("status", {"connections": {"company": 1, "personal": 22}, "by_state": {"needs_reconnect": 1}, "sign_in": "ready", "secret": "set", "values": {"current": 47, "previous": 0, "unreadable": 0}}),
        ("services", {"services": [{"service_id": "calendar", "status": "unverified"}, {"service_id": "removed", "status": "no-longer-offered"}]}),
    ],
)
def test_operator_reads_the_service_snapshot_without_writing(command, payload, service, capsys):
    """Status and services use the operator's snapshot and include setup and unreadable counts."""
    getattr(service, command).return_value = payload
    result = invoke([command], capsys)
    assert result["command"] == command and result["returncode"] == 0
    assert result.items() >= payload.items()
    if command == "status":
        assert result["note"] == "connections on: 23 connections, 1 needs reconnecting; sign-in ready"
    getattr(service, command).assert_called_once_with()
    service.set_enabled.assert_not_called()
    service.set_client.assert_not_called()
    service.clear_client.assert_not_called()


@pytest.mark.parametrize("command,enabled", [("enable", True), ("disable", False)])
def test_operator_switches_the_named_service_and_receives_its_verdict(command, enabled, service, capsys):
    """Both verbs identify the host operator and return the connections count, including on repeat."""
    verdict = "already_enabled" if enabled else "already_disabled"
    service.set_enabled.return_value = {"service_id": "calendar", "verdict": verdict, "setup": "ready", "connections": 0}
    result = invoke([command, "calendar"], capsys)
    assert result["verdict"] == verdict and result["setup"] == "ready" and result["connections"] == 0
    service.set_enabled.assert_called_once_with("calendar", enabled, actor="host:operator", operator=True)


@pytest.mark.parametrize("input_value,expected", [("private secret\n", "private secret"), (" private secret \r\n", " private secret "), ("private secret", "private secret"), ("", None), ("\n", None)])
def test_set_client_reads_only_standard_input_and_keeps_optional_secret(input_value, expected, service, monkeypatch, capsys):
    """Remove one trailing line break, preserve spaces and pass empty input as a request to retain the secret."""
    monkeypatch.setattr(sys, "stdin", StringIO(input_value))
    service.set_client.return_value = {"client_key": "sample-suite", "client_id": "test-id", "services": ["calendar"], "connections": 0, "verdict": "set"}
    result = invoke(["set-client", "sample-suite", "--client-id", "test-id"], capsys)
    service.set_client.assert_called_once_with("sample-suite", "test-id", expected, actor="host:operator", operator=True)
    assert result["verdict"] == "set" and result["returncode"] == 0
    assert "private secret" not in json.dumps(result)


def test_clear_client_returns_the_count_of_connections_affected(service, capsys):
    """Clearing an absent client returns the shared service's idempotent success."""
    service.clear_client.return_value = {"client_key": "sample-suite", "services": ["calendar"], "verdict": "already_clear", "connections": 0}
    result = invoke(["clear-client", "sample-suite"], capsys)
    service.clear_client.assert_called_once_with("sample-suite", operator=True)
    assert result["verdict"] == "already_clear" and result["returncode"] == 0


@pytest.mark.parametrize("client_id,secret", [("client", "private secret\n\n"), ("private secret\rID", "value"), ("client", "private secret\x01"), ("x" * 256, "abc"), ("x", "a" * 1001)])
def test_invalid_client_input_is_refused_without_printing_or_saving_it(client_id, secret, service, monkeypatch, capsys):
    """Secrets and IDs must fit their single-line fields, before any database write."""
    monkeypatch.setattr(sys, "stdin", StringIO(secret))
    result = invoke(["set-client", "sample-suite", "--client-id", client_id], capsys)
    assert result["returncode"] == 1 and result["note"] == "refused; nothing was changed"
    assert "private secret" not in json.dumps(result)
    service.set_client.assert_not_called()


@pytest.mark.parametrize("arguments", [[], ["private secret"], ["enable"], ["--help"], ["status", "private secret"], ["set-client", "sample-suite", "--client-id", "id", "--secret", "private secret"]])
def test_malformed_commands_print_one_refusal_without_echoing_values(arguments, service, capsys):
    """Unrecognized arguments, including a secret passed on the command line, never appear in diagnostics."""
    result = invoke(arguments, capsys)
    assert result["returncode"] == 1 and result["note"] == "refused; nothing was changed"
    assert result["error"] and "private secret" not in json.dumps(result)
    assert not service.method_calls


def test_unexpected_failure_cannot_print_database_parameters_or_stdin(service, monkeypatch, capsys):
    """An exception from saving a secret may contain SQL parameters, which are never echoed."""
    service.set_client.side_effect = RuntimeError("database parameters included private secret")
    monkeypatch.setattr(sys, "stdin", StringIO("private secret"))
    result = invoke(["set-client", "sample-suite", "--client-id", "id"], capsys)
    assert result["returncode"] == 1 and result["note"] == "refused; nothing was changed"
    assert "private secret" not in json.dumps(result)


def test_safe_service_refusals_are_printed_and_internal_diagnostics_are_hidden(service, capsys):
    """An operator sees the service refusal and can correct the problem without reading raw database exceptions."""

    refusal = cli.ConnectionRefusal("sign-in-unavailable", "private exception details", operator_message="the database has no connection tables; this release has not started on it yet")
    service.status.side_effect = refusal
    result = invoke(["status"], capsys)
    assert result["returncode"] == 1 and result["error"] == refusal.operator_message
    assert "private exception details" not in json.dumps(result)


def test_loading_the_rendered_configuration_can_fail_without_echoing_its_values(monkeypatch, capsys):
    """A broken configuration gives one supportable refusal, without printing the secret that failed validation."""
    monkeypatch.setattr(cli.AppConfig, "from_file", Mock(side_effect=ValueError("private secret in configuration")))
    result = invoke(["services"], capsys)
    assert result["returncode"] == 1
    assert result["error"].startswith("the configuration /srv/hartmesh/home/config.yaml cannot be loaded:")
    assert "private secret" not in json.dumps(result)


def test_building_the_service_requests_existing_storage_only(monkeypatch, capsys):
    """Inspecting a stopped or uninitialized installation never creates its database or runs migrations."""
    config = object()
    monkeypatch.setattr(cli.AppConfig, "from_file", lambda: config)
    build = Mock()
    build.return_value.services.return_value = {"services": []}
    monkeypatch.setattr(cli, "build_service", build)
    assert invoke(["services"], capsys)["returncode"] == 0
    build.assert_called_once_with(config, existing_only=True)


def test_cleanup_error_preserves_a_successfully_committed_command(service, capsys):
    """A failed library cleanup cannot undo a saved switch or expose the exception's secret parameters."""
    service.set_enabled.return_value = {"service_id": "calendar", "verdict": "enabled", "setup": "ready", "connections": 0}
    service.close.side_effect = RuntimeError("private secret")
    assert cli.main(["enable", "calendar"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["verdict"] == "enabled"
    assert "cleanup" in captured.err and "private secret" not in captured.err
    service.close.assert_called_once_with()

"""Explicit JSON file criteria through the public acceptance entry point."""

import base64
import json
import os
import shlex
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from deerflow.subagents.acceptance_checks import check_acceptance_criteria, parse_file_criterion, render_acceptance_section

REMOTE_RUNTIME = SimpleNamespace(state={"sandbox": {"sandbox_id": "remote"}})


@pytest.mark.parametrize("sandbox_id", ["local", "local:thread-1"])
@pytest.mark.parametrize("content", [b'{"ok":true}', b"{invalid", None])
@pytest.mark.parametrize("suffix", ["json-valid", 'json-keys:["ok"]'])
def test_local_json_rechecks_revoked_sandbox_grant(tmp_path, monkeypatch, sandbox_id, content, suffix):
    """Retained sandbox IDs do not retain grants; revocation prevents file reads and syntax verdicts."""
    from deerflow.authz.rbac import RbacAuthorizationProvider
    from deerflow.config.authorization_config import AuthorizationConfig

    config = SimpleNamespace(authorization=AuthorizationConfig(enabled=True))
    provider = RbacAuthorizationProvider(roles={"user": {"sandbox": {"allow": "*"}}})
    monkeypatch.setattr("deerflow.config.get_app_config", lambda: config)
    monkeypatch.setattr("deerflow.authz.sandbox_authz.resolve_authorization_provider", lambda config: provider)
    runtime = SimpleNamespace(
        state={"sandbox": {"sandbox_id": sandbox_id}},
        context={"thread_id": "thread-1", "user_id": "user-1", "user_role": "user"},
    )
    if content is not None:
        (tmp_path / "report.json").write_bytes(content)
    criterion = f"file:report.json {suffix}"

    def check():
        return check_acceptance_criteria([criterion], runtime=runtime, thread_data={"workspace_path": str(tmp_path)})

    assert check()["leaves"][0]["checked"] is True
    provider = RbacAuthorizationProvider(roles={"user": {"sandbox": {"allow": []}}})
    open_file = Mock(wraps=os.open)
    monkeypatch.setattr(os, "open", open_file)
    verdict = check()
    open_file.assert_not_called()
    assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (False, False)
    assert verdict["unchecked"] == [criterion]
    assert runtime.state["sandbox"]["sandbox_id"] == sandbox_id

    provider = RbacAuthorizationProvider(roles={"user": {"sandbox": {"allow": "*"}}})
    restored = check()["leaves"][0]
    assert (restored["checked"], restored["holds"]) == (True, content == b'{"ok":true}')
    if content is None:
        open_file.assert_not_called()
    else:
        open_file.assert_called_once()


def test_json_file_is_checked_explicitly(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "report.json").write_bytes(b'{"items": [1, true, null]}')
    runtime = SimpleNamespace(state={"sandbox": {"sandbox_id": "local"}})
    criterion = "file:report.json json-valid"
    verdict = check_acceptance_criteria([criterion], runtime=runtime, thread_data={"workspace_path": str(workspace)})

    assert parse_file_criterion(criterion) == ("file_json_valid", "report.json")
    assert verdict["leaves"][0]["checked"] is True
    assert verdict["leaves"][0]["holds"] is True
    assert verdict["all_hold"] is True


@pytest.mark.parametrize("content", [b"NaN", b"Infinity", b"-Infinity", b'{"value": NaN}'])
def test_nonstandard_constants_do_not_hold(tmp_path, content):
    (tmp_path / "report.json").write_bytes(content)
    verdict = check_acceptance_criteria(
        ["file:report.json json-valid"],
        runtime=SimpleNamespace(state={"sandbox": {"sandbox_id": "local"}}),
        thread_data={"workspace_path": str(tmp_path)},
    )
    assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (True, False)


@pytest.fixture
def remote_sandbox(tmp_path, monkeypatch):
    if sys.platform != "linux":
        pytest.skip("Requires Linux sandbox tools")

    class ShellSandbox:
        transform = staticmethod(lambda output: output)
        before_read = staticmethod(lambda: None)

        def __init__(self):
            self.responses = []

        def execute_command(self, command, **kwargs):
            assert kwargs["env"]
            args = shlex.split(command)
            if "json-read" in args:
                self.before_read()
            prefix = "/mnt/user-data/workspace"
            args = [str(tmp_path) + arg[len(prefix) :] if arg == prefix or arg.startswith(prefix + "/") else arg for arg in args]
            output = subprocess.run(args, capture_output=True, text=True, check=True, timeout=15).stdout
            response = self.transform(output)
            self.responses.append(response)
            return response

        def read_file(self, *args, **kwargs):
            pytest.fail("JSON acceptance must not fall back to unbounded full-content reads")

    sandbox = ShellSandbox()
    monkeypatch.setattr("deerflow.sandbox.tools.ensure_sandbox_initialized", lambda runtime=None: sandbox)
    return sandbox


def test_remote_complete_json_is_checked(tmp_path, remote_sandbox):
    (tmp_path / "report.json").write_bytes(b'{"ok": true}')
    verdict = check_acceptance_criteria(["file:report.json json-valid"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
    assert verdict["all_hold"] is True


@pytest.fixture(params=["local", "remote"])
def check_file(request, tmp_path):
    if request.param == "remote":
        request.getfixturevalue("remote_sandbox")
    runtime = SimpleNamespace(state={"sandbox": {"sandbox_id": request.param}})

    def check(content, *, criterion="file:report.json json-valid", **kwargs):
        if content is not None:
            (tmp_path / "report.json").write_bytes(content)
        return check_acceptance_criteria([criterion], runtime=runtime, thread_data={"workspace_path": str(tmp_path)}, **kwargs)

    return check


@pytest.mark.parametrize(
    ("content", "checked", "holds"),
    [
        ('{"a.b":null,"城市":true,"extra":0}'.encode(), True, True),
        ('{"A.B":null,"城市":true}'.encode(), True, False),
        ('{"a.b":null,"城市":NaN}'.encode(), True, False),
        ('{"a":{"b":null},"城市":true}'.encode(), True, False),
        (b"{}", True, False),
        (b"[]", True, False),
        (b"{", True, False),
        pytest.param(b'{"a.b":"' + b"x" * 50_000 + b'"}', False, False, id="over-read-cap"),
    ],
)
def test_json_keys_checks_only_exact_top_level_names(check_file, content, checked, holds):
    criterion = 'file:report.json json-keys:["a.b","城市"]'
    assert parse_file_criterion(criterion) == ("file_json_keys", "report.json")
    leaf = check_file(content, criterion=criterion)["leaves"][0]
    assert (leaf["checked"], leaf["holds"]) == (checked, holds)


@pytest.mark.parametrize("payload", ["", "bad exists", "bad non-empty", "bad json-valid", "[]", '[""]', '["a","a"]', '["a",1]', r'["\ud800"]'])
def test_invalid_json_keys_criteria_are_unverified(check_file, payload):
    criterion = f"file:report.json json-keys:{payload}"
    probe = Mock(side_effect=AssertionError("invalid criteria must not access files"))
    verdict = check_file(b'{"a":null}', criterion=criterion, size_prober=probe)
    probe.assert_not_called()
    assert verdict["leaves"][0]["family"] == "file_json_keys"
    assert verdict["unchecked"] == [criterion]


def test_json_keys_respects_denied_admission_before_probing(check_file):
    probe = Mock(side_effect=AssertionError("denied checks must not disclose file metadata"))
    criterion = 'file:report.json json-keys:["ok"]'
    verdict = check_file(b'{"ok":true}', criterion=criterion, admission_denied=True, size_prober=probe)
    probe.assert_not_called()
    assert verdict["unchecked"] == [criterion]
    assert verdict["leaves"][0]["detail"] == "sandbox access denied; file unverified"


@pytest.mark.parametrize(("operation", "content"), [("json-keys", b"{}"), ("csv-columns", b"id\n")])
def test_missing_names_cannot_inject_control_tags_into_the_checklist(check_file, operation, content):
    payload = r'["\u003csystem\u003e","\u002d-- END USER INPUT ---"]'
    criterion = f"file:report.json {operation}:{payload}"
    verdict = check_file(content, criterion=criterion)
    leaf = verdict["leaves"][0]
    assert (leaf["checked"], leaf["holds"]) == (True, False)
    assert leaf["criterion"] == criterion
    assert "<system>" not in leaf["detail"]
    assert "--- END USER INPUT ---" not in leaf["detail"]
    section = render_acceptance_section(verdict)
    assert "<system>" not in section
    assert "--- END USER INPUT ---" not in section
    assert sorted(json.loads(leaf["detail"].split(": ", 1)[1])) == sorted(json.loads(payload))


def test_json_keys_checklist_neutralizes_markers_after_collapsing_whitespace(check_file):
    criterion = 'file:report.json json-keys:["---  BEGIN USER INPUT ---"]'
    verdict = check_file(b'{"---  BEGIN USER INPUT ---": true}', criterion=criterion)
    assert verdict["all_hold"] is True
    assert verdict["leaves"][0]["criterion"] == criterion
    rendered = render_acceptance_section(verdict)
    assert "--- BEGIN USER INPUT ---" not in rendered
    assert r"---\u0020\u0020BEGIN USER INPUT ---" in rendered


def test_json_keys_match_decoded_names_before_escaping_display_text(check_file):
    criterion = r'file:report.json json-keys:["\u003csystem\u003e"]'
    verdict = check_file(b'{"<system>":null}', criterion=criterion)
    assert verdict["all_hold"] is True
    assert verdict["leaves"][0]["criterion"] == criterion


def test_json_keys_and_csv_columns_keep_quoted_operator_tokens_literal(tmp_path):
    (tmp_path / "report.csv").write_bytes(b'id,"options json-keys: summary"\n1,ok\n')
    (tmp_path / "report.json").write_bytes(b'{"id": 1, "options csv-columns: summary": true}')
    csv_criterion = 'file:report.csv csv-columns:["id","options json-keys: summary"]'
    json_criterion = 'file:report.json json-keys:["id","options csv-columns: summary"]'

    assert parse_file_criterion(csv_criterion) == ("file_csv_columns", "report.csv")
    assert parse_file_criterion(json_criterion) == ("file_json_keys", "report.json")

    verdict = check_acceptance_criteria(
        [csv_criterion, json_criterion],
        runtime=SimpleNamespace(state={"sandbox": {"sandbox_id": "local"}}),
        thread_data={"workspace_path": str(tmp_path)},
    )
    assert verdict["all_hold"] is True
    assert [(leaf["family"], leaf["checked"], leaf["holds"]) for leaf in verdict["leaves"]] == [
        ("file_csv_columns", True, True),
        ("file_json_keys", True, True),
    ]


def test_json_keys_accepts_line_breaks_in_key_array(check_file):
    payload = json.dumps(["summary", "expectations"], indent=2)
    criterion = f"file:report.json json-keys:{payload}"

    assert parse_file_criterion(criterion) == ("file_json_keys", "report.json")
    leaf = check_file(b'{"summary":"ok","expectations":[]}', criterion=criterion)["leaves"][0]
    assert (leaf["family"], leaf["checked"], leaf["holds"]) == ("file_json_keys", True, True)


def test_json_keys_reports_sorted_missing_key_names_and_bounds_detail(check_file):
    criterion = 'file:report.json json-keys:["summary","expectations","present"]'
    leaf = check_file(b'{"present":true}', criterion=criterion)["leaves"][0]
    assert (leaf["checked"], leaf["holds"]) == (True, False)
    assert leaf["detail"] == 'JSON object is missing required top-level keys: ["expectations", "summary"]'

    long_keys = [f"required_top_level_key_{i:02d}" for i in range(10)]
    long_criterion = f"file:report.json json-keys:{json.dumps(long_keys)}"
    bounded_leaf = check_file(b"{}", criterion=long_criterion)["leaves"][0]
    assert (bounded_leaf["checked"], bounded_leaf["holds"]) == (True, False)
    assert bounded_leaf["detail"].startswith("JSON object is missing required top-level keys: [")
    assert len(bounded_leaf["detail"]) <= 160
    assert bounded_leaf["detail"].endswith("...")


@pytest.mark.parametrize("content", [b"{}", b"[]", b"null", b"true", b"42", b'"text"', b'{"x":1,"x":2}', b"1e400", b"9" * 5000, ' {"城市":"深圳"}\r\n'.encode()])
def test_valid_json_syntax(check_file, content):
    assert check_file(content)["all_hold"] is True


@pytest.mark.parametrize("content", [b"", b"  \r\n", b"{", b'{"a":}', b"[1,]", b"{} {}", b"//comment\n{}", b"\xff", b"\xef\xbb\xbf{}", b"NaN", b"Infinity", b"-Infinity", b'"a\x00b"'])
def test_invalid_complete_json_does_not_hold(check_file, content):
    verdict = check_file(content)
    assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (True, False)
    assert verdict["unchecked"] == []


@pytest.mark.parametrize(("size", "checked", "holds"), [(49_999, True, True), (50_000, True, True), (50_001, False, False)])
def test_byte_limit(check_file, size, checked, holds):
    verdict = check_file(b'"' + b"x" * (size - 2) + b'"')
    assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (checked, holds)


def test_multibyte_content_counts_bytes(check_file):
    verdict = check_file(('"' + "中" * 16_667 + '"').encode())
    assert verdict["leaves"][0]["checked"] is False


def test_missing_file_is_negative(check_file):
    verdict = check_file(None)
    assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (True, False)


def test_parser_depth_limit_is_uncertain(check_file):
    # CPython 3.12's C parser limit differs from the boundary set by sys.setrecursionlimit.
    verdict = check_file(b"[" * 20_000 + b"0" + b"]" * 20_000)
    assert verdict["leaves"][0]["checked"] is False
    assert "resource limit" in verdict["leaves"][0]["detail"]


@pytest.mark.parametrize("size", [None, 1, 3])
def test_unknown_size_or_incomplete_read_is_uncertain(check_file, size):
    verdict = check_file(b"{}", size_prober=lambda *args: size)
    assert verdict["leaves"][0]["checked"] is False


def test_growth_past_limit_is_uncertain(check_file):
    verdict = check_file(b"{}" + b" " * 60_000, size_prober=lambda *args: 2)
    assert verdict["leaves"][0]["checked"] is False


@pytest.mark.parametrize("path", ["../outside.json", "/mnt/user-data/uploads/report.json", "/mnt/user-data/workspace/../../other/report.json"])
def test_out_of_scope_is_uncertain(check_file, path):
    verdict = check_file(b"{}", criterion=f"file:{path} json-valid")
    assert verdict["leaves"][0]["checked"] is False
    assert "outside" in verdict["leaves"][0]["detail"]


def test_missing_thread_context_is_uncertain():
    verdict = check_acceptance_criteria(["file:report.json json-valid"])
    assert verdict["leaves"][0]["checked"] is False


def test_directory_is_uncertain(check_file, tmp_path):
    (tmp_path / "report.json").mkdir()
    assert check_file(None)["leaves"][0]["checked"] is False


@pytest.mark.skipif(os.name == "nt", reason="Requires POSIX symlinks")
def test_symlink_escape_is_uncertain(check_file, tmp_path):
    outside = tmp_path.parent / "outside.json"
    outside.write_bytes(b"{}")
    (tmp_path / "report.json").symlink_to(outside)
    assert check_file(None)["leaves"][0]["checked"] is False


@pytest.mark.skipif(os.name == "nt", reason="Requires POSIX FIFOs")
def test_fifo_is_uncertain_without_opening(check_file, tmp_path):
    os.mkfifo(tmp_path / "report.json")
    assert check_file(None)["leaves"][0]["checked"] is False


@pytest.mark.parametrize("suffix", ["json-valid", 'json-keys:["ok"]'])
def test_remote_incomplete_transport_is_uncertain(tmp_path, remote_sandbox, suffix):
    (tmp_path / "report.json").write_bytes(b"{}")
    remote_sandbox.transform = lambda text: text[:-4] if text.startswith("JSON\n") else text
    verdict = check_acceptance_criteria([f"file:report.json {suffix}"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
    size, partial = remote_sandbox.responses
    assert size.strip() == "2"
    assert partial.startswith("JSON\n") and "END" not in partial
    assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (False, False)


@pytest.mark.parametrize("output", ["Error: permission denied", "JSON\n!invalid!\nEND\n", "JSON\ne30=\nEND\n", "JSON\n" + base64.b64encode(b"{}\n001").decode() + "\nEND\n"])
def test_remote_failed_read_is_not_invalid_json(tmp_path, remote_sandbox, output):
    (tmp_path / "report.json").write_bytes(b"{}")
    remote_sandbox.transform = lambda text: output if text.startswith("JSON\n") else text
    verdict = check_acceptance_criteria(["file:report.json json-valid"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
    assert verdict["leaves"][0]["checked"] is False


def test_local_permission_failure_is_uncertain(tmp_path, monkeypatch):
    (tmp_path / "report.json").write_bytes(b"{}")

    def denied(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(os, "open", denied)
    verdict = check_acceptance_criteria(["file:report.json json-valid"], runtime=SimpleNamespace(state={"sandbox": {"sandbox_id": "local"}}), thread_data={"workspace_path": str(tmp_path)})
    assert verdict["leaves"][0]["checked"] is False


@pytest.mark.parametrize("criterion", ["file:report.json exists", "file:report.json non-empty", "file_written:report.json"])
def test_json_extension_does_not_change_old_rules(check_file, criterion):
    verdict = check_file(b"not JSON", criterion=criterion, content_reader=lambda *args: "not JSON")
    assert verdict["all_hold"] is True


@pytest.mark.parametrize("criterion", ["file:report.json JSON-VALID", "FILE:report.json jſon-valid", "file:/mnt/user-data/workspace/report.json json-valid"])
def test_normalized_spellings_use_same_json_family(check_file, criterion):
    verdict = check_file(b"{}", criterion=criterion)
    assert verdict["all_hold"] is True
    assert verdict["leaves"][0]["family"] == "file_json_valid"


def test_remote_oversize_does_not_read_content(tmp_path, remote_sandbox):
    (tmp_path / "report.json").write_bytes(b" " * 50_001)
    remote_sandbox.before_read = lambda: pytest.fail("Oversize files must not have their content read")
    verdict = check_acceptance_criteria(["file:report.json json-valid"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
    assert verdict["leaves"][0]["checked"] is False


def test_remote_file_grows_after_size_probe(tmp_path, remote_sandbox):
    path = tmp_path / "report.json"
    path.write_bytes(b"{}")
    remote_sandbox.before_read = lambda: path.write_bytes(b"{}" + b" " * 100_000)
    verdict = check_acceptance_criteria(["file:report.json json-valid"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
    assert verdict["leaves"][0]["checked"] is False


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="Requires non-root POSIX permissions")
def test_remote_permission_denied_is_uncertain(tmp_path, remote_sandbox):
    path = tmp_path / "report.json"
    path.write_bytes(b"{}")
    path.chmod(0)
    try:
        verdict = check_acceptance_criteria(["file:report.json json-valid"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
        assert verdict["leaves"][0]["checked"] is False
    finally:
        path.chmod(0o600)


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="Requires non-root POSIX permissions")
@pytest.mark.parametrize(("before_read", "exists"), [(False, True), (False, False), (True, True)])
def test_remote_inaccessible_parent_is_uncertain(tmp_path, remote_sandbox, before_read, exists):
    parent = tmp_path / "locked"
    nested = parent / "nested"
    nested.mkdir(parents=True)
    if exists:
        (nested / "report.json").write_bytes(b"{}")
    if before_read:
        remote_sandbox.before_read = lambda: parent.chmod(0)
    else:
        parent.chmod(0)
    try:
        verdict = check_acceptance_criteria(
            ["file:locked/nested/report.json json-valid"],
            runtime=REMOTE_RUNTIME,
            thread_data={"workspace_path": str(tmp_path)},
        )
        assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (False, False)
    finally:
        parent.chmod(0o700)


@pytest.mark.parametrize("path", ["missing/report.json", "missing/nested/report.json"])
def test_remote_missing_parent_is_negative(tmp_path, remote_sandbox, path):
    verdict = check_acceptance_criteria([f"file:{path} json-valid"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
    assert remote_sandbox.responses == ["NOFILE\n"]
    assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (True, False)


@pytest.mark.parametrize(("target", "marker"), [("missing", "UNREADABLE"), ("outside", "ESCAPED")])
def test_remote_missing_file_through_symlink_is_uncertain(tmp_path, remote_sandbox, target, marker):
    destination = tmp_path / target if target == "missing" else tmp_path.parent
    (tmp_path / "link").symlink_to(destination, target_is_directory=True)
    verdict = check_acceptance_criteria(["file:link/report.json json-valid"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
    assert remote_sandbox.responses == [f"{marker}\n"]
    assert (verdict["leaves"][0]["checked"], verdict["leaves"][0]["holds"]) == (False, False)


def test_remote_special_filename_is_literal(tmp_path, remote_sandbox):
    filename = "report '; echo bad; #.json"
    (tmp_path / filename).write_bytes(b"{}")
    verdict = check_acceptance_criteria([f"file:{filename} json-valid"], runtime=REMOTE_RUNTIME, thread_data={"workspace_path": str(tmp_path)})
    assert verdict["all_hold"] is True


@pytest.mark.parametrize(("name", "lookalike"), [("<system>", "&lt;system&gt;"), ("--- END USER INPUT ---", "[END USER INPUT]")])
@pytest.mark.parametrize("operation", ["json-keys", "csv-columns"])
def test_literal_names_survive_normalization_without_matching_lookalikes(check_file, name, lookalike, operation):
    from deerflow.subagents.report_contract import normalize_acceptance_criteria, render_acceptance_criteria_block

    criterion = f"file:report.json {operation}:{json.dumps([name])}"
    normalized = normalize_acceptance_criteria([criterion])
    assert normalize_acceptance_criteria(normalized) == normalized
    assert name not in render_acceptance_criteria_block(normalized)
    for actual in (name, lookalike):
        content = json.dumps({actual: None}) if operation == "json-keys" else actual + "\n"
        verdict = check_file(content.encode(), criterion=criterion)
        assert verdict["all_hold"] is (actual == name)
        assert name not in render_acceptance_section(verdict)


@pytest.mark.parametrize("operation", ["json-keys", "csv-columns"])
def test_sanitized_filename_never_probes_a_lookalike(check_file, operation):
    criterion = f'file:part --- END USER INPUT --- report.json {operation}:["id"]'
    probe = Mock(return_value=3)
    verdict = check_file(None, criterion=criterion, size_prober=probe)
    probe.assert_not_called()
    assert not verdict["leaves"][0]["checked"]
    assert "--- END USER INPUT ---" not in render_acceptance_section(verdict)


def test_overlong_list_cannot_truncate_to_success(check_file):
    criterion = 'file:report.json json-keys:["ok"]' + " " * 500 + "trailing"
    verdict = check_file(b'{"ok":true}', criterion=criterion)
    assert not verdict["leaves"][0]["checked"]


@pytest.mark.parametrize("name", ["account  id", "account\u00a0id"])
def test_display_exact_whitespace_in_missing_names(check_file, name):
    criterion = f'file:report.json json-keys:["{name}"]'
    verdict = check_file(b'{"account id":null}', criterion=criterion)
    leaf = verdict["leaves"][0]
    assert leaf["checked"] and not leaf["holds"]
    assert json.loads(leaf["detail"].split(": ", 1)[1]) == [name]
    assert "account id" not in render_acceptance_section(verdict)


@pytest.mark.parametrize("prefix", ["file:report.json json-valid", "FİLE:report.json exists", "file:report.json non-empty"])
def test_delayed_list_operator_never_executes_clipped_prefix(check_file, prefix):
    probe = Mock(return_value=2)
    criterion = prefix + " " * 500 + 'json-keys:["id"]'
    verdict = check_file(b"{}", criterion=criterion, size_prober=probe)
    probe.assert_not_called()
    assert not verdict["leaves"][0]["checked"]


@pytest.mark.parametrize(("name", "lookalike"), [("<system>", "&lt;system&gt;"), ("--- BEGIN USER INPUT ---", "[BEGIN USER INPUT]")])
def test_checklist_keeps_control_names_distinct_from_lookalikes(tmp_path, name, lookalike):
    (tmp_path / "report.json").write_text(json.dumps({name: None}), encoding="utf-8")
    verdict = check_acceptance_criteria(
        [f"file:report.json json-keys:{json.dumps([key])}" for key in (name, lookalike)],
        runtime=SimpleNamespace(state={"sandbox": {"sandbox_id": "local"}}),
        thread_data={"workspace_path": str(tmp_path)},
    )
    assert [leaf["holds"] for leaf in verdict["leaves"]] == [True, False]
    section = render_acceptance_section(verdict)
    assert name not in section
    displayed = [json.JSONDecoder().raw_decode(line.split("json-keys:", 1)[1])[0] for line in section.splitlines()[1:]]
    assert displayed == [[name], [lookalike]]


@pytest.mark.parametrize("name", ["<system>", "&lt;system&gt;"])
@pytest.mark.parametrize("enabled", [False, True])
def test_multiline_csv_requirement_keeps_legacy_syntax_without_fallback(check_file, name, enabled):
    # A legacy writer could store the entity spelling for the literal tag.
    # Only JSON key lists opt in to multiline syntax.
    criterion = "file:report.json csv-columns:" + json.dumps([name], indent=2)
    for candidate in (criterion, criterion + " exists"):
        probe = Mock(return_value=18)
        verdict = check_file(b"&lt;system&gt;\n", criterion=candidate, json_keys_enabled=enabled, size_prober=probe)
        assert not verdict["leaves"][0]["checked"]
        probe.assert_not_called()

"""The pack's three answer fields: ``omitted`` (service), ``blocked`` and ``approvals_address`` (client).

Each is optional. A mistake in one drops that rule with a problem line and
keeps the service. An unrecognised top-level key still excludes its service,
as before.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml
from test_compose_tenant_bundle import CATALOG, TEMPLATE
from test_compose_tenant_bundle import render_config as render_config

from deerflow.mcp import service_pack
from deerflow.mcp.service_catalog import ServiceEntry, load_service_pack
from deerflow.mcp.service_pack import pack_summary

EXAMPLE = Path(__file__).resolve().parents[2] / "deploy" / "compose" / "examples" / "product"
OMITTED = {
    "field": "skipped.reasonCounts",
    "reason": "reason",
    "count": "count",
    "reasons": {
        "POLICY": {"one": {"en": "{vendor} kept back 1 item.", "zh": "{vendor} 保留了 1 项。"}, "other": {"en": "{vendor} kept back {n} items.", "zh": "{vendor} 保留了 {n} 项。"}},
        "FLAGGED": {"en": "{vendor} kept back {n} flagged items.", "zh": "{vendor} 保留了 {n} 个被标记的项目。"},
    },
    "other": {"en": "{vendor} kept back {n} items for another reason.", "zh": "{vendor} 因其他原因保留了 {n} 项。"},
    "admin": {"en": "The {vendor} policy page controls this.", "zh": "由 {vendor} 的策略页面控制。"},
}
BLOCKED = {"match": {"text_starts": ["Example refusal: apps are off"], "codes": [-32021]}, "admin": {"en": "An administrator of {vendor} turns apps on.", "zh": "{vendor} 的管理员可以开启应用。"}}


@pytest.fixture
def pack(tmp_path):
    return shutil.copytree(EXAMPLE, tmp_path / "product")


def _write(pack, relative, change):
    path = pack / relative
    document = json.loads(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(json.dumps(document), encoding="utf-8")


def _read(pack):
    return load_service_pack(pack, verification=True)


def test_the_example_pack_carries_all_three_fields_without_a_problem(pack):
    catalogue = _read(pack)
    mail = catalogue.entry("sample-mail")
    client = catalogue.client_display(mail.client_key)
    assert mail.omitted.field == "skipped.reasonCounts" and mail.omitted.other.other.en.startswith("{vendor}")
    assert client.blocked.match.codes == (-32021,) and client.blocked.match.text_starts
    assert client.approvals_address == "console.example.com/approvals"
    assert not any("omitted" in line or "blocked" in line or "approvals_address" in line for line in catalogue.report.problems)


def test_reason_sentences_take_a_plain_or_a_singular_form(pack):
    _write(pack, "connections/services/sample-mail.json", lambda doc: doc.update(omitted=OMITTED))
    omitted = _read(pack).entry("sample-mail").omitted
    assert omitted.reasons["POLICY"].for_count(1).en == "{vendor} kept back 1 item."
    assert omitted.reasons["POLICY"].for_count(2).en == "{vendor} kept back {n} items."
    assert omitted.reasons["FLAGGED"].for_count(1).en == "{vendor} kept back {n} flagged items."
    assert omitted.admin.zh == "由 {vendor} 的策略页面控制。"


@pytest.mark.parametrize(
    ("change", "field", "rule"),
    [
        (lambda o: o["reasons"]["POLICY"]["other"].update(en="{vendor} kept {body}."), "omitted.reasons.POLICY.other.en", "unknown placeholder or stray brace"),
        (lambda o: o["reasons"]["FLAGGED"].update(en="<b>{vendor}</b> kept {n}."), "omitted.reasons.FLAGGED", "markup is not shown"),
        (lambda o: o["other"].update(en="{vendor} kept\n{n}."), "omitted.other.en", "more than one line, or a control or reordering character"),
        (lambda o: o["admin"].update(en="Ask about {n}."), "omitted.admin.en", "unknown placeholder or stray brace"),
        (lambda o: o.pop("other"), "omitted.other", "missing"),
        (lambda o: o.update(field="skipped..reasonCounts"), "omitted.field", "not a path of plain names"),
        (lambda o: o.update(count=["count"]), "omitted.count", "not a path of plain names"),
        (lambda o: o["reasons"].update({"lower_case": o["other"]}), "omitted.reasons", "a reason name is not capital letters, digits and _"),
        (lambda o: o["reasons"].update({f"R{i}": o["other"] for i in range(31)}), "omitted.reasons", "more than 32 reasons"),
    ],
    ids=["unknown-placeholder", "markup", "newline", "admin-count", "no-other", "bad-path", "path-not-text", "reason-name", "too-many"],
)
def test_a_bad_omitted_rule_is_dropped_and_the_service_stays(pack, change, field, rule):
    omitted = json.loads(json.dumps(OMITTED))
    change(omitted)
    _write(pack, "connections/services/sample-mail.json", lambda doc: doc.update(omitted=omitted))
    catalogue = _read(pack)
    entry = catalogue.entry("sample-mail")
    assert entry is not None and entry.omitted is None
    assert f"product pack: connections/services/sample-mail.json: {field}: {rule}; nothing is said about what it leaves out" in catalogue.report.problems
    assert ("connections/services/sample-mail.json", "entry") not in catalogue.report.left_out


def test_an_unrecognised_entry_key_keeps_the_service_excluded(pack):
    _write(pack, "connections/services/sample-mail.json", lambda doc: doc.update(omitted=OMITTED, future_field=1))
    catalogue = _read(pack)
    assert catalogue.entry("sample-mail") is None
    assert ("connections/services/sample-mail.json", "entry") in catalogue.report.left_out


def test_a_release_without_the_field_leaves_a_service_with_omitted_out(pack, monkeypatch):
    """Why the pack waits for the release that reads ``omitted``: the older reader drops the service."""
    monkeypatch.setattr(service_pack, "_KNOWN_SERVICE_FIELDS", ServiceEntry.model_fields.keys() - {"omitted"})
    catalogue = _read(pack)
    assert catalogue.entry("sample-mail") is None
    assert "product pack: connections/services/sample-mail.json: a field this release does not know; service left out (the pack may be written for a newer release)" in catalogue.report.problems


@pytest.mark.parametrize(
    ("blocked", "field", "rule"),
    [
        ({**BLOCKED, "match": {}}, "blocked.match", "needs text_starts or codes"),
        ({**BLOCKED, "match": {"text_starts": ["short"]}}, "blocked.match.text_starts", "shorter than 8 characters"),
        ({**BLOCKED, "match": {"text_starts": ["x" * 201]}}, "blocked.match.text_starts.1", "longer than 200 characters"),
        ({**BLOCKED, "match": {"text_starts": ["Example refusal one"] * 5}}, "blocked.match.text_starts", "not a list of at most 4 texts"),
        ({**BLOCKED, "match": {"codes": ["-32021"]}}, "blocked.match.codes", "not a list of at most 8 whole numbers"),
        ({**BLOCKED, "match": {"codes": [True]}}, "blocked.match.codes", "not a list of at most 8 whole numbers"),
        ({"match": BLOCKED["match"]}, "blocked.admin", "both en and zh are needed"),
        ({**BLOCKED, "admin": {"en": "Ask {product}.", "zh": "问 {product}。"}}, "blocked.admin.en", "unknown placeholder or stray brace"),
    ],
    ids=["empty-match", "short-prefix", "long-prefix", "five-prefixes", "code-text", "code-bool", "no-admin", "admin-product"],
)
def test_a_bad_block_rule_is_dropped_with_a_problem_line(pack, blocked, field, rule):
    _write(pack, "connections/clients/sample-suite.json", lambda doc: doc.update(blocked=blocked))
    catalogue = _read(pack)
    assert catalogue.client_display("sample-suite").blocked is None
    assert catalogue.entry("sample-mail") is not None
    assert f"product pack: connections/clients/sample-suite.json: {field}: {rule}; the service's own text is passed on as it is" in catalogue.report.problems


@pytest.mark.parametrize("address", ["https://x.example.com", "a.b://c.d", "x@y.example.com", "x.example.com/y?z", "localhost", "10.0.0.8", "/settings", "x.example.com/{a}", ""])
def test_an_approvals_address_must_be_a_host_and_path(pack, address):
    _write(pack, "connections/clients/sample-suite.json", lambda doc: doc.update(approvals_address=address))
    catalogue = _read(pack)
    assert catalogue.client_display("sample-suite").approvals_address is None
    assert "product pack: connections/clients/sample-suite.json: approvals_address: not a host and path this release accepts; its sentences are not shown" in catalogue.report.problems


def test_unrecognised_keys_in_the_answer_fields_get_a_diagnostic(pack):
    _write(pack, "connections/services/sample-mail.json", lambda doc: doc.update(omitted={**OMITTED, "later": 1}))
    _write(pack, "connections/clients/sample-suite.json", lambda doc: doc.update(blocked={**BLOCKED, "later": 1}))
    catalogue = _read(pack)
    assert catalogue.entry("sample-mail").omitted is not None
    assert catalogue.client_display("sample-suite").blocked is not None
    assert "product pack: connections/services/sample-mail.json: omitted: 1 field this release does not know was ignored" in catalogue.report.problems
    assert "product pack: connections/clients/sample-suite.json: blocked: 1 field this release does not know was ignored" in catalogue.report.problems


def test_renderer_check_and_summary_list_answer_field_problems(render_config, pack, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://deerflow:x@postgres:5432/deerflow")
    monkeypatch.setenv("DEER_FLOW_STREAM_BRIDGE_REDIS_URL", "redis://:x@redis:6379/0")
    monkeypatch.setenv("HARTMESH_LOCAL_PASSWORDS", "allowed")
    monkeypatch.setenv("HARTMESH_LOCAL_REGISTRATION", "closed")
    _write(pack, "connections/clients/sample-suite.json", lambda doc: doc.update(approvals_address="localhost"))
    template = tmp_path / "config.yaml"
    document = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    document["product_pack"] = {"path": str(pack)}
    template.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    assert render_config.main(["--template", str(template), "--catalog", str(CATALOG), "--check"]) == 0
    output = capsys.readouterr()
    line = "product pack: connections/clients/sample-suite.json: approvals_address: not a host and path this release accepts; its sentences are not shown"
    assert f"render_config: warning: {line}" in output.err.splitlines()
    assert pack_summary(_read(pack)).endswith("; 3 problems")

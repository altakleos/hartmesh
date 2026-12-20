"""Provider data must preserve the existing saved and bundled model calls."""

import ast
import json
from pathlib import Path

import httpx
import pytest
import yaml

from deerflow.config import managed_model_providers as presets
from deerflow.config.model_provider_catalog import ENTRY_FIELDS, classify, load_providers

PROFILE = Path(__file__).resolve().parents[2] / "deploy/compose"
EXAMPLE = PROFILE / "examples/product"
FILES = PROFILE / "providers/models"


# Where a carried entry is right and the older table, which a key saved under
# "Provider keys" is still called through, is not. Any other difference fails.
TABLE_EXCEPTIONS = {
    # DeepSeek serves one model under both names, and it sees pictures.
    ("deepseek", "deepseek-flash"): {"supports_vision": True},
    ("deepseek", "deepseek-v4-flash"): {"supports_vision": True},
}


def test_all_preset_settings():
    catalog = load_providers(None)
    assert not catalog.problems
    assert all(not p.verified for p in catalog.providers.values())
    ids = {"unlisted"}
    for node in ast.walk(ast.parse(Path(presets.__file__).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "model":
            rhs = node.comparators[0]
            values = getattr(presets, rhs.id) if isinstance(rhs, ast.Name) else ast.literal_eval(rhs)
            ids.update([values] if isinstance(values, str) else values)
    used = set()
    for old in presets.PROVIDERS:
        if old.endpoint:
            p = catalog.providers[old.id]
            for model in ids:
                expected = presets.resolve_preset_model(old.id, model, "demo")
                if (old.id, model) in TABLE_EXCEPTIONS:
                    expected = {**expected, **TABLE_EXCEPTIONS[old.id, model]}
                    used.add((old.id, model))
                assert p.settings(model, "demo") == expected, (old.id, model)
    assert used == set(TABLE_EXCEPTIONS)
    assert "openai-compatible" not in catalog.providers


def rows():
    for path in sorted(FILES.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        for row in data["models"]:
            name = path.stem.split("-")[1]
            if name == "moonshot":
                name = "moonshot-cn"
            if name == "volcengine":
                name = "doubao-coding" if "/coding/" in row["api_base"] else "doubao"
            yield name, data["env"], row


def test_bundle_bindings():
    providers = load_providers(None).providers
    for name, setting, row in rows():
        p = providers[name]
        assert row["model_provider"] == name
        assert setting in p.key.settings and row[p.key_field] == "$" + setting
        if name != "atlascloud" or row["use"].startswith("langchain"):
            assert row["use"] == p.use
        for field in ("api_base", "base_url"):
            if field in row:
                assert (p.address_field, p.address) == (field, row[field])
        if name in {"openai", "gemini", "moonshot-cn", "mimo", "novita", "atlascloud"}:
            model = next(m for m in p.models if m.id == row["model"])
            assert model.entry == {k: v for k, v in row.items() if k in ENTRY_FIELDS}


def test_implicit_sdk_routes(monkeypatch):
    from deerflow.config.app_config import AppConfig
    from deerflow.config.sandbox_config import SandboxConfig
    from deerflow.models.factory import create_chat_model

    class Sent(BaseException):
        pass

    paths = []

    def capture(self, request, **kwargs):
        paths.append(request.url.path)
        raise Sent

    monkeypatch.setattr(httpx.Client, "send", capture)
    for var in ("DEEPSEEK_API_BASE", "OPENAI_BASE_URL", "OPENAI_API_BASE", "ANTHROPIC_BASE_URL", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI"):
        monkeypatch.delenv(var, raising=False)
    providers = load_providers(None).providers
    for name, setting, row in rows():
        if "base_url" in row or "api_base" in row:
            continue
        monkeypatch.setenv(setting, "demo")
        p = providers[name]
        calls = [{**row, p.key_field: "demo"}]
        if name != "gemini":
            calls.append(dict(p.settings(row["model"], "demo"), name=row["name"], model=row["model"]))
        for model in calls:
            config = AppConfig(sandbox=SandboxConfig(use="test"), models=[model])
            with pytest.raises(Sent):
                create_chat_model(name=row["name"], app_config=config, attach_tracing=False).invoke("test")
    assert paths == ["/v1/responses", "/v1/responses", "/v1/responses", "/v1/responses", "/v1/messages", "/v1/messages", "/v1beta/models/gemini-3.8-flash:generateContent", "/v1/chat/completions", "/chat/completions"]


def example():
    return json.loads((EXAMPLE / "models/providers/harbor.json").read_text())


@pytest.mark.parametrize(
    "change",
    [
        {"format": 2},
        {"entry": {"reasoning": {"effort": {"values": ["low"], "path": "base_url"}}}},
        {"entry": {"when_thinking_enabled": {"temperature": "cold"}}},
        {"key_field": "gemini_api_key"},
        {"signs": {"limit_reached": [{"status": 429, "message_has": None}]}},
        {"entry": {"reasoning": {"effort": {"values": ["high"], "path": "default_headers.sample"}}}},
        {"id": "different"},
        {"use": "demo:Unlisted"},
        {"address": "http://outside.test"},
        {"address_field": "url"},
        {"entry": {"headers": {}}},
        {"entry": {"when_thinking_enabled": {"extra_body": {"api_key": "private"}}}},
        {"entry": {"reasoning": "$PRIVATE"}},
        {"key": {**example()["key"], "settings": ["not-a-setting"]}},
        {"list": {**example()["list"], "path": "/../elsewhere"}},
        {"signs": {"key_refused": [{"status": 401, "extra": False}]}},
        {"same_as": {"alias": "missing:identifier"}},
        {"picture": "bad.png"},
        {"picture": "bad.jpg"},
    ],
)
def test_fault_is_local(tmp_path, change):
    folder = tmp_path / "models/providers"
    folder.mkdir(parents=True)
    for name in ("bad", "good"):
        data = {**example(), "id": name, "picture": None, "name": "private-value"}
        if name == "bad":
            data.update(change)
        (folder / f"{name}.json").write_text(json.dumps(data))
    (folder / "bad.png").write_bytes(bytes(1024 * 1024 + 1))
    (folder / "bad.jpg").write_bytes(b"wrong")
    c = load_providers(tmp_path)
    assert "good" in c.providers and "bad" not in c.providers
    (problem,) = c.problems
    assert "bad.json" in problem and "private-value" not in problem and "outside.test" not in problem
    assert len(problem.splitlines()) == 1


def test_override_and_aliases(tmp_path):
    folder = tmp_path / "models/providers"
    folder.mkdir(parents=True)
    for name, target in [("openai", None), ("relay", "openai:wave"), ("recursive", "relay:wave")]:
        data = {**example(), "id": name, "picture": None, "same_as": {"wave": target} if target else {}}
        (folder / f"{name}.json").write_text(json.dumps(data))
    c = load_providers(tmp_path)
    assert c.providers["openai"].name == "Harbor"
    assert "relay" in c.providers and "recursive" not in c.providers


def test_signs():
    p = load_providers(EXAMPLE).providers["harbor"]
    assert classify(p, 429, {"detail": {"kind": "spent"}}, "") == ("limit_reached", "key")
    assert classify(p, 429, {"kind": "spent"}, "") is None
    assert classify(p, 429, {"detail": {"kind": "slow"}}, "") is None
    assert classify(p, 402, {}, "") == ("limit_reached", "key")
    assert classify(p, 403, {}, "access suspended") == ("key_refused", "key")
    assert classify(p, 403, {}, "no") is None
    assert classify(p, 404, {}, "") == ("model_gone", "model")
    for other in (None, load_providers(None).providers["openai"]):
        assert classify(other, 401, {}, "") == ("key_refused", "key")
        assert classify(other, 404, {}, "") == ("model_gone", "model")
        assert classify(other, 404, {}, "", on_model=False) is None
        for status in (403, 429):
            assert classify(other, status, {}, "") is None


def _signed(signs):
    from deerflow.config.model_provider_catalog import Provider

    return Provider.model_validate({**example(), "signs": signs})


def test_general_signs_hold_for_each_kind_not_written():
    limit = _signed({"limit_reached": [{"status": 429, "where": "error.code", "is": ["spent"]}]})
    assert classify(limit, 429, {"error": {"code": "spent"}}, "") == ("limit_reached", "key")
    assert classify(limit, 401, {}, "") == ("key_refused", "key")
    assert classify(limit, 404, {}, "") == ("model_gone", "model")
    assert classify(limit, 404, {}, "", on_model=False) is None
    for status in (403, 429, 402):
        assert classify(limit, status, {}, "") is None

    refused = _signed({"key_refused": [{"status": 400, "message_has": ["revoked"]}]})
    assert classify(refused, 400, {}, "key revoked") == ("key_refused", "key")
    assert classify(refused, 401, {}, "") is None
    assert classify(refused, 404, {}, "") == ("model_gone", "model")

    gone = _signed({"model_gone": [{"status": 400, "message_has": ["retired"]}], "key_refused": []})
    assert classify(gone, 400, {}, "model retired") == ("model_gone", "model")
    assert classify(gone, 400, {}, "model retired", on_model=False) is None
    assert classify(gone, 404, {}, "") is None
    assert classify(gone, 401, {}, "") == ("key_refused", "key")


def test_invalid_replacement_restores_alias_target(tmp_path):
    folder = tmp_path / "models/providers"
    folder.mkdir(parents=True)
    for name, target in [("openai", "missing:wave"), ("relay", "openai:gpt-4.1")]:
        data = {**example(), "id": name, "picture": None, "same_as": {"wave": target}}
        (folder / f"{name}.json").write_text(json.dumps(data))
    catalog = load_providers(tmp_path)
    assert len(catalog.problems) == 1 and "openai.json" in catalog.problems[0]
    assert catalog.providers["relay"].same_as == {"wave": "openai:gpt-4.1"}


def test_aliases_follow_restored_targets_across_layers(tmp_path):
    folder = tmp_path / "models/providers"
    folder.mkdir(parents=True)
    for name, aliases in [
        ("anthropic", {}),
        ("bridge", {"other": "anthropic:claude-opus-4-20250514"}),
        ("openai", {"wave": "bridge:wave"}),
        ("relay", {"wave": "openai:gpt-4.1"}),
    ]:
        data = {**example(), "id": name, "picture": None, "same_as": aliases}
        (folder / f"{name}.json").write_text(json.dumps(data))
    catalog = load_providers(tmp_path)
    assert len(catalog.problems) == 2
    assert "bridge" not in catalog.providers and "relay" in catalog.providers
    assert catalog.providers["openai"].name == "OpenAI"

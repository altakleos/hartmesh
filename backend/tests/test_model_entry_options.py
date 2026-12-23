import json
import time

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_model_provider_catalog import example

from deerflow.config.app_config import AppConfig
from deerflow.config.model_lists import _entry
from deerflow.config.model_provider_catalog import carried, load_providers
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.models.factory import create_chat_model


def write_pack(root, name, **data):
    folder = root / "models/providers"
    folder.mkdir(parents=True, exist_ok=True)
    values = {**example(), "picture": None, "id": name, **data}
    (folder / f"{name}.json").write_text(json.dumps(values))


def entry(pid, remote, **options):
    provider = carried()[pid]
    return {"name": "trial", "model": remote, **provider.settings(remote, "local-only"), **options}


class Captured(BaseException):
    pass


@pytest.fixture
def wire(monkeypatch):
    seen = []

    def send(self, request, **kwargs):
        seen.append(json.loads(request.read()))
        raise Captured

    monkeypatch.setattr(httpx.Client, "send", send)
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)

    def capture(row, *, messages="ping", call=None, **options):
        config = AppConfig(sandbox=SandboxConfig(use="test"), models=[row])
        client = create_chat_model(name=row["name"], app_config=config, attach_tracing=False, **options)
        with pytest.raises(Captured):
            client.invoke(messages, **(call or {}))
        body = seen.pop()
        assert "tool_call_ids" not in json.dumps(body)
        assert "leaves_out" not in json.dumps(body)
        return body

    return capture


def test_sampling_is_removed_after_binding(wire, tmp_path):
    row = entry("openai", "tiny", temperature=0.2, top_p=0.5)
    assert wire(row)["temperature"] == 0.2
    row["leaves_out"] = ["temperature", "top_logprobs"]
    for options in ({}, {"model_overrides": {"temperature": 0.3}}, {"temperature": 0.4}, {"call": {"temperature": 0.6, "extra_body": {"top_logprobs": 1, "seed": 2}}}):
        body = wire(row, **options)
        assert "temperature" not in body and "top_logprobs" not in body
        assert body["top_p"] == 0.5
        if "call" in options:
            assert body["seed"] == 2

    write_pack(tmp_path, "harbor", entry={"leaves_out": ["temperature"]})
    providers = load_providers(tmp_path).providers
    packed, _ = _entry({"name": "test", "display_name": "Test", "model_provider": "harbor", "model": "wave", "api_key": "$HARBOR_ACCESS_KEY", "temperature": 0.2}, providers)
    packed["api_key"] = "local-only"
    assert "temperature" not in wire(packed)


@pytest.mark.parametrize("use", ["langchain_anthropic:ChatAnthropic", "langchain_anthropic.chat_models:ChatAnthropic"])
def test_anthropic_catalog_cache_uses_selected_models_sampling_policy(wire, use):
    row = entry("anthropic", "claude-sonnet-5-5", model_provider="anthropic", use=use)
    call = {"temperature": 0.5, "extra_body": {"top_p": 0.7}}
    body = wire(row, call=call, thinking_enabled=True)
    assert body["model"] == "claude-sonnet-5-5"
    assert body["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert "temperature" not in body and "top_p" not in body

    row = entry(
        "anthropic",
        "operator-selected",
        model_provider="messages-compatible",
        use=use,
        base_url="https://messages.example.invalid",
    )
    body = wire(row, call=call)
    assert body["model"] == "operator-selected"
    assert body["messages"][0]["content"] == "ping"
    assert (body["temperature"], body["top_p"]) == (0.5, 0.7)


def test_tool_ids_do_not_change_generation_settings(wire):
    calls = [{"id": i, "name": "lookup", "args": {"q": i}} for i in ("abc", "xyz")]
    messages = [HumanMessage("start"), AIMessage("", tool_calls=calls), ToolMessage("second", tool_call_id="xyz"), ToolMessage("first", tool_call_id="abc")]
    row = entry("gemini", "gemini-trial", temperature=0.7)
    old = wire(row, messages=messages)
    assert old["generationConfig"]["temperature"] == 0.7
    row["tool_call_ids"] = True
    updated = wire(row, messages=messages)
    assert old["generationConfig"] == updated["generationConfig"]
    for block, kind, ids in ((1, "functionCall", ["abc", "xyz"]), (2, "functionResponse", ["xyz", "abc"])):
        assert [p[kind]["id"] for p in updated["contents"][block]["parts"]] == ids
        assert all("id" not in p[kind] for p in old["contents"][block]["parts"])
    row["leaves_out"] = ["temperature"]
    assert "temperature" not in wire(row)["generationConfig"]
    del row["temperature"]
    assert "temperature" not in wire(row)["generationConfig"]


def level(path, values):
    return {"thinking": "optional", "dialect": "none", "effort": {"path": path, "values": values, "default": values[0]}}


@pytest.mark.parametrize("pid,path,levels", [("gemini", "thinking_level", ["low", "medium", "high"]), ("anthropic", "effort", ["low", "medium", "high", "xhigh", "max"])])
def test_effort_when_enabled_only(wire, pid, path, levels):
    row = entry(pid, "trial", reasoning=level(path, levels))
    for on, value in [(True, v) for v in levels] + [(False, levels[-1])]:
        body = wire(row, thinking_enabled=on, reasoning_effort=value)
        actual = body.get("generationConfig", {}).get("thinkingConfig", {}).get("thinking_level") if pid == "gemini" else body.get("output_config", {}).get("effort")
        if on:
            assert actual.lower() == value
        else:
            assert actual is None


@pytest.mark.parametrize(
    "pid,options,field",
    [
        ("openai", {"leaves_out": ["surprise"]}, "leaves_out"),
        ("openai", {"reasoning": {"thinking": "optional", "effort": {"values": []}}}, "reasoning"),
        ("openai", {"tool_call_ids": True}, "tool_call_ids"),
        ("gemini", {"reasoning": level("effort", ["low"])}, "effort"),
        ("anthropic", {"reasoning": level("thinking_level", ["low"])}, "effort"),
        ("gemini", {"reasoning": level("thinking_level", ["low", "xhigh"])}, "thinking_level"),
        ("openai", {"reasoning": level("extra_body.reasoning.effort", ["low"]), "when_thinking_disabled": {"extra_body": {"reasoning": {"effort": "secretvalue"}}}}, "reasoning"),
    ],
)
def test_reports_invalid_model_without_its_values(tmp_path, pid, options, field):
    good = {"id": "clear", "name": "Clear", "entry": {}}
    bad = {"id": "cloudy", "name": "Cloudy", "entry": options}
    write_pack(tmp_path, pid, use=carried()[pid].use, models=[good, bad])
    write_pack(tmp_path, "sail", same_as={"wave": f"{pid}:clear"})
    catalog = load_providers(tmp_path)
    report = "\n".join(catalog.problems)
    assert field in report and pid in report and "cloudy" in report
    assert all(private not in report for private in ["secretvalue", "xhigh", "surprise"])
    assert catalog.providers[pid] == carried()[pid]
    assert not catalog.providers["sail"].same_as
    assert f"{pid}:clear" in "\n".join(catalog.lines())


def test_installed_model_defaults(wire):
    for model in ("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"):
        body = wire(entry("anthropic", model), thinking_enabled=True, temperature=0.5, top_k=5, top_p=0.3)
        assert not body.keys() & {"temperature", "top_p", "top_k"}
        assert body["output_config"]["effort"] == ("medium" if "haiku" in model else "high")
    body = wire(entry("anthropic", "claude-haiku-5-5"), thinking_enabled=False, reasoning_effort="max")
    assert "effort" not in body.get("output_config", {})
    body = wire(entry("gemini", "gemini-3.8-flash"), thinking_enabled=True)
    assert body["generationConfig"]["thinkingConfig"]["thinking_level"] == "MEDIUM"
    for model in ("gpt-6.1-terra", "gpt-6.2-sol", "gpt-6.3-astra"):
        body = wire(entry("openai", model), temperature=0.8, top_p=0.7, top_logprobs=4)
        assert not body.keys() & {"temperature", "top_p", "top_logprobs"}


@pytest.mark.parametrize("options", [{"effort": "max"}, {"call": {"output_config": {"effort": "max"}}}, {"model_overrides": {"model_kwargs": {"effort": "max"}}}])
def test_disabled_effort_cannot_be_restored_by_an_override(wire, options):
    body = wire(entry("anthropic", "claude-haiku-5-5"), thinking_enabled=False, **options)
    assert body["thinking"]["type"] == "disabled"
    assert "effort" not in body.get("output_config", {})


@pytest.mark.parametrize("options", [{"thinking_level": "high"}, {"call": {"thinking_level": "high"}}, {"model_overrides": {"thinking_level": "high"}}])
def test_off_request_does_not_supply_a_native_level(wire, options):
    body = wire(entry("gemini", "gemini-3.8-flash"), thinking_enabled=False, **options)
    assert "thinking_level" not in body.get("generationConfig", {}).get("thinkingConfig", {})


@pytest.mark.parametrize("pid,model", [("openai", "gpt-6.1-terra"), ("anthropic", "generic"), ("gemini", "generic")])
@pytest.mark.parametrize("source", ["model_overrides", "call", "direct"])
def test_injected_profile_options_are_never_sdk_arguments(wire, source, pid, model):
    settings = {"leaves_out": ["temperature"], "tool_call_ids": True}
    wire(entry(pid, model), **(settings if source == "direct" else {source: settings}))


def test_validate_sixty_models(tmp_path):
    write_pack(tmp_path, "test", models=[{"id": str(i), "name": "Test", "entry": {"reasoning": level("reasoning_effort", ["low", "high"])}} for i in range(60)])
    start = time.monotonic()
    catalog = load_providers(tmp_path)
    assert time.monotonic() - start < 5
    assert not catalog.problems
    assert len(catalog.providers["test"].models) == 60

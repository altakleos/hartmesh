"""The bundle's model rows send what their tables say, and are answered.

Each file of the bundle that offers a replaced model is rendered from its one
setting by the bundle's own renderer, each row is built by the production
model factory, and a stand-in for the company's service receives the request
and answers it: a plain message, a picture where the row sees pictures, a tool
and its result, and thinking on and off where the row can do both. Nothing is
sent to a company. That a turn on the whole stack is answered with each setting
alone is in ``test_telegram_compose_turn.py``.
"""

import json
import os
import re

import httpx
import pytest
import yaml
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_compose_operator_models import PROFILE
from test_model_lists import key_store, site  # noqa: F401 -- fixtures

from deerflow.config.app_config import AppConfig
from deerflow.config.sandbox_config import SandboxConfig
from deerflow.models.factory import create_chat_model

FILES = {path.stem: yaml.safe_load(path.read_text(encoding="utf-8")) for path in sorted((PROFILE / "providers/models").glob("*.yaml"))}
TOUCHED = ["10-openai", "30-gemini", "50-moonshot", "60-volcengine", "80-mimo", "90-novita", "95-atlascloud"]
ANSWER = "Answered by the stand-in."
PICTURE = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
RESULT = "The stand-in tool found 42."

# What each row's request must carry, by thinking on or off: the values of the
# tables as they reach the wire. A key mapped to None must be absent. A row
# whose thinking is required has no "off".
EXPECTED = {
    "gpt-6.1-terra": {True: {"reasoning.effort": "medium"}, False: {"reasoning.effort": "none"}},
    "gpt-6.2-sol": {True: {"reasoning.effort": "medium"}},
    # The retired row's 8192 is not carried over.
    "gemini-3.8-flash": {True: {"generationConfig.maxOutputTokens": None}},
    # Nothing of Kimi K2.5's row: no token cap, no thinking switch.
    "kimi-k3.1-pro": {True: {"reasoning_effort": "max", "max_tokens": None, "thinking": None}},
    "novita-deepseek-v4.1-flash": {
        True: {"separate_reasoning": True, "enable_thinking": None, "max_tokens": 32000, "temperature": None, "thinking": None},
        False: {"enable_thinking": False, "separate_reasoning": None, "max_tokens": 32000, "temperature": None, "thinking": None},
    },
    # Unchanged; the plain OpenAI client sends the cap under OpenAI's newer name.
    "atlascloud-deepseek-v3.2": {False: {"max_completion_tokens": 8192, "temperature": 0.7}},
    # Replacements whose models the carried entries do not know yet: no values.
    "doubao-seed-2.0-lite": {False: {"thinking": None, "max_tokens": None}},
    "glm-5.3-cp": {False: {"thinking": None, "max_tokens": None}},
    "deepseek-v4-pro-cp": {},
    "mimo-v2.6-pro": {False: {"thinking": None, "max_tokens": None}},
}


@pytest.fixture(autouse=True)
def _nothing_ambient(monkeypatch):
    """A developer's own keys and gateways must not reach the stand-in's records."""
    for var in list(os.environ):
        if re.search(r"(_API_KEY|_TOKEN|_SECRET|_ORG_ID|_PROJECT_ID|_CREDENTIALS)$", var):
            monkeypatch.delenv(var)
    for var in ("DEEPSEEK_API_BASE", "OPENAI_BASE_URL", "OPENAI_API_BASE", "ANTHROPIC_BASE_URL", "GOOGLE_GENAI_USE_VERTEXAI"):
        monkeypatch.delenv(var, raising=False)


def _reply(request):
    path = request.url.path
    if path.endswith("/responses"):
        message = {"id": "msg_1", "type": "message", "status": "completed", "role": "assistant", "content": [{"type": "output_text", "text": ANSWER, "annotations": []}]}
        usage = {"input_tokens": 1, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 1, "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 2}
        settings = {"parallel_tool_calls": True, "tool_choice": "auto", "tools": [], "metadata": {}}
        return {"id": "resp_1", "object": "response", "created_at": 1800000000, "status": "completed", "model": "stand-in", "output": [message], "usage": usage, **settings}
    if path.endswith("/chat/completions"):
        choice = {"index": 0, "message": {"role": "assistant", "content": ANSWER}, "finish_reason": "stop"}
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        return {"id": "chatcmpl-1", "object": "chat.completion", "created": 1800000000, "model": "stand-in", "choices": [choice], "usage": usage}
    if path.endswith("/messages"):
        usage = {"input_tokens": 1, "output_tokens": 1}
        return {"id": "msg_1", "type": "message", "role": "assistant", "model": "stand-in", "content": [{"type": "text", "text": ANSWER}], "stop_reason": "end_turn", "stop_sequence": None, "usage": usage}
    if path.endswith(":generateContent"):
        candidate = {"content": {"role": "model", "parts": [{"text": ANSWER}]}, "finishReason": "STOP", "index": 0}
        return {"candidates": [candidate], "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2}}
    raise AssertionError(f"no stand-in for {request.url}")


@pytest.fixture
def stand_in(monkeypatch):
    seen = []

    def handle(self, request):
        request.read()
        seen.append(request)
        return httpx.Response(200, json=_reply(request), request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    return seen


def _rendered(site, monkeypatch, stem):  # noqa: F811 - the imported fixture's value
    renderer, shared, _tenant, env = site
    shared.unlink()
    setting = FILES[stem]["env"]
    env = dict(env, **{setting: f"key-{setting.lower()}"})
    monkeypatch.setenv(setting, env[setting])
    document = yaml.safe_load(renderer.render(env))
    rows = [{k: env[v[1:]] if isinstance(v, str) and v.startswith("$") else v for k, v in row.items()} for row in document["models"]]
    return document, rows, env[setting]


def _modes(row):
    thinking = (row.get("reasoning") or {}).get("thinking")
    return {"optional": [True, False], "required": [True]}.get(thinking, [False])


def _lookup(query: str) -> str:
    """Look something up."""
    return RESULT


def _ask(row, thinking, messages, tools=()):
    config = AppConfig(sandbox=SandboxConfig(use="test"), models=[row])
    model = create_chat_model(name=row["name"], thinking_enabled=thinking, app_config=config, attach_tracing=False)
    if tools:
        model = model.bind_tools(list(tools))
    return model.invoke(messages)


def _at(body, dotted):
    value = body
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _sent(request):
    return json.loads(request.content) if request.content else {}


@pytest.mark.parametrize("stem", TOUCHED)
def test_each_setting_alone_makes_its_first_row_the_default(site, monkeypatch, stem):  # noqa: F811 - imported fixture
    document, rows, _key = _rendered(site, monkeypatch, stem)
    assert [row["name"] for row in rows] == [row["name"] for row in FILES[stem]["models"]]
    assert document.get("model_policy", {}).get("default") in (None, rows[0]["name"])


@pytest.mark.parametrize("stem", TOUCHED)
def test_each_row_sends_its_tables_values_and_is_answered(site, monkeypatch, stand_in, stem):  # noqa: F811 - imported fixture
    _document, rows, key = _rendered(site, monkeypatch, stem)
    for row in rows:
        expected = EXPECTED[row["name"]]
        for thinking in _modes(row):
            stand_in.clear()
            plain = _ask(row, thinking, [HumanMessage("Hello")])
            assert plain.content == ANSWER or ANSWER in json.dumps(plain.content), (row["name"], thinking)
            (request,) = stand_in
            body = _sent(request)
            assert row["model"] in (body.get("model"), request.url.path.split("/models/")[-1].split(":")[0]), (row["name"], request.url)
            assert key in {request.headers.get(h, "").removeprefix("Bearer ") for h in ("authorization", "x-goog-api-key")}, row["name"]
            for place, value in expected.get(thinking, {}).items():
                assert _at(body, place) == value, (row["name"], thinking, place, _at(body, place))


@pytest.mark.parametrize("stem", TOUCHED)
def test_each_row_sees_a_picture_and_reads_a_tools_result(site, monkeypatch, stand_in, stem):  # noqa: F811 - imported fixture
    _document, rows, _key = _rendered(site, monkeypatch, stem)
    for row in rows:
        thinking = _modes(row)[0]
        if row.get("supports_vision"):
            stand_in.clear()
            picture = HumanMessage(content=[{"type": "text", "text": "What is this?"}, {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PICTURE}"}}])
            assert ANSWER in json.dumps(_ask(row, thinking, [picture]).content), row["name"]
            # Gemini's SDK writes the picture's bytes in URL-safe base64.
            sent = stand_in[0].content.decode()
            assert PICTURE in sent or PICTURE.replace("+", "-").replace("/", "_") in sent, row["name"]
        stand_in.clear()
        call = {"name": "_lookup", "args": {"query": "the answer"}, "id": "call_1", "type": "tool_call"}
        thought = {"reasoning_content": "First look it up."}
        history = [HumanMessage("What is the answer?"), AIMessage(content="", tool_calls=[call], additional_kwargs=thought), ToolMessage(RESULT, tool_call_id="call_1")]
        assert ANSWER in json.dumps(_ask(row, thinking, history, tools=[_lookup]).content), row["name"]
        sent = stand_in[0].content.decode()
        assert "_lookup" in sent and RESULT in sent, row["name"]
        if row["use"].endswith("PatchedChatStepFun") or row["use"].endswith("PatchedChatDeepSeek") and (row.get("reasoning") or {}).get("history") == "preserve":
            # The model's earlier reasoning goes back with its call.
            assistant = next(m for m in _sent(stand_in[0])["messages"] if m["role"] == "assistant")
            assert assistant.get("reasoning_content") == "First look it up.", row["name"]


# A key saved earlier under "Provider keys" is called through the older table,
# which this change leaves as it is: the same address, protocol and values.
SAVED = [
    ("openai", "gpt-4o", "/v1/chat/completions", {"model": "gpt-4o"}),
    ("anthropic", "claude-sonnet-4-20250514", "/v1/messages", {"model": "claude-sonnet-4-20250514", "thinking": {"type": "enabled", "budget_tokens": 1024}}),
]


@pytest.mark.parametrize(("provider", "model", "path", "sent"), SAVED, ids=[model for _, model, _, _ in SAVED])
def test_a_key_saved_earlier_is_called_as_before(stand_in, provider, model, path, sent):
    from deerflow.config.managed_models import ManagedModel

    saved = ManagedModel(name="kept", provider=provider, model=model, api_key="saved-key").runtime_config()
    config = AppConfig(sandbox=SandboxConfig(use="test"), models=[saved])
    answer = create_chat_model(name="kept", thinking_enabled="thinking" in sent, app_config=config, attach_tracing=False).invoke([HumanMessage("Hello")])

    assert ANSWER in json.dumps(answer.content)
    (request,) = stand_in
    assert request.url.path == path
    assert "saved-key" in {request.headers.get("authorization", "").removeprefix("Bearer "), request.headers.get("x-api-key", "")}
    body = _sent(request)
    for key, value in sent.items():
        assert body.get(key) == value, (model, key, body.get(key))

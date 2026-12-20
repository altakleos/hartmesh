"""What each kind of saved model sends to its provider, pinned from the code as it is.

Each ``ManagedModel`` record the ``/api/managed-models`` routes stored is
rebuilt for every run: its ``runtime_config()`` joins the effective ``AppConfig``
(``merge_managed_models``) and ``create_chat_model`` builds the client under the
saved name. A change to where those models are stored, or to the table that
routes them, must leave the request a provider receives untouched. This module is
the oracle for that: every case rebuilds one saved model and compares what it
sends over HTTP with ``fixtures/saved_model_requests.json``.

What a case does
    It saves a ``ManagedModel`` (explicit name, a stand-in key) to a store in a
    temporary runtime home, merges the store into an ``AppConfig``, and for each
    of the case's calls builds the client as ``make_lead_agent`` does
    (``create_chat_model(name, thinking_enabled=..., reasoning_effort=...,
    app_config=..., attach_tracing=False, model_overrides=...)``) and drives it
    with one fixed human message and no tools. Runs that stream ``messages`` (the
    web UI and the IM channels request ``messages-tuple``) make LangGraph stream
    the model call, so those calls use ``astream``. Scheduled and notification
    runs pass ``stream_mode=None``, which is ``values`` only; LangChain streams a
    model call only when a streaming handler is attached, which LangGraph does for
    ``messages``. The calls named ``thinking-on-not-streamed`` (one case per wire
    shape) use ``ainvoke`` and record the body such a run should send.

Nothing reaches the network. ``httpx.AsyncClient.send`` is replaced, so the real
address stays in the recorded URL and every client, however it was built, is
intercepted. The replacement answers HTTP 400 with a stand-in error; no SDK
retries that, so each call sends exactly one request, and the test asserts it.
The one exception is a call the SDK itself refuses before sending anything (an
unknown keyword argument); it is recorded as ``failure_before_sending``.
``httpx.Client.send`` raises: no case may take the synchronous path. Provider
environment variables (``OPENAI_*``, ``ANTHROPIC_*``, ``DEEPSEEK_*`` and so on) and
the tenant-written switch are removed for every case, because the SDKs turn them
into addresses and headers.

What is recorded, per saved model: the saved fields, the ``runtime_config()``
dump (without the key) and the client class; per call: ``thinking_enabled``,
``reasoning_effort`` and ``model_overrides`` as given, and the request (method,
URL without query string, query parameters if any, kept headers, JSON body). A call
that sends exactly what an earlier call of the same model sent records
``{"same_as": <that call>}`` instead of repeating it.

Headers. The key's value is replaced by ``<key>`` in the one header that carries
it (``authorization`` as ``Bearer <key>``, or ``x-api-key``); a case without a key
keeps the constant header the code sends. The exact names in ``DROPPED_HEADERS``
are dropped and listed in the fixture; any other header, including one that
appears with a new SDK, is recorded and shows up as a diff. ``host`` repeats the
URL, ``content-length`` follows the body, ``accept-encoding`` follows the installed
codecs, and ``user-agent`` and the platform and version ``x-stainless-*`` headers
describe the machine and the SDK release.

``context_window`` (only set on the built client's profile) and ``supports_vision``
(profile metadata the factory strips) never reach the wire; cases that set them
are compared with their base case in ``test_metadata_fields_leave_the_request_unchanged``.
``max_tokens`` and ``reasoning`` do change the request, by a different key for each
wire shape; the ``max-tokens-*`` cases are compared the same way and must differ.

Not covered: the connection check of ``/api/managed-models/test`` (its own
overrides and a bound tool), requests that bind tools, and the network path of a
tenant-written deployment (its transport checks the host's addresses before it
connects; the request it would carry is recorded).

Regenerating. ``REGENERATE_SAVED_MODEL_REQUESTS=1`` makes
``test_regenerate_fixture`` rebuild every case in one test and rewrite the
fixture; the comparison tests are skipped then. Run it in one process, not in
shards::

    cd backend && REGENERATE_SAVED_MODEL_REQUESTS=1 \\
        uv run --no-sync pytest tests/test_saved_model_requests.py -q

After a change that is meant to keep requests identical, nothing under ``calls``
may differ in ``git diff`` of the fixture; a difference there is a change of what a
provider receives. A difference in ``runtime_config`` or ``client`` needs judging
before it is regenerated, because a run reads the config above the client too:
``context_window`` becomes the profile's ``max_input_tokens`` (summarization
thresholds), the thinking contract decides whether a run turns thinking on and
which effort it requests, and ``supports_vision`` decides whether the image tool is
offered and whether image content is passed on.
"""

import json
import os
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

import anthropic
import httpx
import openai
import pytest
from langchain_core.messages import HumanMessage

from deerflow.community.endpoint_policy import TENANT_WRITTEN_ENV
from deerflow.config.app_config import AppConfig
from deerflow.config.managed_models import ManagedModel, ManagedModelStore, merge_managed_models
from deerflow.models.factory import create_chat_model

FIXTURE = Path(__file__).parent / "fixtures" / "saved_model_requests.json"
REGENERATING = os.environ.get("REGENERATE_SAVED_MODEL_REQUESTS") == "1"

MESSAGE = "Say hello."
STOP = "recorded-request-stop"
KEY_PLACEHOLDER = "<key>"
DROPPED_HEADERS = (
    "accept-encoding",
    "content-length",
    "host",
    "user-agent",
    "x-stainless-arch",
    "x-stainless-os",
    "x-stainless-package-version",
    "x-stainless-retry-count",
    "x-stainless-runtime",
    "x-stainless-runtime-version",
)
KEY_HEADERS = ("authorization", "x-api-key")
# SDKs and clients read these into addresses, keys and headers; no case may depend on the machine.
ENVIRONMENT_PREFIXES = ("OPENAI_", "ANTHROPIC_", "DEEPSEEK_", "MOONSHOT_", "MINIMAX_", "STEPFUN_", "ZAI_", "ZHIPU_", "DASHSCOPE_", "ARK_", "VOLCENGINE_", "BYTEPLUS_")

PROVIDER_IDS = (
    "openai",
    "anthropic",
    "deepseek",
    "qwen-cn",
    "doubao",
    "doubao-coding",
    "byteplus-agent-plan",
    "moonshot-cn",
    "zhipu-cn",
    "zai",
    "minimax",
    "minimax-cn",
    "stepfun",
    "openai-compatible",
)


@dataclass(frozen=True)
class Call:
    """One run's request for the model: what ``make_lead_agent`` hands ``create_chat_model``."""

    name: str
    thinking_enabled: bool
    reasoning_effort: str | None = None
    model_overrides: dict | None = None
    # A run that streams ``messages`` (the web UI, the IM channels) drives the model with ``astream``;
    # one that asks for ``values`` only (scheduled and notification runs) drives it with ``ainvoke``.
    streamed: bool = True


@dataclass(frozen=True)
class Case:
    id: str
    saved: dict
    calls: tuple[Call, ...]
    keyless: bool = False
    tenant_written: bool = False
    # ("same", base id) or ("different", base id): how this case's requests relate to the base case's.
    relation: tuple[str, str] | None = None


ON = Call("thinking-on", True)
OFF = Call("thinking-off", False)
EFFORT_HIGH = Call("thinking-on-effort-high", True, "high")
NOT_STREAMED = Call("thinking-on-not-streamed", True, streamed=False)
STANDARD = (ON, OFF)
WITH_EFFORT = (ON, OFF, EFFORT_HIGH)
# One case per wire shape also records the request of a run that does not stream.
NOT_STREAMED_CASES = (
    "openai-gpt-6-sol",
    "openai-gpt-4.1",
    "anthropic-claude-sonnet-4-5-20250929",
    "deepseek-deepseek-v4-flash",
    "moonshot-cn-kimi-k3.1-pro",
    "minimax-MiniMax-M3",
    "unlisted-stepfun-unlisted-model",
    "own-address",
    "own-address-official-deepseek-root",
)

OPENAI_SAMPLING = {"temperature": 0.4, "top_p": 0.8, "top_logprobs": 2}
MOONSHOT_SAMPLING = {"temperature": 0.4, "top_p": 0.8, "presence_penalty": 0.1, "frequency_penalty": 0.1, "n": 2}
OPENAI_SAMPLING_CALLS = (Call("thinking-on-sampling", True, None, OPENAI_SAMPLING), Call("thinking-off-sampling", False, None, OPENAI_SAMPLING))
MOONSHOT_SAMPLING_CALLS = (Call("thinking-on-sampling", True, None, MOONSHOT_SAMPLING), Call("thinking-off-sampling", False, None, MOONSHOT_SAMPLING))

# Every model id the provider table of the day names, by provider (the saved
# ``model`` string), in the order of the table. The first id of a provider is its
# first listed preset model.
TABLE_NAMED = {
    "openai": ("gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano", "gpt-4o", "gpt-4o-mini", "gpt-6-astra", "gpt-6-luna", "gpt-6-sol", "gpt-6.1-sol", "gpt-6.1-terra"),
    "anthropic": ("claude-opus-4-20250514", "claude-sonnet-4-20250514", "claude-sonnet-4-5-20250929"),
    "deepseek": ("deepseek-flash", "deepseek-v4-flash", "deepseek-v4-pro"),
    "doubao": ("doubao-seed-1-8-251228",),
    "byteplus-agent-plan": ("deepseek-v4-pro", "deepseek-v4.1-flash", "deepseek-v4.1-flash-economy", "dola-seed-2.1-turbo", "seed-2.0-lite", "seed-2.0-mini"),
    "moonshot-cn": ("kimi-k2.5", "kimi-k3.1-pro", "kimi-k3.1-pro-highspeed"),
    "zhipu-cn": ("glm-4.5", "glm-4.6", "glm-4.7", "glm-5.3-flash"),
    "zai": ("glm-4.5", "glm-4.6", "glm-4.7", "glm-5.3-flash"),
    "minimax": ("MiniMax-M2.7", "MiniMax-M2.7-highspeed", "MiniMax-M3", "MiniMax-M3.1-Flash", "MiniMax-M4"),
    "minimax-cn": ("MiniMax-M2.7", "MiniMax-M2.7-highspeed", "MiniMax-M3", "MiniMax-M3.1-Flash", "MiniMax-M4"),
}
GPT6_IDS = ("gpt-6-astra", "gpt-6-luna", "gpt-6-sol", "gpt-6.1-sol", "gpt-6.1-terra")
SAMPLING_EXTRAS = {
    **{("openai", model): OPENAI_SAMPLING_CALLS for model in GPT6_IDS},
    ("openai", "gpt-4.1"): OPENAI_SAMPLING_CALLS[:1],
    ("moonshot-cn", "kimi-k2.5"): MOONSHOT_SAMPLING_CALLS,
    ("moonshot-cn", "kimi-k3.1-pro"): MOONSHOT_SAMPLING_CALLS[:1],
    ("moonshot-cn", "kimi-k3.1-pro-highspeed"): MOONSHOT_SAMPLING_CALLS[:1],
}
# Ids a provider's bundle lists but the table does not name, and one id nobody
# names on each provider (a synthetic id where the provider lists no presets).
NOT_NAMED = {
    "openai": ("gpt-6.2-sol", "gpt-6.3-astra"),
    "anthropic": ("claude-fable-5-2", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"),
}
UNLISTED_ID = "unlisted-model"
UNLISTED = {provider: ("deepseek-chat" if provider == "deepseek" else UNLISTED_ID) for provider in PROVIDER_IDS if provider != "openai-compatible"}

OWN_ADDRESS = "https://llm.example.test/v1"
CONTRACT_EFFORT_VALUES = ["none", "low", "high"]


def preset(provider: str, model: str, calls: tuple[Call, ...] = WITH_EFFORT, *, case_id: str | None = None, relation: tuple[str, str] | None = None, **fields) -> Case:
    return Case(case_id or f"{provider}-{model}", {"provider": provider, "model": model, **fields}, calls, relation=relation)


def own_address(case_id: str, model: str, base_url: str = OWN_ADDRESS, calls: tuple[Call, ...] = STANDARD, *, relation: tuple[str, str] | None = None, **fields) -> Case:
    saved = {"provider": "openai-compatible", "model": model, "base_url": base_url, **fields}
    return Case(case_id, saved, calls, relation=relation)


def contract(thinking: str, dialect: str = "none", *, effort_path: str | None = None, values: list[str] | None = None, default: str | None = None, history: str | None = None) -> dict:
    result: dict = {"thinking": thinking, "dialect": dialect}
    if history is not None:
        result["history"] = history
    if effort_path is not None or values is not None:
        effort: dict = {"values": values or ["low", "high"]}
        if effort_path is not None:
            effort["path"] = effort_path
        if default is not None:
            effort["default"] = default
        result["effort"] = effort
    return result


def build_cases() -> list[Case]:
    cases: list[Case] = []
    # 1. Every id the table names, on its own provider: thinking on and off, and a requested effort.
    for provider, models in TABLE_NAMED.items():
        for model in models:
            cases.append(preset(provider, model, WITH_EFFORT + SAMPLING_EXTRAS.get((provider, model), ())))
    # 2. Ids the table does not name.
    for provider, models in NOT_NAMED.items():
        for model in models:
            cases.append(preset(provider, model, WITH_EFFORT))
    # 3. An id nobody names, on every provider.
    for provider, model in UNLISTED.items():
        cases.append(preset(provider, model, STANDARD, case_id=f"unlisted-{provider}-{model}"))
    # 4. An own address (the provider the table calls openai-compatible).
    cases += [
        own_address("own-address", "example-chat-model", calls=WITH_EFFORT),
        Case("own-address-keyless", {"provider": "openai-compatible", "model": "example-chat-model", "base_url": OWN_ADDRESS}, STANDARD, keyless=True),
        own_address("own-address-model-gpt-6-sol", "gpt-6-sol", calls=STANDARD + OPENAI_SAMPLING_CALLS[:1]),
        own_address("own-address-model-gpt-6-sol-official-openai-url", "gpt-6-sol", "https://api.openai.com/v1", STANDARD + OPENAI_SAMPLING_CALLS[:1]),
        own_address("own-address-model-claude-sonnet-4-5", "claude-sonnet-4-5-20250929"),
        own_address("own-address-model-kimi-k3.1-pro-official-moonshot-url", "kimi-k3.1-pro", "https://api.moonshot.cn/v1", STANDARD + MOONSHOT_SAMPLING_CALLS[:1]),
        Case("own-address-http-and-port", {"provider": "openai-compatible", "model": "example-chat-model", "base_url": "http://llm.example.test:8080/v1/"}, STANDARD),
    ]
    # 5. The official DeepSeek address, for which the code picks a different client class.
    cases += [
        own_address("own-address-official-deepseek-root", "deepseek-chat", "https://api.deepseek.com", WITH_EFFORT),
        own_address("own-address-official-deepseek-v1", "deepseek-chat", "https://api.deepseek.com/v1", WITH_EFFORT),
        own_address("own-address-official-deepseek-v1-trailing-slash", "deepseek-chat", "https://api.deepseek.com/v1/", WITH_EFFORT),
        own_address("own-address-official-deepseek-v1-other-model", "deepseek-v4-pro", "https://api.deepseek.com/v1", WITH_EFFORT),
        own_address("own-address-near-deepseek-host", "deepseek-chat", "https://api.deepseek.com.example.test/v1", WITH_EFFORT),
        own_address("own-address-near-deepseek-scheme", "deepseek-chat", "http://api.deepseek.com", WITH_EFFORT),
        own_address("own-address-near-deepseek-port", "deepseek-chat", "https://api.deepseek.com:8443/v1", WITH_EFFORT),
        own_address("own-address-near-deepseek-path", "deepseek-chat", "https://api.deepseek.com/v2", WITH_EFFORT),
    ]
    # 6. Saved capability overrides: ``reasoning`` on models with and without the table's templates.
    effort_paths = ("extra_body.reasoning_effort", "output_config.effort", "effort")
    for path in effort_paths:
        slug = path.replace(".", "-").replace("_", "-")
        cases.append(preset("openai", "gpt-6-sol", WITH_EFFORT, case_id=f"contract-gpt-6-sol-effort-path-{slug}", reasoning=contract("optional", effort_path=path, values=CONTRACT_EFFORT_VALUES)))
    cases += [
        preset("openai", "gpt-6-sol", WITH_EFFORT, case_id="contract-gpt-6-sol-effort-own-values", reasoning=contract("optional", effort_path="reasoning_effort", values=["low", "high"], default="low")),
        preset("openai", "gpt-6-sol", WITH_EFFORT, case_id="contract-gpt-6-sol-no-effort", reasoning=contract("optional")),
        preset("openai", "gpt-6-sol", WITH_EFFORT, case_id="contract-gpt-6-sol-thinking-unsupported", reasoning=contract("unsupported")),
        preset("openai", "gpt-6-sol", WITH_EFFORT, case_id="contract-gpt-6-sol-thinking-required", reasoning=contract("required")),
        preset("openai", "gpt-6-astra", WITH_EFFORT, case_id="contract-gpt-6-astra-effort-path-extra-body", reasoning=contract("required", effort_path="extra_body.reasoning_effort", values=["low", "high", "xhigh"], default="low")),
        preset(
            "deepseek",
            "deepseek-v4-flash",
            WITH_EFFORT,
            case_id="contract-deepseek-v4-flash-effort-path-extra-body",
            reasoning=contract("optional", "openai_extra_body", effort_path="extra_body.reasoning_effort", values=["low", "high", "max"], history="preserve"),
        ),
        preset(
            "deepseek", "deepseek-v4-flash", WITH_EFFORT, case_id="contract-deepseek-v4-flash-effort-own-values", reasoning=contract("optional", "openai_extra_body", effort_path="reasoning_effort", values=["low", "high"], history="clear")
        ),
        preset("deepseek", "deepseek-v4-flash", WITH_EFFORT, case_id="contract-deepseek-v4-flash-thinking-unsupported", reasoning=contract("unsupported")),
        preset("deepseek", "deepseek-v4-flash", WITH_EFFORT, case_id="contract-deepseek-v4-flash-thinking-required", reasoning=contract("required", "openai_extra_body")),
        preset("anthropic", "claude-sonnet-4-5-20250929", WITH_EFFORT, case_id="contract-claude-sonnet-4-5-effort-path-output-config", reasoning=contract("optional", "anthropic", effort_path="output_config.effort", values=["low", "high"])),
        preset("anthropic", "claude-sonnet-4-5-20250929", WITH_EFFORT, case_id="contract-claude-sonnet-4-5-thinking-unsupported", reasoning=contract("unsupported")),
        preset("moonshot-cn", "kimi-k3.1-pro", WITH_EFFORT + MOONSHOT_SAMPLING_CALLS[:1], case_id="contract-kimi-k3.1-pro-thinking-optional-extra-body", reasoning=contract("optional", "openai_extra_body")),
        own_address("contract-own-address-extra-body-dialect", "example-chat-model", calls=WITH_EFFORT, reasoning=contract("optional", "openai_extra_body", effort_path="reasoning_effort", values=["low", "high"])),
        own_address("contract-own-address-effort-path-effort", "example-chat-model", calls=WITH_EFFORT, reasoning=contract("optional", "openai_extra_body", effort_path="effort", values=["low", "high"])),
        own_address("contract-own-address-vllm-dialect", "example-chat-model", calls=STANDARD, reasoning=contract("optional", "vllm_chat_template")),
        own_address("contract-own-address-thinking-required", "example-chat-model", calls=STANDARD, reasoning=contract("required", "openai_extra_body", history="preserve")),
        own_address("contract-own-address-thinking-unsupported", "example-chat-model", calls=STANDARD, reasoning=contract("unsupported")),
        own_address(
            "contract-official-deepseek-address-effort-own-values", "deepseek-chat", "https://api.deepseek.com", WITH_EFFORT, reasoning=contract("optional", "openai_extra_body", effort_path="reasoning_effort", values=["low", "high"])
        ),
        own_address("contract-official-deepseek-address-thinking-unsupported", "deepseek-chat", "https://api.deepseek.com", WITH_EFFORT, reasoning=contract("unsupported")),
    ]
    # 7. Saved fields that change the request: the output cap, by the key each wire shape uses.
    for provider, model in (
        ("openai", "gpt-6-sol"),
        ("openai", "gpt-4.1"),
        ("anthropic", "claude-sonnet-4-5-20250929"),
        ("deepseek", "deepseek-v4-flash"),
        ("minimax", "MiniMax-M3"),
        ("moonshot-cn", "kimi-k3.1-pro"),
        ("stepfun", UNLISTED_ID),
    ):
        base = f"unlisted-{provider}-{model}" if model == UNLISTED_ID else f"{provider}-{model}"
        cases.append(preset(provider, model, STANDARD, case_id=f"max-tokens-{base}", max_tokens=1500, relation=("different", base)))
    cases.append(own_address("max-tokens-own-address", "example-chat-model", calls=STANDARD, max_tokens=1500, relation=("different", "own-address")))
    # 8. Saved fields that never reach the wire: the context window and the vision flag.
    for provider, model, vision in (("openai", "gpt-6-sol", False), ("anthropic", "claude-sonnet-4-5-20250929", False), ("deepseek", "deepseek-v4-flash", True)):
        base = f"{provider}-{model}"
        cases.append(preset(provider, model, STANDARD, case_id=f"context-window-{base}", context_window=200000, relation=("same", base)))
        cases.append(preset(provider, model, STANDARD, case_id=f"supports-vision-{base}", supports_vision=vision, relation=("same", base)))
    cases.append(own_address("context-window-own-address", "example-chat-model", calls=STANDARD, context_window=200000, relation=("same", "own-address")))
    cases.append(own_address("supports-vision-own-address", "example-chat-model", calls=STANDARD, supports_vision=True, relation=("same", "own-address")))
    # 9. A tenant-written deployment gives an own address its own HTTP clients; the request is the same.
    cases += [
        Case("tenant-written-own-address", {"provider": "openai-compatible", "model": "example-chat-model", "base_url": OWN_ADDRESS}, STANDARD, tenant_written=True, relation=("same", "own-address")),
        Case(
            "tenant-written-official-deepseek-address",
            {"provider": "openai-compatible", "model": "deepseek-chat", "base_url": "https://api.deepseek.com"},
            WITH_EFFORT,
            tenant_written=True,
            relation=("same", "own-address-official-deepseek-root"),
        ),
    ]
    return [replace(case, calls=case.calls + (NOT_STREAMED,)) if case.id in NOT_STREAMED_CASES else case for case in cases]


CASES = build_cases()


def _check_cases() -> None:
    ids = [case.id for case in CASES]
    assert len(ids) == len(set(ids)), "duplicate case ids"
    for case in CASES:
        assert len(case.id) <= 100
        assert len({call.name for call in case.calls}) == len(case.calls)
        if case.relation is not None:
            assert case.relation[1] in ids


_check_cases()


@pytest.fixture
def wire(monkeypatch):
    """Replace the HTTP client's ``send``; the list holds the requests the models sent."""
    for name in list(os.environ):
        if name.startswith(ENVIRONMENT_PREFIXES):
            monkeypatch.delenv(name)
    monkeypatch.delenv(TENANT_WRITTEN_ENV, raising=False)
    sent: list[httpx.Request] = []

    async def send(client, request, **kwargs):
        sent.append(request)
        return httpx.Response(400, request=request, json={"error": {"type": "invalid_request_error", "message": STOP}})

    def send_synchronously(client, request, **kwargs):
        raise AssertionError("a saved model took the synchronous HTTP path")

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    monkeypatch.setattr(httpx.Client, "send", send_synchronously)
    return sent


def capture_request(request: httpx.Request, key: str | None) -> dict:
    body_text = request.content.decode("utf-8")
    headers = {name: value for name, value in request.headers.items() if name not in DROPPED_HEADERS}
    if key is not None:
        holders = [name for name, value in headers.items() if key in value]
        assert len(holders) == 1 and holders[0] in KEY_HEADERS, f"the key must travel in exactly one of {KEY_HEADERS}, it was in {holders}"
        headers[holders[0]] = headers[holders[0]].replace(key, KEY_PLACEHOLDER)
        assert key not in body_text and key not in str(request.url)
    record: dict = {
        "method": request.method,
        "url": f"{request.url.scheme}://{request.url.netloc.decode('ascii')}{request.url.path}",
        "headers": headers,
        "body": json.loads(body_text),
    }
    if request.url.query:
        record["query"] = dict(request.url.params)
    return record


async def record_case(case: Case, home: Path, monkeypatch, sent: list[httpx.Request]) -> dict:
    """Save the case's model, rebuild it for each call the way a run does, and record what it sends."""
    monkeypatch.setenv("DEER_FLOW_HOME", str(home))
    if case.tenant_written:
        monkeypatch.setenv(TENANT_WRITTEN_ENV, "on")
    else:
        monkeypatch.delenv(TENANT_WRITTEN_ENV, raising=False)
    key = None if case.keyless else f"standin-key-{case.id}"
    profile = ManagedModel(name=case.id, api_key=key, **case.saved)
    ManagedModelStore().save(profile, expected_revision=None)
    config = merge_managed_models(AppConfig.model_validate({"sandbox": {"use": "test"}}))
    runtime = config.get_model_config(case.id)
    assert runtime is not None
    calls = []
    clients = set()
    requests: dict[str, dict] = {}
    for call in case.calls:
        sent.clear()
        model = create_chat_model(
            case.id,
            thinking_enabled=call.thinking_enabled,
            reasoning_effort=call.reasoning_effort,
            app_config=config,
            attach_tracing=False,
            model_overrides=call.model_overrides,
        )
        clients.add(f"{type(model).__module__}:{type(model).__qualname__}")
        failure = None
        try:
            if call.streamed:
                async for _ in model.astream([HumanMessage(content=MESSAGE)]):
                    pass
            else:
                await model.ainvoke([HumanMessage(content=MESSAGE)])
        except (openai.BadRequestError, anthropic.BadRequestError) as error:
            assert STOP in str(error)
        except TypeError as error:
            # The SDK refused the call itself (an unknown keyword): nothing was sent, and that is the outcome.
            assert not sent, f"{case.id}/{call.name} sent a request and then failed with {type(error).__name__}"
            failure = f"{type(error).__name__}: {error}"
        else:
            raise AssertionError(f"{case.id}/{call.name}: the stand-in HTTP 400 was not raised")
        entry: dict = {"name": call.name, "thinking_enabled": call.thinking_enabled}
        if not call.streamed:
            entry["streamed"] = False
        if call.reasoning_effort is not None:
            entry["reasoning_effort"] = call.reasoning_effort
        if call.model_overrides is not None:
            entry["model_overrides"] = call.model_overrides
        if failure is not None:
            entry["failure_before_sending"] = failure
        else:
            assert len(sent) == 1, f"{case.id}/{call.name} sent {len(sent)} requests"
            http = capture_request(sent[0], key)
            # A call that sends what an earlier call of the same model sent says so instead of repeating it.
            earlier = next((name for name, seen in requests.items() if seen == http), None)
            entry["http"] = {"same_as": earlier} if earlier is not None else http
            requests.setdefault(call.name, http)
        calls.append(entry)
    assert len(clients) == 1, f"{case.id} built different clients for different calls: {clients}"
    record = {
        "id": case.id,
        "saved_model": profile.model_dump(mode="json", exclude_unset=True, exclude={"api_key", "name"}),
        "runtime_config": runtime.model_dump(mode="json", exclude_none=True, exclude={"api_key"}),
        "client": clients.pop(),
        "calls": calls,
    }
    return json.loads(json.dumps(record, sort_keys=True))


def fixture_document(cases: list[dict]) -> dict:
    return {
        "capture": {
            "call": "create_chat_model(name, thinking_enabled, reasoning_effort, app_config, attach_tracing=False, model_overrides), then model.astream([HumanMessage(message)])",
            "message": MESSAGE,
            "dropped_headers": sorted(DROPPED_HEADERS),
            "key_placeholder": KEY_PLACEHOLDER,
            "transport": "httpx.AsyncClient.send replaced; answers HTTP 400, which no SDK retries",
        },
        "cases": cases,
    }


@cache
def recorded() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def recorded_case(case_id: str) -> dict:
    return next(item for item in recorded()["cases"] if item["id"] == case_id)


def recorded_request(case_id: str) -> dict[str, dict | None]:
    """The request of each call of a recorded case, by call name, with ``same_as`` resolved (None: nothing was sent)."""
    calls = {call["name"]: call for call in recorded_case(case_id)["calls"]}
    requests: dict[str, dict | None] = {}
    for name, call in calls.items():
        http = call.get("http")
        requests[name] = calls[http["same_as"]]["http"] if http is not None and "same_as" in http else http
    return requests


@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
async def test_saved_model_sends_the_recorded_request(case, wire, tmp_path, monkeypatch):
    if REGENERATING:
        pytest.skip("regenerating the fixture")
    actual = await record_case(case, tmp_path, monkeypatch, wire)
    expected = recorded_case(case.id)
    assert [call["name"] for call in actual["calls"]] == [call["name"] for call in expected["calls"]]
    for actual_call, expected_call in zip(actual["calls"], expected["calls"], strict=True):
        assert actual_call == expected_call, f"{case.id}/{actual_call['name']}: the request on the wire changed"
    assert actual == expected, f"{case.id}: the request is unchanged but the saved model, its runtime config or its client class changed"


@pytest.mark.asyncio
async def test_regenerate_fixture(wire, tmp_path, monkeypatch):
    if not REGENERATING:
        pytest.skip("set REGENERATE_SAVED_MODEL_REQUESTS=1 to rewrite the fixture")
    records = [await record_case(case, tmp_path / f"case-{index}", monkeypatch, wire) for index, case in enumerate(CASES)]
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(fixture_document(records), indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


@pytest.mark.skipif(REGENERATING, reason="regenerating the fixture")
def test_fixture_holds_exactly_the_cases_in_order():
    document = recorded()
    assert [item["id"] for item in document["cases"]] == [case.id for case in CASES]
    assert document["capture"]["dropped_headers"] == sorted(DROPPED_HEADERS)
    assert document["capture"]["key_placeholder"] == KEY_PLACEHOLDER


@pytest.mark.skipif(REGENERATING, reason="regenerating the fixture")
def test_fixture_holds_no_stand_in_key():
    assert "standin-key" not in FIXTURE.read_text(encoding="utf-8")


@pytest.mark.skipif(REGENERATING, reason="regenerating the fixture")
def test_every_provider_has_a_case():
    assert {case.saved["provider"] for case in CASES} == set(PROVIDER_IDS)
    for provider in PROVIDER_IDS:
        assert any(case.saved["provider"] == provider and case.calls for case in CASES)


@pytest.mark.skipif(REGENERATING, reason="regenerating the fixture")
@pytest.mark.parametrize("case", [case for case in CASES if case.relation is not None], ids=lambda case: case.id)
def test_metadata_fields_leave_the_request_unchanged(case):
    """A case that names a base case sends the same request, or (``max_tokens``) a different one, for each call it shares."""
    relation, base_id = case.relation
    base = recorded_request(base_id)
    own = recorded_request(case.id)
    shared = [name for name in own if name in base]
    assert shared
    for name in shared:
        if relation == "same":
            assert own[name] == base[name], f"{case.id}/{name} differs from {base_id}"
        else:
            assert own[name] != base[name], f"{case.id}/{name} equals {base_id}: the field changed nothing"

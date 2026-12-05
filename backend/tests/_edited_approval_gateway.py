"""Served edit/approval test. Only inference and the sandbox provider boundary are offline."""

import asyncio
import json
import sqlite3
import threading
from contextlib import closing, contextmanager

import pytest
import yaml
from _turn_phase_probe_model import ProbeStreamingChatModel
from langchain_core.messages import AIMessageChunk, HumanMessage
from langchain_core.outputs import ChatGenerationChunk
from test_turn_phase_gateway_stream_e2e import _MINIMAL_CONFIG_YAML, _run_body, serve_gateway

from deerflow.community.aio_sandbox import network_proxy
from deerflow.sandbox.local import LocalSandboxProvider

ORIGINAL = "Summarize the old itinerary."
ORIGINAL_REPLY = "The old itinerary is ready."
EDITED = "Check the revised itinerary online."
FOLLOWUP = "Which itinerary are we discussing?"
FOLLOWUP_REPLY = "We are discussing the revised itinerary."
DECISION_REPLY = "The network decision was received."
HOST = "itinerary.example"
HOLD_MODEL_ON = "probe:hang"
MODEL_WAITING = threading.Event()


class ItineraryModel(ProbeStreamingChatModel):
    async def _astream(self, messages, **kwargs):
        human_text = [message.text for message in messages if isinstance(message, HumanMessage)]
        latest = human_text[-1]
        if HOLD_MODEL_ON in latest:
            MODEL_WAITING.set()
            await asyncio.sleep(60)
            raise AssertionError("the test did not interrupt the waiting model")
        if "probe:error" in latest:
            raise RuntimeError("Scripted itinerary lookup failure")
        if EDITED in latest and not self._already_called_tool(messages):
            call = {"name": "ls", "id": "itinerary-lookup", "index": 0, "args": json.dumps({"path": "/mnt/user-data/workspace", "description": "Check the itinerary workspace"})}
            yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[call]))
            return
        if FOLLOWUP in latest:
            # Assert the history actually supplied to inference, independently of the public feed.
            revised = any(EDITED in text for text in human_text) and not any(ORIGINAL in text for text in human_text)
            reply = FOLLOWUP_REPLY if revised else "The itinerary history is wrong."
        elif ORIGINAL in latest:
            reply = ORIGINAL_REPLY
        else:
            reply = DECISION_REPLY
        yield ChatGenerationChunk(message=AIMessageChunk(content=reply))


class ItinerarySandbox(LocalSandboxProvider):
    """The local workspace tool returns normally. Simulate the proxy's denied connection at the provider boundary."""

    def __init__(self):
        super().__init__()
        self.requests = {}

    def sandbox_network_mode(self):
        return "allowlist"

    def consume_network_policy_events(self, sandbox_id):
        request_id = network_proxy.record_denial(HOST, 443, "CONNECT")
        self.requests[request_id] = sandbox_id
        return network_proxy.pending_events()

    def decide_network_policy_request(self, sandbox_id, request_id, decision):
        return self.requests.get(request_id) == sandbox_id and network_proxy.decide(request_id, decision, ttl=self.sandbox_network_temporary_grant_ttl())

    def network_policy_request_pending(self, sandbox_id, request_id):
        if self.requests.get(request_id) != sandbox_id:
            return False
        with closing(sqlite3.connect(network_proxy.POLICY_DB.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT surfaced, decision FROM events WHERE request_id = ?", (request_id,)).fetchone() == (1, None)


@contextmanager
def serve_edited_gateway(home, *, database=None):
    config = yaml.safe_load(_MINIMAL_CONFIG_YAML)
    config["models"][0]["use"] = "_edited_approval_gateway:ItineraryModel"
    config["sandbox"]["use"] = "_edited_approval_gateway:ItinerarySandbox"
    config["tool_groups"] = [{"name": "file"}]
    config["tools"] = [{"name": "ls", "group": "file", "use": "deerflow.sandbox.tools:ls_tool"}]
    config["run_events"] = {"backend": "db"}
    if database:
        config["database"] = database
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(network_proxy, "POLICY_DB", home / "policy.sqlite")
        patch.setenv("DEERFLOW_NETWORK_MODE", "allowlist")
        patch.setenv("DEERFLOW_ALLOW_DOMAINS_JSON", "[]")
        with serve_gateway(home, config_yaml=yaml.safe_dump(config)) as gateway:
            yield gateway


def answer_body(card, decision):
    option = next(option for option in card["options"] if option["id"] == decision)
    response = {"version": 1, "kind": "human_input_response", "source": card["source"], "request_id": card["request_id"], "response_kind": "option", "option_id": decision, "value": option["value"]}
    body = _run_body(f'For your clarification "{card["question"]}", my answer is: {option["value"]}')
    body["input"]["messages"][0]["additional_kwargs"] = {"hide_from_ui": True, "human_input_response": response}
    return body

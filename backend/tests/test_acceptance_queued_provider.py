"""The bundle fixture reads the current turn's attached file to produce its answer."""

import hashlib
import json
import runpy
from pathlib import Path

import pytest

PROVIDER = Path(__file__).resolve().parents[2] / "docker/acceptance/provider.py"


def test_queued_answer_comes_from_one_real_read():
    reply = runpy.run_path(str(PROVIDER))["reply"]
    path = "/mnt/user-data/uploads/report (2).txt"
    text = f"<current_uploads>\n  Path: {path}\n</current_uploads>\nacceptance:queue-read:0123456789abcdef0123456789abcdef"
    body = {"tools": [{"function": {"name": "read_file"}}], "messages": [{"role": "user", "content": text}]}
    result = reply(body)
    (call,) = result["tool_calls"]
    assert call["function"]["name"] == "read_file" and json.loads(call["function"]["arguments"]) == {"path": path}
    content = "separately generated file bytes"
    body["messages"].extend([{"role": "assistant", **result}, {"role": "tool", "tool_call_id": call["id"], "content": content}])
    assert reply(body) == {"content": "Queued file SHA-256 " + hashlib.sha256(content.encode()).hexdigest()}
    body["messages"] = body["messages"][:1]
    body["messages"][0]["content"] = text.replace("  Path:", "  Path: /mnt/user-data/uploads/other.txt\n  Path:")
    with pytest.raises(ValueError, match="exactly one"):
        reply(body)

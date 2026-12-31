"""Synthetic catalogue and calls for the offline receiver."""

from base64 import b64encode


def pack(service="post", tool="send"):
    optional = {"type": "string", "role": "reference", "required": False}
    data = {"type": "string", "role": "data"}
    part = {
        "type": "object",
        "role": "attachment",
        "fields": {"name": data, "mime": data, "data": {**data, "required": False}, "item": optional, "revision": optional.copy()},
        "delivery": {"name": "name", "metadata": ["mime"], "content": "data", "encoding": "base64", "item": "item", "revision": "revision", "contract": "pinned-v1"},
    }
    fields = {"to": {"type": "string", "role": "recipient"}, "text": {"type": "string", "role": "text"}, "files": {"type": "array", "role": "data", "items": part}}
    return {"version": 1, "service_id": service, "tools": {tool: {"effect": "send", "fields": fields}, "inspect": {"effect": "lookup", "fields": {}}}}


def arguments(*files):
    return {"to": "reader", "text": "hello", "files": list(files)}


def inline(content: bytes, name="doc"):
    return {"name": name, "mime": "application/octet-stream", "data": b64encode(content).decode("ascii")}


def revision(item="one", revision="a", name="doc"):
    result = {"name": name, "mime": "application/octet-stream", "item": item}
    if revision is not None:
        result["revision"] = revision
    return result

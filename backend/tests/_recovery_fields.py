"""Example declarations for the offline catalogue."""

from _attachment_fields import arguments as message
from _attachment_fields import pack as catalogue


def pack(service="post", tool="send"):
    raw = catalogue(service, tool)
    reference = {"type": "string", "role": "reference"}
    raw["tools"]["status"] = {"effect": "lookup", "fields": {"attempt": reference}}
    send = raw["tools"][tool]
    fields = send["fields"]
    fields["work"] = {"type": "array", "role": "data", "items": reference.copy()}
    for key in ("cc", "bcc"):
        fields[key] = {"type": "array", "role": "data", "items": fields["to"].copy()}
    for key in ("key", "other"):
        fields[key] = {"type": "string", "role": "data", "required": False}
    send["recovery"] = {
        "effect": "mail",
        "work": ["work"],
        "targets": ["to", "cc", "bcc"],
        "retry": {"field": "key", "seconds": 300},
        "status": {"tool": "status", "field": "attempt", "echo": "attempt", "success": {"state": "done"}, "failure": {"state": "void"}},
    }
    return raw


def arguments(*files):
    return {**message(*files), "work": ["one"], "cc": [], "bcc": []}

"""Run-scoped attribution and per-call stream cleanup."""

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any


@dataclass
class Caption:
    announced: bool = False
    attached: bool = False

    def attach(self, event: dict[str, Any]) -> None:
        if self.attached:
            return
        asked = event["asked"]
        kind = "other_model_without_pictures" if event.get("pictures_left_out") else "other_model"
        if event.get("not_offered"):
            if asked and not self.announced:
                kind = "no_longer_offered"
            elif event.get("default_reason"):
                asked = event["default"]
            else:
                return
        if asked and event["answered"]:
            event["line"] = {"kind": kind, "asked": asked[:255], "answered": event["answered"][:255]}
            self.attached = True


# A worker can outlast the bounded cache of model health findings.
current: ContextVar[Caption | None] = ContextVar("answer_caption", default=None)
streamed: ContextVar[set[str] | None] = ContextVar("attempt_pieces", default=None)


def withdraw() -> None:
    ids = streamed.get()
    if not ids:
        return
    from langgraph.config import get_stream_writer

    try:
        get_stream_writer()({"type": "llm.withdrawn", "withdrawn": sorted(ids)})
    except RuntimeError:
        # A direct invocation can have callbacks but no LangGraph stream.
        pass
    finally:
        ids.clear()

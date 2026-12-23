"""Callback handler that collects LLM token usage within a subagent.

Each subagent execution creates its own collector. After the subagent
finishes, the collected records are transferred to the parent RunJournal
via :meth:`RunJournal.record_external_llm_usage_records`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from deerflow.models.call_failures import CALLED_ROW


class SubagentTokenCollector(BaseCallbackHandler):
    """Lightweight callback handler that collects LLM token usage within a subagent."""

    def __init__(self, caller: str):
        super().__init__()
        self.caller = caller
        self._records: dict[str, dict[str, int | str | None]] = {}
        # Each time another model answered for the one the subagent asked: the event's fields, for the parent's run events.
        self.stand_ins: list[dict[str, Any]] = []

        self._model_nodes = 0
        self._tool_started = False

    def on_chain_start(self, serialized: Any, inputs: Any, *, name: str | None = None, metadata: dict[str, Any] | None = None, **kwargs: Any) -> None:
        # Count graph turns, not the attempts made inside a model's retry loop.
        if name == "model" and metadata and metadata.get("langgraph_node") == "model":
            self._model_nodes += 1

    def on_tool_start(self, serialized: Any, input_str: str, **kwargs: Any) -> None:
        # A write can succeed before a tool raises or its return fails validation.
        self._tool_started = True

    def before_tool_dispatch(self) -> bool:
        # Missing callbacks and later turns both leave dispatch uncertain.
        return self._model_nodes == 1 and not self._tool_started

    def on_custom_event(self, name: str, data: Any, **kwargs: Any) -> None:
        from deerflow.runtime.events.catalog import LLM_STAND_IN_EVENT

        if name == LLM_STAND_IN_EVENT.event_type and isinstance(data, Mapping):
            from deerflow.runtime.events.catalog import LLM_STAND_IN_FIELDS, LLM_STAND_IN_OPTIONAL_FIELDS

            self.stand_ins.append({field: data[field] for field in (*LLM_STAND_IN_FIELDS, *LLM_STAND_IN_OPTIONAL_FIELDS) if field in data})

    def on_llm_end(
        self,
        response: Any,
        *,
        run_id: Any,
        tags: list[str] | None = None,
        **kwargs: Any,
    ) -> None:
        rid = str(run_id)
        if rid in self._records and self._records[rid]["total_tokens"]:
            return

        for generation in response.generations:
            for gen in generation:
                message = getattr(gen, "message", None)
                if message is None:
                    continue
                usage = getattr(message, "usage_metadata", None)
                usage_dict = dict(usage) if usage else {}
                input_tk = usage_dict.get("input_tokens", 0) or 0
                output_tk = usage_dict.get("output_tokens", 0) or 0
                total_tk = usage_dict.get("total_tokens", 0) or 0
                if total_tk <= 0:
                    total_tk = input_tk + output_tk
                if total_tk < 0:
                    continue
                # Prompt-cache hits, bounded per call: batch usage adds these
                # records up without going through the journal.
                details = usage_dict.get("input_token_details") or {}
                cache_read_tk = 0
                if isinstance(details, Mapping):
                    try:
                        cache_read_tk = max(0, min(int(details.get("cache_read") or 0), int(input_tk)))
                    except (TypeError, ValueError):
                        cache_read_tk = 0
                # Capture the model that actually produced this response so the
                # parent journal can bucket tokens by real model rather than the
                # lead agent's resolved model
                response_metadata = getattr(message, "response_metadata", None) or {}
                model_name: str | None = None
                if isinstance(response_metadata, Mapping):
                    model_name = response_metadata.get("model_name") or response_metadata.get("model")
                record: dict[str, int | str | None] = {
                    "source_run_id": rid,
                    "count_call": 1,
                    "caller": self.caller,
                    "model_name": model_name,
                    "input_tokens": input_tk,
                    "output_tokens": output_tk,
                    "total_tokens": total_tk,
                }
                # Sparse, matching the journal's per-model buckets: the key is
                # only present when the provider actually reported cache hits.
                if choice := CALLED_ROW.get():
                    record["row"], record["row_display_name"] = choice
                if cache_read_tk > 0:
                    record["cache_read_tokens"] = cache_read_tk
                # A later generation or callback may supply usage for this call.
                # Prefer reported zero over missing metadata, and positive usage over both.
                if not usage_dict:
                    record["usage_missing"] = 1
                    self._records.setdefault(rid, record)
                    continue
                self._records[rid] = record
                if total_tk > 0:
                    return

    def snapshot_records(self, *, include_pending: bool = True) -> list[dict[str, int | str | None]]:
        """Keep pending calls out of progress snapshots until usage can no longer arrive."""
        return [record for record in list(self._records.values()) if include_pending or record["total_tokens"]]

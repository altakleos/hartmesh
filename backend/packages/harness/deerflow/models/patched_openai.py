"""Patched ChatOpenAI that preserves thought signatures for Gemini thinking models.

Gemini signs tool calls and requires each signature back, unchanged and on the
same call, in the following requests; without it the service answers 400
``INVALID_ARGUMENT``. Google Cloud's thought-signature documentation shows it,
in its Chat Completions examples, at
``tool_calls[].extra_content.google.thought_signature``; some gateways use a
``thought_signature`` field on the tool call itself. Both places are
supported. The same documentation says that of parallel calls in one reply only
the first is signed.

A signature goes back only to the service that made it: another service can
refuse a field it does not know. The stored call carries a short digest of the
address that answered (never the address: people can read messages), and the
signature is sent when the model in use has the same address. So another Gemini
model there gets it; so would a model of another maker behind the same gateway
address. A stored call without a digest is not sent.

``langchain_openai.ChatOpenAI`` keeps neither when it reads a reply, nor sends
them. This adapter keeps, for each signed call of a whole or streamed reply,
its ``id``, ``index``, service and signature in ``additional_kwargs["tool_calls"]``, and
puts the signature back where it was found.
"""

from __future__ import annotations

import hashlib
from typing import Any

from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult

from deerflow.models.assistant_payload_replay import restore_assistant_payloads
from deerflow.models.openai_response import GuardedChatOpenAI


class PatchedChatOpenAI(GuardedChatOpenAI):
    """ChatOpenAI with ``thought_signature`` preservation for Gemini thinking via OpenAI gateway.

    A reply without signatures, and a request without stored ones, are left as
    ``ChatOpenAI`` has them.

    See the Gemini example in ``config.example.yaml`` for Google's official
    OpenAI-compatible endpoint and its reasoning configuration.
    """

    def _service(self) -> str:
        """A short digest of the address this model calls."""
        client = self.root_client or self.root_async_client
        return hashlib.sha256(str(client.base_url).encode()).hexdigest()[:16]

    def _create_chat_result(self, response: Any, generation_info: dict | None = None) -> ChatResult:
        result = super()._create_chat_result(response, generation_info=generation_info)
        source = response if isinstance(response, dict) else response.model_dump(exclude={"choices": {"__all__": {"message": {"parsed"}}}})
        for generation, choice in zip(result.generations, source["choices"]):
            _keep_signed_calls(generation.message, _whole_reply_entries(choice["message"].get("tool_calls"), self._service()))
        return result

    def _convert_chunk_to_generation_chunk(self, chunk: dict, default_chunk_class: type, base_generation_info: dict | None) -> ChatGenerationChunk | None:
        generation = super()._convert_chunk_to_generation_chunk(chunk, default_chunk_class, base_generation_info)
        choices = chunk.get("choices") or (chunk.get("chunk") or {}).get("choices")
        if generation is not None and choices:
            frame = (choices[0].get("delta") or {}).get("tool_calls")
            _keep_signed_calls(generation.message, _frame_entries(frame, self._service(), getattr(self, "_chat_stream_tracker", None)))
        return generation

    def _get_request_payload(
        self,
        input_: LanguageModelInput,
        *,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> dict:
        """Get request payload with ``thought_signature`` preserved on tool-call objects.

        Overrides the parent method to re-inject ``thought_signature`` fields
        on tool-call objects that were stored in
        ``additional_kwargs["tool_calls"]`` by LangChain but dropped during
        serialisation.
        """
        # Capture the original LangChain messages *before* conversion so we can
        # access fields that the serialiser might drop.
        original_messages = self._convert_input(input_).to_messages()

        # Obtain the base payload from the parent implementation.
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)

        def restore(payload_msg: dict, orig_msg: AIMessage) -> None:
            if _made_by(orig_msg, self._service()):
                _restore_tool_call_signatures(payload_msg, orig_msg)

        restore_assistant_payloads(payload.get("messages", []), original_messages, restore)

        return payload


def _signature_fields(call: dict) -> dict:
    """The signature of a raw tool call, at the place or places it was found."""
    fields: dict = {}
    # A gateway may use either snake_case or camelCase.
    if sig := call.get("thought_signature") or call.get("thoughtSignature"):
        fields["thought_signature"] = sig
    extra = call.get("extra_content")
    google = extra.get("google") if isinstance(extra, dict) else None
    if isinstance(google, dict) and (sig := google.get("thought_signature")):
        fields["extra_content"] = {"google": {"thought_signature": sig}}
    return fields


def _entry(call_id: Any, index: Any, fields: dict) -> dict:
    """What is stored for a signed call: no name and no arguments."""
    entry = {"id": call_id} if call_id else {}
    if type(index) is int:
        entry["index"] = index
    return {**entry, **fields}


def _whole_reply_entries(calls: Any, service: str) -> list[dict]:
    if not isinstance(calls, list):
        return []
    return [_entry(call.get("id"), position, {"service": service, **fields}) for position, call in enumerate(calls) if isinstance(call, dict) and (fields := _signature_fields(call))]


def _frame_entries(calls: Any, service: str, tracker: Any) -> list[dict]:
    """Entries for one streamed frame; LangChain merges them across frames by ``index``.

    A later frame names its call by ``index`` only, so *tracker* supplies the
    ``id``. It also keeps a repeated value from being merged onto itself.
    """
    if not isinstance(calls, list):
        return []
    entries = []
    for call in calls:
        if not isinstance(call, dict):
            continue
        if fields := _signature_fields(call):
            fields = {"service": service, **fields}
        call_id, index = call.get("id"), call.get("index")
        if tracker is not None and type(index) is int:
            call_id = call_id or tracker.fragments.identity(index)
            fields = {key: value for key, value in fields.items() if (index, key) not in tracker.signed_calls}
            tracker.signed_calls.update((index, key) for key in fields)
        if fields:
            entries.append(_entry(call_id, index, fields))
    return entries


def _keep_signed_calls(message: Any, entries: list[dict]) -> None:
    if entries:
        message.additional_kwargs["tool_calls"] = entries


def _made_by(message: AIMessage, service: str) -> bool:
    """Whether the signatures stored on *message* came from *service*."""
    return any(call.get("service") == service for call in message.additional_kwargs.get("tool_calls") or [])


def _restore_tool_call_signatures(payload_msg: dict, orig_msg: AIMessage) -> None:
    """Put stored signatures back onto the tool-call objects in *payload_msg*.

    Calls are matched by ``id``. A stored entry whose ``id`` no payload call
    has is matched by position: its ``index``, or its place in the list. Older
    messages hold whole raw calls; only their signatures are taken.
    """
    raw_tool_calls: list[dict] = orig_msg.additional_kwargs.get("tool_calls") or []
    payload_tool_calls: list[dict] = payload_msg.get("tool_calls") or []

    if not raw_tool_calls or not payload_tool_calls:
        return

    # Build an id → raw_tc lookup for efficient matching.
    raw_by_id: dict[str, dict] = {}
    for raw_tc in raw_tool_calls:
        tc_id = raw_tc.get("id")
        if tc_id:
            raw_by_id[tc_id] = raw_tc
    payload_ids = {payload_tc.get("id") for payload_tc in payload_tool_calls}
    unclaimed = {raw_tc.get("index", place): raw_tc for place, raw_tc in enumerate(raw_tool_calls) if raw_tc.get("id") not in payload_ids}

    for idx, payload_tc in enumerate(payload_tool_calls):
        # Try matching by id first, then fall back to positional.
        raw_tc = raw_by_id.get(payload_tc.get("id", ""))
        if raw_tc is None:
            raw_tc = unclaimed.get(idx)

        if raw_tc is not None:
            payload_tc.update(_signature_fields(raw_tc))

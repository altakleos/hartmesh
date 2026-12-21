"""Apply a model's sampling exclusions after client defaults and invocation overrides."""

from collections.abc import Mapping


def wire_options(settings: dict, omitted: frozenset[str]) -> dict:
    kept = {k: v for k, v in settings.items() if k not in omitted and k not in {"leaves_out", "tool_call_ids"}}
    for key in ("extra_body", "model_kwargs"):
        nested = kept.get(key)
        if isinstance(nested, Mapping):
            kept[key] = wire_options(nested, omitted)
    for key, field in (("output_config", "effort"), ("thinking_config", "thinking_level")):
        nested = kept.get(key)
        if field in omitted and isinstance(nested, Mapping) and field in nested:
            kept[key] = {k: v for k, v in nested.items() if k != field}
            if not kept[key]:
                del kept[key]
    return kept


class SamplingFilter:
    """Final check on the dictionaries sent to OpenAI-compatible and Anthropic SDKs."""

    def _get_request_payload(self, *args, **kwargs):
        omitted = getattr(self, "_omitted_options", frozenset())
        payload = super()._get_request_payload(*args, **wire_options(kwargs, omitted))
        return wire_options(payload, omitted)

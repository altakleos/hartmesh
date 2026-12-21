"""Apply a model's sampling exclusions after client defaults and invocation overrides."""

from collections.abc import Mapping


def without_sampling(settings: dict, omitted: frozenset[str]) -> dict:
    kept = {k: v for k, v in settings.items() if k not in omitted}
    for key in ("extra_body", "model_kwargs"):
        nested = kept.get(key)
        if isinstance(nested, Mapping):
            kept[key] = without_sampling(nested, omitted)
    return kept


class SamplingFilter:
    """Final check on the dictionaries sent to OpenAI-compatible and Anthropic SDKs."""

    def _get_request_payload(self, *args, **kwargs):
        omitted = getattr(self, "_omitted_sampling", None)
        if not omitted:
            return super()._get_request_payload(*args, **kwargs)
        payload = super()._get_request_payload(*args, **without_sampling(kwargs, omitted))
        return without_sampling(payload, omitted)

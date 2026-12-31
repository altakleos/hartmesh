"""Immutable pack data. These checks require independently authenticated inputs."""

import json
from typing import NamedTuple


class Retry(NamedTuple):
    field: str
    seconds: int


class Status(NamedTuple):
    tool: str
    field: str
    echo: str
    success: str
    failure: str

    def settle(self, attempt: str, response: dict) -> str:
        """Compare the entire flat result, including JSON scalar types."""
        if type(attempt) is not str or not attempt or type(response) is not dict or len(response) > 17:
            return "unknown"
        if any(type(k) is not str or type(v) not in (str, int, float, bool) for k, v in response.items()):
            return "unknown"
        if response.get(self.echo) != attempt:
            return "unknown"
        try:
            body = json.dumps({k: v for k, v in response.items() if k != self.echo}, allow_nan=False, sort_keys=True, separators=(",", ":"))
        except ValueError:
            return "unknown"
        return {self.success: "success", self.failure: "failure"}.get(body, "unknown")


class Recovery(NamedTuple):
    effect: str
    work: tuple[str, ...]
    targets: tuple[str, ...]
    retry: Retry | None
    status: Status | None


def values(arguments: dict, paths: tuple[str, ...]) -> tuple[str, ...]:
    """Collect identifiers from a classified call in path order and then array order."""
    result = []

    def visit(value, keys, depth):
        if depth > 12:
            raise ValueError
        if type(value) is list:
            for item in value:
                visit(item, keys, depth + 1)
        elif keys and type(value) is dict and keys[0] in value:
            visit(value[keys[0]], keys[1:], depth + 1)
        elif not keys and type(value) is str and 0 < len(value) <= 1024 and len(result) < 256:
            result.append(value)
        else:
            raise ValueError

    for path in paths:
        visit(arguments, path.split("."), 0)
    return tuple(result)

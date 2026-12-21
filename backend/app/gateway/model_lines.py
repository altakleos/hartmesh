"""Join run attribution to detached conversation data."""

from inspect import iscoroutinefunction
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from deerflow.runtime.events.catalog import LLM_STAND_IN_EVENT

Label = Annotated[str, Field(min_length=1, max_length=255)]


class ModelLine(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["other_model_without_pictures", "other_model", "no_longer_offered"]
    asked: Label
    answered: Label

    def prefix(self, body: str) -> str:
        template = {
            "no_longer_offered": "{asked} is no longer offered here, so {answered} answered.",
            "other_model": "{asked} could not answer, so {answered} did.",
            "other_model_without_pictures": "{asked} could not answer, so {answered} did, without the pictures.",
        }[self.kind]
        caption = template.format(asked=self.asked, answered=self.answered)
        return caption + "\n" + body if body else caption


def read_line(raw: Any) -> ModelLine | None:
    try:
        return ModelLine.model_validate(raw) if raw else None
    except ValidationError:
        return None


async def run_caption(read):
    """One parent caption per run. Child calls can fill earlier pages."""
    cursor = 0
    while True:
        params = {"limit": 64, **({"after_seq": cursor} if cursor else {})}
        rows = await read(params)
        lines = []
        for row in rows:
            if type(row.get("seq")) is not int or row["seq"] <= cursor:
                raise ValueError("Invalid caption cursor")
            cursor = row["seq"]
            data = row.get("content")
            if row.get("event_type") == LLM_STAND_IN_EVENT.event_type and isinstance(data, dict) and not (row.get("metadata") or {}).get("task_id"):
                if line := read_line(data.get("line")):
                    lines.append(line)
        if lines or len(rows) < params["limit"]:
            return lines[0] if len(lines) == 1 else None


async def captions(store, thread, hidden):
    if not iscoroutinefunction(getattr(store, "list_thread_events", None)):
        return {}
    event_type = LLM_STAND_IN_EVENT.event_type
    events = await store.list_thread_events(thread, event_type)
    result = {}
    for event in events:
        data = event.get("content")
        run = event.get("run_id")
        if not isinstance(data, dict) or run in hidden or (event.get("metadata") or {}).get("task_id"):
            continue
        mid = data.get("message_id")
        if isinstance(mid, str) and (line := read_line(data.get("line"))):
            result[run, mid] = (line, data.get("asked_row"))
    return result


def row_caption(row, by_id):
    msg = row.get("content")
    if row.get("event_type") != "llm.ai.response" or not isinstance(msg, dict):
        return None
    meta = row.get("metadata") or {}
    mid = msg.get("id")
    if not isinstance(mid, str) or not isinstance(meta, dict) or meta.get("task_id"):
        return None
    matched = by_id.get((row.get("run_id"), mid))
    return matched[0] if matched else read_line(meta.get("inherited_line"))


def _public_row(row):
    meta = row.get("metadata") or {}
    if "inherited_line" in meta or "inherited_selection" in meta:
        return {**row, "metadata": {k: v for k, v in meta.items() if k not in {"inherited_line", "inherited_selection"}}}
    return row


def overlay(row, by_id):
    if line := row_caption(row, by_id):
        msg = row["content"]
        kwargs = {**(msg.get("additional_kwargs") or {}), "model_line": line.model_dump()}
        row = {**row, "content": {**msg, "additional_kwargs": kwargs}}
    return _public_row(row)


async def decorate(store, thread, rows, hidden=()):
    if not any(r.get("event_type") == "llm.ai.response" for r in rows):
        return rows
    matches = await captions(store, thread, hidden)
    return [_public_row(row) if row.get("run_id") in hidden else overlay(row, matches) for row in rows]


async def decorate_run(store, request, thread, rows, user_id):
    if not rows:
        return rows
    from app.gateway.conversation_reader import default_history_hidden_run_ids

    projected = await decorate(store, thread, rows)
    if any(first is not second for first, second in zip(rows, projected, strict=True)):
        from app.gateway.deps import get_run_manager

        hidden = await default_history_hidden_run_ids(get_run_manager(request), thread, user_id=user_id)
        if rows[0]["run_id"] in hidden:
            return [_public_row(row) for row in rows]
    return projected


async def inherited(store, thread, hidden):
    # Branch grants permit message rows only. Their metadata carries the
    # caption. Stop at the first ordinary turn rather than walking all rows.
    after = 0
    while hasattr(store, "list_messages"):
        rows = await store.list_messages(thread, after_seq=after, limit=100, user_id=None)
        for row in rows:
            if not row.get("run_id", "").startswith("branch-seed-"):
                return
            if row["run_id"] in hidden:
                continue
            meta = row.get("metadata") or {}
            if line := read_line(meta.get("inherited_line")):
                yield row["content"]["id"], (line, meta.get("inherited_selection"))
        if len(rows) < 100 or rows[-1]["seq"] <= after:
            return
        after = rows[-1]["seq"]


async def choice_seen(store, thread, name, display, hidden, *, unique_label=True):
    matches = await captions(store, thread, hidden)
    if any(line.kind == "no_longer_offered" and key == name for line, key in matches.values()):
        return True
    async for _, (line, key) in inherited(store, thread, hidden):
        if line.kind == "no_longer_offered" and (key == name if key else unique_label and line.asked == display):
            return True
    return False


async def seed_branch(store, thread, events, hidden):
    by_id = {mid: value for (_, mid), value in (await captions(store, thread, hidden)).items()}
    by_id.update({mid: value async for mid, value in inherited(store, thread, hidden)})
    for event in events:
        mid = event["content"].get("id")
        if event["event_type"] == "llm.ai.response" and mid in by_id:
            line, name = by_id[mid]
            event["metadata"]["inherited_line"] = line.model_dump()
            if name:
                event["metadata"]["inherited_selection"] = name

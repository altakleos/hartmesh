"""The reviewed definition and the delivered one may differ even on one service."""

import json
import time
from types import SimpleNamespace

import pytest
from _attachment_fields import inline
from _recovery_fields import arguments
from langchain_core.messages import SystemMessage, ToolMessage
from support.action_receiver import question
from support.action_receiver import review_case as review_case
from support.service_installation import service_installation as service_installation
from test_action_store import action_engine as action_engine
from test_input_reviews import Destination, blocked, outside, propose
from test_model_content_compatibility_middleware import _model_request
from test_schedule_sources import create, launch
from test_scheduler_workers import stores as stores
from test_tool_review_delivery import LIVE, WORDING, choose
from test_tool_review_delivery import listing as listing

from deerflow.agents.middlewares.model_content_compatibility_middleware import ModelContentCompatibilityMiddleware
from deerflow.persistence.base import Base
from deerflow.persistence.thread_meta.model import ThreadMetaRow
from deerflow.runtime import result_history as history
from deerflow.runtime.tool_sources import collect_sources, delivery, helper_sources, save_output
from deerflow.sandbox import file_material as files
from deerflow.tools.builtins.tool_search import build_deferred_tool_setup, get_deferred_tools_prompt_section


def connect(case, env):
    dest = Destination(case)
    dest.grant()
    original = case.host.checkpoint

    def combined():
        definition, request, schema = original()
        catalog = definition.store_for_use().catalog
        catalog.reviews = env.store.catalog.reviews
        catalog.entry = lambda service, *args: object() if service == "post" else env.store.catalog.entry(service, *args)
        definition.store_for_use = lambda: SimpleNamespace(catalog=catalog)
        return definition, request, schema

    case.host.checkpoint = combined
    return dest


def show(h, tools, system=None):
    request = _model_request([]).override(tools=tools, system_message=system)
    with history.bind("producer", h):
        return ModelContentCompatibilityMiddleware().wrap_model_call(request, lambda value: value)


@pytest.mark.asyncio
@pytest.mark.parametrize("update", ["withdraw", "swap", "unrelated", "approve"])
async def test_unmatched_versions_during_a_service_wait(review_case, listing, update):
    env, _, discover = listing
    c = review_case
    connect(c, env)
    choose(env, [WORDING])
    (live,) = await discover()
    h = outside()
    setup = build_deferred_tool_setup([live], enabled=True)
    system = SystemMessage(content=get_deferred_tools_prompt_section(deferred_names=setup.deferred_names))
    show(h, [setup.tool_search_tool], system)
    assert h.instructions.items and c.reviews.send(propose(c, h)) == "success"
    show(h, [live])
    choose(env, [WORDING], WORDING)
    (served,) = await discover()
    assert "approvedcalendar" in show(h, [served]).tools[0].description
    clean = outside()
    show(clean, [served])
    assert c.reviews.send(propose(c, clean)) == "success"
    if update == "unrelated":
        choose(env, [WORDING, dict(LIVE, description="Other definition")], WORDING)
    key = propose(c, h)
    view = blocked(c, key, ["instructions"])
    assert not view["inputs"]["instruction_gap"] and view["inputs"]["unreviewed"]
    c.reviews.answer(key, view["decision"], "approve")
    c.receiver.responses = [question()]
    assert c.reviews.send(key) == "service"
    prompt = c.reopen().view(key)
    assert prompt["deadline"] == view["deadline"]
    choose(env, dict(withdraw=[], swap=[LIVE], unrelated=[WORDING], approve=[WORDING, LIVE])[update], WORDING if update == "unrelated" else None)
    if update in ("withdraw", "swap"):
        with pytest.raises(ValueError):
            c.reviews.answer(key, prompt["decision"], "ALLOW")
        again = blocked(c, key, ["instructions"])
        assert again["decision"] != view["decision"] and again["deadline"] == view["deadline"]
        assert c.counts() == (3, 0, 2)
        c.reviews.answer(key, again["decision"], "approve")
        prompt = c.reviews.view(key)
    c.reviews.answer(key, prompt["decision"], "ALLOW")
    assert c.reopen().send(key) == "success" and c.counts() == (3, 1, 3)
    assert not env.stub.requests_of("tools/call")


def attach(case):
    flow = case.host.open()
    file = flow.local("note")
    args = arguments(inline(file.content))
    handle = flow.prepare("file", args, [file], time.time() + 300)
    return propose(case, history.History("fresh"), args, draft=handle)


@pytest.mark.asyncio
@pytest.mark.parametrize("helper", [False, True])
async def test_file_retains_the_producers_only_unmatched_definition(review_case, listing, monkeypatch, helper):
    env, _, discover = listing
    c = review_case
    connect(c, env)
    choose(env, [WORDING])
    h = outside()
    show(h, await discover())
    target = c.host.data / "note"
    location = c.host.location
    monkeypatch.setattr(files, "locate", lambda *_: location)
    for missing in (False, True):
        h.instructions.unknown = missing
        with history.bind("producer", h), collect_sources(h.receive), delivery(SimpleNamespace(tool_call={"id": "file"})) as finish:
            if helper:
                with helper_sources(), files.writing(location, "content"):
                    target.write_text("content")
            else:
                with save_output("note", "content"):
                    target.write_text("content")
            finish(ToolMessage(content="done", tool_call_id="file"))
        choose(env, [WORDING])
        key = attach(c)
        view = blocked(c, key, ["instructions"])
        assert view["inputs"]["instruction_gap"] == missing and view["inputs"]["outside"]
        choose(env, [LIVE])
        blocked(c, key, ["instructions"] if missing else [])
        if missing:
            blocked(c, attach(c), ["instructions"])
        else:
            assert c.reviews.send(attach(c)) == "success"
    assert c.counts() == (1, 0, 1)


@pytest.mark.asyncio
async def test_legacy_producer_summary_and_file(review_case, listing):
    env, _, discover = listing
    c = review_case
    connect(c, env)
    choose(env, [LIVE])
    h = outside()
    show(h, await discover())
    h.summarize("compressed")
    raw = json.loads(json.dumps(h.dump()))
    del raw["instructions"]["producer"]
    restored = history.History("old", raw, [], "compressed")
    view = blocked(c, propose(c, restored), ["instructions"])
    assert view["inputs"]["instruction_gap"] and not view["inputs"]["unreviewed"]
    assert view["inputs"]["outside"]
    with history.bind("other", restored):
        c.host.save(b"more", history.contribution())
    blocked(c, attach(c), ["instructions"])
    clear = history.Contribution(frozenset(), False)
    c.host.save(b"clean", clear)
    assert c.reviews.send(attach(c)) == "success"
    index = c.host.data.parent / "control" / ".material"
    entries = json.loads(index.read_text())
    entries[c.host.location.key()] = entries[c.host.location.key()][:4] + [[], False]
    index.write_text(json.dumps(entries))
    blocked(c, attach(c), ["instructions"])
    target = c.host.data / "note"
    target.write_bytes(b"untracked")
    missing = blocked(c, attach(c), ["origin", "instructions"])
    assert not missing["inputs"]["outside"]
    assert c.counts() == (1, 0, 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("carrier", ["summary", "file", "schedule"])
async def test_duplicate_stored_definitions_cannot_establish_coverage(review_case, listing, carrier):
    from deerflow.scheduler import instruction_sources

    env, _, discover = listing
    c = review_case
    connect(c, env)
    choose(env, [WORDING])
    h = outside()
    show(h, await discover())
    choose(env, [WORDING], WORDING)
    (served,) = await discover()
    show(h, [served])
    clean = outside()
    show(clean, [served, served])
    show(clean, [served])
    assert not clean.instructions.unknown and len(clean.instructions.items) == 1
    assert c.reviews.send(propose(c, clean)) == "success"
    assert len(h.instructions.items) == 2
    repeated = [list(next(iter(clean.instructions.items)))] * 2
    if carrier == "summary":
        h.summarize("short")
        raw = h.dump()
        raw["instructions"]["items"] = repeated
        first = history.History("resume", raw, [], "short")
        first.compact([], "short", "again")
        restored = history.History("next", first.dump(), [], "again")
    else:
        with history.bind("producer", h):
            origin = history.contribution()
        if carrier == "file":
            saved = files.pack(origin)
            saved[2][:2] = repeated
            item = files.unpack(saved)
        else:
            task = json.loads(instruction_sources._encode_fields("task", {"prompt": origin}))
            task["fields"]["prompt"]["instructions"] = repeated
            item = instruction_sources._decode(json.dumps(task), "task")["prompt"]
        assert item.reads == h.reads and not item.unknown
        assert item.instructions == clean.instructions.items and item.instruction_gap
        restored = history.History("fresh")
        restored.receive(ToolMessage(content="retained", tool_call_id="one"), (history.Transfer("delivery", item),))
    assert restored.instructions.items == clean.instructions.items
    view = blocked(c, propose(c, restored), ["instructions"])
    assert view["inputs"] == dict(outside=True, origin_gap=False, instruction_gap=True, unreviewed=False)
    assert c.counts() == (1, 0, 1)


@pytest.mark.asyncio
async def test_task_instructions_at_a_fresh_proposal(review_case, stores, listing, monkeypatch):
    from deerflow.config.app_config import AppConfig

    env, _, discover = listing
    c = review_case
    connect(c, env)
    choose(env, [WORDING])
    source = outside()
    show(source, await discover())
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: AppConfig.model_construct())
    async with stores.sf.kw["bind"].begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with stores.sf.begin() as session:
        session.add(ThreadMetaRow(thread_id="origin", user_id="alice"))
    with history.bind("source", source):
        task = await create(stores, monkeypatch, history.contribution(), stop_condition="Friday")
    fresh = history.History("scheduled")
    fresh.receive(ToolMessage(content="instructions", tool_call_id="schedule"), (history.Transfer("schedule", await launch(stores, task)),))
    key = propose(c, fresh)
    blocked(c, key, ["instructions"])
    choose(env, [LIVE])
    blocked(c, key, [])
    assert c.reviews.send(propose(c, fresh)) == "success"

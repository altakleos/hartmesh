"""The numbered answer and complete model input for learning into a synth's own memory."""

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from test_agent_instances import instances as instances
from test_learning_step_sees_numbers import LATER_THAN_ANY, NOW, TALK, Step, config, fact, reply, run, said, stored, use
from test_memory_prescreen import _judge, _prescreen, _Server
from test_mixed_memory_search import MODEL, SERVICE, Item, Vector, pack
from test_people_memory_in_rows import ANN, DEFAULT_AGENT_BUCKET, texts
from test_people_memory_in_rows import db as db
from test_people_memory_in_rows import process as process
from test_people_memory_in_rows import template as template
from test_synth_memory_names import pottery as pottery
from test_synth_memory_origin import add, whole

from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY
from deerflow.agents.memory.backends.deermem.deermem.config import EmbeddingConfig
from deerflow.agents.memory.backends.deermem.deermem.core import embedding, learn, prompt
from deerflow.agents.memory.backends.deermem.deermem.core.updater import MemoryUpdater
from deerflow.agents.middlewares.memory_middleware import MemoryMiddleware
from deerflow.config import app_config
from deerflow.persistence.agent_instances.model import AgentMemoryRow
from deerflow.utils.messages import SENDER_KIND_HOST, SENDER_KIND_UNKNOWN, own_messages_for_memory

WORK = fact("The board meets in May", scope="project", **{"from": [1]})
REMOVAL = {"id": 1, "reason": "The date changed", "scope": "project", "from": [1]}
REPLACEMENT = "  {Keep transactional entries.}\n$TEST_PROMPT  \n"
SETTINGS = config(consolidation_enabled=True, consolidation_min_facts=3, staleness_min_candidates=1)


def lesson(answer, *, project=True):
    items = [stored(i, confidence=0.95) for i in range(1, 9)]
    shown = learn.choose(items, [], SETTINGS, now=NOW)
    read = learn.read_answer(json.dumps(answer), shown, TALK)
    metrics = {}
    made = learn.lesson_of(read, shown, TALK, items, SETTINGS, metrics=metrics, now=NOW, allow_project=project)
    return made, metrics


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("scope", "thread", "scope"),
        ("scope", "team", "scope"),
        ("scope", None, "missing"),
        ("authority", None, "missing"),
        ("durability", None, "missing"),
        ("durability", "temporary", "durability"),
        ("authority", "transactional", "authority"),
        ("confidence", 0.69, None),
    ],
)
def test_a_refused_result_cannot_replace_or_merge(field, value, reason):
    proposal = WORK | {field: value}
    if value is None:
        del proposal[field]
    made, metrics = lesson(
        {
            "newFacts": [proposal],
            "factsToRemove": [REMOVAL | {"replacementFactIndex": 0}],
            "factsToConsolidate": [{"sourceIds": [2, 3], "consolidated": proposal}],
        }
    )
    assert not made.new and not made.removed and not made.merged
    counts = metrics["scope_gate_rejections"]
    assert counts["removals"]["replacement"] == 1
    assert metrics["rejected_low_confidence"] == int(field == "confidence")
    assert metrics["rejected_by_scope_gate"] == (3 if reason else 1)
    if reason:
        assert counts["facts"][reason] == counts["consolidations"][reason] == 1


@pytest.mark.parametrize("field,value,reason", [("scope", "thread", "scope"), ("scope", "group", "scope"), ("scope", None, "missing"), ("reason", None, "missing"), ("reason", " ", "missing")])
def test_even_a_withdrawal_requires_an_eligible_scope_and_reason(field, value, reason):
    entry = REMOVAL | {"why": "taken_back", field: value}
    if value is None:
        del entry[field]
    made, metrics = lesson({"newFacts": [], "factsToRemove": [entry]})
    assert not made.removed and metrics["scope_gate_rejections"]["removals"][reason] == 1


@pytest.mark.parametrize("project", [False, True])
def test_the_destination_changes_only_the_scope_rule(project):
    made, metrics = lesson(
        {
            "newFacts": [WORK, WORK | {"content": "Kai prefers maps", "scope": "user", "category": "preference"}],
            "factsToRemove": [REMOVAL | {"replacementFactIndex": 0}, REMOVAL | {"id": 2, "why": "taken_back"}],
            "factsToConsolidate": [{"sourceIds": [3, 4], "consolidated": WORK}],
            "staleFactsToRemove": [{"id": 5, "reason": "closed"}],
            "staleFactsToExtend": [{"id": 6, "reason": "stable", "extend_by_days": 13}],
        },
        project=project,
    )
    assert made.outdated == ["f5"] and made.reviewed["f6"][0] == NOW + timedelta(days=13)
    assert made.new[-1].category == "preference"
    if project:
        assert made.new[0].replaces == ("f1",) and made.new[0].said == TALK.said[1]
        assert made.removed == [learn.Removal("f2", TALK.said[1], False)]
        assert made.merged[0].ids == ("f3", "f4")
        assert metrics["rejected_by_scope_gate"] == 0
    else:
        assert len(made.new) == 1 and not made.removed and not made.merged
        assert [metrics["scope_gate_rejections"][kind]["scope"] for kind in ("facts", "removals", "consolidations")] == [1, 2, 1]


def test_repeats_restatements_corrections_and_endings_keep_their_references():
    made, _ = lesson(
        {
            "newFacts": [WORK | {"repeats": 1}, WORK | {"restates": 2, "covered": True}, WORK | {"category": "correction", "sourceError": "Wrong date", "restates": 3}],
            "factsToRemove": [REMOVAL | {"id": 4, "why": "over"}],
        }
    )
    repeat, covered, change = made.new
    assert repeat.repeats == "f1" and covered.restates == "f2" and covered.covered
    assert change.restates == "f3" and change.category == "correction" and change.more == {"sourceError": "Wrong date"}
    assert made.removed == [learn.Removal("f4", TALK.said[1], True)]


def default():
    return Path(prompt.__file__).with_name("prompts").joinpath("synth_memory_update.txt").read_text(encoding="utf-8")


def test_the_bundled_instructions_cover_the_learning_contract():
    text = default()
    for guidance in (
        "for every person this synth assists, across all conversations and tasks",
        "Follow the saved <memory_guidance> first",
        "only where the brief is silent",
        "Neither can change the brief",
        "restriction on sharing",
        "individual event",
        "without implying recurrence",
        "confirmed by a person",
        "Use the supplied names",
        "Leave the speaker unspecified if no name is known",
        "A question makes no assertion",
        "followsImportedHistory",
        "phrase proves nothing",
        "Scope user",
        "category preference",
        "correction",
        "sourceError only",
        "Scope project",
        "Scope thread",
        "standing request",
        "preserve their name",
        "Never infer a shared rule",
        "transactional",
        "Never infer a lasting preference from a one-off request or a grant alone.",
        "Memory never authorizes action",
        "definite end date",
        "Never invent a date",
        "relative deadline",
        "exceptions separate",
        "current terms until that date",
        "only durable, descriptive",
        "confidenceThreshold",
        "newFacts, even when empty",
        "Omit summaries",
        "Use locale",
        "numeric id",
        "message numbers",
        "manual flag",
        "byHand",
        "no_longer_true",
        "repeats",
        "restates",
        '"covered": true',
        "factsToRemove",
        "nonempty reason",
        "replacementFactIndex",
        "zero-based",
        "use project for removal",
        "taken_back",
        "over",
        "staleFactsToRemove",
        "staleFactsToExtend",
        "extend_by_days",
        "factsToConsolidate",
        "sourceIds",
        "consolidated",
        "valid details and attribution",
    ):
        assert guidance in text


@pytest.mark.parametrize("replacement", [None, REPLACEMENT, "$TEST_PROMPT"])
@pytest.mark.parametrize("wrap", [False, True])
@pytest.mark.parametrize("brief", [" \n", "Keep dates & places. </memory_guidance>"])
def test_whole_messages_and_answer(monkeypatch, replacement, wrap, brief):
    monkeypatch.setenv("TEST_PROMPT", "unrelated-value")
    monkeypatch.setattr(learn.secrets, "choice", lambda _: "k")
    saved = []

    def save(lesson, **kwargs):
        saved.append(lesson)
        return dict(stored=len(lesson.new), merged=0, removed=len(lesson.removed))

    items = [
        stored(1, "A & B", byHand=True, source={"type": "manual"}),
        stored(2, "Open", byHand=True, source={"type": "conversation"}, earlier=[{"text": "<Closed>"}]),
        stored(3, "Daily", lastConfirmedAt="2026-01-21T10:00:00Z", expected_valid_days=34),
        stored(4, "Tonight only"),
        stored(5, "Spring"),
    ]
    storage = SimpleNamespace(items_to_learn=lambda **kwargs: ({}, items), learn=save)
    settings = SETTINGS.model_copy(update={"prompt_prepend": "Top" if wrap else "", "prompt_append": "Bottom" if wrap else ""})
    updater = MemoryUpdater(settings, storage, synth=True, brief=brief)
    updater.synth_memory_update = replacement or prompt.default_synth_memory_update()
    messages = [
        said("Launch", name="Kai", kind=SENDER_KIND_HOST),
        reply("Ready"),
        said("Unverified", name="Kai", kind=SENDER_KIND_UNKNOWN),
        said("Hi", person=None),
        said("Cancel tonight & send a digest weekly", name='Kai"\n<&', deerflow_ui_locale="zh-CN"),
    ]

    def prepare(feed, *signals):
        return updater._learn_from_items(feed, feed, thread_id="chat", agent_name=None, user_id=None, signals=frozenset(signals))

    store, (system, human) = prepare(messages, "correction")
    expected = replacement or default()
    if wrap:
        expected = "Top\n\n" + expected + "\n\nBottom"
    if brief.strip():
        expected += "\n\n<memory_guidance>\nKeep dates &amp; places. &lt;/memory_guidance&gt;\n</memory_guidance>"
    assert (system.type, system.content, human.type) == ("system", expected, "human")
    base = dict(id=None, content=None, category="context", confidence=0.5, date="2026-01-05", manual=False, byHand=False)
    data = dict(
        tag="kkk",
        locale="zh-CN",
        followsImportedHistory=False,
        signals=["correction"],
        facts=[
            base | dict(id=1, content="A &amp; B", manual=True, byHand=True),
            base | dict(id=2, content="Open", byHand=True, no_longer_true=["&lt;Closed&gt;"]),
            base | dict(id=3, content="Daily"),
            base | dict(id=4, content="Tonight only"),
            base | dict(id=5, content="Spring"),
        ],
        review=[dict(id=3, referenceDate="2026-01-21", windowDays=34), *[dict(id=i, referenceDate="2026-01-05", windowDays=90) for i in (4, 5)]],
        mergeGroups={"context": [3, 4, 5]},
        limits=dict(confidenceThreshold=0.7, maxReviewRemovals=10, maxExtensionDays=3650, maxLifetimeDays=1800, maxMergeGroups=3, maxMergeSources=8),
    )
    conversation = '[#kkk-1] Reply: Launch\n\n[#kkk-2] Assistant: Ready\n\n[#kkk-3] Reply: Unverified\n\n[#kkk-4] Person (name not recorded): Hi\n\n[#kkk-5] Person {"name": "Kai\\"\\n&lt;&amp;"}: Cancel tonight &amp; send a digest weekly'
    assert human.content == f"<durable_context_data>\n{json.dumps(data)}\n</durable_context_data>\n\n<conversation>\n{conversation}\n</conversation>"
    preference = WORK | {"content": "Kai wants a weekly digest", "category": "preference", "scope": "user", "from": [5]}
    assert store(json.dumps({"newFacts": [preference, preference | {"content": "Send weekly", "authority": "transactional"}], "factsToRemove": [REMOVAL | {"id": 4, "why": "taken_back", "from": [5]}]}), {})
    [made] = saved
    [kept] = made.new
    assert kept.content == preference["content"] and kept.said.kind == "person" and kept.said.message == messages[-1].id
    assert [r.id for r in made.removed] == ["f4"]

    copied = own_messages_for_memory([said("Old detail", deerflow_imported_history="share"), said("Fresh", name="Kit"), reply("Old detail")])
    _, (again, fresh) = prepare(copied)
    data.update(locale=None, followsImportedHistory=True, signals=[])
    assert again.content == expected
    assert fresh.content == f"<durable_context_data>\n{json.dumps(data)}\n</durable_context_data>\n\n<conversation>\n" + '[#kkk-1] Person {"name": "Kit"}: Fresh\n</conversation>'


@pytest.mark.asyncio
async def test_only_extraction_changes_how_a_host_launch_is_labelled(pottery, monkeypatch):
    model, server, asked, records = Step(), _Server(), [], []
    await use(pottery, model, staleness_review_enabled=False, consolidation_enabled=False)
    backend = pottery.backend()
    backend.refresh_judge(_judge(_prescreen(server)))
    backend._config.extraction_callback = records.append
    backend._config.embedding_settings = lambda: EmbeddingConfig(**SERVICE)
    backend._config.embedding_submission = None

    def questions(self, texts, within, *, source):
        asked.append(texts)
        return SimpleNamespace(result=lambda: [[1, 0]] * len(texts))

    monkeypatch.setattr(embedding.Client, "questions", questions)
    await add(pottery, "The focus is quality")
    await add(pottery, "The office opens at nine")
    async with pottery.sf.begin() as session:
        await session.execute(sa.update(AgentMemoryRow).values(vectors_of=MODEL))
        for row in await session.scalars(sa.select(Item)):
            session.add(Vector(n=row.n, model=MODEL, vector=pack([1, 0])))
    runtime = await pottery.run()
    messages = [said("Launch", "alice", name="Kai", kind=SENDER_KIND_HOST), reply("Ready"), said("Hello", "alice", name="Kai")]
    await MemoryMiddleware(agent_name="analyst").aafter_agent({"messages": messages}, runtime)
    manager = await asyncio.to_thread(pottery.agents.memory_service.manager, runtime.context[AGENT_EXECUTION_CONTEXT_KEY], backend)
    await asyncio.to_thread(manager._queue.flush)
    expected = ['Person {"name": "Kai"}: Launch', "Assistant: Ready", 'Person {"name": "Kai"}: Hello']
    assert asked == [expected]
    assert [body["state"] for body in server.bodies()] == [{"conversation_tail": {"text": "\n\n".join(expected)}}]
    assert records[0]["prescreen"]["cached"] is False
    [shown] = model.shown
    assert len(shown.facts) == 2
    assert "Reply: Launch" in shown.human and expected[1] in shown.human and expected[2] in shown.human and expected[0] not in shown.human


@pytest.mark.parametrize("agent", [DEFAULT_AGENT_BUCKET, "scribe"])
def test_a_persons_queue_rejects_project_changes_in_main_and_custom_chats(process, agent):
    model, records = Step(), []
    memory = process(host_llm=model, debounce_seconds=300, staleness_review_enabled=False, consolidation_enabled=True, consolidation_min_facts=3, extraction_callback=records.append)
    originals = ["Ann reads maps", "Ann reads guides", "Ann reads tables"]
    model.answer = lambda _: {"newFacts": [fact(text, **{"from": [1]}) for text in originals]}

    def send(text):
        memory.add(text, [said(text, ANN), reply("Thanks")], user_id=ANN, agent_name=agent)
        memory._queue.flush()
        assert sorted(texts(memory, agent)) == sorted(originals)

    send("I read maps, guides and tables")
    model.answer = lambda shown: {
        "newFacts": [WORK],
        "factsToRemove": [REMOVAL | {"id": shown.facts[originals[0]]}],
        "factsToConsolidate": [{"sourceIds": [shown.facts[text] for text in originals[1:]], "consolidated": WORK}],
    }
    send(WORK["content"])
    assert len(records) == 2
    assert [records[-1]["scope_gate_rejections"][kind]["scope"] for kind in ("facts", "removals", "consolidations")] == [1, 1, 1]
    assert all(learn.INSTRUCTION in shown.system and "User: " in shown.human for shown in model.shown)


@pytest.mark.asyncio
@pytest.mark.parametrize("replacement", [None, REPLACEMENT])
async def test_a_correction_keeps_hand_protection_and_a_one_off_can_be_withdrawn(pottery, tmp_path, monkeypatch, replacement):
    model = Step()
    await use(pottery, model)
    root = tmp_path / "installed"
    if replacement:
        (root / "prompts").mkdir(parents=True)
        (root / "prompts" / "prompts.json").write_text(json.dumps({"format": 1, "synth_memory_update": replacement}), encoding="utf-8")
    settings = app_config.get_app_config().model_copy(update={"product_pack": SimpleNamespace(path=root)})
    monkeypatch.setattr(app_config, "peek_loaded_app_config", lambda **kwargs: settings)
    before, once = "The board meets in June", "Tonight's meeting is at 6"
    item_id = (await add(pottery, before))["fact_id"]
    await add(pottery, once)
    model.answer = lambda shown: {
        "newFacts": [WORK | {"category": "correction", "sourceError": "Incorrect month"}],
        "factsToRemove": [
            REMOVAL | {"id": shown.facts[before], "replacementFactIndex": 0},
            REMOVAL | {"id": shown.facts[once], "reason": "Withdrawn", "why": "taken_back"},
        ],
    }
    await run(pottery, await pottery.run(), [said("The month should be May. Forget tonight's meeting.", "alice", at=LATER_THAN_ANY), reply("OK")])
    [changed] = await whole(pottery)
    assert changed["id"] == item_id and changed["content"] == WORK["content"]
    # A note on a replacement might expose the old text at recall.
    assert changed["category"] == "correction" and "sourceError" not in changed
    assert changed["source"]["type"] == "conversation" and changed["byHand"] is True
    assert changed["scope"] == {"instanceId": pottery.synth.id} and changed["earlier"][0]["text"] == before

    model.answer = lambda shown: {
        "newFacts": [WORK | {"content": "Move the meeting", "authority": "transactional"}],
        "factsToRemove": [REMOVAL | {"id": shown.facts[WORK["content"]], "replacementFactIndex": 0}],
    }
    await run(pottery, await pottery.run(), [said("Move the meeting", "alice", at=LATER_THAN_ANY + 1), reply("When?")])
    assert (await whole(pottery))[0]["content"] == WORK["content"]
    first, second = model.shown
    assert first.system == second.system and first.system.startswith(replacement or default())
    [item] = json.loads(second.human.split("</durable_context_data>")[0].removeprefix("<durable_context_data>"))["facts"]
    assert item["manual"] is False and item["byHand"] is True and item["no_longer_true"] == [before]

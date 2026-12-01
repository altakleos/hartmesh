"""An assignment command reaches the draft on every synth."""

import asyncio

import pytest
from _telegram_bot_test_support import make_update
from _telegram_repository_test_support import db as db
from sqlalchemy import select
from test_telegram_work_chat_runtime import installed_work_runtime
from test_telegram_work_source_delivery import work_delivery as work_delivery
from test_work_attention_pages import work_pages as work_pages

from deerflow.persistence.agent_instances.model import AgentDefinitionRevisionRow, AgentInstanceRow
from deerflow.persistence.telegram_bots.model import TelegramActRow, TelegramOutboxRow


@pytest.mark.asyncio
@pytest.mark.parametrize("held", ["owner", "shared"])
async def test_every_synth_takes_an_assignment_whatever_its_brief_once_allowed(work_delivery, monkeypatch, held):
    from app.telegram_bots.assign import DraftAssignment
    from deerflow.agent_instances.contract import DefinitionSnapshot

    e = work_delivery
    owner = await installed_work_runtime(e)
    asked = []

    async def draft(words, **kwargs):
        asked.append(words)
        return DraftAssignment(objective="Review the guide", success_criteria="Report verified gaps")

    monkeypatch.setattr("app.telegram_bots.assignment_requests.draft_assignment", draft)
    async with e.db.sessions.begin() as writer:
        await e.db.hold(writer, e.instance.id, e.link.owner_user_id, held)
        instance = await writer.get(AgentInstanceRow, e.instance.id)
        old = await writer.get(AgentDefinitionRevisionRow, instance.definition_revision)
        snapshot = DefinitionSnapshot.capture(owner_id=old.owner_id, config={**old.config, "work_policy": {"enabled": False}}, soul=old.soul)
        writer.add(AgentDefinitionRevisionRow(revision=snapshot.revision, owner_id=snapshot.owner_id, config=snapshot.config, soul=snapshot.soul))
        await writer.flush()
        instance.definition_revision = snapshot.revision
    try:
        update = make_update(6311, account=e.link.chat_id, text="/assign Review the guide")
        assert await e.channel.handle_update(update)
        await e.channel._drain_ingress()
        for _ in range(200):
            async with e.db.sessions() as reader:
                drafts = list(await reader.scalars(select(TelegramActRow)))
                sources = [part.get("source_ref", {}).get("key") for row in await reader.scalars(select(TelegramOutboxRow)) for part in row.parts]
            if drafts:
                break
            await asyncio.sleep(0.05)
        assert asked == ["Review the guide"] and [row.state for row in drafts] == ["draft"]
        assert "assign.no_work" not in sources
    finally:
        await owner.stop()

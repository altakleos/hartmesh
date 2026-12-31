"""Cross-field message hits require current, independently visible evidence."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from deerflow_extension_api.search import SearchMessage, SearchPage, SearchThread

from app.gateway import discover_chats as chats
from app.gateway.work_discovery import Query, View

pytestmark = pytest.mark.asyncio


async def test_live_override_follows_the_admitted_history_scope():
    from deerflow.runtime.runs.manager import RunManager, RunStatus
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    manager = RunManager(store=MemoryRunStore())
    corpus = SimpleNamespace(run_manager=manager, user_id="reader")
    run = await manager.create("chat", user_id="other", metadata={"regenerate_from_run_id": "source"})
    personal = await chats.replay_check(corpus, {"chat"}, {("chat", "inc"): SimpleNamespace(shared_history=False)})
    shared = await chats.replay_check(corpus, {"chat"}, {("chat", "inc"): SimpleNamespace(shared_history=True)})
    await manager.set_status(run.run_id, RunStatus.success, persist=False)
    assert await personal({"chat"})
    assert not await shared({"chat"})
    assert await shared(set())
    assert not await shared({"new"})


@pytest.mark.parametrize("earlier_match", [True, False])
async def test_order_includes_earlier_discussion_with_later_message(monkeypatch, earlier_match):
    from app.gateway import discovery_groups as groups

    view, provider, corpus, chat = setup()
    view.terms = ("walnut",)
    message = SearchMessage("old", "inc", "hit", "r", 1, "user", "Walnut", "")
    provider.search.side_effect = lambda _, threads, **kw: SearchPage((message,) if earlier_match and threads[0].thread_id == "old" else ())
    corpus.latest_messages.return_value = {"hit": message}
    corpus.thread.side_effect = lambda thread: SearchThread(thread, "inc", "Report", chat.updated_at)
    corpus._page = AsyncMock(side_effect=lambda thread, **kw: ([{"created_at": f"2025-07-0{1 if thread == 'new' else 5}T00:00:00+00:00"}], False))

    async def discussions():
        yield "new"
        yield "old"

    task = SimpleNamespace(kind="assignment", key="assignment:a", title="review", words=("walnut",), at=datetime(2025, 1, 1, tzinfo=UTC), completed_once=True, discussions=discussions, public=lambda: dict(id="a"))
    monkeypatch.setattr(groups.tasks, "parent", AsyncMock(return_value=task))
    monkeypatch.setattr(chats, "participant_names", AsyncMock(return_value=[]))
    page = groups.Page(None, 4)
    await groups.work(corpus, view, {"chats": page}, task, 32)
    (row,) = page.result()["items"]
    assert row["thread_id"] == ("old" if earlier_match else "new")
    assert row.get("message_id") == ("hit" if earlier_match else None)
    assert row["at"].startswith("2025-07-05")


def setup():
    user = SimpleNamespace(id="reader", system_role="user")
    auth = SimpleNamespace(user=user, permissions=["threads:read", "runs:read"], has_permission=lambda *_: True)
    provider = SimpleNamespace(search=AsyncMock(), ready=True)
    app = SimpleNamespace(state=SimpleNamespace(extensions=SimpleNamespace(workspace_search_providers=[("test", provider)])))
    req = SimpleNamespace(state=SimpleNamespace(auth=auth, user=user, auth_source="session"), app=app)
    view = View(req, Query(query="2025.Report % WALNUT", locale="en-US", time_zone="UTC"))
    chat = SearchThread("chat", "inc", "Report", datetime(2025, 3, 1, tzinfo=UTC).isoformat())
    corpus = SimpleNamespace(request=req, thread=AsyncMock(return_value=chat), latest_messages=AsyncMock(), owns=AsyncMock(return_value=True))
    return view, provider, corpus, chat


async def test_separate_messages_and_stale_version():
    view, provider, corpus, chat = setup()

    def message(n, body):
        return SearchMessage("chat", "inc", str(n), "r", n, "user", body, "")

    events = [message(1, "Discount 5%"), message(2, "Walnut"), message(3, "Walnut")]
    provider.search.side_effect = lambda _, query, **kw: SearchPage(tuple(e for e in events if query in e.text.casefold()))
    corpus.latest_messages.return_value = {"1": events[0], "2": message(5, "new"), "3": events[2]}
    match = await chats.check(corpus, view, chat, names=())
    assert match.complete and match.found and match.anchor.message_id == "3"
    corpus.latest_messages.return_value = {"1": events[0], "2": message(5, "new")}
    assert not (await chats.check(corpus, view, chat, names=())).found
    corpus.owns.return_value = False
    assert not (await chats.check(corpus, view, chat, names=("Walnut 5%",))).found


async def test_disabled_error_and_indexing():
    view, provider, corpus, chat = setup()
    for result, status in [(ValueError(), "unavailable"), (SearchPage(indexing=True), "indexing")]:
        provider.search.side_effect = [result]
        answer = await chats.check(corpus, view, chat, names=())
        assert not answer.found and answer.coverage == status
    provider.ready = False
    assert (await chats.check(corpus, view, chat, names=())).coverage == "unavailable"
    assert (await chats.check(corpus, view, chat, names=("Walnut 5%",))).found
    corpus.latest_messages.assert_not_awaited()

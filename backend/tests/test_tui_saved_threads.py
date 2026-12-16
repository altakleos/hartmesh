"""Terminal discovery against real root checkpoints and their local ownership records."""

import json
import os
from contextlib import ExitStack
from types import SimpleNamespace

import pytest
from _thread_checkpoint_helpers import make_saver, prepare_terminal_tables, put_thread
from langgraph.checkpoint.base import empty_checkpoint

from deerflow.client import DeerFlowClient, StreamEvent
from deerflow.runtime.capture_resources import OwnedCheckpointSaver
from deerflow.runtime.user_context import bind_authenticated_user, reset_current_user, set_current_user
from deerflow.tui import cli
from deerflow.tui.app import DeerFlowTUI, SelectScreen
from deerflow.tui.cli import LaunchPlan
from deerflow.tui.session import open_session

pytestmark = pytest.mark.no_auto_user


def _open_local(monkeypatch, saver, backend="sqlite", *, legacy=None):
    config = SimpleNamespace(database=SimpleNamespace(backend=backend), checkpointer=legacy)
    monkeypatch.setattr("deerflow.config.app_config.get_app_config", lambda: config)

    def init(client, *, checkpointer):
        client._checkpointer = checkpointer
        client._app_config = config

    monkeypatch.setattr(DeerFlowClient, "__init__", init)
    monkeypatch.setattr("deerflow.runtime.checkpointer.provider.get_checkpointer", lambda: saver)
    return open_session(persistence=False)


@pytest.fixture
def local(monkeypatch):
    with make_saver("cached-sqlite") as saver:
        conn = saver.source_saver.conn
        prepare_terminal_tables(saver)

        def save(tid, title="Plan", *, owner="default", agent="lead_agent", metadata=None, namespace="", incarnation="first"):
            conn.execute("INSERT OR IGNORE INTO threads_meta VALUES (?, ?, ?, ?, '2022-11-05', NULL, ?)", (tid, owner, agent, incarnation, json.dumps(metadata or {"source": "tui"})))
            checkpoint = empty_checkpoint()
            checkpoint["channel_values"] = {"title": title}
            checkpoint["channel_versions"] = {"title": 1}
            saver.put({"configurable": {"thread_id": tid, "checkpoint_ns": namespace}}, checkpoint, {"source": "input", "step": -1, "parents": {}}, {"title": 1})

        wrapped = OwnedCheckpointSaver(saver, profile="unsupported", loop=None)
        session = _open_local(monkeypatch, wrapped)
        streamed = []

        def stream(client, message, *, thread_id=None, **kwargs):
            streamed.append((thread_id, message))
            yield StreamEvent(type="end", data={})

        monkeypatch.setattr(DeerFlowClient, "stream", stream)
        monkeypatch.setattr(cli, "_make_session", lambda: session)
        yield SimpleNamespace(session=session, save=save, conn=conn, saver=wrapped, streamed=streamed)


def test_listing_exact_id_and_recent_title_share_the_same_owner_window(local, capsys):
    local.save("-old", "Archive", agent="lead-agent", incarnation=None)
    local.save("first", "Project plan")
    for i in range(1000):
        local.save(f"notes-{i}")
    local.save("collision", "-old")
    local.save("first", "New plan")
    local.save("private", "Other plan", owner="other")
    assert cli.main(["threads", "list", "--json", "--limit", "2"]) == 0
    rows = json.loads(capsys.readouterr().out)["thread_list"]
    assert [(row["thread_id"], row["title"]) for row in rows] == [("first", "New plan"), ("collision", "-old")]
    assert all(row["updated_at"] and "incarnation" not in row for row in rows)
    assert local.session.resolve_thread(LaunchPlan(mode="print", continue_recent=True)) == "first"
    assert cli.main(["--resume=-old", "--print", "one"]) == 0
    assert cli.main(["--resume=New plan", "--print", "two"]) == 0
    assert local.streamed == [("-old", "one"), ("first", "two")]


def test_scope_precedes_decoding_and_excludes_unowned_or_bound_rows(local, monkeypatch, capsys):
    local.save("ok", "Valid")
    local.save("theirs", "Private", owner="other")
    local.save("ownerless", "Unknown", owner=None)
    local.save("custom", agent="researcher")
    local.save("legacy-custom", agent="lead-agent", metadata={"source": "tui", "agent_name": "lead-agent"})
    local.save("web", metadata={"source": "web"})
    local.save("bound")
    local.conn.execute("INSERT INTO agent_conversations VALUES ('bound')")
    local.save("subgraph", namespace="task")
    put_thread(local.saver, "orphan", ["2023-04-01T10:00:00Z"], title="Lost")

    decoded = []
    original = local.saver.get_tuple

    def observe(config):
        decoded.append(config["configurable"]["thread_id"])
        return original(config)

    monkeypatch.setattr(local.saver, "get_tuple", observe)
    assert [row["thread_id"] for row in local.session.recent_threads()] == ["ok"]
    for ref in ("theirs", "Private", "ownerless", "custom", "legacy-custom", "web", "bound", "subgraph", "orphan", "missing"):
        assert cli.main([f"--resume={ref}", "--print", "keep going"]) == 1
        output = capsys.readouterr()
        assert not output.out and "Private" not in output.err and "Traceback" not in output.err
    assert not local.streamed
    assert set(decoded) <= {"ok"}


def test_lookup_failure_cannot_redirect_a_prompt_to_another_title_or_create_an_id(local, capsys):
    local.save("other", "planning")
    local.conn.execute("DROP TABLE threads_meta")
    for args in (["threads", "list", "--json"], ["--continue", "--print", "go"], ["--resume=planning", "--print", "go"]):
        assert cli.main(args) == 1
        output = capsys.readouterr()
        assert not output.out and "try again" in output.err.lower()
        assert "threads_meta" not in output.err and "planning" not in output.err
    assert not local.streamed


def test_signed_in_context_cannot_discover_default_threads(local, capsys):
    local.save("local")
    token = set_current_user(SimpleNamespace(id="someone"))
    try:
        assert cli.main(["threads", "list"]) == 1
    finally:
        reset_current_user(token)
    with bind_authenticated_user("someone"):
        assert cli.main(["--resume=local", "--print", "go"]) == 1
    assert not capsys.readouterr().out
    assert not local.streamed


def test_memory_checkpointer_does_not_grant_access_to_a_persistent_database(monkeypatch):
    with make_saver("memory") as saver:
        session = _open_local(monkeypatch, saver, legacy=SimpleNamespace(type="memory"))
        with pytest.raises(ValueError):
            session.resolve_ref("valid-id")
        with pytest.raises(ValueError):
            session.recent_threads()


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [40, 128])
async def test_revoke_while_picking_or_after_switch_preserves_context_and_blocks_send(local, width):
    local.save("before", "First")
    local.save("next", "Very long chat title " * 10)
    app = DeerFlowTUI(local.session, LaunchPlan(mode="tui", thread_id="before"))
    async with app.run_test(size=(width, 35)) as pilot:
        await pilot.pause()
        composer = app.query_one("#composer")
        composer.value = "/threads"
        await pilot.press("enter")
        assert isinstance(app.screen, SelectScreen)
        local.conn.execute("UPDATE threads_meta SET user_id='other' WHERE thread_id='next'")
        await pilot.press("enter")
        await pilot.pause()
        assert app._conv_thread_id == "before"
        assert app.focused is composer
        assert any(row.tone == "error" for row in app.state.rows if row.kind == "system")
        local.conn.execute("UPDATE threads_meta SET user_id='default' WHERE thread_id='next'")
        composer.value = "/resume next"
        await pilot.press("enter")
        await pilot.pause()
        assert app._conv_thread_id == "next"
        local.conn.execute("UPDATE threads_meta SET incarnation='replacement' WHERE thread_id='next'")
        composer.value = "unsent question"
        await pilot.press("enter")
        await pilot.pause()
        assert not app._streaming and local.streamed == []
        assert composer.value == "unsent question"


def test_memory_only_sessions_cannot_read_another_embedded_clients_checkpoints(monkeypatch, tmp_path):
    from deerflow.config.paths import Paths

    paths = Paths(base_dir=tmp_path)
    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: paths)
    with make_saver("memory") as saver:
        put_thread(saver, "external", ["2023-04-01T10:00:00Z"], title="Other")
        session = _open_local(monkeypatch, saver, "memory")
        assert session.recent_threads() == []
        assert session.resolve_ref("usable") == "usable"
        paths.thread_dir("leftover", user_id="default").mkdir(parents=True)
        with pytest.raises(ValueError):
            session.resolve_ref("leftover")
        put_thread(session.client._checkpointer, "usable", ["2023-04-02T10:00:00Z"], title="Test")
        assert session.resolve_ref("Test #0") == "usable"


def test_empty_sqlite_before_first_interactive_session(monkeypatch):
    with make_saver("sqlite") as saver:
        session = _open_local(monkeypatch, saver)
        assert session.recent_threads() == []
        with pytest.raises(ValueError):
            session.resolve_ref("new-id")
        with pytest.raises(ValueError):
            session.resolve_thread(LaunchPlan(mode="print", continue_recent=True))


def test_missing_access_to_an_existing_id_cannot_redirect_by_title(local):
    local.save("previous", "Other", owner="other")
    local.save("new", "previous")
    assert cli.main(["--resume=previous", "--print", "continue"]) == 1
    assert not local.streamed


def test_ownership_loss_during_lookup_discards_the_whole_listing(local, monkeypatch, capsys):
    local.save("saved", "Undisclosed")
    original = local.saver.get_tuple

    def revoke(config):
        result = original(config)
        local.conn.execute("UPDATE threads_meta SET user_id='other' WHERE thread_id='saved'")
        return result

    monkeypatch.setattr(local.saver, "get_tuple", revoke)
    assert cli.main(["threads", "list", "--json"]) == 1
    output = capsys.readouterr()
    assert not output.out and "Undisclosed" not in output.err


@pytest.mark.asyncio
async def test_picker_flattens_control_characters_but_keeps_brackets_literal(local):
    local.save("item", "Weekly\nreview\x1b[2J\x07\u202e [/bold]")
    app = DeerFlowTUI(local.session, LaunchPlan(mode="tui"))
    async with app.run_test(size=(40, 35)) as pilot:
        await pilot.pause()
        app.query_one("#composer").value = "/threads"
        await pilot.press("enter")
        assert isinstance(app.screen, SelectScreen)
        label = app.screen._options[0][1]
        assert "Weekly review" in label and "[/bold]" in label
        assert not any(ch in label for ch in "\n\x1b\x07\u202e")
        await pilot.press("escape")
        assert app.focused is app.query_one("#composer")


def test_denied_between_headless_resolution_and_dispatch(local, monkeypatch, capsys):
    local.save("item", "Weekly review")
    resolve = local.session.resolve_thread

    def revoke(plan):
        thread_id = resolve(plan)
        local.conn.execute("UPDATE threads_meta SET user_id='other' WHERE thread_id='item'")
        return thread_id

    monkeypatch.setattr(local.session, "resolve_thread", revoke)
    assert cli.main(["--resume=item", "--json", "question"]) == 1
    assert local.streamed == []
    assert json.loads(capsys.readouterr().out)["type"] == "error"


def test_unreadable_exact_id_never_reaches_the_model(local, monkeypatch, capsys):
    local.save("planning", "Weekly review")
    local.save("other", "planning")

    def unreadable(config):
        raise RuntimeError("private database diagnostics")

    monkeypatch.setattr(local.saver, "get_tuple", unreadable)
    assert cli.main(["--resume=planning", "--print", "continue"]) == 1
    assert not local.streamed
    output = capsys.readouterr()
    assert not output.out and "private database diagnostics" not in output.err


def test_postgres_scope_and_recheck(monkeypatch):
    with make_saver("postgres") as saver:
        prepare_terminal_tables(saver, postgres=True)
        with saver._cursor() as cursor:
            for tid, owner in (("local", "default"), ("remote", "other")):
                cursor.execute("""INSERT INTO threads_meta VALUES (%s, %s, 'lead_agent', 'first', now(), NULL, '{"source": "tui"}')""", (tid, owner))
        session = _open_local(monkeypatch, saver, "postgres")
        put_thread(saver, "local", ["2023-04-02T10:00:00Z"], title="Local")
        put_thread(saver, "remote", ["2023-04-02T11:00:00Z"], title="Private")
        assert [row["thread_id"] for row in session.recent_threads(limit=1)] == ["local"]
        assert session.resolve_ref("Local #0") == "local"
        with pytest.raises(ValueError):
            session.resolve_ref("remote")
        with saver._cursor() as cursor:
            cursor.execute("UPDATE threads_meta SET user_id = 'other' WHERE thread_id = 'local'")
        with pytest.raises(ValueError):
            session.check_selected("local")


@pytest.fixture
def interactive(monkeypatch, tmp_path, request):
    """Share one private database between the actual metadata writer and saver."""
    from langgraph.checkpoint.sqlite import SqliteSaver
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from deerflow.config.paths import Paths
    from deerflow.persistence.postgres_url import normalize_asyncpg_url
    from deerflow.persistence.thread_meta import ThreadMetaRepository
    from deerflow.persistence.thread_meta.model import ThreadMetaRow
    from deerflow.tui.persistence import ThreadMetaWriter, _LoopThread

    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: Paths(base_dir=tmp_path))
    backend = getattr(request, "param", "sqlite")

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(ThreadMetaRow.__table__.create)
            await conn.exec_driver_sql("CREATE TABLE agent_conversations (thread_id TEXT PRIMARY KEY)")

    with ExitStack() as stack:
        if backend == "postgres":
            saver = stack.enter_context(make_saver("postgres"))
            uri = os.getenv("DEERFLOW_TEST_POSTGRES_URL") or os.environ["TEST_POSTGRES_URI"]
            with saver._cursor() as cursor:
                cursor.execute("SELECT current_schema() AS name")
                schema = cursor.fetchone()["name"]
            engine = create_async_engine(normalize_asyncpg_url(uri), connect_args={"server_settings": {"search_path": schema}})
        else:
            path = tmp_path / "interactive.db"
            engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
            saver = stack.enter_context(SqliteSaver.from_conn_string(str(path)))
            saver.setup()
        loop = _LoopThread()
        stack.callback(loop.close)
        stack.callback(lambda: loop.run(engine.dispose()))
        loop.run(setup())
        session = _open_local(monkeypatch, saver, backend)
        session.writer = ThreadMetaWriter(loop, ThreadMetaRepository(async_sessionmaker(engine)))
        streamed = []

        def stream(message, *, thread_id, **kwargs):
            streamed.append((thread_id, message))
            put_thread(saver, thread_id, ["2023-04-01T10:00:00Z"], title="Plan")
            yield StreamEvent(type="values", data={"title": "Saved title"})
            yield StreamEvent(type="end", data={})

        monkeypatch.setattr(session.client, "stream", stream)
        yield SimpleNamespace(session=session, conn=saver.conn, streamed=streamed, backend=backend)


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["memory", "sqlite"])
async def test_goal_before_first_message_belongs_to_this_session(interactive, monkeypatch, backend):
    with make_saver("memory") as memory:
        session = _open_local(monkeypatch, memory, "memory") if backend == "memory" else interactive.session
        app = DeerFlowTUI(session, LaunchPlan(mode="tui"))
        async with app.run_test() as pilot:
            composer = app.query_one("#composer")
            composer.value = "/goal finish planning"
            await pilot.press("enter")
            tid = app._conv_thread_id
            assert any(row.text == "Goal set: finish planning" for row in app.state.rows)
            composer.value = "/goal"
            await pilot.press("enter")
            assert any(row.text == "Goal: finish planning" for row in app.state.rows)
            composer.value = "/new"
            await pilot.press("enter")
            assert [row["thread_id"] for row in session.recent_threads()] == [tid]
            composer.value = f"/resume {tid}"
            await pilot.press("enter")
            assert app._conv_thread_id == tid
            composer.value = "/goal clear"
            await pilot.press("enter")
            assert session.client.get_goal(tid)["goal"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE threads_meta SET user_id='other' WHERE thread_id=?",
        "UPDATE threads_meta SET incarnation='replacement' WHERE thread_id=?",
        "INSERT INTO agent_conversations VALUES (?)",
        "DELETE FROM threads_meta WHERE thread_id=?",
        "DELETE FROM checkpoints WHERE thread_id=?",
    ],
)
async def test_new_chat_rechecks_first_write_before_followup(interactive, mutation):
    app = DeerFlowTUI(interactive.session, LaunchPlan(mode="tui"))
    async with app.run_test() as pilot:
        composer = app.query_one("#composer")
        composer.value = "start"
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause()
            if not app._streaming:
                break
        tid = app._conv_thread_id
        assert not app._streaming and interactive.streamed == [(tid, "start")]
        assert [row["thread_id"] for row in interactive.session.recent_threads()] == [tid]
        with interactive.conn:
            interactive.conn.execute(mutation, (tid,))
        composer.value = "/goal do not save"
        await pilot.press("enter")
        assert interactive.session.client.get_goal(tid)["goal"] is None
        composer.value = "unsent"
        await pilot.press("enter")
        assert interactive.streamed == [(tid, "start")]
        assert composer.value == "unsent"
        if mutation.startswith("DELETE FROM threads_meta"):
            assert interactive.conn.execute("SELECT 1 FROM threads_meta").fetchone() is None


@pytest.mark.asyncio
async def test_new_chat_cannot_adopt_replacement_during_metadata_creation(interactive, monkeypatch):
    writer = interactive.session.writer
    create = writer.ensure_created

    def replace(tid, **kwargs):
        result = create(tid, **kwargs)
        with interactive.conn:
            interactive.conn.execute("UPDATE threads_meta SET incarnation='replaced' WHERE thread_id=?", (tid,))
        return result

    monkeypatch.setattr(writer, "ensure_created", replace)
    app = DeerFlowTUI(interactive.session, LaunchPlan(mode="tui"))
    async with app.run_test():
        app._handle_goal("keep this private")
        assert interactive.session.client.get_goal(app._conv_thread_id)["goal"] is None
        assert any(row.tone == "error" for row in app.state.rows if row.kind == "system")


@pytest.mark.asyncio
async def test_legacy_memory_can_start_unsaved_chat(monkeypatch, tmp_path):
    from deerflow.config.paths import Paths

    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: Paths(base_dir=tmp_path))
    with make_saver("memory") as saver:
        session = _open_local(monkeypatch, saver, "memory", legacy=SimpleNamespace(type="memory"))
        app = DeerFlowTUI(session, LaunchPlan(mode="tui"))
        async with app.run_test():
            app._handle_goal("finish planning")
            app._handle_goal("")
            assert any(row.text == "Goal: finish planning" for row in app.state.rows)
            assert [row["thread_id"] for row in session.recent_threads()] == [app._conv_thread_id]
            assert session.resolve_ref(app._conv_thread_id) == app._conv_thread_id
            with pytest.raises(ValueError):
                session.resolve_ref("someone-else")
            put_thread(saver, "someone-else", ["2023-04-01T10:00:00Z"])
            with pytest.raises(ValueError):
                session.resolve_ref("someone-else")


def test_memory_id_cannot_be_claimed_by_two_terminals_before_first_write(monkeypatch, tmp_path):
    from deerflow.config.paths import Paths

    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: Paths(base_dir=tmp_path))
    with make_saver("memory") as saver:
        first = _open_local(monkeypatch, saver, "memory")
        second = _open_local(monkeypatch, saver, "memory")
        assert first.resolve_ref("pending") == "pending"
        with pytest.raises(ValueError):
            second.resolve_ref("pending")
        put_thread(first.client._checkpointer, "pending", ["2023-04-02T10:00:00Z"], title="First only")
        assert second.recent_threads() == []
        assert first.resolve_ref("First only #0") == "pending"


def test_memory_session_rejects_recreated_namespace(monkeypatch, tmp_path):
    from deerflow.config.paths import Paths

    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: Paths(base_dir=tmp_path))
    with make_saver("memory") as saver:
        session = _open_local(monkeypatch, saver, "memory")
        session.resolve_ref("thread")
        put_thread(saver, "thread", ["2023-04-02T10:00:00Z"], title="Original")
        session.resolve_ref("thread")
        saver.delete_thread("thread")
        put_thread(saver, "thread", ["2023-04-02T11:00:00Z"], title="Replacement")
        assert session.recent_threads() == []
        with pytest.raises(ValueError):
            session.check_selected("thread")


@pytest.mark.asyncio
@pytest.mark.parametrize("next_draft", ["", "still typing"])
async def test_worker_recheck_preserves_unsent_text_without_overwriting_edits(local, monkeypatch, next_draft):
    local.save("item", "Plan")
    app = DeerFlowTUI(local.session, LaunchPlan(mode="tui", thread_id="item"))
    start = app._start_run_thread

    async with app.run_test() as pilot:
        composer = app.query_one("#composer")

        def revoke_before_worker(text, run):
            local.conn.execute("UPDATE threads_meta SET user_id='other' WHERE thread_id='item'")
            composer.value = next_draft
            start(text, run)

        monkeypatch.setattr(app, "_start_run_thread", revoke_before_worker)
        composer.value = "unsent prompt"
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause()
            if not app._streaming:
                break
        assert not app._streaming and not local.streamed
        assert composer.value == (next_draft or "unsent prompt")
        assert any("Message was not sent" in row.text for row in app.state.rows if row.kind == "system")


@pytest.mark.asyncio
@pytest.mark.parametrize("mutation", ["owner", "bound", "lost-ack"])
async def test_unconfirmed_creation_never_authorizes_existing_state(interactive, monkeypatch, mutation):
    session = interactive.session
    writer = session.writer
    create = writer._store.create

    async def fail(*args, **kwargs):
        if mutation == "lost-ack":
            await create(*args, **kwargs)
        raise TimeoutError

    monkeypatch.setattr(writer._store, "create", fail)
    app = DeerFlowTUI(session, LaunchPlan(mode="tui"))
    async with app.run_test() as pilot:
        composer = app.query_one("#composer")
        composer.value = "start"
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause()
            if not app._streaming:
                break
        tid = app._conv_thread_id
        assert not app._streaming
        if mutation == "lost-ack":
            assert interactive.conn.execute("SELECT incarnation FROM threads_meta WHERE thread_id=?", (tid,)).fetchone()[0]
            assert not interactive.streamed and composer.value == "start"
        else:
            assert interactive.streamed == [(tid, "start")]
            monkeypatch.setattr(writer._store, "create", create)
            if mutation == "owner":
                writer._loop.run(create(tid, user_id="other", assistant_id="lead_agent"))
            else:
                with interactive.conn:
                    interactive.conn.execute("INSERT INTO agent_conversations VALUES (?)", (tid,))
        calls = []
        monkeypatch.setattr(writer, "ensure_created", lambda *args, **kwargs: None)
        for name in ("set_goal", "get_goal", "clear_goal", "list_uploads"):
            monkeypatch.setattr(session.client, name, lambda *args: calls.append(args) or {})
        app._handle_goal("private")
        app._handle_goal("")
        app._handle_goal("clear")
        app._show_uploads()
        assert not calls
        composer.value = "unsent"
        await pilot.press("enter")
        await pilot.pause()
        assert composer.value == "unsent"
        assert all(message != "unsent" for _, message in interactive.streamed)


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_recheck_agent_on_newest_root_before_decoding_or_using(monkeypatch, backend):
    from deerflow.runtime.context_keys import CHECKPOINT_AGENT_NAME_METADATA_KEY, DEFAULT_AGENT_NAME_METADATA_VALUE

    postgres = backend == "postgres"
    with make_saver(backend) as saver:
        prepare_terminal_tables(saver, postgres=postgres)
        with saver._cursor() if postgres else saver.cursor() as cursor:
            for tid in ("latest", "other"):
                param = "%s" if postgres else "?"
                cursor.execute(f"""INSERT INTO threads_meta VALUES ({param}, 'default', 'lead_agent', 'first', '2023-01-01', NULL, '{{"source": "tui"}}')""", (tid,))
        session = _open_local(monkeypatch, saver, backend)

        def save(tid, binding):
            config = {"configurable": {"thread_id": tid, "checkpoint_ns": ""}}
            saver.put(config, empty_checkpoint(), {CHECKPOINT_AGENT_NAME_METADATA_KEY: binding}, {})

        save("other", DEFAULT_AGENT_NAME_METADATA_VALUE)
        save("latest", DEFAULT_AGENT_NAME_METADATA_VALUE)
        assert session.resolve_ref("latest") == "latest"
        save("latest", "researcher")
        original = saver.get_tuple

        def read(config):
            assert config["configurable"]["thread_id"] == "other"
            return original(config)

        monkeypatch.setattr(saver, "get_tuple", read)
        assert session.resolve_thread(LaunchPlan(mode="tui", continue_recent=True)) == "other"
        with pytest.raises(ValueError):
            session.check_selected("latest")
        with pytest.raises(ValueError):
            session.resolve_ref("latest")


@pytest.mark.asyncio
@pytest.mark.parametrize("interactive", ["sqlite", "postgres"], indirect=True)
@pytest.mark.parametrize("change", ["unchanged", "replacement", "binding"])
async def test_queued_title_belongs_to_original_conversation(interactive, monkeypatch, change):
    session = interactive.session
    writer = session.writer
    set_title = writer.set_title
    conn = interactive.conn
    writes = []

    def delayed(thread_id, title, **kwargs):
        writes.append((thread_id, title))
        # The write was already scheduled when the record changed.
        if change == "replacement":
            conn.execute("UPDATE threads_meta SET incarnation='replacement'")
        if change == "binding":
            conn.execute("INSERT INTO agent_conversations SELECT thread_id FROM threads_meta")
        conn.commit()
        set_title(thread_id, title, **kwargs)

    monkeypatch.setattr(writer, "set_title", delayed)
    app = DeerFlowTUI(session, LaunchPlan(mode="tui"))
    async with app.run_test() as pilot:
        composer = app.query_one("#composer")
        composer.value = "begin"
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause()
            if app._run and app._run.stopped.is_set():
                break
        assert app._run.stopped.is_set()
        assert writes == [(app._conv_thread_id, "Saved title")]
        result = conn.execute("SELECT display_name FROM threads_meta").fetchone()[0]
        assert result == ("Saved title" if change == "unchanged" else None)


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_legacy_sql_allows_fresh_chat_without_resuming_stored_ids(monkeypatch, backend, tmp_path):
    from deerflow.config.paths import Paths
    from deerflow.tui.session import Session

    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: Paths(base_dir=tmp_path))
    with make_saver(backend) as saver:
        put_thread(saver, "old", ["2023-04-02T10:00:00Z"])
        session = _open_local(monkeypatch, saver, "memory", legacy=SimpleNamespace(type=backend))
        with pytest.raises(ValueError):
            session.resolve_ref("old")
        # Even a directly injected legacy saver cannot authorize follow-ups.
        unsafe = Session(client=DeerFlowClient(checkpointer=saver))
        with pytest.raises(ValueError):
            unsafe.check_selected("old")
        with pytest.raises(ValueError):
            unsafe.check_selected("fresh")
        isolated = session.client._checkpointer
        assert isolated is not saver
        session.check_selected("fresh")
        put_thread(isolated, "fresh", ["2023-04-02T11:00:00Z"])
        session.check_selected("fresh")
        assert saver.get_tuple({"configurable": {"thread_id": "fresh", "checkpoint_ns": ""}}) is None
        prepare_terminal_tables(saver, postgres=backend == "postgres")
        with saver._cursor() if backend == "postgres" else saver.cursor() as cursor:
            cursor.execute("""INSERT INTO threads_meta VALUES ('fresh', 'other', 'lead_agent', 'first', '2023-01-01', NULL, '{"source": "tui"}')""")
        with pytest.raises(ValueError):
            unsafe.check_selected("fresh")


def test_legacy_split_cannot_publish_or_claim_existing_saver_state(monkeypatch, tmp_path):
    from deerflow.config.paths import Paths

    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: Paths(base_dir=tmp_path))
    with make_saver("memory") as saver:
        _open_local(monkeypatch, saver, "sqlite", legacy=SimpleNamespace(type="memory"))
        monkeypatch.setattr("deerflow.tui.persistence.build_persistence", lambda: pytest.fail("unexpected cross-store metadata writer"))
        session = open_session()
        assert session.writer is None
        assert session.client._checkpointer is not saver
        saver = session.client._checkpointer
        session.check_selected("fresh")
        put_thread(saver, "fresh", ["2023-04-02T10:00:00Z"])
        session.check_selected("fresh")
        saver.delete_thread("fresh")
        put_thread(saver, "fresh", ["2023-04-02T11:00:00Z"])
        with pytest.raises(ValueError):
            session.check_selected("fresh")


def test_sqlite_discovery_with_json1_before_arrow_operators(local):
    import sqlite3

    local.save("old")

    # System SQLite 3.35 and 3.37 provide JSON1 without the newer operators.
    def json1_only(action, _arg, name, _db, _trigger):
        if action == sqlite3.SQLITE_FUNCTION and name in {"->", "->>"}:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    local.conn.set_authorizer(json1_only)
    assert local.session.resolve_thread(LaunchPlan(mode="tui", continue_recent=True)) == "old"


def test_named_memory_root_cannot_hide_another_conversation(monkeypatch, tmp_path):
    from deerflow.config.paths import Paths
    from deerflow.runtime.context_keys import CHECKPOINT_AGENT_NAME_METADATA_KEY

    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: Paths(base_dir=tmp_path))
    with make_saver("memory") as saver:
        session = _open_local(monkeypatch, saver, "memory")
        for tid in ("visible", "changed"):
            assert session.resolve_ref(tid) == tid
            put_thread(saver, tid, ["2023-04-02T10:00:00Z"], title="Plan")
        session.resolve_ref("changed")
        config = {"configurable": {"thread_id": "changed", "checkpoint_ns": ""}}
        saver.put(config, empty_checkpoint(), {CHECKPOINT_AGENT_NAME_METADATA_KEY: "custom"}, {})
        assert session.resolve_thread(LaunchPlan(mode="tui", continue_recent=True)) == "visible"
        assert session.resolve_ref("Plan #0") == "visible"
        with pytest.raises(ValueError):
            session.check_selected("changed")
        with pytest.raises(ValueError):
            session.resolve_ref("changed")


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
@pytest.mark.parametrize("replace", [False, True])
async def test_legacy_chat_stops_on_lost_or_replaced_root(monkeypatch, backend, replace, tmp_path):
    from deerflow.config.paths import Paths

    monkeypatch.setattr("deerflow.config.paths.get_paths", lambda: Paths(base_dir=tmp_path))
    with make_saver(backend) as shared:
        session = _open_local(monkeypatch, shared, "sqlite", legacy=SimpleNamespace(type=backend))
        saver = session.client._checkpointer
        app = DeerFlowTUI(session, LaunchPlan(mode="tui"))
        calls = []

        def stream(message, *, thread_id, **kwargs):
            calls.append(message)
            put_thread(saver, thread_id, ["2023-04-02T10:00:00Z"], title="Plan")
            yield StreamEvent(type="end", data={})

        monkeypatch.setattr(session.client, "stream", stream)
        async with app.run_test() as pilot:
            composer = app.query_one("#composer")

            async def submit(text):
                composer.value = text
                await pilot.press("enter")
                for _ in range(100):
                    await pilot.pause()
                    if not app._streaming:
                        break
                assert not app._streaming

            assert any("session only" in row.text for row in app.state.rows if row.kind == "system")
            await submit("begin")
            await submit("followup")
            tid = app._conv_thread_id
            assert calls == ["begin", "followup"]
            assert shared.get_tuple({"configurable": {"thread_id": tid, "checkpoint_ns": ""}}) is None
            saver.delete_thread(tid)
            if replace:
                put_thread(saver, tid, ["2023-04-02T11:00:00Z"], title="Other")
            await submit("keep private")
            assert calls == ["begin", "followup"]
            assert composer.value == "keep private"


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
@pytest.mark.parametrize("tables", ["none", "owners", "bindings"])
def test_unfinished_bootstrap_allows_only_a_proven_empty_first_turn(monkeypatch, backend, tables):
    postgres = backend == "postgres"
    with make_saver(backend) as saver:
        if tables != "none":
            table = "threads_meta" if tables == "owners" else "agent_conversations"
            with saver._cursor() if postgres else saver.cursor() as cursor:
                cursor.execute(f"CREATE TABLE {table} (thread_id TEXT PRIMARY KEY)")
                cursor.execute(f"INSERT INTO {table} VALUES ('busy')")
        session = _open_local(monkeypatch, saver, backend)
        if tables != "none":
            with pytest.raises(ValueError):
                session.check_selected("busy")
        assert not session.check_selected("fresh")
        put_thread(saver, "fresh", ["2023-04-01T10:00:00Z"], title="Unverified")
        with pytest.raises(ValueError):
            session.check_selected("fresh")


def test_split_history_recovery_does_not_recommend_an_unavailable_command(monkeypatch, capsys):
    with make_saver("sqlite") as saver:
        session = _open_local(monkeypatch, saver, legacy=SimpleNamespace(type="sqlite"))
        monkeypatch.setattr(cli, "_make_session", lambda: session)
        for argv in (["threads", "list", "--json"], ["--resume=previous", "--print", "hello"], ["--continue", "--print", "hello"]):
            assert cli.main(argv) == 1
            output = capsys.readouterr()
            assert not output.out
            assert "unified database" in output.err and "threads list" not in output.err and "previous" not in output.err
        with pytest.raises(ValueError, match="unified database"):
            session.resolve_thread(LaunchPlan(mode="tui", thread_id="previous"))
        with pytest.raises(ValueError, match="unified database"):
            session.recent_threads()

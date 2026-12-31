"""The host decides each agent run's folders, on every call.

An agent's workspace is one container without a ``/mnt/user-data`` link for
workspace, uploads or outputs. These tests read what the host sends the sandbox
client; the native Docker tier shows what the container does with it.
"""

import asyncio
import shlex
import subprocess
from dataclasses import replace
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from test_agent_execution_runtime import execution as make_execution

import deerflow.sandbox.tools as sandbox_tools
from deerflow.agent_instances.conversations import AGENT_EXECUTION_CONTEXT_KEY, AgentExecution
from deerflow.agent_instances.run_paths import run_paths, translate_command, translate_path

HOME = "/mnt/spaces/home"
LIBRARY = f"{HOME}/library"
# The folder of the conversation the default execution runs in.
WORK = f"{HOME}/conversations/chat"
OTHER = {"workspace_path": f"{HOME}/elsewhere", "uploads_path": f"{HOME}/elsewhere/uploads", "outputs_path": f"{HOME}/elsewhere/outputs", "library_path": LIBRARY}
FOLDERS = {
    "one": {"workspace_path": f"{HOME}/one", "uploads_path": f"{HOME}/one/uploads", "outputs_path": f"{HOME}/one/outputs", "library_path": LIBRARY},
    "two": {"workspace_path": f"{HOME}/two", "uploads_path": f"{HOME}/two/in", "outputs_path": f"{HOME}/two/out", "library_path": LIBRARY},
}


class FolderExecution(AgentExecution):
    """An execution whose run works in a folder of its own."""

    @property
    def thread_paths(self):
        return FOLDERS[self.thread_id]


class Client:
    """Records every path and command the host sends one run's sandbox client."""

    id = "attachment"

    def __init__(self, files=None):
        self.sent, self.files = [], dict(files or {})

    def execute_command(self, command, env=None, timeout=None):
        self.sent.append(command)
        return "done"

    def read_file(self, path, **kwargs):
        self.sent.append(path)
        return self.files.get(path, "old text")

    def write_file(self, path, content, append=False):
        self.sent.append(path)
        self.files[path] = content

    def list_dir(self, path):
        self.sent.append(path)
        return [path + "/a.txt"]

    def glob(self, path, pattern, **kwargs):
        self.sent.append(path)
        return [path + "/a.txt"], False

    def grep(self, path, pattern, **kwargs):
        self.sent.append(path)
        return [], False

    def download_file(self, path, *, max_bytes=None):
        self.sent.append(path)
        return self.files[path]


def _execution(thread_id=None):
    base = make_execution()
    if thread_id is None:
        return base
    return FolderExecution(**{name: getattr(base, name) for name in ("instance", "requester", "definition", "home_generation", "authority", "thread_incarnation")}, thread_id=thread_id)


def _runtime(execution, client, *, thread_data=None):
    context = {AGENT_EXECUTION_CONTEXT_KEY: execution, "thread_id": execution.thread_id, "user_id": "requester"}
    state = {"thread_data": OTHER if thread_data is None else thread_data, "sandbox": {"sandbox_id": client.id}}
    return SimpleNamespace(context=context, state=state, config={}, tool_call_id="call", client=client)


@pytest.fixture(autouse=True)
def the_runs_client(monkeypatch):
    monkeypatch.setattr(sandbox_tools, "ensure_sandbox_initialized", lambda runtime: runtime.client)


def test_each_conversation_and_each_attempt_works_in_its_own_folder_beside_the_library():
    base = make_execution()
    other = replace(base, thread_id="other")
    attempt = replace(base, work=SimpleNamespace(work_id="w" * 32))
    assert base.thread_paths == {"workspace_path": WORK, "uploads_path": f"{WORK}/uploads", "outputs_path": f"{WORK}/outputs", "library_path": LIBRARY}
    assert other.thread_paths["workspace_path"] == f"{HOME}/conversations/other" and other.thread_paths["library_path"] == LIBRARY
    folder = f"{HOME}/assignments/{'w' * 32}"
    assert attempt.thread_paths == {"workspace_path": folder, "uploads_path": folder, "outputs_path": f"{folder}/outputs", "library_path": LIBRARY}
    # A helper carries its parent's execution, and so its folder.
    assert base.for_helper().thread_paths == base.thread_paths


def _calls(runtime, name):
    """One call of each file tool on the compatibility name *name*."""
    base = f"/mnt/user-data/{name}"
    sandbox_tools.read_file_tool.func(runtime, f"{base}/a.txt")
    sandbox_tools.write_file_tool.func(runtime, f"{base}/b.txt", "text")
    sandbox_tools.str_replace_tool.func(runtime, f"{base}/c.txt", "old", "old")
    sandbox_tools.ls_tool.func(runtime, base)
    sandbox_tools.glob_tool.func(runtime, "*", base)
    sandbox_tools.grep_tool.func(runtime, "x", base)


@pytest.mark.parametrize("name,folder", [("workspace", WORK), ("uploads", f"{WORK}/uploads"), ("outputs", f"{WORK}/outputs")])
def test_every_file_tool_reaches_the_file_the_link_led_to(name, folder):
    client = Client()
    _calls(_runtime(_execution(), client), name)
    assert client.sent == [f"{folder}/a.txt", f"{folder}/b.txt", f"{folder}/c.txt", f"{folder}/c.txt", folder, folder, folder]


def test_a_column_page_reads_the_same_file_as_the_page_before_it():
    client = Client({f"{WORK}/uploads/a.txt": "0123456789"})
    runtime = _runtime(_execution(), client)
    page = sandbox_tools.read_file_tool.func(runtime, "/mnt/user-data/uploads/a.txt", start_line=1, end_line=1, start_column=4)
    assert page.content == "3456789"
    assert client.sent == [f"{WORK}/uploads/a.txt"]


def test_a_real_path_and_the_shared_mount_are_sent_as_they_are():
    client = Client()
    runtime = _runtime(_execution(), client)
    for path in (f"{HOME}/notes.txt", "/mnt/user-data/shared/policy.md", "/mnt/user-data/outputs-old/x", "/mnt/user-data", "/mnt/user-data/files/x"):
        sandbox_tools.read_file_tool.func(runtime, path)
    assert client.sent == [f"{HOME}/notes.txt", "/mnt/user-data/shared/policy.md", "/mnt/user-data/outputs-old/x", "/mnt/user-data", "/mnt/user-data/files/x"]


def test_the_gate_that_reads_before_a_write_reads_the_same_file():
    client = Client({f"{WORK}/outputs/a.txt": "current"})
    assert sandbox_tools.read_current_file_content(_runtime(_execution(), client), "/mnt/user-data/outputs/a.txt") == "current"
    assert client.sent == [f"{WORK}/outputs/a.txt"]


def test_two_runs_of_one_workspace_each_resolve_their_own_folder_on_every_interleaved_call():
    clients = {name: Client() for name in FOLDERS}
    runtimes = {name: _runtime(_execution(name), clients[name]) for name in FOLDERS}
    for _ in range(2):
        for name, runtime in runtimes.items():
            _calls(runtime, "outputs")
            sandbox_tools.bash_tool.func(runtime, "cp /mnt/user-data/uploads/in.csv /mnt/user-data/outputs/", "", None, "call")
    for name, client in clients.items():
        out, into = FOLDERS[name]["outputs_path"], FOLDERS[name]["uploads_path"]
        assert len(client.sent) == 16
        for sent in client.sent:
            assert out in sent
            assert FOLDERS["two" if name == "one" else "one"]["workspace_path"] not in sent
        commands = [sent for sent in client.sent if "cp " in sent]
        assert len(commands) == 2 and all(f"cp {into}/in.csv {out}/" in command and f"cd {FOLDERS[name]['workspace_path']} && {{" in command for command in commands)


def test_saved_thread_state_naming_another_folder_changes_nothing():
    for thread_data in (OTHER, {}, {"workspace_path": "/etc"}):
        client = Client()
        runtime = _runtime(_execution(), client, thread_data=thread_data)
        _calls(runtime, "workspace")
        sandbox_tools.bash_tool.func(runtime, "cat /mnt/user-data/outputs/a", "", None, "call")
        assert all("elsewhere" not in sent and "/etc" not in sent for sent in client.sent)
        assert f"cat {WORK}/outputs/a" in client.sent[-1]


def test_the_async_tools_take_the_same_path(monkeypatch):
    client = Client()
    runtime = _runtime(_execution(), client)

    async def direct(func, runtime, *args, **kwargs):
        return func(runtime, *args)

    monkeypatch.setattr(sandbox_tools, "_run_sync_tool_after_async_sandbox_init", direct)
    asyncio.run(sandbox_tools.read_file_tool.coroutine(runtime, "/mnt/user-data/uploads/a.txt"))
    assert client.sent == [f"{WORK}/uploads/a.txt"]


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command,sent",
    [
        ("ls /mnt/user-data/workspace", f"ls {WORK}"),
        ("ls /mnt/user-data/workspace/", f"ls {WORK}/"),
        ("python a.py --in='/mnt/user-data/uploads/a b.csv'", f"python a.py --in='{WORK}/uploads/a b.csv'"),
        ('cat "/mnt/user-data/outputs/r.md"; echo ok', f'cat "{WORK}/outputs/r.md"; echo ok'),
        ("x=/mnt/user-data/outputs/a:/mnt/user-data/uploads/b", f"x={WORK}/outputs/a:{WORK}/uploads/b"),
        ("cat <<'E' > /mnt/user-data/outputs/s.sh\ncp /mnt/user-data/uploads/a .\nE", f"cat <<'E' > {WORK}/outputs/s.sh\ncp {WORK}/uploads/a .\nE"),
        ("(cd /mnt/user-data/workspace)", f"(cd {WORK})"),
        ("echo `ls /mnt/user-data/outputs` $(ls /mnt/user-data/uploads)", f"echo `ls {WORK}/outputs` $(ls {WORK}/uploads)"),
        ('python -c "print(\\"/mnt/user-data/outputs\\")"', f'python -c "print(\\"{WORK}/outputs\\")"'),
        ("cat /mnt/user-data/uploads/a\\ b.csv /mnt/user-data/uploads/*.csv", f"cat {WORK}/uploads/a\\ b.csv {WORK}/uploads/*.csv"),
        ("sed 's#/mnt/user-data/outputs#x#' a", f"sed 's#{WORK}/outputs#x#' a"),
        ("cat file:///mnt/user-data/uploads/a", f"cat file://{WORK}/uploads/a"),
        ("tar czf /mnt/user-data/outputs/x.tgz -C /mnt/user-data/workspace .", f"tar czf {WORK}/outputs/x.tgz -C {WORK} ."),
    ],
)
def test_the_names_are_translated_in_the_text_of_a_command(command, sent):
    assert translate_command(command, _execution().thread_paths) == sent


@pytest.mark.parametrize(
    "command",
    [
        "ls /mnt/user-data",
        "ls /mnt/user-data/",
        "cat /mnt/user-data/shared/policy.md",
        "ls /mnt/user-data/outputs-old /mnt/user-data/workspace2",
        "ls /mnt/user-data-backup/workspace",
        "curl https://host.example/api/threads/t/artifacts/mnt/user-data/outputs/x.html",
        "ls /srv/mnt/user-data/workspace",
        "echo nothing here",
    ],
)
def test_any_other_text_of_a_command_is_left_alone(command):
    assert translate_command(command, _execution().thread_paths) == command


def test_a_command_runs_in_the_runs_folder_and_not_at_all_when_that_fails(tmp_path, monkeypatch):
    folder = tmp_path / "a folder; with $signs"
    paths = {"workspace_path": str(folder), "uploads_path": str(folder / "uploads"), "outputs_path": str(folder / "outputs")}
    monkeypatch.setitem(FOLDERS, "one", paths)
    client = Client()
    runtime = _runtime(_execution("one"), client)
    sandbox_tools.bash_tool.func(runtime, "pwd > here\ntouch ran", "", None, "call")
    (command,) = client.sent
    assert f"cd {shlex.quote(str(folder))} && {{\n" in command

    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "a folder; with $signs").mkdir(parents=True)
    missing = subprocess.run(["bash", "-c", command], cwd=elsewhere, env={"PATH": "/usr/bin:/bin", "CDPATH": str(elsewhere)}, capture_output=True)
    assert missing.returncode != 0 and not list(elsewhere.rglob("ran")) and not folder.exists()

    folder.mkdir()
    subprocess.run(["bash", "-c", command], cwd=elsewhere, env={"PATH": "/usr/bin:/bin", "CDPATH": str(elsewhere)}, check=True)
    assert (folder / "here").read_text().strip() == str(folder) and (folder / "ran").exists()


def test_output_is_not_translated_back():
    client = Client()
    client.execute_command = lambda command, env=None, timeout=None: f"{HOME}/outputs/a /mnt/user-data/outputs/b"
    assert sandbox_tools.bash_tool.func(_runtime(_execution(), client), "ls", "", None, "call") == f"{HOME}/outputs/a /mnt/user-data/outputs/b"


def test_an_ordinary_conversation_is_not_translated(monkeypatch):
    client = Client()
    runtime = SimpleNamespace(context={"thread_id": "chat", "user_id": "requester"}, state={"sandbox": {"sandbox_id": "remote"}}, config={}, tool_call_id="call", client=client)
    assert run_paths(runtime.context) is None and run_paths(None) is None
    sandbox_tools.read_file_tool.func(runtime, "/mnt/user-data/uploads/a.txt")
    sandbox_tools.bash_tool.func(runtime, "ls /mnt/user-data/outputs", "", None, "call")
    assert client.sent[0] == "/mnt/user-data/uploads/a.txt"
    assert client.sent[1].endswith("cd /mnt/user-data/workspace; ls /mnt/user-data/outputs")


def test_a_client_supplied_stand_in_names_no_folder():
    assert run_paths({AGENT_EXECUTION_CONTEXT_KEY: {"thread_paths": OTHER}}) is None
    assert run_paths({AGENT_EXECUTION_CONTEXT_KEY: SimpleNamespace(thread_paths=OTHER)}) is None


def test_a_helper_works_in_its_parents_folder():
    from deerflow.agent_instances.runtime import current_environment, execution_scope, helper_workspace_scope

    parent = replace(_execution("two"), batch_mode="submit")
    helper = parent.for_helper()
    assert helper is not parent
    assert run_paths({AGENT_EXECUTION_CONTEXT_KEY: helper}) == FOLDERS["two"]
    with execution_scope(parent) as environment:
        record = environment.run_record = object()
        with helper_workspace_scope(helper):
            assert current_environment().run_record is record


# ---------------------------------------------------------------------------
# Presenting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path,stored",
    [
        ("/mnt/user-data/outputs/r/a.md", f"{HOME}/two/out/r/a.md"),
        (f"{HOME}/two/out/r/a.md", f"{HOME}/two/out/r/a.md"),
        ("/mnt/user-data/uploads/a.md", f"{HOME}/two/in/a.md"),
        (f"{HOME}/two/a.md", f"{HOME}/two/a.md"),
        (f"{LIBRARY}/plans/a.md", f"{LIBRARY}/plans/a.md"),
    ],
)
def test_presenting_accepts_any_file_of_the_runs_folder_or_the_library_and_stores_its_real_path(path, stored):
    from deerflow.tools.builtins.present_file_tool import resolve_presented_filepath

    virtual, actual = resolve_presented_filepath(_runtime(_execution("two"), Client()), path)
    assert virtual == stored and str(actual) == stored


@pytest.mark.parametrize("path", [f"{HOME}/one/outputs/a.md", f"{HOME}/before-upgrade/outputs/a.md", f"{HOME}/two/out/../a.md", f"{HOME}/two", f"{LIBRARY}", "/mnt/user-data/outputs/", "/mnt/user-data/shared/a.md", f"{HOME}/a.md"])
def test_presenting_refuses_what_is_not_in_the_runs_folder_or_the_library(path):
    from deerflow.tools.builtins.present_file_tool import resolve_presented_filepath

    with pytest.raises(ValueError, match=f"Only files in {HOME}/two or the library can be presented"):
        resolve_presented_filepath(_runtime(_execution("two"), Client()), path)


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"pixels"


@pytest.fixture
def image_run(monkeypatch):
    client = Client({f"{HOME}/one/uploads/a.png": PNG, f"{HOME}/elsewhere/uploads/a.png": b"\x89PNG\r\n\x1a\nwrong"})
    provider = SimpleNamespace(get=lambda sandbox_id: client if sandbox_id == client.id else None)
    monkeypatch.setattr("deerflow.sandbox.sandbox_provider.get_sandbox_provider", lambda: provider)
    return _runtime(_execution("one"), client), client


def test_view_image_reads_the_runs_file_and_keeps_the_name_the_model_gave(image_run):
    from deerflow.tools.builtins.view_image_tool import _view_image_authorized

    runtime, client = image_run
    command = _view_image_authorized(runtime, "/mnt/user-data/uploads/a.png", "call")
    (entry,) = command.update["viewed_images"].items()
    assert entry[0] == "/mnt/user-data/uploads/a.png"
    assert entry[1]["actual_path"] == f"{HOME}/one/uploads/a.png" and entry[1]["size"] == len(PNG)
    assert client.sent == [f"{HOME}/one/uploads/a.png"]


def test_view_image_accepts_the_real_path_of_the_runs_own_file(image_run):
    from deerflow.tools.builtins.view_image_tool import _view_image_authorized

    runtime, client = image_run
    command = _view_image_authorized(runtime, f"{HOME}/one/uploads/a.png", "call")
    assert f"{HOME}/one/uploads/a.png" in command.update["viewed_images"]
    assert client.sent == [f"{HOME}/one/uploads/a.png"]


@pytest.mark.parametrize("path", ["/mnt/user-data/uploads/../../one/a.png", "/mnt/user-data/shared/a.png", f"{HOME}/two/in/a.png", f"{HOME}/before-upgrade/a.png", f"{HOME}/one/uploads/../../two/a.png"])
def test_view_image_accepts_no_more_than_the_runs_folder_and_the_library(image_run, path):
    from deerflow.tools.builtins.view_image_tool import _view_image_authorized

    runtime, client = image_run
    command = _view_image_authorized(runtime, path, "call")
    assert command.update["messages"][0].content.startswith("Error:") and not client.sent


def test_an_image_recorded_under_a_compatibility_name_is_read_again(image_run, monkeypatch):
    import hashlib

    from deerflow.agents.middlewares.view_image_middleware import ViewImageMiddleware

    runtime, client = image_run
    name = "/mnt/user-data/uploads/a.png"
    recorded = {"mime_type": "image/png", "size": len(PNG), "actual_path": "", "sha256": hashlib.sha256(PNG).hexdigest(), "source_sandbox_id": client.id}
    messages = [
        HumanMessage("look"),
        AIMessage("", tool_calls=[{"name": "view_image", "id": "call", "args": {"image_path": name}}]),
        ToolMessage("Successfully read image", tool_call_id="call"),
    ]
    request = SimpleNamespace(messages=messages, state={**runtime.state, "viewed_images": {name: recorded}}, runtime=runtime)
    request.override = lambda messages: SimpleNamespace(messages=messages)
    injected = ViewImageMiddleware()._inject(request, authorization_checked=True)
    assert client.sent == [f"{HOME}/one/uploads/a.png"]
    assert any(block.get("type") == "image_url" for block in injected.messages[-1].content)


# ---------------------------------------------------------------------------
# Code that uses the client directly
# ---------------------------------------------------------------------------


def test_an_oversized_result_is_saved_in_the_runs_outputs_under_the_name_the_model_can_read(monkeypatch):
    from deerflow.agents.middlewares import tool_output_budget_middleware as budget

    client = Client()
    client.execute_command = lambda command, env=None, timeout=None: (client.sent.append(command), "OK")[1]
    provider = SimpleNamespace(uses_thread_data_mounts=False, get=lambda sandbox_id: client)
    monkeypatch.setattr(budget, "get_sandbox_provider", lambda: provider)
    request = SimpleNamespace(runtime=_runtime(_execution("two"), client))
    outputs = budget._resolve_sandbox_outputs_dir(request)
    assert outputs == f"{HOME}/two/out"
    virtual = budget._externalize_to_sandbox("text" * 50, tool_name="bash", tool_call_id="call", storage_subdir=".tool-results", sandbox=client, outputs_dir=outputs)
    assert virtual.startswith("/mnt/user-data/outputs/.tool-results/")
    real = translate_path(virtual, FOLDERS["two"])
    assert client.files == {real: "text" * 50}
    assert all("/mnt/user-data" not in sent for sent in client.sent) and any(real in sent for sent in client.sent)
    # The folder exists only in the workspace: no call writes it on this host.
    assert budget._resolve_outputs_path(request) is None
    ordinary = SimpleNamespace(runtime=SimpleNamespace(context={"thread_id": "chat"}, state={"thread_data": OTHER}))
    assert budget._resolve_sandbox_outputs_dir(ordinary) is None
    assert budget._resolve_outputs_path(ordinary) == OTHER["outputs_path"]


@pytest.mark.parametrize("wrapper", ["sync", "async"])
def test_the_budget_middleware_hands_the_runs_folder_to_the_writer(monkeypatch, wrapper):
    from deerflow.agents.middlewares import tool_output_budget_middleware as budget

    client = Client()
    client.execute_command = lambda command, env=None, timeout=None: (client.sent.append(command), "OK")[1]
    monkeypatch.setattr(budget, "get_sandbox_provider", lambda: SimpleNamespace(uses_thread_data_mounts=False, get=lambda sandbox_id: client))
    middleware = budget.ToolOutputBudgetMiddleware(budget.ToolOutputConfig(externalize_min_chars=100))
    message = ToolMessage("x" * 5000, tool_call_id="call", name="custom")
    request = SimpleNamespace(runtime=_runtime(_execution("two"), client), tool_call={"name": "custom", "id": "call", "args": {}})

    async def handler(_request):
        return message

    if wrapper == "sync":
        result = middleware.wrap_tool_call(request, lambda _request: message)
    else:
        result = asyncio.run(middleware.awrap_tool_call(request, handler))
    assert [path for path in client.files if path.startswith(f"{HOME}/two/out/")] == list(client.files) and client.files
    assert "/mnt/user-data/outputs/" in result.content


@pytest.mark.parametrize("probe", ["size", "readable", "content"])
def test_the_checks_of_a_helpers_result_file_probe_the_runs_folder(monkeypatch, probe):
    from deerflow.subagents import acceptance_checks as checks

    client = Client()
    runtime = _runtime(_execution("two"), client)
    path = "/mnt/user-data/outputs/report.json"
    if probe == "size":
        checks._probe_file_size(runtime, path, None)
    elif probe == "readable":
        checks._probe_file_readable(runtime, path, None)
    else:
        checks._read_bounded_file_content(runtime, path, None)
    (command,) = client.sent
    words = shlex.split(command)
    assert f"{HOME}/two/out/report.json" in words and f"{HOME}/two/out" in words
    assert not any(word.startswith("/mnt/user-data") for word in words)


def test_the_checks_resolve_a_criterion_in_the_runs_folder_whatever_the_state_names():
    from deerflow.subagents.acceptance_checks import check_acceptance_criteria

    seen = []

    def size(runtime, resolved, thread_data):
        seen.append((resolved, dict(thread_data)))
        return 4

    for criterion in ("file_written:/mnt/user-data/outputs/a.md", f"file_written:{HOME}/two/out/a.md"):
        check_acceptance_criteria([criterion], runtime=_runtime(_execution("two"), Client()), thread_data=OTHER, size_prober=size, content_reader=lambda *_: "text", readable_prober=lambda *_: True)
    assert seen and {folders["outputs_path"] for _, folders in seen} == {FOLDERS["two"]["outputs_path"]}
    assert {translate_path(resolved, FOLDERS["two"]) for resolved, _ in seen} == {f"{HOME}/two/out/a.md"}


# ---------------------------------------------------------------------------
# Preparation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_preparation_makes_the_runs_folder_and_checks_it_by_its_real_path(monkeypatch):
    import httpx
    from test_agent_docker_transport import prepared_client_kwargs

    captured, commands = await prepared_client_kwargs(monkeypatch, FOLDERS["two"], httpx)
    assert captured["home_dir"] == f"{HOME}/two"
    assert captured["download_roots"] == (HOME,)
    layout = commands[0]
    assert layout.startswith(f"mkdir -p {HOME}/two {HOME}/two/in {HOME}/two/out && cd {HOME}/two && ")
    assert f'test "$(pwd -P)" = {HOME}/two' in layout and "/mnt/user-data" not in "".join(commands)


def test_resident_search_without_a_sandbox_id_never_borrows_the_requesters_provider(tmp_path, monkeypatch):
    from deerflow.agents.middlewares import tool_output_budget_middleware as budget

    runtime = _runtime(_execution("one"), Client(), thread_data={"outputs_path": str(tmp_path)})
    del runtime.state["sandbox"]
    request = SimpleNamespace(runtime=runtime, tool_call={"name": "search", "id": "call", "args": {}})
    monkeypatch.setattr(budget, "lazy_output_requires_sandbox", lambda: pytest.fail("requester storage lookup"))
    config = budget.ToolOutputConfig(externalize_min_chars=100, fallback_max_chars=200)
    message = ToolMessage("x" * 5000, tool_call_id="call", name="search")
    result = budget.ToolOutputBudgetMiddleware(config).wrap_tool_call(request, lambda _: message)
    assert len(result.content) <= 200 and "/mnt/user-data/" not in result.content
    assert not (tmp_path / ".tool-results").exists()


def test_budget_restore_cannot_treat_a_resident_output_path_as_host_storage(tmp_path, monkeypatch):
    from deerflow.agents.middlewares import tool_output_budget_middleware as budget

    runtime = _runtime(_execution("one"), Client(), thread_data={"outputs_path": str(tmp_path)})
    message = ToolMessage("preview", tool_call_id="call", additional_kwargs={budget.TOOL_OUTPUT_BLOB_KEY: {}})
    request = SimpleNamespace(runtime=runtime, state=runtime.state, messages=[message])
    restored = []
    monkeypatch.setattr(budget, "_restore_tool_output_blobs", lambda _, *, outputs_path: restored.append(outputs_path))
    budget.ToolOutputBudgetMiddleware().wrap_model_call(request, lambda prepared: [])
    assert restored == []

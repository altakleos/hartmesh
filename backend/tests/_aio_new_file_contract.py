"""What a real AIO image must confirm before a gated ``write_file`` may create a file.

Shared by the native image tests. The caller supplies a running sandbox and a
writable directory in it.
"""

import shlex
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.messages import ToolMessage
from langgraph.prebuilt.tool_node import ToolCallRequest

from deerflow.agents.middlewares.read_before_write_middleware import WRITE_BLOCK_KEY, ReadBeforeWriteMiddleware
from deerflow.sandbox.read_file_contract import SandboxReadFailure
from deerflow.sandbox.tools import write_file_tool


def assert_gated_write_creates_only_new_files(sandbox, directory: str) -> None:
    path = f"{directory}/new-{uuid.uuid4().hex} file.txt"
    runtime = SimpleNamespace(state={"sandbox": {"sandbox_id": sandbox.id}}, context={"thread_id": "new-file"})

    def write(content: str) -> ToolMessage:
        args = {"path": path, "content": content}
        request = ToolCallRequest(tool_call={"name": "write_file", "args": args, "id": "call-1"}, tool=None, state={"messages": []}, runtime=runtime)
        return ReadBeforeWriteMiddleware().wrap_tool_call(request, lambda _request: ToolMessage(content=write_file_tool.func(runtime=runtime, **args), tool_call_id="call-1", name="write_file"))

    with (
        patch("deerflow.sandbox.tools.ensure_sandbox_initialized", lambda _runtime: sandbox),
        patch("deerflow.sandbox.tools.ensure_thread_directories_exist", lambda _runtime: None),
        patch("deerflow.sandbox.tools.is_local_sandbox", lambda _runtime: False),
    ):
        absent = sandbox.read_file(path)
        assert isinstance(absent, SandboxReadFailure) and absent.missing, f"The image did not confirm an absent file: {absent.error!r}"
        assert write("first\n").content == "OK"
        assert sandbox.read_file(path) == "first\n"
        blocked = write("second\n")
        assert blocked.status == "error" and WRITE_BLOCK_KEY in blocked.additional_kwargs
        assert sandbox.read_file(path) == "first\n"

    # The second check, whatever wording this image's download route uses.
    link = f"{path}.link"
    sandbox.execute_command(f"ln -s nowhere {shlex.quote(link)}")
    assert sandbox._confirms_absence(f"{path}.other")
    assert sandbox._confirms_absence(f"{directory}/no-such-folder/new.txt")
    assert not sandbox._confirms_absence(path)
    assert not sandbox._confirms_absence(link)
    assert not sandbox._confirms_absence(directory)

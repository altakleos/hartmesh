"""Prepare the bundled API at build time. Keep all routes and the original lifespan."""

import threading


def slim(env):
    disabled = ("BROWSER", "CODE_SERVER", "JUPYTER", "MCP_BROWSER", "NODEJS_REPL", "VNC")
    return env.get("JUPYTER_POOL_SIZE") == "0" and all(env.get("DISABLE_" + name) == "true" for name in disabled)


class TerminalOnDemand:
    """The two web-terminal handlers share one manager on the server's event loop."""

    def __init__(self):
        self._lock = threading.Lock()
        self._manager = None

    def __getattr__(self, name):
        with self._lock:
            if self._manager is None:
                from app.services.shell_ws import TerminalWsManager

                self._manager = TerminalWsManager()
            manager = self._manager
        return getattr(manager, name)


def defer_kernel(source):
    """Keep the real zero-sized session pool. Load only kernel operations on demand."""
    lines = ["from __future__ import annotations\n"]
    for line in source.splitlines(keepends=True):
        if line.startswith("from jupyter_client"):
            continue
        indent = line[: len(line) - len(line.lstrip())]
        if "start_new_kernel(" in line:
            lines.append(indent + "from jupyter_client.manager import start_new_kernel\n")
        if "kernelspec.find_kernel_specs(" in line:
            lines.append(indent + "from jupyter_client import kernelspec\n")
        lines.append(line)
    return "".join(lines)


def install(app):
    import hashlib
    import py_compile

    def checked(path, expected):
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Unexpected source for {path.name}")
        return data.decode("utf-8")

    server = app / "server.py"
    source = checked(server, "acee710cda323a230b487559ac8a89fb93e43f40f7592ae2c93ab94e0832cc9f")
    kernel = checked(app / "services/jupyter.py", "7212c4c1c7bdef0fdd3ade4ef3b8d40943f3cbc23047df4742b233924a33d5c0")
    checked(app / "services/shell_ws.py", "2739d865202f5e7bd9da55535bbbfe5ff499929e8d0ca81bbb1a57475f29a1e4")
    source = source.replace(
        "    from app.services.jupyter import JupyterService",
        """    from app.hm_slim import slim
    if slim(os.environ):
        from app.services.hm_jupyter import JupyterService
        from app.hm_slim import TerminalOnDemand as TerminalWsManager
    else:
        from app.services.jupyter import JupyterService
        from app.services.shell_ws import TerminalWsManager""",
    )
    source = source.replace("\n    from app.services.shell_ws import TerminalWsManager\n", "\n")
    for path, text in ((app / "services/hm_jupyter.py", defer_kernel(kernel)), (server, source)):
        path.write_text(text, encoding="utf-8")
        py_compile.compile(str(path), doraise=True)


if __name__ == "__main__":
    from pathlib import Path

    install(Path(__file__).parent)

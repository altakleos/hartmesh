"""Offline contracts for optional dependencies in the bundled API process."""

import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
IMAGE = ROOT / "docker/sandbox"


@pytest.fixture
def launch():
    return runpy.run_path(str(IMAGE / "slim.py"))


def test_only_complete_slim_profile_selects_deferred_imports(launch):
    profile = yaml.safe_load((ROOT / "deploy/compose/config.yaml").read_text())["sandbox"]["environment"]
    selected = launch["slim"]
    assert selected(profile)
    for name in ("DISABLE_BROWSER", "DISABLE_JUPYTER", "JUPYTER_POOL_SIZE", "DISABLE_CODE_SERVER", "DISABLE_VNC", "DISABLE_MCP_BROWSER", "DISABLE_NODEJS_REPL"):
        assert not selected({k: v for k, v in profile.items() if k != name})
        assert not selected({**profile, name: "1"})
    assert not selected({})


def test_terminal_manager_initialized_once_on_demand(launch, monkeypatch):
    made = []

    def create():
        made.append(1)
        return SimpleNamespace(terminals=[], name="terminal")

    monkeypatch.setitem(sys.modules, "app.services.shell_ws", SimpleNamespace(TerminalWsManager=create))
    manager = launch["TerminalOnDemand"]()
    assert not made
    assert manager.name == "terminal"
    manager.terminals.append("one")
    assert manager.terminals == ["one"] and len(made) == 1


def test_kernel_client_imported_only_when_a_kernel_is_requested(launch, monkeypatch):
    source = """from jupyter_client import BlockingKernelClient, kernelspec
from jupyter_client.manager import KernelManager, start_new_kernel
def session(kc: BlockingKernelClient, km: KernelManager):
    return start_new_kernel(kernel_name='demo')
def available():
    return kernelspec.find_kernel_specs()
"""
    monkeypatch.setitem(sys.modules, "jupyter_client", None)
    monkeypatch.setitem(sys.modules, "jupyter_client.manager", None)
    module = {}
    exec(launch["defer_kernel"](source), module)
    monkeypatch.setitem(sys.modules, "jupyter_client", SimpleNamespace(kernelspec=SimpleNamespace(find_kernel_specs=lambda: ["demo"])))
    monkeypatch.setitem(sys.modules, "jupyter_client.manager", SimpleNamespace(start_new_kernel=lambda **kwargs: kwargs))
    assert module["available"]() == ["demo"]
    assert module["session"](None, None) == {"kernel_name": "demo"}


def test_integrated_build_rejects_drift_before_writing(launch, tmp_path):
    server = tmp_path / "server.py"
    server.write_text("changed")
    with pytest.raises(ValueError, match="server.py"):
        launch["install"](tmp_path)
    assert list(tmp_path.iterdir()) == [server]
    assert server.read_text() == "changed"
    recipe = (IMAGE / "Dockerfile").read_text()
    assert "/opt/python3.12/bin/python" in recipe and "slim.py" in recipe

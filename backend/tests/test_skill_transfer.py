"""Exercise the container program on a private synthetic Home with no daemon."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from deerflow.agent_instances import runtime, skill_transfer
from deerflow.agent_instances.public_skills import PublicSkillCapture
from deerflow.config.app_config import AppConfig
from deerflow.sandbox.sandbox import Sandbox

CID = "c" * 64
REV = "a" * 64
PATH = "public/example/SKILL.md"
DATA = b"Use this.\x00\xff"


def capture(files=((PATH, DATA),), revision=REV):
    return PublicSkillCapture(revision, frozenset(), files)


@pytest.fixture
def home(tmp_path, monkeypatch):
    root = tmp_path / "home"
    root.mkdir()
    calls = []

    def launch(command, **kwargs):
        assert command[:7] == ["docker", "exec", "-i", CID, "python3", "-I", "-S"]
        assert command[7] == "-c" and len(command) == 9
        source = command[8].replace("/mnt/spaces/home", str(root))
        assert str(root) in source
        calls.append(command)
        return subprocess.Popen([sys.executable, "-I", "-S", "-c", source], **kwargs)

    monkeypatch.setattr(skill_transfer, "_launch", launch)
    return root / ".agent-skill-packages", calls


def install(package):
    for batch in skill_transfer.batches(package):
        skill_transfer.install(CID, batch)


def test_one_launch_and_verified_reuse(home):
    root, calls = home
    package = capture(tuple((f"public/A folder/{i} 'file", DATA) for i in range(22)))
    install(package)
    assert len(calls) == 1
    files = [root / REV / path for path, _ in package.files]
    assert all(file.read_bytes() == DATA for file in files)
    inode = files[0].stat().st_ino
    files[1].unlink()
    files[2].write_bytes(b"bad")
    install(package)
    assert len(calls) == 2 and files[0].stat().st_ino == inode
    assert all(file.read_bytes() == DATA for file in files)


@pytest.mark.parametrize("kind", ["root", "revision", "parent", "leaf", "hard"])
def test_links_are_never_targets(home, kind):
    root, _ = home
    outside = root.parent / "other"
    outside.mkdir()
    victim = outside / "file"
    victim.write_bytes(b"other person")
    file = root / REV / PATH
    target = {"root": root, "revision": root / REV, "parent": file.parent}.get(kind, file)
    target.parent.mkdir(parents=True, exist_ok=True)
    if kind == "hard":
        target.hardlink_to(victim)
    else:
        target.symlink_to(victim if kind == "leaf" else outside)
    with pytest.raises(skill_transfer.TransferError):
        install(capture())
    assert list(outside.iterdir()) == [victim] and victim.read_bytes() == b"other person"


def test_parallel_same_and_different_revisions(home):
    root, _ = home
    other = capture(((PATH, b"second"),), "b" * 64)
    with ThreadPoolExecutor(max_workers=4) as jobs:
        list(jobs.map(install, [capture(), other] * 4))
    assert (root / REV / PATH).read_bytes() == DATA
    assert (root / other.revision / PATH).read_bytes() == b"second"


def test_recovery_preserves_peer_files_and_rejects_linked_staging(home):
    root, _ = home
    root.mkdir()
    peer = root / ".copy-other"
    peer.write_bytes(b"peer")
    pending = root / ".copy-pending"
    pending.hardlink_to(peer)
    with pytest.raises(skill_transfer.CopyRejected):
        install(capture())
    assert pending.samefile(peer)
    pending.unlink()
    pending.write_bytes(b"interrupted")
    install(capture())
    assert not pending.exists()
    assert peer.read_bytes() == b"peer"


def test_replaced_staging_file_is_neither_published_nor_unlinked(home, monkeypatch):
    root, _ = home
    peer = root / ".peer"
    root.mkdir()
    peer.write_bytes(b"peer")
    change = f"os.replace({str(peer)!r}, {str(root / '.copy-pending')!r})"
    monkeypatch.setattr(skill_transfer, "_COPY", skill_transfer._COPY.replace("stream.flush()", "stream.flush(); " + change))
    with pytest.raises(skill_transfer.CopyRejected):
        install(capture())
    assert not (root / REV / PATH).exists()
    assert (root / ".copy-pending").read_bytes() == b"peer"


def test_final_substitution_preserves_old_file(home, monkeypatch):
    root, _ = home
    file = root / REV / PATH
    file.parent.mkdir(parents=True)
    file.write_bytes(b"earlier")
    peer = root / ".peer"
    peer.symlink_to("elsewhere")
    call = "os.replace(tmp, name, src_dir_fd=stage, dst_dir_fd=fd)"
    assert call in skill_transfer._COPY
    change = f"os.replace({str(peer)!r}, {str(root / '.copy-pending')!r})"
    monkeypatch.setattr(skill_transfer, "_COPY", skill_transfer._COPY.replace(call, change + "; " + call))
    with pytest.raises(skill_transfer.CopyRejected):
        install(capture())
    assert not file.is_symlink()
    assert file.read_bytes() == b"earlier"


def test_missing_home_is_never_created_by_the_transfer(home):
    root, _ = home
    root.parent.rmdir()
    with pytest.raises(skill_transfer.TransferError):
        install(capture())
    assert not root.parent.exists()


def test_substituted_bytes_during_readback_are_refused(home, monkeypatch):
    root, _ = home
    install(capture())
    source = skill_transfer._COPY.replace("sys.stdout.buffer.write(actual)", "sys.stdout.buffer.write(b'x'*len(actual))")
    monkeypatch.setattr(skill_transfer, "_COPY", source)
    with pytest.raises(skill_transfer.TransferError):
        install(capture())
    assert (root / REV / PATH).read_bytes() == DATA


def test_directory_swapped_during_readback_is_not_ready(home, monkeypatch):
    outside = home[0].parent / "other"
    outside.mkdir()
    change = f"os.rename(parent, parent+'.old'); os.symlink({str(outside)!r}, parent)"
    source = skill_transfer._COPY.replace("require(len(actual) == len(content))", change)
    monkeypatch.setattr(skill_transfer, "_COPY", source)
    with pytest.raises(skill_transfer.TransferError):
        install(capture())
    assert not list(outside.iterdir())


@pytest.mark.parametrize("replacements", [1, 2, 8])
def test_peer_publishing_the_same_file_during_readback(home, monkeypatch, replacements):
    original = "info = os.fstat(file)"
    peer = f"""
        if globals().get("raced", 0) < {replacements}:
            globals()["raced"] = globals().get("raced", 0) + 1
            with open(parent + "/.peer", "wb") as other:
                other.write(content)
            os.replace(parent + "/.peer", parent + "/" + name)
        info = os.fstat(file)"""
    monkeypatch.setattr(skill_transfer, "_COPY", skill_transfer._COPY.replace(original, peer))
    install(capture())
    assert (home[0] / REV / PATH).read_bytes() == DATA


def test_full_capture_is_split_and_verified(home):
    root, calls = home
    content = b"x" * (8 << 20)
    package = capture(tuple((f"public/test/{i}", content) for i in range(8)))
    install(package)
    assert 1 < len(calls) <= 8
    assert all((root / REV / path).read_bytes() == content for path, _ in package.files)


@pytest.mark.parametrize("path", ["../elsewhere", "/absolute", "public/../outside", "public//name"])
def test_bad_paths_never_reach_the_container(home, path):
    with pytest.raises(skill_transfer.TransferError):
        install(capture(((path, DATA),)))
    assert not home[1]


@pytest.mark.parametrize("output", ["b''", "b'forged'", "data[:-1]", "data+b'extra'"])
def test_readback_must_be_exact(home, monkeypatch, output):
    def launch(command, **kwargs):
        return subprocess.Popen([sys.executable, "-c", f"import sys; data=sys.stdin.buffer.read(); sys.stdout.buffer.write({output})"], **kwargs)

    monkeypatch.setattr(skill_transfer, "_launch", launch)
    with pytest.raises(skill_transfer.TransferError):
        install(capture())


@pytest.mark.parametrize("failure", ["disk", "interrupted", "substitution"])
def test_failed_publication_never_accepts_partial_or_redirected_files(home, monkeypatch, failure):
    root, _ = home
    file = root / REV / PATH
    file.parent.mkdir(parents=True)
    file.write_bytes(b"earlier")
    outside = root.parent / "elsewhere"
    outside.mkdir()
    replacement = {
        "disk": "raise OSError(28, 'No space left')",
        "interrupted": "os._exit(9)",
        "substitution": f"os.rename(parent, parent+'.old'); os.symlink({str(outside)!r}, parent)",
    }[failure]
    with monkeypatch.context() as patch:
        source = skill_transfer._COPY.replace("stream.flush()", "stream.flush(); " + replacement)
        patch.setattr(skill_transfer, "_COPY", source)
        with pytest.raises(skill_transfer.TransferError) as failure_info:
            install(capture())
        assert isinstance(failure_info.value, skill_transfer.CopyRejected) == (failure != "interrupted")
    assert not list(outside.iterdir())
    if failure == "substitution":
        file.parent.unlink()
        file.parent.with_suffix(".old").rename(file.parent)
    assert file.read_bytes() == b"earlier"
    install(capture())
    assert file.read_bytes() == DATA
    assert not list(root.rglob(".copy-*"))


@pytest.mark.asyncio
async def test_preparation_keeps_the_layout_shell_and_checks_the_order_between_batches(home, monkeypatch):
    root, calls = home
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    transport.container_id = CID
    monkeypatch.setattr("deerflow.agent_instances.docker_transport.DockerControlTransport", lambda cid: transport)
    sandbox = Mock(spec=Sandbox, execute_command=Mock(return_value="HARTMESH_HOME_READY"), close=Mock())
    monkeypatch.setattr("deerflow.community.aio_sandbox.aio_sandbox.AioSandbox", lambda *args, **kwargs: sandbox)
    paths = {name + "_path": "/mnt/spaces/home/conversations/example/" + name for name in ("workspace", "uploads", "outputs")}
    execution = SimpleNamespace(authority=SimpleNamespace(validate=AsyncMock()), thread_paths=paths)
    attached = SimpleNamespace(id="attachment", container_id=CID)
    baseline = SimpleNamespace(_config={}, sandbox_ready_timeout=lambda: 5)
    config = AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"})
    args = (execution, baseline, attached, capture(), config)
    provider = await runtime._prepare_client(*args)
    assert len(calls) == 1 and provider.skill_revision == REV
    assert (root / REV / PATH).read_bytes() == DATA
    sandbox.execute_command.assert_called_once()
    assert "HARTMESH_HOME_READY" in sandbox.execute_command.call_args.args[0]
    execution.authority.validate.assert_awaited_once_with(execution)
    monkeypatch.setattr(skill_transfer, "_BATCH", 120)
    order = AsyncMock(side_effect=[None, None, PermissionError()])
    with pytest.raises(PermissionError):
        await runtime._prepare_client(execution, baseline, attached, capture(((PATH, DATA), ("public/example/B", DATA))), config, check_order=order)
    assert len(calls) == 2 and not (root / REV / "public/example/B").exists()
    sandbox.close.assert_called_once()

"""The built-in search tells its four outcomes apart, against the image the bundle pins.

The instance's sources are replaced by local stand-ins inside its own container
(``support/searxng_pinned``). In one instance, in order: every source answers
with nothing; every image source refuses before any is set aside, then again at
once, set aside; for web, one source answers with results while the others
refuse, one answers with nothing while the others refuse (now set aside), all
refuse, and all again at once, set aside; then, once the image sources are back,
the same two mixed cases for images. The test settings set a refused source aside
for ``SET_ASIDE`` seconds instead of the default day, and each step is placed where
the earlier ones leave the sources it needs. Every call goes through the guard
tool assembly puts around the search.

No instance here may need an outside address to start: a plugin that fetches
while the worker starts takes the worker down when that address refuses.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import yaml

from deerflow.community.search_guard import IMAGE_SEARCH_UNAVAILABLE_MESSAGE, SEARCH_UNAVAILABLE_MESSAGE, guard_search_tool
from deerflow.community.searxng import tools as searxng_tools
from deerflow.config.tool_config import ToolConfig
from deerflow.reflection import resolve_variable

ROOT = Path(__file__).resolve().parents[2]
SUPPORT = Path(__file__).resolve().parent / "support" / "searxng_pinned"
DOCKER = shutil.which("docker")
SOURCE_PORT = 18931
WEB = ("wa", "wb", "wc")
IMAGES = ("ia", "ib", "ic")
USES = {"web_search": "deerflow.community.searxng.tools:web_search_tool", "image_search": "deerflow.community.searxng.tools:image_search_tool"}

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(DOCKER is None, reason="no docker client installed")]


#: Seconds the instance sets a refusing source aside for.
SET_ASIDE = 12


def _pinned_image() -> str:
    compose = yaml.safe_load((ROOT / "deploy" / "compose" / "compose.yaml").read_text(encoding="utf-8"))
    return compose["services"]["searxng"]["image"]


def _plugins() -> dict:
    """The product's plugin table, less its own plugins, which need the bundle mounted.

    Without a table the image's own plugins load, and one of them downloads a
    rule list at every start. ``test_search_starts_without_a_plugin_that_fetches``
    holds what the product's table lists.
    """

    settings = yaml.safe_load((ROOT / "deploy" / "compose" / "searxng" / "settings.yml").read_text(encoding="utf-8"))
    return {name: value for name, value in settings["plugins"].items() if name.startswith("searx.")}


def _settings() -> dict:
    def engine(name: str, category: str) -> dict:
        return {"name": f"standin {name}", "engine": "standin_engine", "shortcut": name, "categories": [category], "search_url": f"http://127.0.0.1:{SOURCE_PORT}/{name}", "enable_http": True, "disabled": False}

    return {
        "use_default_settings": {"engines": {"keep_only": []}},
        "general": {"instance_name": "standin", "enable_metrics": False},
        "server": {"limiter": False, "image_proxy": False, "secret_key": uuid.uuid4().hex},
        # A refused source is set aside for SET_ASIDE seconds rather than a day, so
        # the image category can be refused, set aside and then asked again.
        "search": {"formats": ["html", "json"], "suspended_times": {"SearxEngineAccessDenied": SET_ASIDE}},
        "outgoing": {"request_timeout": 3.0},
        "plugins": _plugins(),
        "engines": [engine(name, "general") for name in WEB] + [engine(name, "images") for name in IMAGES],
    }


def _docker(*args: str, check: bool = True) -> str:
    done = subprocess.run([DOCKER, *args], capture_output=True, text=True, timeout=180, check=False)
    if check and done.returncode != 0:
        raise AssertionError(f"docker {args[0]} failed: {done.stderr.strip()[-400:]}")
    return done.stdout.strip()


def _how_it_stands(name: str) -> str:
    """Whether the container still runs, and the end of each of its two outputs."""

    def ask(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([DOCKER, *args], capture_output=True, text=True, errors="replace", timeout=60, check=False)

    state = ask("inspect", "-f", "{{.State.Status}}, exit code {{.State.ExitCode}}, restarts {{.RestartCount}}", name)
    if state.returncode != 0:
        return f"the container is gone: {state.stderr.strip()[-400:]}"
    logs = ask("logs", "--tail", "60", name)
    return f"the container is {state.stdout.strip()}\n--- its stderr ---\n{logs.stderr[-3000:]}\n--- its stdout ---\n{logs.stdout[-1500:]}"


def _standin_mounts(work: Path) -> list[str]:
    """Write the test settings and sources into ``work``; the arguments that mount them."""

    (work / "settings.yml").write_text(yaml.safe_dump(_settings()), encoding="utf-8")
    shutil.copy(SUPPORT / "sources.py", work / "sources.py")
    (work / "modes.json").write_text("{}", encoding="utf-8")
    for path in work.iterdir():
        path.chmod(0o644)
    work.chmod(0o755)
    return [
        "-v", f"{work / 'settings.yml'}:/etc/searxng/settings.yml:ro",
        "-v", f"{SUPPORT / 'standin_engine.py'}:/usr/local/searxng/searx/engines/standin_engine.py:ro",
        "-v", f"{work}:/standin:ro",
    ]  # fmt: skip


@pytest.fixture(scope="module")
def instance(tmp_path_factory):
    work = tmp_path_factory.mktemp("searxng-pinned")
    mounts = _standin_mounts(work)
    name = f"standin-searxng-{uuid.uuid4().hex[:8]}"
    try:
        # No --rm: a container that stopped during its start has to keep its output.
        _docker("run", "-d", "--name", name, "-p", "127.0.0.1::8080", *mounts, _pinned_image())
        try:
            port = _docker("port", name, "8080/tcp").splitlines()[0].rsplit(":", 1)[1]
            base = f"http://127.0.0.1:{port}"
            _docker("exec", "-d", name, "python3", "/standin/sources.py", str(SOURCE_PORT))
            deadline = time.monotonic() + 90
            while True:
                try:
                    if httpx.get(f"{base}/healthz", timeout=2).status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                if time.monotonic() > deadline:
                    raise AssertionError("no answer on /healthz")
                time.sleep(0.5)
        except (AssertionError, IndexError) as error:
            raise AssertionError(f"the pinned SearXNG did not start ({error}); {_how_it_stands(name)}") from error
        yield SimpleNamespace(base=base, modes=work / "modes.json")
    finally:
        _docker("rm", "-f", "-v", name, check=False)


async def _ask(monkeypatch, instance, tool: str, modes: dict[str, str]):
    instance.modes.write_text(json.dumps(modes), encoding="utf-8")
    entry = ToolConfig(name=tool, group="web", use=USES[tool], base_url=instance.base)
    monkeypatch.setattr(searxng_tools, "get_app_config", lambda: SimpleNamespace(get_tool_config=lambda name: entry if name == tool else None))
    guarded = guard_search_tool(resolve_variable(USES[tool], object), USES[tool], entry.model_extra)
    return await guarded.ainvoke({"query": "standin question"})


def _all(names: tuple[str, ...], mode: str, **override: str) -> dict[str, str]:
    return {**{name: mode for name in names}, **override}


async def test_the_four_outcomes_against_the_pinned_image(monkeypatch, caplog, instance):
    caplog.set_level(logging.ERROR, logger="deerflow.community.search_guard")

    def line() -> str:
        (record,) = caplog.records
        caplog.clear()
        return record.getMessage()

    # Every source answers, with nothing: nothing found.
    assert json.loads(await _ask(monkeypatch, instance, "web_search", _all(WEB, "empty"))) == []
    images = json.loads(await _ask(monkeypatch, instance, "image_search", _all(IMAGES, "empty")))
    assert images["results"] == [] and images["note"] != searxng_tools.SOME_SOURCES_SILENT_NOTE
    assert not caplog.records

    # Every image source refuses, none set aside yet: a failure, each source with its reason.
    images_set_aside = time.monotonic()
    assert await _ask(monkeypatch, instance, "image_search", _all(IMAGES, "refuse")) == IMAGE_SEARCH_UNAVAILABLE_MESSAGE
    refused = line()
    assert refused.startswith("image_search (SearXNG) failed: no_answer; sources: ")
    assert all(f"standin {name}: access denied" in refused for name in IMAGES) and "Suspended" not in refused

    # Asked again at once, the instance names every image source as set aside: still a failure.
    assert await _ask(monkeypatch, instance, "image_search", _all(IMAGES, "refuse")) == IMAGE_SEARCH_UNAVAILABLE_MESSAGE
    assert line().count("Suspended") == len(IMAGES)

    # One web source answers with results while the others refuse: its results.
    web = json.loads(await _ask(monkeypatch, instance, "web_search", _all(WEB, "refuse", wa="results")))
    assert [row["url"] for row in web] == ["https://example.org/wa"]

    # One answers with nothing while the others refuse (now set aside): an empty result that says so.
    reply = json.loads(await _ask(monkeypatch, instance, "web_search", _all(WEB, "refuse", wa="empty")))
    assert reply == {"results": [], "note": searxng_tools.SOME_SOURCES_SILENT_NOTE}
    assert not caplog.records

    # All refuse, two of them already set aside: the same failure line.
    assert await _ask(monkeypatch, instance, "web_search", _all(WEB, "refuse")) == SEARCH_UNAVAILABLE_MESSAGE
    refused = line()
    assert refused.startswith("web_search (SearXNG) failed: no_answer; sources: ") and all(f"standin {name}: " in refused for name in WEB)

    # Asked again at once, the instance names every source as set aside, and it is still a failure.
    assert await _ask(monkeypatch, instance, "web_search", _all(WEB, "refuse")) == SEARCH_UNAVAILABLE_MESSAGE
    assert line().count("Suspended") == len(WEB)

    # Once the image sources are back: one answers with results while the others refuse...
    await asyncio.sleep(max(0.0, images_set_aside + SET_ASIDE + 1 - time.monotonic()))
    images = json.loads(await _ask(monkeypatch, instance, "image_search", _all(IMAGES, "refuse", ia="results")))
    assert "https://example.org/ia.png" in json.dumps(images["results"])
    assert not caplog.records

    # ...then answers with nothing while the others are set aside: an empty result that says so.
    images = json.loads(await _ask(monkeypatch, instance, "image_search", _all(IMAGES, "refuse", ia="empty")))
    assert images["results"] == [] and images["note"] == searxng_tools.SOME_SOURCES_SILENT_NOTE
    assert not caplog.records


def _bundle_copy(tmp_path) -> Path:
    bundle = tmp_path / "bundle"
    shutil.copytree(ROOT / "deploy" / "compose" / "searxng", bundle, ignore=shutil.ignore_patterns("__pycache__"))
    tmp_path.chmod(0o755)
    bundle.chmod(0o755)
    for path in bundle.iterdir():
        path.chmod(0o644)
    return bundle


@contextmanager
def _bundled(bundle: Path, *extra: str):
    """The bundle's script and settings, on a container with no network at all."""

    name = f"standin-searxng-{uuid.uuid4().hex[:8]}"
    _docker(
        "run", "-d", "--name", name, "--network", "none", "--user", "1000:1000", "--read-only",
        "--tmpfs", "/etc/searxng:mode=1777", "--tmpfs", "/tmp:mode=1777", "--tmpfs", "/var/cache/searxng:mode=1777",
        "-v", f"{bundle}:/opt/hartmesh/searxng:ro", *extra,
        "--entrypoint", "sh", _pinned_image(), "/opt/hartmesh/searxng/run.sh",
    )  # fmt: skip
    try:
        deadline = time.monotonic() + 90
        while _docker("exec", name, "wget", "-qO-", "http://127.0.0.1:8080/healthz", check=False) != "OK":
            assert time.monotonic() < deadline, f"the bundled SearXNG did not start; {_how_it_stands(name)}"
            time.sleep(0.5)
        yield name
    finally:
        _docker("rm", "-f", name, check=False)


def test_the_bundled_plugin_cleans_addresses_before_results_are_merged(tmp_path):
    """Two engines report one page under different tracking parameters: one result."""

    bundle = _bundle_copy(tmp_path)
    settings = yaml.safe_load((bundle / "settings.yml").read_text(encoding="utf-8"))
    standins = _settings()
    settings["use_default_settings"] = standins["use_default_settings"]
    settings["engines"] = [engine for engine in standins["engines"] if engine["name"] in ("standin wa", "standin wb")]
    (bundle / "settings.yml").write_text(yaml.safe_dump(settings), encoding="utf-8")
    sources = tmp_path / "sources"
    sources.mkdir()
    shutil.copy(SUPPORT / "sources.py", sources / "sources.py")
    modes = {"wa": "https://example.org/page?id=7&srsltid=one", "wb": "https://example.org/page?utm_source=b&id=7"}
    (sources / "modes.json").write_text(json.dumps(modes), encoding="utf-8")
    sources.chmod(0o755)
    for path in sources.iterdir():
        path.chmod(0o644)
    engine = f"{SUPPORT / 'standin_engine.py'}:/usr/local/searxng/searx/engines/standin_engine.py:ro"
    with _bundled(bundle, "-v", engine, "-v", f"{sources}:/standin:ro") as name:
        _docker("exec", "-d", name, "python3", "/standin/sources.py", str(SOURCE_PORT))
        time.sleep(1)
        reply = json.loads(_docker("exec", name, "wget", "-qO-", "http://127.0.0.1:8080/search?q=standin&format=json"))
        (row,) = reply["results"]
        assert row["url"] == "https://example.org/page?id=7"
        assert sorted(row["engines"]) == ["standin wa", "standin wb"]


def test_the_stand_in_instance_starts_with_no_network(tmp_path):
    """The settings the four outcomes run on, on a container with no network at all."""

    work = tmp_path / "standin"
    work.mkdir()
    tmp_path.chmod(0o755)
    name = f"standin-searxng-{uuid.uuid4().hex[:8]}"
    try:
        _docker("run", "-d", "--name", name, "--network", "none", *_standin_mounts(work), _pinned_image())
        deadline = time.monotonic() + 90
        while _docker("exec", name, "wget", "-qO-", "http://127.0.0.1:8080/healthz", check=False) != "OK":
            assert time.monotonic() < deadline, f"the pinned SearXNG did not start; {_how_it_stands(name)}"
            time.sleep(0.5)
        done = subprocess.run([DOCKER, "logs", name], capture_output=True, text=True, timeout=60, check=True)
        assert "https://" not in done.stdout + done.stderr, "the start tried an outside address"
    finally:
        _docker("rm", "-f", "-v", name, check=False)


def test_the_bundled_instance_starts_with_no_network(tmp_path):
    """The profile's own settings and script, on a container with no network at all.

    The plugin table is held against the image's own here, so a moved pin that
    adds or drops a plugin is read again rather than carried over unseen.
    """

    bundle = _bundle_copy(tmp_path)
    with _bundled(bundle) as name:
        done = subprocess.run([DOCKER, "logs", name], capture_output=True, text=True, timeout=60, check=True)
        assert "https://" not in done.stdout + done.stderr, "the start tried an outside address"
        theirs = yaml.safe_load(_docker("exec", name, "cat", "/usr/local/searxng/searx/settings.yml"))["plugins"]
        del theirs["searx.plugins.tracker_url_remover.SXNGPlugin"]
        ours = yaml.safe_load((bundle / "settings.yml").read_text(encoding="utf-8"))["plugins"]
        assert ours.pop("hartmesh_tracking.SXNGPlugin") == {"active": True}
        assert ours == theirs

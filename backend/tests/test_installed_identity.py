import json
import os
import shutil
from pathlib import Path

import pytest
from PIL import Image

from deerflow.config.app_config import AppConfig
from deerflow.config.identity_pack import read_identity
from deerflow.config.product_identity import identity_for, mounted_identity
from deerflow.config.ui_config import product_name

EXAMPLE = Path(__file__).resolve().parents[2] / "deploy/compose/examples/product"


@pytest.fixture(autouse=True)
def fresh_payload():
    mounted_identity.cache_clear()
    yield
    mounted_identity.cache_clear()


@pytest.fixture
def pack(tmp_path):
    return shutil.copytree(EXAMPLE, tmp_path / "product")


def write(pack, product, **rest):
    (pack / "identity/identity.json").write_text(json.dumps(dict(format=1, product=product, **rest)), encoding="utf8")


def config(pack):
    return AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"}, product_pack={"path": str(pack)}, ui={"product_name": "x" * 41, "about_markdown": "x" * 16385})


def test_identity_is_frozen_before_old_validation(pack, monkeypatch):
    from deerflow.config.product_identity_export import offline_product_identity

    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", "/missing")
    monkeypatch.setenv("HARTMESH_PRODUCT_NAME", "Earlier")
    c = config(pack)
    current = identity_for(c)
    assert product_name(c) == current["name"] == "Example Assist"
    assert current["provider"]["name"] == "Example Hosting"
    assert all(current["product"][k].startswith("data:image/png;base64,") for k in ("logo", "logo_on_dark", "browser_icon"))
    assert offline_product_identity(c)["identity"] == dict(
        schema_version=1, mode="report", name=current["name"], product=dict(name=current["name"], logo=current["product"]["logo"], browser_icon=current["product"]["browser_icon"]), provider=None
    )
    write(pack, {"name": "New"})
    assert identity_for(config(pack)) == current


@pytest.mark.parametrize("bad", ["\ud800", "\u0085", "\u2028", "\u2029", "x" * 41, "", "\u202a"])
def test_bad_name_falls_back(pack, monkeypatch, bad):
    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", "/missing")
    monkeypatch.setenv("HARTMESH_PRODUCT_NAME", "Earlier")
    write(pack, {"name": "Sample" + bad if bad else bad})
    assert product_name(config(pack)) == "Earlier"
    assert not read_identity(pack).name


@pytest.mark.parametrize("kind", ["checksum", "link", "hardlink", "pipe", "folder", "animated", "oversize", "truncated"])
def test_broken_picture_preserves_name(pack, kind):
    path = pack / "identity/logo.png"
    if kind == "checksum":
        data = bytearray(path.read_bytes())
        data[29] ^= 1
        path.write_bytes(data)
    elif kind == "animated":
        Image.new("RGB", (32, 32)).save(path, save_all=True, append_images=[Image.new("RGB", (32, 32), "red")])
    elif kind == "oversize":
        Image.new("RGB", (1025, 1)).save(path)
    elif kind == "truncated":
        path.write_bytes(b"bad")
    elif kind != "folder":
        path.unlink()
        if kind == "pipe":
            os.mkfifo(path)
        elif kind == "link":
            path.symlink_to("icon.png")
        else:
            os.link(path.with_name("icon.png"), path)
    write(pack, dict(name="Sample", logo="../logo.png" if kind == "folder" else "logo.png"))
    c = config(pack)
    assert product_name(c) == "Sample"
    assert not identity_for(c)["product"]["logo"]
    assert "product.logo:" in str(read_identity(pack).problems)


def test_report(pack, capsys):
    from app.connections.pack_report import main

    for args, rc in [([], 1), (["--name-today", "Example Assist"], 0), (["--name-today", "Old"], 1), (["--name-today", "Old", "--new-name"], 0)]:
        assert main([str(pack), *args]) == rc
        assert capsys.readouterr().out.startswith("identity: format 1, sha256 ")
    (pack / "identity/identity.json").write_text('{"format":1,"format":1,"product":{"name":"Secret"}}')
    assert main([str(pack), "--name-today", "Old", "--new-name"]) == 1
    assert "Secret" not in capsys.readouterr().out
    shutil.rmtree(pack / "identity")
    assert main([str(pack)]) == 0


def test_partial_pictures_and_provider(pack, monkeypatch):
    from fastapi import Response

    from app.gateway.routers.product import get_product_identity
    from app.telegram_bots.support import support_name

    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", "/missing")
    monkeypatch.setenv("HARTMESH_PRODUCT_NAME", "Earlier")
    (pack / "identity/about.md").write_bytes(b"\xff")
    tenant = pack.parent / "tenant"
    tenant.mkdir()
    (tenant / "provider.json").write_text('{"display_name":"Customer support"}')
    write(pack, dict(name="$Example", browser_icon="icon.png"), provider={"name": "A" * 80, "support_url": "http://example.com"})
    c = AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"}, product_pack={"path": str(pack)}, tenant_bundle={"path": str(tenant)}, ui={"about_markdown": "Old"})
    assert c.ui.about_markdown is None
    assert support_name(c) == "A" * 80
    data = get_product_identity(Response(), c)
    assert data["name"] == "$Example" and data["provider"] is None
    assert data["product"]["browser_icon"] and not data["product"]["logo"]
    assert identity_for(c)["provider"]["support_url"] is None
    lines, attention = read_identity(pack).report("Earlier", tenant, environ=os.environ)
    assert attention and "provider.json: will not be used" in lines
    assert "HARTMESH_PRODUCT_PAYLOAD: will not be used" in lines
    assert "HARTMESH_PRODUCT_NAME: will not be used" in lines


def test_invalid_provider_never_uses_tenant(pack):
    from app.telegram_bots.support import support_name

    write(pack, dict(name="Sample", logo="logo.png"), provider={"name": "X" * 81})
    (pack / "provider.json").write_text('{"display_name":"Older"}')
    c = config(pack)
    c.tenant_bundle.path = str(pack)
    assert support_name(c) is None
    assert identity_for(c)["product"]["logo"] and not identity_for(c)["product"]["browser_icon"]
    assert "provider.name:" in str(read_identity(pack).problems)


def test_budget_and_hidden_files(pack):
    from random import Random

    root = pack / "identity"
    for name in (".DS_Store", "._logo.png"):
        (root / name).touch()
    assert not read_identity(pack).problems
    for i, name in enumerate(["logo.png", "logo-on-dark.png", "icon.png"]):
        Image.frombytes("RGB", (250, 250), Random(i).randbytes(250 * 250 * 3)).save(root / name)
    result = read_identity(pack)
    assert set(result.pictures) == {"logo", "browser_icon"}
    assert len(result.problems) == 1 and "logo_on_dark" in result.problems[0]


def test_inaccessible_identity(pack, monkeypatch):
    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", "/missing")
    monkeypatch.setenv("HARTMESH_PRODUCT_NAME", "Earlier")
    root = pack / "identity"
    root.chmod(0)
    try:
        assert product_name(config(pack)) == "Earlier"
        assert read_identity(pack).report("Earlier")[1]
    finally:
        root.chmod(0o755)


def test_pack_can_omit_provider_and_about(pack):
    from app.telegram_bots.support import support_name

    write(pack, dict(name="New"))
    (pack / "identity/about.md").unlink()
    (pack / "provider.json").write_text('{"display_name":"Earlier provider"}')
    c = AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"}, product_pack={"path": str(pack)}, tenant_bundle={"path": str(pack)}, ui={"about_markdown": "Earlier text"})
    assert support_name(c) == "Earlier provider" and c.ui.about_markdown == "Earlier text"
    assert not any(read_identity(pack).pictures.values())


def test_file_as_pack_root_does_not_relax_old_rules(pack, monkeypatch):
    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", "/missing")
    with pytest.raises(ValueError, match="payload"):
        AppConfig(sandbox={"use": "deerflow.sandbox.local:LocalSandboxProvider"}, product_pack={"path": str(pack / "pack.json")})


def test_malformed_old_provider(pack):
    from deerflow.config.tenant_bundle import load_tenant_bundle

    (pack / "provider.json").write_text(json.dumps({"display_name": "a\ud800", "support_url": "https://example.com/\ud800"}))
    data = load_tenant_bundle(pack)
    assert data.provider_name is None and data.support_url is None


def test_gateway_reload_holds_pack_path(pack, tmp_path, monkeypatch):
    from deerflow.config.app_config import get_app_config, reload_app_config, reset_app_config

    path = tmp_path / "config.yaml"

    def change(folder):
        path.write_text(f"sandbox:\n  use: deerflow.sandbox.local:LocalSandboxProvider\nproduct_pack:\n  path: {folder}\nui:\n  product_name: $ABSENT_NAME\n")

    change(pack)
    monkeypatch.setenv("HARTMESH_PRODUCT_PAYLOAD", "/missing")
    reset_app_config()
    try:
        assert product_name(reload_app_config(str(path))) == "Example Assist"
        change(tmp_path / "elsewhere")
        assert product_name(get_app_config()) == "Example Assist"
    finally:
        reset_app_config()

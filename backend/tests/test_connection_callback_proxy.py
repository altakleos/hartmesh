"""Exercise callback logging with a live Gateway and nginx on loopback."""

import os
import re
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

import httpx
import pytest
import yaml
from support.nginx_conf import REPO_ROOT

pytestmark = pytest.mark.skipif(shutil.which("nginx") is None, reason="requires nginx")
CALLBACK = "/api/connections/callback"


def wait_for_listener(process, port, log):
    deadline = time.monotonic() + 45
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.05)
    pytest.fail(f"Listener did not start: {log.read_text(encoding='utf-8')[-2000:]}")


@contextmanager
def listener(command, port, log, **kwargs):
    with log.open("ab") as output:
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, **kwargs)
        try:
            wait_for_listener(process, port, log)
            yield
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


@pytest.fixture(scope="module")
def gateway(tmp_path_factory):
    log = tmp_path_factory.mktemp("callback-gateway") / "uvicorn.log"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        command = [sys.executable, "-m", "uvicorn", "app.gateway.app:app", "--fd", str(sock.fileno()), "--lifespan", "off"]
        with listener(command, port, log, pass_fds=(sock.fileno(),), cwd=REPO_ROOT / "backend"):
            yield port, log


def loopback_config(profile, root, port, upstream):
    """Change only listener, upstream addresses and writable paths in the distributed configuration."""
    out = root / "nginx.conf"
    for directory in ("logs", "run", "temp", "nginx/temp"):
        (root / directory).mkdir(parents=True)
    if profile == "multi":
        subprocess.run(
            [sys.executable, REPO_ROOT / "scripts/dev_multi_instance.py", "nginx-conf", "--state-dir", root, "--out", out, "--listen-port", str(port), "--gateway-port", str(upstream), "--frontend-port", str(upstream)],
            check=True,
        )
        return out
    if profile == "helm":
        helm = shutil.which("helm")
        if not helm:
            pytest.skip("requires helm to render the chart")
        rendered = subprocess.check_output([helm, "template", "test", REPO_ROOT / "deploy/helm/deer-flow", "--show-only", "templates/configmap-nginx.yaml"], text=True)
        config = yaml.safe_load(rendered)["data"]["nginx.conf"]
    elif profile == "compose":
        directory = REPO_ROOT / "deploy/compose/nginx"
        env = dict(os.environ, HARTMESH_RENDER_ONLY="1", HARTMESH_PUBLIC_HOST="workspace.example", HARTMESH_TRUSTED_PROXIES="127.0.0.1", HARTMESH_NGINX_SOURCE=str(directory / "nginx.conf"), HARTMESH_NGINX_TARGET=str(out))
        subprocess.run(["sh", directory / "render.sh"], env=env, check=True)
        config = out.read_text(encoding="utf-8")
    else:
        name = "nginx.local.conf" if profile == "local" else "nginx.conf"
        config = (REPO_ROOT / "docker/nginx" / name).read_text(encoding="utf-8")

    config = re.sub(r"^\s*listen \[(?:::|::1)\]:2026[^;]*;", "", config, flags=re.M)
    config = re.sub(r"(?m)^(\s*)listen (?:127\.0\.0\.1:)?2026(?: default_server)?;", rf"\g<1>listen 127.0.0.1:{port};", config)
    for host in ("127.0.0.1:8001", "127.0.0.1:3000", "gateway:8001", "frontend:3000", "provisioner:8002"):
        config = config.replace(host, f"127.0.0.1:{upstream}")
    if profile != "local":
        temp = "\n".join(f"{name}_temp_path temp/{name};" for name in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
        config = config.replace("http {", "http {\n" + temp, 1).replace("pid /tmp/nginx.pid;", "pid run/nginx.pid;")
    out.write_text(config, encoding="utf-8")
    return out


@pytest.mark.parametrize("profile", ["local", "docker", "compose", "helm", "multi"])
@pytest.mark.parametrize("available", [True, False], ids=["gateway", "upstream-unavailable"])
def test_callback_diagnostics_keep_the_path_and_status_without_query_values(tmp_path, gateway, profile, available):
    gateway_port, gateway_log = gateway
    # Hold a free port without listening to model an unavailable Gateway.
    with socket.socket() as unavailable, socket.socket() as reservation:
        unavailable.bind(("127.0.0.1", 0))
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
        config = loopback_config(profile, tmp_path, port, gateway_port if available else unavailable.getsockname()[1])
        reservation.close()
        target = f"http://127.0.0.1:{port}"
        log = tmp_path / "proxy.log"
        command = ["nginx", "-p", str(tmp_path), "-c", str(config), "-e", "stderr", "-g", "daemon off; master_process off;"]
        status = "303" if available else "502"
        values = {"code": f"fixture-code-{profile}-{available}", "state": f"fixture-state-{profile}-{available}", "error_description": f"fixture-detail-{profile}-{available}"}
        control = f"ordinary-{profile}-{available}"
        with listener(command, port, log), httpx.Client(base_url=target, headers={"Host": "workspace.example", "X-Forwarded-Proto": "https"}, trust_env=False) as client:
            for suffix in ("", "/"):
                response = client.get(CALLBACK + suffix, params=values)
                assert response.status_code == (307 if available and suffix else int(status))
                if available and suffix:
                    scheme = "http" if profile in {"local", "multi"} else "https"
                    assert response.headers["location"].startswith(f"{scheme}://workspace.example{CALLBACK}?")
                    assert values["code"] in response.headers["location"]
            assert client.get("/api/ordinary-probe", params={"page": control}).status_code == (401 if available else 502)

    proxy_logs = "\n".join(path.read_text(encoding="utf-8") for path in (log, *(tmp_path / "logs").glob("*.log")))
    gateway_logs = gateway_log.read_text(encoding="utf-8")
    assert all(value not in proxy_logs + gateway_logs for value in values.values())
    assert f'GET {CALLBACK} HTTP/1.1" {status}' in proxy_logs
    assert f"upstream_status={status}" in proxy_logs
    assert control in proxy_logs
    if available:
        assert f'GET {CALLBACK} HTTP/1.1" {status}' in gateway_logs
        assert control in gateway_logs
    else:
        assert "connect() failed" in proxy_logs and 'request: "GET /api/ordinary-probe?' in proxy_logs

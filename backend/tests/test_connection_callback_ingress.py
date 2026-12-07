"""The browser return is reachable and its authorization code stays out of access logs."""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from support.nginx_conf import extract_location_block


def test_real_gateway_routes_require_authentication_except_for_the_sanitized_return():
    from app.gateway.app import create_app

    client = TestClient(create_app(), follow_redirects=False)
    try:
        assert client.get("/api/connections").status_code == 401
        response = client.post("/api/connections/unknown/sign-in", json={"scope": "personal"})
        assert response.status_code in (401, 403)
        response = client.get("/api/connections/callback", params={"code": "fixture-code", "state": "fixture-state"})
        assert response.status_code == 303
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["location"] == "/login?next=%2Fworkspace%3Fconnection_return%3Dinvalid"
    finally:
        client.close()


def test_gateway_access_log_drops_private_arguments():
    from app.connections.access_log import install_callback_log_filter

    install_callback_log_filter()
    logger = logging.getLogger("uvicorn.access")
    for path in ("/api/connections/callback?code=fixture&state=s", "/api/v1/auth/users?query=fixture", "/api/v1/auth/users/?query=fixture", "/api/other?limit=2"):
        record = logger.makeRecord(logger.name, logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d', ("client", "GET", path, "1.1", 303), None)
        assert logger.filter(record)
        if "fixture" in path:
            assert path.partition("?")[0] + " HTTP/" in record.getMessage()
            assert "fixture" not in record.getMessage()
        else:
            assert path in record.getMessage()


@pytest.mark.parametrize("path", ["docker/nginx/nginx.conf", "docker/nginx/nginx.local.conf", "deploy/compose/nginx/nginx.conf", "deploy/helm/deer-flow/templates/configmap-nginx.yaml", "scripts/dev_multi_instance.py"])
def test_distributed_proxies_keep_callback_queries_out_of_access_and_error_logs(path):
    text = (Path(__file__).resolve().parents[2] / path).read_text(encoding="utf-8")
    assert "map $uri $log_connection_request" in text
    assert "/api/connections/callback 0;" in text
    assert "/api/v1/auth/users 0;" in text
    assert "if=$log_connection_request;" in text
    callback = extract_location_block(text, "~ ^/api/(connections/callback|v1/auth/users)/?$")
    assert " connection_callback;" in callback and "error_log /dev/null;" in callback
    assert "log_format connection_callback '$remote_addr [$time_local] \"$request_method $uri $server_protocol\" $status upstream_status=$upstream_status';" in text

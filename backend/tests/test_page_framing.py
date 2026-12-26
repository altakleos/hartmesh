"""The pages the Gateway itself draws say who may show them in a frame, and say it once."""

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.testclient import TestClient

from app.gateway.page_framing import PageFramingMiddleware

SANDBOX = "sandbox"


@pytest.fixture
def client():
    app = FastAPI()
    app.add_middleware(PageFramingMiddleware)

    @app.get("/page")
    def page():
        return HTMLResponse("<p>hi</p>")

    @app.get("/strict")
    def strict():
        return HTMLResponse("<p>hi</p>", headers={"Content-Security-Policy": SANDBOX})

    @app.get("/data")
    def data():
        return JSONResponse({})

    @app.get("/saved")
    def saved():
        return HTMLResponse("<p>hi</p>", headers={"Content-Disposition": "attachment; filename=a.html"})

    return TestClient(app)


def framing(response):
    return response.headers.get_list("content-security-policy"), response.headers.get_list("x-frame-options")


@pytest.mark.parametrize("path", ["/page", "/docs", "/redoc"])
def test_a_page_allows_only_this_origin(client, path):
    assert framing(client.get(path)) == (["frame-ancestors 'self'"], ["SAMEORIGIN"])


def test_a_stricter_policy_is_left_alone(client):
    assert framing(client.get("/strict")) == ([SANDBOX], [])


@pytest.mark.parametrize("path", ["/data", "/saved"])
def test_what_is_no_page_is_left_alone(client, path):
    assert framing(client.get(path)) == ([], [])


def test_the_gateway_has_it():
    from app.gateway.app import create_app

    assert framing(TestClient(create_app()).get("/docs")) == (["frame-ancestors 'self'"], ["SAMEORIGIN"])

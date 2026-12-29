"""A memory of thousands of facts passes the proxy when it is imported.

Without a size of its own a location has nginx's 1m, which is less than such a file.
"""

from __future__ import annotations

import re

import pytest
from support.nginx_conf import NGINX_CONFIGS, extract_location_block, parse_body_size_bytes, parse_read_timeout_seconds, read_config

from app.gateway.routers.agent_instances import router as synths
from app.gateway.routers.memory import router as people
from deerflow.agent_instances.memory import MAX_IMPORT_BYTES

ALL = (*NGINX_CONFIGS, "deploy/compose/nginx/nginx.conf")
PERSON, SYNTH, NEIGHBOUR = "/api/memory", "~ ^/api/agent-instances/[^/]+/memory(/|$)", r"~ ^/api/projects/[^/]+/documents"


def forwarded(block):
    return {line.strip() for line in block.splitlines() if re.match(r"\s*proxy_(pass|http_version|set_header)\b", line)}


@pytest.mark.parametrize("path", ALL)
@pytest.mark.parametrize("location", [PERSON, SYNTH])
def test_an_import_passes_and_goes_on_as_with_the_neighbours(path, location):
    content = read_config(path)
    block = extract_location_block(content, location)
    assert parse_body_size_bytes(block) == MAX_IMPORT_BYTES == 32 * 1024 * 1024
    assert "proxy_request_buffering off;" in block
    assert forwarded(block) == forwarded(extract_location_block(content, NEIGHBOUR))


@pytest.mark.parametrize("path", ALL)
def test_a_synths_memory_waits_as_long_as_before_and_no_other_route_changes(path):
    content = read_config(path)
    assert parse_read_timeout_seconds(extract_location_block(content, SYNTH)) >= parse_read_timeout_seconds(extract_location_block(content, "/api/"))
    pattern = re.compile(SYNTH[2:])
    of_synths = [route.path.replace("{instance_id}", "s-1") for route in synths.routes if "/memory" in route.path]
    assert of_synths and all(pattern.search(route) for route in of_synths)
    for other in ("/api/agent-instances/s-1", "/api/agent-instances/s-1/home/content", "/api/agent-instances/s-1/memoryx", "/api/agent-instances/memory", "/api/threads/t/memory"):
        assert not pattern.search(other), other
    assert all(route.path.startswith(PERSON) for route in people.routes)

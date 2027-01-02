import re

import pytest
from support.nginx_conf import NGINX_CONFIGS, extract_location_block, read_config


@pytest.mark.parametrize("path", (*NGINX_CONFIGS, "deploy/compose/nginx/nginx.conf"))
def test_public_installation_resources_skip_combined_logs_and_private_headers(path):
    config = read_config(path)
    block = extract_location_block(config, r"~ ^/(manifest\.webmanifest/?$|app-icons(/|$))")
    assert "access_log off;" in block
    assert "error_log /dev/null;" in block
    assert "proxy_pass_request_headers off;" in block
    assert "proxy_pass_request_body off;" in block
    assert 'add_header Cache-Control "no-store" always;' in block
    frontend = extract_location_block(config, "/")
    assert re.findall(r"proxy_pass (\S+);", block) == re.findall(r"proxy_pass (\S+);", frontend)
    assert "access_log off;" not in frontend

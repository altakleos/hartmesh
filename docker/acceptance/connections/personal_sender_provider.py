"""Test-only loopback mail and approval service. Never return bearers in the observations."""

import json
from urllib.parse import parse_qs, urlsplit

from support.service_endpoint_stub import ServiceEndpointStub

PEOPLE = ("alpha", "beta")


class Mail(ServiceEndpointStub):
    def __init__(self):
        super().__init__("sample-mail")
        self.owners = {}
        self.counts = {
            person: {"requests": 0, "calls": 0} for person in (*PEOPLE, "unknown")
        }

    def _handler(self):
        mail = self

        class Handler(super()._handler()):
            def do_GET(self):  # noqa: N802
                target = urlsplit(self.path)
                with mail.authority.lock:
                    if target.path == "/observations":
                        return self._send(200, mail.counts)
                    if target.path != "/authorize":
                        return super().do_GET()
                    account = self.headers.get("X-Synthetic-Account")
                    if account not in PEOPLE:
                        return self._send(403)
                    form = {
                        key: values[0] for key, values in parse_qs(target.query).items()
                    }
                    approved = mail._authorize(form)
                    if approved.status == 302:
                        code = parse_qs(urlsplit(approved.headers["Location"]).query)[
                            "code"
                        ][0]
                        mail.owners[code] = account
                    return self._reply(approved)

        return Handler

    def _token_request(self, path, form):
        with self.authority.lock:
            owner = self.owners.get(form.get("code") or form.get("refresh_token"))
            reply = super()._token_request(path, form)
            if reply.status == 200 and isinstance(reply.body, dict):
                for field in ("access_token", "refresh_token"):
                    if field in reply.body:
                        assert owner in PEOPLE
                        self.owners[reply.body[field]] = owner
            return reply

    def _mcp(self, headers, message):
        bearer = headers.get("Authorization", "").removeprefix("Bearer ")
        with self.authority.lock:
            owner = self.owners.get(bearer, "unknown")
            self.counts[owner]["requests"] += 1
            reply = super()._mcp(headers, message)
            if (
                reply.status == 200
                and message.get("method") == "tools/call"
                and "result" in reply.body
            ):
                assert owner in PEOPLE and message["params"]["name"] == "read_message"
                self.counts[owner]["calls"] += 1
                reply.body["result"]["content"] = [
                    {"type": "text", "text": f"Personal notice for {owner}."}
                ]
            return reply


def control(port, label=None, url=None):
    """The host test calls this inside the Gateway. Authorization values travel on stdin only."""
    import http.client

    client = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        if label:
            target = urlsplit(url)
            assert label in PEOPLE and (target.scheme, target.netloc, target.path) == (
                "https",
                "sample-mail.provider.test",
                "/authorize",
            )
            client.request(
                "GET",
                "/authorize?" + target.query,
                headers={"X-Synthetic-Account": label},
            )
            response = client.getresponse()
            assert response.status == 302
            return response.getheader("Location")
        client.request("GET", "/observations")
        response = client.getresponse()
        assert response.status == 200
        return json.loads(response.read())
    finally:
        client.close()


if __name__ == "__main__":
    import sys
    from pathlib import Path

    args = json.load(sys.stdin)
    print(
        json.dumps(
            control(int(Path("/tmp/personal-sender-provider.port").read_text()), **args)
        )
    )

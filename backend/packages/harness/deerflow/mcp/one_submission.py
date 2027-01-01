"""Private, synchronous test adapters. No configured endpoint or production registration."""

import json
import socket
from copy import deepcopy
from http.client import HTTPConnection
from inspect import iscoroutinefunction
from urllib.parse import urlsplit

from deerflow.mcp import wire
from deerflow.mcp.draft_files import Route
from deerflow.mcp.service_questions import catalogue_account
from deerflow.mcp.tool_descriptions import _canonical, _validate_json


class Unsupported(ValueError):
    """This adapter cannot give a single-exchange guarantee."""


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def _reply(connection):
    with connection.getresponse() as response:
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError
        if response.chunked or response.length is None or not 0 < response.length <= 65536 or len(response.headers.get_all("Content-Length")) != 1:
            raise ValueError
        raw = response.read()
    body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    _validate_json(body)
    if type(body) is not dict or body.keys() != {"jsonrpc", "id", "result"} or body["jsonrpc"] != "2.0" or type(body["id"]) is not int or body["id"] != 1 or type(body["result"]) is not dict:
        raise ValueError
    return body["result"]


class OneSubmission:
    """One direct attempt per admission. Durable exclusivity belongs to the caller."""

    __slots__ = ("_account", "_headers", "_lookup", "_port", "_route", "_schema", "_send", "_status", "_success", "_tool")

    def __init__(self):
        raise Unsupported

    @classmethod
    def controlled(cls, route, send, lookup, *, status="status"):
        """Pure in-process service doubles only. No client, middleware or transport stack."""
        if not all(callable(fn) and not iscoroutinefunction(fn) for fn in (send, lookup)):
            raise Unsupported
        self = object.__new__(cls)
        self._route = route
        self._port = None
        self._send, self._lookup, self._status = send, lookup, status
        return self

    @classmethod
    def loopback(cls, route, port, headers, tool, schema, *, success):
        """Bind one local fixture to the credential scope and an independently checked reply."""
        account = catalogue_account.get()
        if type(route) is not Route or not (urlsplit(route.destination).hostname or "").endswith(".test"):
            raise Unsupported
        if not account or account[0] != route.connection or type(port) is not int or not 0 < port < 65536:
            raise Unsupported
        if len(headers) != 1 or not all(k.lower() == "authorization" for k in headers):
            raise Unsupported
        self = object.__new__(cls)
        self._route, self._port, self._tool, self._account = route, port, tool, account
        self._headers, self._schema, self._success = dict(headers), deepcopy(schema), _canonical(success)
        return self

    def supports(self, route):
        return type(route) is Route and type(self._route) is Route and route == self._route and (self._port is None or self._account == catalogue_account.get())

    def submit(self, route, payload: bytes, *, before_send):
        if not self.supports(route) or not callable(before_send) or iscoroutinefunction(before_send):
            raise Unsupported
        if self._port is None:
            before_send()
            return self._send(route, payload)
        args = json.loads(payload, object_pairs_hook=_unique)
        if type(args) is not dict or _canonical(wire.header_arguments(self._schema, args)).encode() != payload:
            raise Unsupported
        result = self._exchange(route.tool, args, before_send)
        if result is None:
            return "lost"
        return "success" if _canonical(result) == self._success else "unknown"

    def lookup(self, route, name, inputs, *, before_send):
        if not self.supports(route) or name == route.tool or not callable(before_send) or iscoroutinefunction(before_send):
            raise Unsupported
        if self._port is None:
            if name != self._status:
                raise Unsupported
            before_send()
            return self._lookup(route, name, inputs)
        result = self._exchange(name, inputs, before_send)
        if result is None:
            raise ValueError
        return result

    def _exchange(self, name, args, before_send):
        if name != self._tool:
            raise Unsupported
        prefix = "io.modelcontextprotocol/"
        meta = {prefix + "protocolVersion": wire.STATELESS_VERSION, prefix + "clientInfo": {"name": "fixture", "version": "1"}, prefix + "clientCapabilities": {}}
        message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args, "_meta": meta}}
        body = _canonical(message).encode()
        headers = {"Mcp-Method": "tools/call", "Mcp-Name": name, "MCP-Protocol-Version": wire.STATELESS_VERSION, "Content-Type": "application/json", **self._headers}
        if name == self._route.tool:
            headers.update(wire.mcp_param_headers(wire.x_mcp_header_map(self._schema), args))
        # A fresh connection, no redirects, no interceptors and no reopening after failure.
        connection = HTTPConnection("127.0.0.1", self._port, timeout=10)
        connection.auto_open = False
        connection.set_debuglevel(0)
        try:
            connection.connect()
            before_send()
            connection.request("POST", "/mcp", body, headers)
            # Only EOF before even one response byte after a complete write proves loss.
            # Timeout, partial, malformed or unrecognised replies remain uncertain.
            if connection.sock.recv(1, socket.MSG_PEEK) == b"":
                return None
            return _reply(connection)
        finally:
            connection.close()

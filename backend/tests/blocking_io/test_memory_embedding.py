"""The loop serving the request can also answer the call for a vector."""

import asyncio
import json

import pytest

from deerflow.agents.memory.backends.deermem.deermem.config import EmbeddingConfig
from deerflow.agents.memory.backends.deermem.deermem.core.embedding import client


@pytest.mark.asyncio
async def test_asking_for_a_vector_keeps_the_loop_free(monkeypatch):
    seen = []

    async def serve(reader, writer):
        headers = await reader.readuntil(b"\r\n\r\n")
        size = int(headers.lower().split(b"content-length: ")[1].splitlines()[0])
        seen.append(json.loads(await reader.readexactly(size)))
        writer.write(b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{"data":[{"index":0,"embedding":[3,5]}]}')
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    monkeypatch.setenv("SSL_CERT_FILE", "/no/ambient/certificate")
    async with await asyncio.start_server(serve, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        service = client(EmbeddingConfig(url=f"http://127.0.0.1:{port}", model="local", dimensions=2))
        assert await service.questions(["seeds"], within=5).wait() == [[3, 5]]
        assert seen == [{"model": "local", "input": ["seeds"], "encoding_format": "float"}]

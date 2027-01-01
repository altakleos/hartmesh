"""Local, stateless sentence embeddings. No dependency on the Gateway."""

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from time import time_ns

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

_FILES = {"tokenizer.json", "onnx/model_q4.onnx", "onnx/model_q4.onnx_data"}
_MAX_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Settings:
    root: Path
    model: str
    minimum_mib: int
    enabled: bool


def _runtime(root: Path):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    if hasattr(tokenizer, "compile"):
        tokenizer = tokenizer.compile()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.log_severity_level = 4
    session = ort.InferenceSession(str(root / "onnx/model_q4.onnx"), options, providers=["CPUExecutionProvider"])

    def encode(text: str) -> list[float]:
        ids = np.asarray([tokenizer.encode(text).ids[:512]], dtype=np.int64)
        return session.run(["sentence_embedding"], {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0].tolist()

    return encode


def _verify(root: Path) -> str | None:
    try:
        entries = (root / "files.txt").read_text(encoding="utf-8").splitlines()
        rows = [row.split() for row in entries if row.strip() and not row.startswith("#")]
        if len(rows) != len(_FILES) or {name for name, _, _, _ in rows} != _FILES:
            return "invalid manifest"
    except (ValueError, OSError):
        return "missing or unreadable manifest"
    for name, size, digest, _ in rows:
        try:
            path = root / "model" / name
            if str(path.stat().st_size) != size:
                return "wrong checksum for " + name
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    return "wrong checksum for " + name
        except OSError:
            return "missing or unreadable " + name
    return None


def load(settings: Settings, memory_mib: int, factory=_runtime):
    if not settings.enabled:
        reason = "disabled"
    elif memory_mib < settings.minimum_mib:
        reason = "insufficient server memory"
    else:
        reason = _verify(settings.root)
        if not reason:
            try:
                return "ready", factory(settings.root / "model")
            except Exception:
                reason = "runtime unavailable"
    logging.getLogger(__name__).warning("Local embeddings offline (%s)", reason)
    return reason, None


def vectors(encode):
    lock = asyncio.Lock()
    active = 0
    fastest_ns = 0
    prepared = False

    def encode_in_time(text, deadline_ms):
        nonlocal fastest_ns, prepared
        start = time_ns()
        if deadline_ms is not None:
            left = deadline_ms * 1_000_000 - start
            if left <= 0:
                raise TimeoutError
            if left < fastest_ns:
                # A cold start or unusual input must not prevent recovery.
                fastest_ns = 0
                raise TimeoutError
        result = encode(text)
        elapsed = time_ns() - start
        if prepared and elapsed > 0 and (not fastest_ns or elapsed < fastest_ns):
            fastest_ns = elapsed
        prepared = True
        return result

    async def run(texts, deadline_ms=None):
        nonlocal active
        if active >= 9:
            return None
        active += 1
        try:
            result = []
            for text in texts:
                # Yield between items so a question can pass a long batch.
                async with lock:
                    if deadline_ms is not None and time_ns() // 1_000_000 >= deadline_ms:
                        raise TimeoutError
                    task = asyncio.create_task(asyncio.to_thread(encode_in_time, text, deadline_ms))
                    try:
                        result.append(await asyncio.shield(task))
                    except asyncio.CancelledError:
                        await task
                        raise
            return result
        finally:
            active -= 1

    return run


def app_for(settings: Settings, state: str, encode) -> Starlette:
    run = vectors(encode)

    async def health(request: Request):
        return JSONResponse({"state": state})

    async def embeddings(request: Request):
        if encode is None:
            return Response(status_code=503)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > _MAX_BYTES:
                return Response(status_code=413)
            body.extend(chunk)
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            return Response(status_code=400)
        if not isinstance(payload, dict) or payload.get("model", settings.model) != settings.model or payload.get("encoding_format", "float") != "float":
            return Response(status_code=400)
        texts = payload.get("input")
        if isinstance(texts, str):
            texts = [texts]
        if not isinstance(texts, list) or not 1 <= len(texts) <= 64 or not all(isinstance(text, str) and len(text) <= 16384 for text in texts):
            return Response(status_code=400)
        try:
            deadline = request.headers.get("X-Embedding-Deadline-Ms")
            if deadline is not None and (len(deadline) > 16 or not deadline.isdecimal()):
                return Response(status_code=400)
            values = await run(texts, int(deadline) if deadline else None)
            if values is None:
                return Response(status_code=429)
            data = [{"object": "embedding", "index": index, "embedding": value} for index, value in enumerate(values)]
            return JSONResponse({"object": "list", "model": settings.model, "data": data})
        except TimeoutError:
            return Response(status_code=408)
        except Exception:
            # Third-party exception messages can contain the original input.
            return Response(status_code=503)

    return Starlette(routes=[Route("/healthz", health), Route("/v1/embeddings", embeddings, methods=["POST"])])

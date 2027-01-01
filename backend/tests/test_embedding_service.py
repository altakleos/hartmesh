import asyncio
import hashlib
import threading

import pytest
from starlette.testclient import TestClient

from app.embedding_service import Settings, app_for, load, vectors


@pytest.fixture
def settings(tmp_path):
    rows = []
    for path in ("tokenizer.json", "onnx/model_q4.onnx", "onnx/model_q4.onnx_data"):
        target = tmp_path / "model" / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(b"abc")
        rows.append(f"{path} 3 {hashlib.sha256(b'abc').hexdigest()} https://example.invalid/{path}")
    (tmp_path / "files.txt").write_text("\n".join(rows), encoding="utf-8")
    return Settings(tmp_path, "demo", 6500, True)


@pytest.mark.parametrize("failure", ["missing", "checksum", "unavailable", "disabled", "memory", "manifest"])
def test_words_still_work(settings, failure, caplog):
    from dataclasses import replace

    if failure == "missing":
        (settings.root / "model/onnx/model_q4.onnx_data").unlink()
    elif failure == "checksum":
        (settings.root / "model/tokenizer.json").write_bytes(b"bad")
    elif failure == "manifest":
        (settings.root / "files.txt").write_text("", encoding="utf-8")
    elif failure == "disabled":
        settings = replace(settings, enabled=False)

    def refuse(path):
        assert failure == "unavailable"
        raise ValueError("private detail")

    state, encode = load(settings, 6100 if failure == "memory" else 6900, refuse)
    assert failure in state and encode is None
    assert state in caplog.text and "private detail" not in caplog.text
    with TestClient(app_for(settings, state, encode)) as client:
        assert client.get("/healthz").json() == {"state": state}
        assert client.post("/v1/embeddings", json={"input": ["word"]}).status_code == 503


def test_embeddings(settings, caplog):
    state, encode = load(settings, 6500, lambda root: lambda text: [float(len(text))])
    assert state == "ready"
    with TestClient(app_for(settings, state, encode)) as client:

        def post(data):
            return client.post("/v1/embeddings", json=data)

        response = post({"model": "demo", "input": ["hi", "new"], "encoding_format": "float"})
        assert response.json()["data"] == [{"object": "embedding", "index": i, "embedding": [float(i + 2)]} for i in range(2)]
        assert post({"input": "hey"}).json()["data"][0]["embedding"] == [3]
        for data in ([], {}, {"input": []}, {"input": [1]}, {"input": ["x"] * 65}, {"input": "x", "model": "other"}, {"input": "x", "encoding_format": "base64"}):
            assert post(data).status_code == 400
        assert post({"input": "x" * 1048576}).status_code == 413
        assert post({"input": "x" * 16385}).status_code == 400
        assert client.post("/v1/embeddings", content=b"bad").status_code == 400


def test_stale_requests_never_start_encoding(settings):
    sent = []
    with TestClient(app_for(settings, "ready", sent.append)) as client:
        assert client.post("/v1/embeddings", json={"input": "old"}, headers={"X-Embedding-Deadline-Ms": "1"}).status_code == 408
    assert not sent


def test_no_text_on_error(settings, caplog):
    def fail(text):
        raise RuntimeError(text)

    with TestClient(app_for(settings, "ready", fail)) as client:
        response = client.post("/v1/embeddings", json={"input": ["a private question"]})
        assert response.status_code == 503
        assert "a private question" not in response.text + caplog.text


@pytest.mark.asyncio
async def test_questions_can_pass_a_batch():
    started = threading.Event()
    release = threading.Event()
    order = []

    def encode(text):
        order.append(text)
        started.set()
        assert release.wait(5)
        return [1.0]

    run = vectors(encode)
    batch = asyncio.create_task(run(["one", "two"]))
    assert await asyncio.to_thread(started.wait, 5)
    others = [asyncio.create_task(run([str(i)])) for i in range(8)]
    await asyncio.sleep(0)
    try:
        assert await asyncio.wait_for(run(["overflow"]), 1) is None
    finally:
        release.set()
    await asyncio.gather(batch, *others)
    assert order == ["one", *(str(i) for i in range(8)), "two"]


def test_cpu_runtime_cuts_at_token_limit(settings, monkeypatch):
    import sys
    from types import SimpleNamespace

    import numpy as np

    class Session:
        def __init__(self, path, options, providers):
            assert options.intra_op_num_threads == 2 and providers == ["CPUExecutionProvider"]
            assert path.endswith("model_q4.onnx")

        def run(self, names, inputs):
            assert names == ["sentence_embedding"]
            np.testing.assert_array_equal(inputs["input_ids"], np.arange(512).reshape(1, 512))
            np.testing.assert_array_equal(inputs["attention_mask"], np.ones((1, 512)))
            return [np.array([[0.1, 0.9]])]

    tokenizer = SimpleNamespace(encode=lambda text: SimpleNamespace(ids=list(range(len(text)))))
    monkeypatch.setitem(sys.modules, "tokenizers", SimpleNamespace(Tokenizer=SimpleNamespace(from_file=lambda path: SimpleNamespace(compile=lambda: tokenizer))))
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(SessionOptions=SimpleNamespace, InferenceSession=Session))
    state, encode = load(settings, 7000)
    assert state == "ready"
    assert encode("z" * 600) == [0.1, 0.9]


@pytest.mark.parametrize(("source", "expected"), [("MemTotal: 6656000 kB", 6500), ("MemTotal: bad", 0), ("", 0)])
def test_guest_memory(monkeypatch, source, expected):
    from pathlib import Path

    from app.embedding_service.__main__ import memory_mib

    monkeypatch.setattr(Path, "read_text", lambda *a, **kw: source)
    assert memory_mib() == expected

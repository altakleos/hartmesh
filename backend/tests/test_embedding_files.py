import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

PROFILE = Path(__file__).resolve().parents[2] / "deploy/compose"
FILES = PROFILE / "embeddings"


def test_all_files_are_pinned_and_terms_supplied():
    rows = [line.split() for line in (FILES / "files.txt").read_text().splitlines()]
    assert sorted(row[0] for row in rows) == ["onnx/model_q4.onnx", "onnx/model_q4.onnx_data", "tokenizer.json"]
    for name, size, digest, url in rows:
        assert re.fullmatch(r"https://huggingface.co/[^/]+/[^/]+/resolve/[a-f0-9]{40}/" + re.escape(name), url)
        assert re.fullmatch(r"[a-f0-9]{64}", digest) and int(size) > 0
    assert "EmbeddingGemma" in (FILES / "TERMS.txt").read_text()
    assert "Gemma Prohibited Use Policy" in (FILES / "PROHIBITED_USE.txt").read_text()
    assert "gemma.ai/resources/terms" in (FILES / "NOTICE.txt").read_text()


def test_fetch_checks_both_sources_and_keeps_the_existing_file_on_failure(tmp_path):
    script = tmp_path / "scripts/fetch-embedding-files.sh"
    script.parent.mkdir()
    shutil.copy(PROFILE / "scripts" / script.name, script)
    root = tmp_path / "embeddings"
    root.mkdir()
    name = "onnx/model_q4.onnx"
    old = tmp_path / "old"
    (old / "onnx").mkdir(parents=True)
    (old / name).write_bytes(b"abc")
    digest = hashlib.sha256(b"abc").hexdigest()
    (root / "files.txt").write_text(f"{name} 3 {digest} https://example.invalid/model\n")
    stub = tmp_path / "curl"
    stub.write_text('#!/bin/sh\necho called >>"$LOG"\nprintf "%s" "$RESPONSE"\n')
    stub.chmod(0o755)
    log = tmp_path / "calls"

    def run(response):
        return subprocess.run(["bash", str(script), str(old)], cwd=tmp_path, env=dict(os.environ, PATH=f"{tmp_path}:" + os.environ["PATH"], LOG=str(log), RESPONSE=response), timeout=10).returncode

    target = root / "model" / name
    assert run("bad") == 0 and target.read_bytes() == b"abc" and not log.exists()
    (old / name).write_bytes(b"bad")
    assert run("bad") == 0 and not log.exists()
    target.write_bytes(b"previous")
    assert run("bad") != 0 and target.read_bytes() == b"previous"
    assert run("abc") == 0 and target.read_bytes() == b"abc"
    assert log.read_text().splitlines() == ["called", "called"]

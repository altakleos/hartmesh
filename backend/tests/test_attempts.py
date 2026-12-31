"""Reservations and outcomes survive process changes without retaining messages."""

import concurrent.futures
import time
from contextvars import copy_context

import pytest

from deerflow.mcp.attempt_store import Store
from deerflow.mcp.attempts import Attempts, Evidence

A = Evidence("family", "account", "scope", ("one",), ("a",))
B = Evidence("family", "account", "scope", ("two",), ("a",))


def ledger(path):
    return Attempts(Store(path))


def new(book, proof=A, identity="actor"):
    return book.propose(identity, "call", proof, time.time() + 300)


def reserve(book, handle, proof=A, identity="actor", decision=None):
    return book.start(handle, identity, "call", proof, decision, 300)


def race(fn):
    def worker(ctx):
        try:
            return ctx.run(fn)
        except ValueError:
            return None

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        return list(pool.map(worker, [copy_context() for _ in range(4)]))


@pytest.fixture
def book(tmp_path):
    return Attempts(Store.create(tmp_path))


@pytest.mark.parametrize("outcome,risk", [("success", "repeat"), ("unsent", "clear"), ("unknown", "possible")])
def test_overlap(book, tmp_path, outcome, risk):
    one = new(book)
    two = new(book, identity="other")
    assert book.assess(two, "other", "call", A).risk == "clear"
    assert reserve(book, one)
    assert book.assess(two, "other", "call", A).risk == "wait"
    with pytest.raises(ValueError):
        reserve(book, two, identity="other")
    assert reserve(book, new(book, B), B)
    book.finish(one, outcome)
    restarted = ledger(tmp_path)
    view = restarted.assess(two, "other", "call", A)
    assert view.risk == risk
    if risk != "clear":
        with pytest.raises(ValueError):
            reserve(book, two, identity="other")
    assert sum(bool(value) for value in race(lambda: reserve(ledger(tmp_path), two, identity="other", decision=view))) == 1


def test_approval_does_not_cover_new_success(book):
    a = new(book)
    reserve(book, a)
    book.finish(a, "unknown")
    b = new(book)
    review = book.assess(b, "actor", "call", A)
    c = new(book)
    reserve(book, c, decision=book.assess(c, "actor", "call", A))
    book.finish(c, "success")
    with pytest.raises(ValueError):
        reserve(book, b, decision=review)
    book.cancel(b, "actor")
    with pytest.raises(ValueError):
        reserve(book, b, decision=review)


def test_retry_settlement(book, tmp_path):
    a = new(book)
    reserve(book, a)
    book.finish(a, "lost")
    claim = book.claim(a, "actor", "call")
    assert book.status(a, "actor", "call")
    book.settle(a, "failure")
    with pytest.raises(ValueError):
        book.retry(a, "actor", "call", claim)
    b = new(book)
    reserve(book, b)
    book.finish(b, "lost")
    winners = [r for r in race(lambda: ledger(tmp_path).claim(b, "actor", "call")) if r]
    (claim,) = winners
    assert book.status(b, "actor", "call")
    book.retry(b, "actor", "call", claim)
    book.depart(b, "actor", "call", True, lambda: None)
    book.settle(b, "failure")
    assert book.assess(new(book), "actor", "call", A).risk == "wait"
    book.finish(b, "lost", retry=True)
    with pytest.raises(ValueError):
        book.claim(b, "actor", "call")
    assert book.assess(new(book), "actor", "call", A).risk == "possible"


def test_restart_in_new_process(book, tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    one = new(book)
    two = new(book)
    reserve(book, one)
    book.finish(one, "lost")
    script = """from pathlib import Path
import sys
from deerflow.mcp.attempts import Attempts, Evidence
from deerflow.mcp.attempt_store import Store
book=Attempts(Store(Path(sys.argv[1])))
print(book.assess(sys.argv[2],'actor','call',Evidence('family','account','scope',('one',),('a',))).risk)
"""
    result = subprocess.run([sys.executable, "-c", script, str(tmp_path), two], cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True, text=True)
    assert result.stdout.strip() == "possible"
    book.forget("actor")
    assert book.assess(new(book, B, identity="other"), "other", "call", B).risk == "possible"


def test_multiple_unknowns_and_new_success(book):
    first = new(book)
    reserve(book, first)
    book.finish(first, "lost")
    other = new(book, B)
    reserve(book, other, B)
    book.finish(other, "unknown")
    check = new(book)
    assert book.assess(check, "actor", "call", A).risk == "possible"
    claim = book.claim(first, "actor", "call")
    reserve(book, check, decision=book.assess(check, "actor", "call", A))
    with pytest.raises(ValueError):
        book.retry(first, "actor", "call", claim)
    book.finish(check, "success")
    assert book.assess(new(book), "actor", "call", A).risk == "possible"


def test_late_loss_cannot_erase_newer_success(book, monkeypatch):
    one = new(book)
    reserve(book, one)
    two = new(book)
    t = time.time() + 61
    monkeypatch.setattr(time, "time", lambda: t)
    warning = book.assess(two, "actor", "call", A)
    reserve(book, two, decision=warning)
    book.finish(two, "success")
    book.finish(one, "lost")
    claim = book.claim(one, "actor", "call")
    with pytest.raises(ValueError):
        book.retry(one, "actor", "call", claim)

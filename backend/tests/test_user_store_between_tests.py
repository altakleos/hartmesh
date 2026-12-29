"""The user store that ``app.gateway.deps`` keeps for the process does not reach the next test. The two cases run in this order."""

from app.gateway import deps


def test_a_test_leaves_a_user_store_behind():
    deps._cached_repo = deps._cached_local_provider = object()


def test_the_next_one_does_not_meet_it():
    assert deps._cached_repo is None and deps._cached_local_provider is None

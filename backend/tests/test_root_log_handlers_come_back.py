"""What a test or a module's fixture hangs on the root logger is gone for the next test. The order of these tests counts."""

import logging

import pytest

from deerflow.logging_config import install_url_log_redaction

LEFT = logging.NullHandler()


@pytest.fixture(scope="module")
def _a_server_sets_its_logging_up():
    install_url_log_redaction()


def _nothing_is_left():
    assert LEFT not in logging.root.handlers
    assert not [found for handler in logging.root.handlers for found in handler.filters]


def test_one_test_sets_the_logging_up():
    install_url_log_redaction()
    logging.root.addHandler(LEFT)
    assert all(handler.filters for handler in logging.root.handlers if handler is not LEFT)


def test_the_next_one_sees_nothing_of_it():
    _nothing_is_left()


def test_a_fixture_of_the_module_sets_it_up(_a_server_sets_its_logging_up):
    assert logging.root.handlers


def test_the_one_after_the_fixture_sees_nothing_of_it():
    _nothing_is_left()

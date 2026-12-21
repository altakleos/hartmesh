"""A fresh resume keeps the original's independent proof and refuses without it.

These cases run the journey of test_telegram_continuation_resume_views in other
modes. They live apart so the two files can run in different test processes.
"""

import pytest
from _config_singleton_guard import restore_config_singletons  # noqa: F401 -- autouse fixture
from _run_output_capture_test_support import capture_environment as capture_environment
from _run_output_capture_test_support import output_store as output_store
from test_telegram_continuation_resume_views import test_saved_request_opens_fresh_resume_without_replaying_primary as saved_resume
from test_telegram_supervisor import _supervisor_logging as _supervisor_logging


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["changed", "marker", "retention", "retention-corrupt"])
async def test_continuation_preview_preserves_independent_receipt_proof(capture_environment, monkeypatch, tmp_path, mode):
    await saved_resume(capture_environment, monkeypatch, tmp_path, "decision", "expired", mode=mode)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["primary-ack", "missing-origin", "missing-marker", "missing-witness"])
async def test_fresh_resume_rejects_missing_original_proof(capture_environment, monkeypatch, tmp_path, mode):
    await saved_resume(capture_environment, monkeypatch, tmp_path, "decision", "expired", mode=mode)

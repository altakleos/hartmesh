"""LangSmith tracer that keeps address paths and queries out of run errors."""

from __future__ import annotations

from langchain_core.tracers.langchain import LangChainTracer
from langchain_core.tracers.schemas import Run

from deerflow.logging_config import redact_urls


class RedactingLangChainTracer(LangChainTracer):
    """Clean a failed run's error text, as logs are cleaned, before it is sent.

    The text is the exception's ``repr`` and traceback. LangSmith's client
    ``anonymizer`` covers inputs and outputs only, so it is cleaned in the
    tracer's per-run-type error hooks. The exception object is not touched.
    """

    def _on_llm_error(self, run: Run) -> None:
        super()._on_llm_error(self._redact_error(run))

    def _on_chain_error(self, run: Run) -> None:
        super()._on_chain_error(self._redact_error(run))

    def _on_tool_error(self, run: Run) -> None:
        super()._on_tool_error(self._redact_error(run))

    def _on_retriever_error(self, run: Run) -> None:
        super()._on_retriever_error(self._redact_error(run))

    @staticmethod
    def _redact_error(run: Run) -> Run:
        if run.error:
            run.error = redact_urls(run.error)
        return run

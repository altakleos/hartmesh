"""DeerFlow terminal workbench (TUI), embedded over DeerFlowClient."""


class SessionOnlyHistory(ValueError):
    """A separate checkpointer cannot establish local ownership."""

    def __init__(self):
        super().__init__("Saved conversations require unified database settings. Start a new chat or configure database without a separate checkpointer.")

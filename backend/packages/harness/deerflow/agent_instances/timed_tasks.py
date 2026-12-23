"""Tasks that a synth does at set times. They are built in parts, and no setting opens them before the last one.

Read ``SYNTH_TASKS_READY`` through this module at the moment of use, never by
name at import. Closed, every released answer and text stays as it was; until
then ``GET /api/features`` says nothing of them.
"""

SYNTH_TASKS_READY = False

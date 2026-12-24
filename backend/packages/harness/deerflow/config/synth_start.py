"""A synth's new beginning: from a job, with what the job needs. It is built in parts, and no setting opens them before the last one.

Read ``SYNTH_START_READY`` through this module at the moment of use, never by
name at import. Closed, every released answer and text stays as it was, and
``GET /api/features`` says nothing of it.

Before it opens, the page of a private synth must stop saying that the synth
can never be shared: the button for a shared copy stands right under it.
``test_synth_start_closed.py`` fails while both would show.
"""

SYNTH_START_READY = False

"""Routes that no answer tells of before ``synth_start`` opens."""

from starlette.routing import Match

from deerflow.config import synth_start


class OnceOpen:
    """Put it before the router's own route class. While closed the address is as unknown as any other; leave it out of the API description, too."""

    def matches(self, scope):
        return super().matches(scope) if synth_start.SYNTH_START_READY else (Match.NONE, {})

"""The sources an answer names, as a person sees them now."""

from functools import wraps

from app.gateway.routers.agent_instances import _service
from deerflow.agent_instances import earlier_files


def with_sources(route):
    """Say of each stored source in a route's answer where it is opened now. The route takes ``request``."""

    @wraps(route)
    async def answered(*args, **kwargs):
        value = await route(*args, **kwargs)
        return await earlier_files.shown(await _service(kwargs["request"]), value)

    return answered

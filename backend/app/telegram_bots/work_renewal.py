"""Tell a source that moved while its message was being renewed from one that is gone."""

from contextlib import asynccontextmanager
from datetime import timedelta

from app.telegram_bots.producer import DeliveryRetry, ProductSourceRetired


@asynccontextmanager
async def renewal(moved):
    """Around the write of a renewal, whose source was read before the writer was held.

    Work that moves in between fails the write's check with the error of a source that is gone, which ends the
    message for good. `moved` reads again, outside the writer: it raises when the source is gone and answers whether
    it now differs from the one that was used.
    """
    try:
        yield
    except ProductSourceRetired:
        if await moved():
            raise DeliveryRetry(timedelta(seconds=1)) from None
        raise

import asyncio
import logging
from time import time

from .broker import teardown_session
from .config import settings
from .models import SESSIONS

logger = logging.getLogger(__name__)

SCAN_INTERVAL = 15


async def lifecycle_loop() -> None:
    while True:
        await asyncio.sleep(SCAN_INTERVAL)
        now = time()
        expired = []
        for sid, sess in list(SESSIONS.items()):
            idle = now - sess.last_active > settings.idle_timeout
            lifetime = now - sess.created_at > settings.max_lifetime
            if idle or lifetime:
                reason = "idle timeout" if idle else "max lifetime"
                logger.info("lifecycle teardown %s (%s)", sid, reason)
                expired.append(sid)
        for sid in expired:
            await teardown_session(sid)

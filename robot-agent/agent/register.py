import asyncio
import logging

import httpx

from .config import settings
from .docker_sessions import active_count

logger = logging.getLogger(__name__)


async def register_once() -> None:
    payload = {
        "robot_id": settings.robot_id,
        "tailnet_host": settings.tailnet_host,
        "capacity": settings.capacity,
        "secret": settings.robot_shared_secret,
    }
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(f"{settings.gateway_url.rstrip('/')}/api/robots/register", json=payload)
        resp.raise_for_status()
    logger.info("registered robot %s with gateway", settings.robot_id)


async def heartbeat_once() -> None:
    payload = {
        "robot_id": settings.robot_id,
        "active": active_count(),
        "secret": settings.robot_shared_secret,
    }
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.post(f"{settings.gateway_url.rstrip('/')}/api/robots/heartbeat", json=payload)
        resp.raise_for_status()


async def registration_loop() -> None:
    while True:
        try:
            await register_once()
            await heartbeat_once()
        except Exception:
            logger.exception("registration/heartbeat failed")
        await asyncio.sleep(settings.heartbeat_interval)

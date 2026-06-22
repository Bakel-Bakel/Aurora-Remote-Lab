import contextlib
import logging
import secrets
from pathlib import Path

import httpx

from .config import settings
from .models import ROBOTS, SESSIONS, Session

logger = logging.getLogger(__name__)


def pick_robot(mode: str):
    for r in ROBOTS.values():
        if not r.online:
            continue
        if mode == "robot" and r.active > 0:
            continue
        if r.active < r.capacity:
            return r
    return None


def _domain_id_for(robot, mode: str) -> int:
    return settings.robot_domain_id if mode == "robot" else (10 + robot.active)


async def create_session(user: str, mode: str) -> str | None:
    robot = pick_robot(mode)
    if robot is None:
        return None

    robot.active += 1
    try:
        pub = Path(str(settings.gateway_key_path_resolved) + ".pub").read_text().strip()
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"http://{robot.tailnet_host}:{settings.agent_port}/session",
                headers={"X-Agent-Secret": settings.robot_shared_secret},
                json={
                    "mode": mode,
                    "domain_id": _domain_id_for(robot, mode),
                    "authorized_key": pub,
                },
            )
        resp.raise_for_status()
        data = resp.json()
    except Exception:
        robot.active -= 1
        raise

    sid = secrets.token_urlsafe(12)
    SESSIONS[sid] = Session(
        session_id=sid,
        user=user,
        robot_id=robot.robot_id,
        container_id=data["container_id"],
        host=robot.tailnet_host,
        port=data["port"],
        mode=mode,
    )
    return sid


async def teardown_session(session_id: str) -> None:
    sess = SESSIONS.pop(session_id, None)
    if not sess:
        return

    robot = ROBOTS.get(sess.robot_id)
    with contextlib.suppress(Exception):
        async with httpx.AsyncClient(timeout=15) as client:
            await client.delete(
                f"http://{sess.host}:{settings.agent_port}/session/{sess.container_id}",
                headers={"X-Agent-Secret": settings.robot_shared_secret},
            )
    if robot and robot.active > 0:
        robot.active -= 1
    logger.info("teardown session %s on robot %s", session_id, sess.robot_id)

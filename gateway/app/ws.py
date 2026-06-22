import logging
from time import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .auth import verify_ws_token
from .broker import teardown_session
from .config import settings
from .models import SESSIONS
from .ssh_bridge import run_bridge

logger = logging.getLogger(__name__)
router = APIRouter()


@router.websocket("/ws/terminal/{session_id}")
async def terminal(ws: WebSocket, session_id: str, token: str = ""):
    try:
        user = verify_ws_token(token)
    except Exception:
        await ws.close(code=4401)
        return

    sess = SESSIONS.get(session_id)
    if not sess or sess.user != user:
        await ws.close(code=4403)
        return

    await ws.accept()

    def mark_active() -> None:
        sess.last_active = time()

    try:
        await run_bridge(
            ws,
            sess.host,
            sess.port,
            str(settings.gateway_key_path_resolved),
            on_activity=mark_active,
            session_id=session_id,
        )
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.exception("bridge error for session %s", session_id)
    finally:
        await teardown_session(session_id)

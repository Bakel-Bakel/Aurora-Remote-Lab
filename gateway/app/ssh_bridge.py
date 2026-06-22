import asyncio
import contextlib
import json
import logging
from pathlib import Path
from typing import Callable

import asyncssh
from fastapi import WebSocket
from starlette.websockets import WebSocketState

from .config import settings

logger = logging.getLogger(__name__)

DATA, RESIZE, NOTICE = 0x00, 0x01, 0x02


def _host_key_path(host: str, port: int) -> Path:
    safe = f"{host}_{port}".replace(":", "_")
    return Path(settings.known_hosts_dir) / safe


async def _connect_ssh(host: str, port: int, key_path: str, username: str):
    key_path_resolved = str(Path(key_path).resolve())
    connect_kwargs: dict = {
        "host": host,
        "port": port,
        "username": username,
        "client_keys": [key_path_resolved],
    }

    if settings.pin_ssh_host_keys:
        kh_dir = Path(settings.known_hosts_dir)
        kh_dir.mkdir(parents=True, exist_ok=True)
        kh_file = _host_key_path(host, port)
        if kh_file.exists():
            connect_kwargs["known_hosts"] = [str(kh_file)]
        else:
            connect_kwargs["known_hosts"] = None
            conn = await asyncssh.connect(**connect_kwargs)
            with contextlib.suppress(Exception):
                kh_file.write_text(conn.get_host_public_key().export_line() + "\n")
            return conn
    else:
        connect_kwargs["known_hosts"] = None

    return await asyncssh.connect(**connect_kwargs)


class SessionRecorder:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self._path: Path | None = None
        if settings.session_recording:
            rec_dir = Path(settings.recordings_dir)
            rec_dir.mkdir(parents=True, exist_ok=True)
            self._path = rec_dir / f"{session_id}.log"

    def write(self, direction: str, data: bytes) -> None:
        if self._path is None:
            return
        try:
            with self._path.open("ab") as fh:
                fh.write(f"[{direction}]".encode())
                fh.write(data)
                fh.write(b"\n")
        except OSError:
            logger.exception("failed to record session %s", self.session_id)


async def run_bridge(
    ws: WebSocket,
    host: str,
    port: int,
    key_path: str,
    username: str = "student",
    cols: int = 80,
    rows: int = 24,
    on_activity: Callable[[], None] | None = None,
    session_id: str | None = None,
):
    recorder = SessionRecorder(session_id) if session_id else None
    conn = await _connect_ssh(host, port, key_path, username)
    proc = await conn.create_process(
        term_type="xterm-256color",
        term_size=(cols, rows),
        encoding=None,
        stdin=asyncssh.PIPE,
    )

    async def send_notice(msg: str) -> None:
        if ws.application_state == WebSocketState.CONNECTED:
            payload = json.dumps({"msg": msg}).encode()
            await ws.send_bytes(bytes([NOTICE]) + payload)

    async def pty_to_ws():
        with contextlib.suppress(asyncssh.misc.ConnectionLost, asyncio.CancelledError):
            while not proc.stdout.at_eof():
                data = await proc.stdout.read(4096)
                if not data:
                    break
                if recorder:
                    recorder.write("out", data)
                await ws.send_bytes(bytes([DATA]) + data)

    async def ws_to_pty():
        with contextlib.suppress(Exception):
            while True:
                msg = await ws.receive_bytes()
                if not msg:
                    continue
                op, payload = msg[0], msg[1:]
                if op == DATA:
                    proc.stdin.write(payload)
                    if recorder:
                        recorder.write("in", payload)
                    if on_activity:
                        on_activity()
                elif op == RESIZE:
                    d = json.loads(payload.decode())
                    proc.change_terminal_size(d["cols"], d["rows"])

    await send_notice("connected")
    t1 = asyncio.create_task(pty_to_ws())
    t2 = asyncio.create_task(ws_to_pty())
    try:
        await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in (t1, t2):
            t.cancel()
        proc.close()
        conn.close()
        with contextlib.suppress(Exception):
            await conn.wait_closed()
        if ws.application_state == WebSocketState.CONNECTED:
            await ws.close()

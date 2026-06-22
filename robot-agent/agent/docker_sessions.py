import contextlib
import secrets
import socket

import docker

from .config import settings

_client = None
RUNNING: dict[str, int] = {}


def _docker():
    global _client
    if _client is None:
        _client = docker.from_env()
    return _client


def _free_port() -> int:
    s = socket.socket()
    s.bind(("", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def active_count() -> int:
    return len(RUNNING)


def start_session(
    mode: str,
    domain_id: int,
    authorized_key: str,
    cpus: float = 1.5,
    mem: str = "1g",
) -> dict:
    if active_count() >= settings.capacity:
        raise RuntimeError("at capacity")

    name = f"aurora-session-{secrets.token_hex(4)}"
    port = _free_port()
    common = dict(
        detach=True,
        remove=True,
        name=name,
        nano_cpus=int(cpus * 1e9),
        mem_limit=mem,
        pids_limit=256,
        cap_drop=["ALL"],
        cap_add=["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE"],
        security_opt=["no-new-privileges"],
        tmpfs={"/home/student": "rw,size=256m", "/tmp": "rw,size=64m"},
    )
    env = {
        "ROS_DOMAIN_ID": str(domain_id),
        "AUTHORIZED_KEY": authorized_key,
        "SSHD_PORT": str(port),
    }

    if mode == "robot":
        container = _docker().containers.run(
            settings.image,
            network_mode="host",
            environment=env,
            **common,
        )
    else:
        env["SSHD_PORT"] = "22"
        container = _docker().containers.run(
            settings.image,
            ports={"22/tcp": port},
            environment=env,
            **common,
        )

    RUNNING[container.id] = port
    return {"container_id": container.id, "port": port}


def stop_session(container_id: str) -> None:
    RUNNING.pop(container_id, None)
    with contextlib.suppress(Exception):
        _docker().containers.get(container_id).remove(force=True)

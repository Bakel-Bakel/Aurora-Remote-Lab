from dataclasses import dataclass, field
from time import time

# In-memory stores for v0.1. Replace with Redis/Postgres for multi-gateway or persistence.


@dataclass
class Robot:
    robot_id: str
    tailnet_host: str
    capacity: int
    active: int = 0
    last_heartbeat: float = field(default_factory=time)

    @property
    def online(self) -> bool:
        return (time() - self.last_heartbeat) < 30


@dataclass
class Session:
    session_id: str
    user: str
    robot_id: str
    container_id: str
    host: str
    port: int
    mode: str
    created_at: float = field(default_factory=time)
    last_active: float = field(default_factory=time)


ROBOTS: dict[str, Robot] = {}
SESSIONS: dict[str, Session] = {}

from time import time

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel, Field

from .auth import issue_token, issue_ws_token, verify_credentials, verify_token
from .broker import create_session, teardown_session
from .config import settings
from .models import ROBOTS, Robot

router = APIRouter(prefix="/api")


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    token: str


class SessionRequest(BaseModel):
    mode: str = Field(default="sandbox", pattern="^(sandbox|robot)$")


class SessionResponse(BaseModel):
    session_id: str
    ws_url: str


class RobotRegisterRequest(BaseModel):
    robot_id: str
    tailnet_host: str
    capacity: int
    secret: str


class RobotHeartbeatRequest(BaseModel):
    robot_id: str
    active: int
    secret: str


class RobotInfo(BaseModel):
    robot_id: str
    tailnet_host: str
    capacity: int
    active: int
    online: bool
    last_heartbeat: float


class OkResponse(BaseModel):
    ok: bool = True


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="missing bearer token")
    return authorization.removeprefix("Bearer ").strip()


@router.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest):
    if not verify_credentials(body.username, body.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    return LoginResponse(token=issue_token(body.username))


@router.post("/session", response_model=SessionResponse)
async def start_session(body: SessionRequest, authorization: str | None = Header(default=None)):
    user = verify_token(_bearer_token(authorization))
    if body.mode == "robot" and not settings.robot_mode_allowed(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="robot mode not permitted")

    try:
        sid = await create_session(user, body.mode)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"failed to create session: {exc}",
        ) from exc

    if sid is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="no robot available")

    ws_token = issue_ws_token(sid, user)
    base = settings.public_ws_base.rstrip("/")
    ws_url = f"{base}/ws/terminal/{sid}?token={ws_token}"
    return SessionResponse(session_id=sid, ws_url=ws_url)


@router.delete("/session/{session_id}", response_model=OkResponse)
async def end_session(session_id: str, authorization: str | None = Header(default=None)):
    user = verify_token(_bearer_token(authorization))
    sess = SESSIONS.get(session_id)
    if not sess or sess.user != user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="session not found")
    await teardown_session(session_id)
    return OkResponse()


@router.post("/robots/register", response_model=OkResponse)
async def register_robot(body: RobotRegisterRequest):
    if body.secret != settings.robot_shared_secret:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid secret")
    existing = ROBOTS.get(body.robot_id)
    if existing:
        existing.tailnet_host = body.tailnet_host
        existing.capacity = body.capacity
        existing.last_heartbeat = time()
    else:
        ROBOTS[body.robot_id] = Robot(
            robot_id=body.robot_id,
            tailnet_host=body.tailnet_host,
            capacity=body.capacity,
        )
    return OkResponse()


@router.post("/robots/heartbeat", response_model=OkResponse)
async def robot_heartbeat(body: RobotHeartbeatRequest):
    if body.secret != settings.robot_shared_secret:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid secret")
    robot = ROBOTS.get(body.robot_id)
    if not robot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="robot not registered")
    robot.active = body.active
    robot.last_heartbeat = time()
    return OkResponse()


@router.get("/robots", response_model=list[RobotInfo])
async def list_robots():
    return [
        RobotInfo(
            robot_id=r.robot_id,
            tailnet_host=r.tailnet_host,
            capacity=r.capacity,
            active=r.active,
            online=r.online,
            last_heartbeat=r.last_heartbeat,
        )
        for r in ROBOTS.values()
    ]

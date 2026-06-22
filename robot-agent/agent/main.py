import asyncio
import logging
from contextlib import suppress
from contextlib import asynccontextmanager

from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from .config import settings
from .docker_sessions import active_count, start_session, stop_session
from .register import registration_loop

logger = logging.getLogger(__name__)


class SessionRequest(BaseModel):
    mode: str = Field(default="sandbox", pattern="^(sandbox|robot)$")
    domain_id: int = 0
    authorized_key: str
    cpus: Optional[float] = 1.5
    mem: Optional[str] = "1g"


class SessionResponse(BaseModel):
    container_id: str
    port: int


class OkResponse(BaseModel):
    ok: bool = True


class HealthResponse(BaseModel):
    robot_id: str
    active: int
    capacity: int


def verify_secret(x_agent_secret: Optional[str] = Header(default=None)) -> None:
    if x_agent_secret != settings.robot_shared_secret:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid secret")


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(registration_loop())
    logger.info("aurora robot-agent started on %s:%s", settings.agent_bind, settings.agent_port)
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    logger.info("aurora robot-agent stopped")


app = FastAPI(title="Aurora Robot Agent", lifespan=lifespan)


@app.post("/session", response_model=SessionResponse, dependencies=[Depends(verify_secret)])
async def create_session(body: SessionRequest):
    try:
        data = start_session(
            mode=body.mode,
            domain_id=body.domain_id,
            authorized_key=body.authorized_key,
            cpus=body.cpus or 1.5,
            mem=body.mem or "1g",
        )
    except RuntimeError as exc:
        if str(exc) == "at capacity":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="at capacity") from exc
        raise
    return SessionResponse(**data)


@app.delete("/session/{container_id}", response_model=OkResponse, dependencies=[Depends(verify_secret)])
async def destroy_session(container_id: str):
    stop_session(container_id)
    return OkResponse()


@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse(
        robot_id=settings.robot_id,
        active=active_count(),
        capacity=settings.capacity,
    )

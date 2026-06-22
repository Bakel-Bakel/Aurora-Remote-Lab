import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .api import router as api_router
from .lifecycle import lifecycle_loop
from .ws import router as ws_router

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(lifecycle_loop())
    logger.info("aurora gateway started")
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    logger.info("aurora gateway stopped")


app = FastAPI(title="Aurora Student Terminal", lifespan=lifespan)
app.include_router(api_router)
app.include_router(ws_router)
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")

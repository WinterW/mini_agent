"""FastAPI application entrypoint.

Wires up:
- ``/api/chat`` (SSE)
- ``/api/skills``, ``/api/skills/refresh``
- ``/api/tools``
- ``/healthz``
- Static UI mounted at ``/``.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from . import skills, tools  # noqa: F401  (register tools; load skills package)
from .api import chat, health
from .state import init_skills

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    n = await init_skills()
    logger.info("ready: %d skills, %d tools", n, len(tools.REGISTRY.names()))
    yield


app = FastAPI(
    title="Mini Agent",
    description="Minimal but complete general-purpose LLM agent.",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(chat.router)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

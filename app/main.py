"""FastAPI application entrypoint.

Wires up:
- ``/api/chat`` (SSE)
- ``/api/sessions``, ``/api/memories`` (REST)
- ``/api/skills``, ``/api/skills/refresh``
- ``/api/tools``
- optional service routers declared by ``SERVICE_MODULES``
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
from .api import chat, health, sessions
from .extensions import include_service_modules
from .state import close_memory, init_memory, init_skills

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    n = await init_skills()
    mm = init_memory()
    mem_status = f"backend={mm.sessions.__class__.__name__}" if mm else "disabled"
    logger.info("ready: %d skills, %d tools, memory=%s", n, len(tools.REGISTRY.names()), mem_status)
    try:
        yield
    finally:
        await close_memory()


app = FastAPI(
    title="Mini Agent",
    description="Minimal but complete general-purpose LLM agent.",
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(chat.router)
app.include_router(sessions.router)
include_service_modules(app)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

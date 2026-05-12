"""Health and readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from ..config import get_settings

router = APIRouter()


@router.get("/healthz")
async def healthz() -> dict:
    """Liveness probe: process is up and config loaded. Does NOT call the LLM."""
    s = get_settings()
    return {
        "status": "ok",
        "provider": s.LLM_PROVIDER,
        "model": s.LLM_MODEL,
    }

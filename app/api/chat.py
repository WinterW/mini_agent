"""POST /api/chat — Server-Sent Events stream of agent events."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..agent import Agent, Message
from ..config import get_settings
from ..providers import get_provider
from ..skills.registry import bind_skill_registry, reset_skill_registry
from ..state import get_skill_registry

logger = logging.getLogger(__name__)
router = APIRouter()


class MessageIn(BaseModel):
    role: str = Field(..., pattern="^(system|user|assistant|tool)$")
    content: str = ""
    tool_call_id: str | None = None
    name: str | None = None


class ChatRequest(BaseModel):
    messages: list[MessageIn]
    provider: str | None = None
    model: str | None = None
    system_prompt: str | None = None
    max_steps: int | None = None


def _sse(event: str, data: Any) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n".encode()


@router.post("/api/chat")
async def chat(req: ChatRequest, request: Request):
    """Stream the agent's events as SSE.

    The client posts the full ``messages`` history; the server runs one agent
    turn appending new assistant + tool messages and emits events as they
    happen. Disconnects cancel the underlying generator.
    """
    settings = get_settings()
    incoming = [Message.from_dict(m.model_dump()) for m in req.messages]

    last_user: str | None = None
    history: list[Message] = []
    if incoming and incoming[-1].role == "user":
        last_user = incoming[-1].content
        history = incoming[:-1]
    else:
        history = incoming

    try:
        provider = get_provider(req.provider)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=400)

    if req.model:
        provider.model = req.model  # type: ignore[attr-defined]

    skill_registry = get_skill_registry()
    agent = Agent(
        provider=provider,
        skill_registry=skill_registry,
        system_prompt=(req.system_prompt or settings.SYSTEM_PROMPT or ""),
        max_steps=req.max_steps or settings.MAX_STEPS,
        tool_timeout=settings.TOOL_TIMEOUT,
        skill_index_limit=settings.SKILL_MAX_INITIAL_LIST,
        history=history,
    )

    async def gen():
        token = bind_skill_registry(skill_registry)
        try:
            async for ev in agent.run(last_user):
                if await request.is_disconnected():
                    logger.info("client disconnected, stopping run")
                    break
                yield _sse(ev.type, ev.to_dict()["data"])
        except Exception as exc:  # noqa: BLE001
            logger.exception("agent run crashed")
            yield _sse("error", {"message": str(exc)})
        finally:
            reset_skill_registry(token)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.get("/api/skills")
async def list_skills_endpoint() -> dict:
    """List skills currently in the registry."""
    reg = get_skill_registry()
    if reg is None:
        return {"skills": []}
    return {"skills": [r.to_summary() | {"description": r.description} for r in reg.all()]}


@router.post("/api/skills/refresh")
async def refresh_skills_endpoint() -> dict:
    """Re-scan all configured skill sources."""
    from ..state import refresh_skills

    n = await refresh_skills()
    return {"count": n}


@router.get("/api/tools")
async def list_tools_endpoint() -> dict:
    """List all currently registered tools."""
    from ..tools import REGISTRY

    return {
        "tools": [
            {"name": s.name, "description": s.description, "parameters": s.parameters}
            for s in REGISTRY.all()
        ]
    }

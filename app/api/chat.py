"""POST /api/chat — Server-Sent Events stream of agent events."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from ..agent.messages import Message
from ..config import get_settings
from ..state import get_default_orchestrator, get_skill_registry

logger = logging.getLogger(__name__)
router = APIRouter()


class MessageIn(BaseModel):
    role: str = Field(..., pattern="^(system|user|assistant|tool)$")
    content: str = ""
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class ChatRequest(BaseModel):
    messages: list[MessageIn] = Field(..., min_length=1, max_length=200)
    provider: str | None = None
    model: str | None = Field(default=None, max_length=200)
    system_prompt: str | None = Field(default=None, max_length=20_000)
    max_steps: int | None = Field(default=None, ge=1, le=100)
    session_id: str | None = Field(default=None, max_length=128)
    namespace: str = Field(default="default", min_length=1, max_length=128, pattern=r"^[\w.-]+$")

    @field_validator("provider")
    @classmethod
    def _provider_allowed(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return value
        provider = value.lower().strip()
        allowed = {"openai", "openai_compat", "ollama", "deepseek", "qwen", "vllm", "anthropic"}
        if provider not in allowed:
            raise ValueError(f"provider must be one of: {', '.join(sorted(allowed))}")
        return provider


def _sse(event: str, data: Any) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n".encode()


@router.post("/api/chat")
async def chat(req: ChatRequest, request: Request):
    """Stream the agent's events as SSE.

    When session_id is provided and memory is enabled, session history
    is loaded and new messages are saved automatically. Otherwise behaves
    the same as before -- stateless pass-through.
    """
    settings = get_settings()
    incoming = _incoming_messages(req)
    orch = get_default_orchestrator()

    async def gen():
        try:
            async for ev in orch.run(
                messages=incoming,
                session_id=req.session_id,
                namespace=req.namespace,
                system_prompt=req.system_prompt or settings.SYSTEM_PROMPT or "",
                provider_name=req.provider,
                model=req.model,
                max_steps=req.max_steps,
            ):
                if await request.is_disconnected():
                    logger.info("client disconnected, stopping run")
                    break
                yield _sse(ev.type, ev.to_dict()["data"])
        except Exception as exc:  # noqa: BLE001
            logger.exception("agent run crashed")
            yield _sse("error", {"message": str(exc)})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


def _incoming_messages(req: ChatRequest) -> list[Message]:
    """Normalize request messages.

    In session mode, the server owns persisted history. The client may display
    history locally, but only the latest user turn should enter orchestration.
    """
    incoming = [Message.from_dict(m.model_dump()) for m in req.messages]
    if not req.session_id:
        return incoming
    for message in reversed(incoming):
        if message.role == "user" and message.content:
            return [message]
    raise HTTPException(422, "session chat requires a user message")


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
    from ..tools import visible_specs

    return {
        "tools": [
            {"name": s.name, "description": s.description, "parameters": s.parameters}
            for s in visible_specs()
        ]
    }

"""Service API for the zhaopin business scenario."""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from mini_agent.agent.messages import Message
from mini_agent.config import get_settings
from mini_agent.state import get_agent_runner, get_memory_manager

from .orchestrator import ZhaopinServiceOrchestrator

logger = logging.getLogger(__name__)
router = APIRouter()

_IDENT_PATTERN = r"^[\w.-]+$"


class ServiceMessageIn(BaseModel):
    role: str = Field(..., pattern="^(system|user|assistant|tool)$")
    content: str = ""
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None


class ZhaopinChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(..., min_length=1, max_length=128, pattern=_IDENT_PATTERN)
    messages: list[ServiceMessageIn] = Field(..., min_length=1, max_length=200)
    new_session: bool = False


def _sse(event: str, data: Any) -> bytes:
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n".encode()


@router.post("/api/service/zhaopin/chat")
async def zhaopin_chat(req: ZhaopinChatRequest, request: Request):
    """Stream a zhaopin service chat as SSE."""
    if get_memory_manager() is None:
        raise HTTPException(503, "Memory system is not enabled (set MEMORY_BACKEND)")

    settings = get_settings()
    incoming = _latest_user_message(req.messages)
    orch = get_zhaopin_service_orchestrator()

    async def gen():
        try:
            async for ev in orch.run(
                messages=incoming,
                user_id=req.user_id,
                new_session=req.new_session,
                system_prompt=settings.SYSTEM_PROMPT or "",
            ):
                if await request.is_disconnected():
                    logger.info("client disconnected, stopping zhaopin service run")
                    break
                yield _sse(ev.type, ev.to_dict()["data"])
        except Exception as exc:  # noqa: BLE001
            logger.exception("zhaopin service run crashed")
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


@lru_cache(maxsize=1)
def get_zhaopin_service_orchestrator() -> ZhaopinServiceOrchestrator:
    memory = get_memory_manager()
    if memory is None:
        raise RuntimeError("Memory system is not enabled (set MEMORY_BACKEND)")
    return ZhaopinServiceOrchestrator(
        runner=get_agent_runner(),
        memory=memory,
    )


def _latest_user_message(messages: list[ServiceMessageIn]) -> list[Message]:
    for message in reversed(messages):
        if message.role == "user" and message.content:
            return [Message.from_dict(message.model_dump())]
    raise HTTPException(422, "service chat requires a user message")

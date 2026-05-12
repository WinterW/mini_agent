"""HTTP fetch tool: GET a URL and return text body."""

from __future__ import annotations

import httpx

from .registry import ToolError, tool

_MAX_BYTES = 256 * 1024


@tool
async def http_fetch(url: str, timeout: int = 30) -> str:
    """HTTP GET a URL and return the response body as text (truncated to 256KiB)."""
    if not url.startswith(("http://", "https://")):
        raise ToolError("url must start with http:// or https://")
    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
        resp = await client.get(url)
    body = resp.content[:_MAX_BYTES]
    text = body.decode(resp.encoding or "utf-8", errors="replace")
    if len(resp.content) > _MAX_BYTES:
        text += "\n... [truncated]"
    return f"status={resp.status_code}\n{text}"

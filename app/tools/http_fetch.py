"""HTTP fetch tool: GET a URL and return text body."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from ..config import get_settings
from .registry import ToolError, tool

_MAX_BYTES = 256 * 1024


@tool
async def http_fetch(url: str, timeout: int = 30) -> str:
    """HTTP GET a URL and return the response body as text (truncated to 256KiB)."""
    if not url.startswith(("http://", "https://")):
        raise ToolError("url must start with http:// or https://")
    async with httpx.AsyncClient(follow_redirects=False, timeout=timeout) as client:
        resp = await _get_with_checked_redirects(client, url)
    body = resp.content[:_MAX_BYTES]
    text = body.decode(resp.encoding or "utf-8", errors="replace")
    if len(resp.content) > _MAX_BYTES:
        text += "\n... [truncated]"
    return f"status={resp.status_code}\n{text}"


async def _get_with_checked_redirects(client: httpx.AsyncClient, url: str) -> httpx.Response:
    current = url
    for _ in range(6):
        await _validate_url(current)
        resp = await client.get(current)
        if resp.status_code not in {301, 302, 303, 307, 308}:
            return resp
        location = resp.headers.get("location")
        if not location:
            return resp
        current = str(resp.url.join(location))
    raise ToolError("too many redirects")


async def _validate_url(url: str) -> None:
    settings = get_settings()
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        raise ToolError("url must include a hostname")

    allowed_hosts = settings.http_fetch_allowed_hosts
    if allowed_hosts and host not in allowed_hosts:
        raise ToolError(f"host not allowed by HTTP_FETCH_ALLOWED_HOSTS: {host}")

    if settings.HTTP_FETCH_ALLOW_PRIVATE_IPS:
        return

    try:
        infos = await asyncio.to_thread(
            socket.getaddrinfo,
            host,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise ToolError(f"could not resolve host: {host}") from exc

    blocked: set[str] = set()
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _is_private_or_local(ip):
            blocked.add(str(ip))
    if blocked:
        raise ToolError(f"host resolves to private/local address: {host} -> {', '.join(sorted(blocked))}")


def _is_private_or_local(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )

"""Shell tool: run a shell command and return combined stdout/stderr."""

from __future__ import annotations

import asyncio

from ..config import get_settings
from .registry import ToolError, tool

_MAX_OUTPUT = 64 * 1024  # 64KiB cap to keep tool messages tractable for the model


@tool
async def shell(cmd: str, timeout: int = 30) -> str:
    """Run a shell command and return its combined stdout/stderr (truncated to 64KiB)."""
    settings = get_settings()
    if not settings.ENABLE_SHELL_TOOL:
        raise ToolError("shell tool is disabled by ENABLE_SHELL_TOOL")
    if not cmd or not cmd.strip():
        raise ToolError("cmd must be non-empty")
    cwd = settings.shell_working_dir
    if not cwd.is_dir():
        raise ToolError(f"SHELL_WORKING_DIR is not a directory: {cwd}")
    proc = await asyncio.create_subprocess_shell(
        cmd,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise ToolError(f"shell command timed out after {timeout}s") from exc

    text = out.decode("utf-8", errors="replace")
    if len(text) > _MAX_OUTPUT:
        text = text[:_MAX_OUTPUT] + f"\n... [truncated, {len(text) - _MAX_OUTPUT} bytes omitted]"
    return f"exit_code={proc.returncode}\n{text}"

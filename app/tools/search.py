"""Search tools: grep (via ripgrep) and find_files (glob)."""

from __future__ import annotations

import asyncio
import fnmatch
from pathlib import Path

from .registry import ToolError, tool

_EXCLUDED_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".mypy_cache", ".ruff_cache"}

_MAX_OUTPUT = 64 * 1024


def _resolve(path: str) -> Path:
    if not path:
        raise ToolError("path must be non-empty")
    return Path(path).expanduser()


@tool
async def grep(pattern: str, path: str = ".", include: str = "", max_results: int = 50) -> str:
    """Search for a regex pattern in files under path.

    Returns structured matches: file, line number, and matching text.
    Uses ripgrep (rg) if available, falls back to grep -rn.
    ``include``: glob filter for file names, e.g. "*.py".
    """
    if not pattern:
        raise ToolError("pattern must be non-empty")

    base = _resolve(path)
    if not base.exists():
        raise ToolError(f"path does not exist: {base}")

    cmd = await _build_grep_cmd(pattern, str(base), include, max_results)

    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=30)
    except TimeoutError as exc:
        proc.kill()
        await proc.wait()
        raise ToolError("grep timed out after 30s") from exc

    text = out.decode("utf-8", errors="replace")
    if not text.strip():
        return "No matches found."

    if len(text) > _MAX_OUTPUT:
        text = text[:_MAX_OUTPUT] + "\n... [truncated]"
    return text


async def _build_grep_cmd(pattern: str, path: str, include: str, max_results: int) -> str:
    """Build the shell command, preferring rg over grep."""
    rg_available = await _check_command("rg")

    if rg_available:
        parts = ["rg", "--line-number", "--no-heading", f"--max-count={max_results}"]
        if include:
            parts.append(f"--glob={_shell_quote(include)}")
        parts.append("--")
        parts.append(_shell_quote(pattern))
        parts.append(_shell_quote(path))
    else:
        parts = ["grep", "-rn", f"--include={_shell_quote(include)}"] if include else ["grep", "-rn"]
        parts.append("--")
        parts.append(_shell_quote(pattern))
        parts.append(_shell_quote(path))
        parts.append(f"| head -n {max_results}")

    return " ".join(parts)


async def _check_command(name: str) -> bool:
    try:
        proc = await asyncio.create_subprocess_exec(
            "which", name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        return proc.returncode == 0
    except OSError:
        return False


def _shell_quote(s: str) -> str:
    """Simple shell quoting."""
    return "'" + s.replace("'", "'\\''") + "'"


@tool
def find_files(pattern: str, path: str = ".", max_results: int = 100) -> str:
    """Find files matching a glob pattern recursively.

    Excludes common non-source directories (.git, node_modules, __pycache__, .venv).
    Returns one file path per line.
    """
    if not pattern:
        raise ToolError("pattern must be non-empty")

    base = _resolve(path)
    if not base.is_dir():
        raise ToolError(f"not a directory: {base}")

    results: list[str] = []
    for p in _walk(base):
        if fnmatch.fnmatch(p.name, pattern):
            results.append(str(p))
            if len(results) >= max_results:
                break

    if not results:
        return "No files found."
    return "\n".join(results)


def _walk(base: Path):
    """Walk directory tree, skipping excluded dirs."""
    try:
        entries = sorted(base.iterdir(), key=lambda e: e.name)
    except PermissionError:
        return
    for entry in entries:
        if entry.is_dir():
            if entry.name in _EXCLUDED_DIRS:
                continue
            yield from _walk(entry)
        else:
            yield entry

"""Filesystem tools: read / write / list."""

from __future__ import annotations

from pathlib import Path

from .registry import ToolError, tool

_MAX_READ = 256 * 1024  # 256KiB


def _resolve(path: str) -> Path:
    if not path:
        raise ToolError("path must be non-empty")
    return Path(path).expanduser()


@tool
def fs_read(path: str, start: int = 0, length: int = 0) -> str:
    """Read a UTF-8 text file. ``length=0`` reads to end (capped at 256KiB)."""
    p = _resolve(path)
    if not p.is_file():
        raise ToolError(f"not a file: {p}")
    data = p.read_bytes()
    if start:
        data = data[start:]
    cap = _MAX_READ if length <= 0 else min(length, _MAX_READ)
    truncated = len(data) > cap
    data = data[:cap]
    text = data.decode("utf-8", errors="replace")
    if truncated:
        text += "\n... [truncated]"
    return text


@tool
def fs_write(path: str, content: str, append: bool = False) -> str:
    """Write or append UTF-8 text to a file (creates parent directories)."""
    p = _resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with p.open(mode, encoding="utf-8") as fh:
        fh.write(content)
    return f"wrote {len(content)} chars to {p}"


@tool
def fs_list(path: str = ".", max_entries: int = 200) -> list[dict]:
    """List entries in a directory. Returns ``[{name, type, size}, ...]``."""
    p = _resolve(path)
    if not p.is_dir():
        raise ToolError(f"not a directory: {p}")
    out: list[dict] = []
    for entry in sorted(p.iterdir(), key=lambda e: e.name):
        try:
            stat = entry.stat()
        except OSError:
            continue
        out.append(
            {
                "name": entry.name,
                "type": "dir" if entry.is_dir() else "file",
                "size": stat.st_size,
            }
        )
        if len(out) >= max_entries:
            break
    return out

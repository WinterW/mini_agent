"""Filesystem tools: read / write / list."""

from __future__ import annotations

from .policy import ensure_parent_allowed, resolve_workspace_path
from .registry import ToolError, tool

_MAX_READ = 256 * 1024  # 256KiB
_MAX_LINES = 10_000


@tool
def fs_read(path: str, start_line: int = 0, end_line: int = 0) -> str:
    """Read a UTF-8 text file with line numbers.

    When start_line/end_line > 0, returns only that line range.
    When both are 0, returns the full file (capped at 256KiB / 10000 lines).
    Output format: ``LINE_NUMBER|content``.
    """
    p = resolve_workspace_path(path, must_exist=True)
    if not p.is_file():
        raise ToolError(f"not a file: {p}")

    data = p.read_bytes()
    if len(data) > _MAX_READ:
        data = data[:_MAX_READ]
        truncated_bytes = True
    else:
        truncated_bytes = False

    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)

    if start_line > 0 or end_line > 0:
        s = max(start_line, 1)
        e = end_line if end_line > 0 else len(lines)
        selected = lines[s - 1 : e]
        offset = s
    else:
        selected = lines[:_MAX_LINES]
        offset = 1

    width = len(str(offset + len(selected) - 1)) if selected else 1
    numbered = []
    for i, line in enumerate(selected):
        ln = offset + i
        numbered.append(f"{ln:>{width}}|{line.rstrip()}")

    result = "\n".join(numbered)
    if truncated_bytes or (start_line == 0 and end_line == 0 and len(lines) > _MAX_LINES):
        result += "\n... [truncated]"
    return result


@tool
def fs_write(path: str, content: str, append: bool = False) -> str:
    """Write or append UTF-8 text to a file (creates parent directories)."""
    p = resolve_workspace_path(path, must_exist=False)
    ensure_parent_allowed(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with p.open(mode, encoding="utf-8") as fh:
        fh.write(content)
    return f"wrote {len(content)} chars to {p}"


@tool
def fs_list(path: str = ".", max_entries: int = 200) -> list[dict]:
    """List entries in a directory. Returns ``[{name, type, size}, ...]``."""
    p = resolve_workspace_path(path, must_exist=True)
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

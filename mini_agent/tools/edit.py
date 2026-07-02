"""Editing tools: precise text replacement with auto-verification."""

from __future__ import annotations

import difflib
import subprocess
from pathlib import Path

from .policy import ensure_parent_allowed, resolve_workspace_path
from .registry import ToolError, tool

_CODE_EXTENSIONS = {".py", ".js", ".ts", ".jsx", ".tsx", ".go", ".rs", ".java", ".rb"}

_LINTERS: dict[str, list[str]] = {
    ".py": ["ruff", "check", "--select", "E9,F63,F7,F82", "--no-fix", "--quiet", "{path}"],
}

_LINT_TIMEOUT = 5


def _auto_verify(p: Path) -> str:
    """Run a fast syntax-level lint on code files. Returns empty string if clean or not applicable."""
    suffix = p.suffix.lower()
    if suffix not in _CODE_EXTENSIONS:
        return ""
    cmd_template = _LINTERS.get(suffix)
    if not cmd_template:
        return ""
    cmd = [part.replace("{path}", str(p)) for part in cmd_template]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=_LINT_TIMEOUT,
        )
    except FileNotFoundError:
        return ""
    except subprocess.TimeoutExpired:
        return ""

    output = (result.stdout + result.stderr).strip()
    if result.returncode == 0 or not output:
        return ""
    return output


def _make_diff(old_lines: list[str], new_lines: list[str], path: str) -> str:
    diff = difflib.unified_diff(
        old_lines, new_lines,
        fromfile=f"a/{path}", tofile=f"b/{path}",
        lineterm="",
    )
    return "\n".join(diff)


@tool
def str_replace(path: str, old_str: str, new_str: str) -> str:
    """Replace one exact occurrence of old_str with new_str in a file.

    old_str must appear exactly once. Returns a diff and lint result for code files.
    """
    if not old_str:
        raise ToolError("old_str must be non-empty")
    if old_str == new_str:
        raise ToolError("old_str and new_str are identical; no change needed")

    p = resolve_workspace_path(path, must_exist=True)
    if not p.is_file():
        raise ToolError(f"not a file: {p}")

    content = p.read_text(encoding="utf-8")
    count = content.count(old_str)
    if count == 0:
        raise ToolError("old_str not found in file")
    if count > 1:
        raise ToolError(f"old_str appears {count} times; must be unique (add more context)")

    new_content = content.replace(old_str, new_str, 1)

    old_lines = content.splitlines()
    new_lines = new_content.splitlines()

    start_line = None
    for i, (a, b) in enumerate(zip(old_lines, new_lines, strict=False)):
        if a != b:
            start_line = i + 1
            break
    if start_line is None:
        start_line = min(len(old_lines), len(new_lines)) + 1

    p.write_text(new_content, encoding="utf-8")

    diff_text = _make_diff(old_lines, new_lines, str(p))
    lint_output = _auto_verify(p)

    parts = [f"Replaced 1 occurrence in {path} (line {start_line})"]
    if diff_text:
        parts.append(diff_text)
    if lint_output:
        parts.append(f"\n⚠ LINT ERRORS:\n{lint_output}")
    else:
        parts.append("\nLint: CLEAN")

    return "\n\n".join(parts)


@tool
def insert_lines(path: str, after_line: int, content: str) -> str:
    """Insert text content after the specified line number.

    Use after_line=0 to insert at the beginning of the file.
    """
    if not content:
        raise ToolError("content must be non-empty")

    p = resolve_workspace_path(path, must_exist=True)
    if not p.is_file():
        raise ToolError(f"not a file: {p}")

    lines = p.read_text(encoding="utf-8").splitlines(keepends=True)

    if after_line < 0 or after_line > len(lines):
        raise ToolError(f"after_line={after_line} out of range [0, {len(lines)}]")

    new_lines_to_insert = content.splitlines(keepends=True)
    if new_lines_to_insert and not new_lines_to_insert[-1].endswith("\n"):
        new_lines_to_insert[-1] += "\n"

    new_lines = lines[:after_line] + new_lines_to_insert + lines[after_line:]
    p.write_text("".join(new_lines), encoding="utf-8")

    lint_output = _auto_verify(p)
    inserted_count = len(new_lines_to_insert)
    parts = [f"Inserted {inserted_count} line(s) after line {after_line} in {path}"]
    if lint_output:
        parts.append(f"\n⚠ LINT ERRORS:\n{lint_output}")
    else:
        parts.append("\nLint: CLEAN")
    return "\n".join(parts)


@tool
def create_file(path: str, content: str = "") -> str:
    """Create a new file with optional content. Refuses to overwrite existing files."""
    p = resolve_workspace_path(path, must_exist=False)
    ensure_parent_allowed(p)
    if p.exists():
        raise ToolError(f"file already exists: {p} (use str_replace to edit)")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")

    lint_output = _auto_verify(p)
    parts = [f"Created {path} ({len(content)} chars)"]
    if lint_output:
        parts.append(f"\n⚠ LINT ERRORS:\n{lint_output}")
    else:
        parts.append("\nLint: CLEAN")
    return "\n".join(parts)

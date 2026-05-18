"""Shared safety policy for built-in tools."""

from __future__ import annotations

from pathlib import Path

from ..config import get_settings
from .registry import ToolError


def workspace_roots() -> list[Path]:
    """Return configured tool roots, resolved and de-duplicated."""
    roots = get_settings().tool_workspace_roots
    if not roots:
        roots = [Path.cwd().resolve()]

    out: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        resolved = root.expanduser().resolve()
        if resolved not in seen:
            out.append(resolved)
            seen.add(resolved)
    return out


def resolve_workspace_path(path: str, *, must_exist: bool | None = None) -> Path:
    """Resolve a path and ensure it stays under an allowed tool root."""
    if not path:
        raise ToolError("path must be non-empty")

    raw = Path(path).expanduser()
    candidate = raw if raw.is_absolute() else Path.cwd() / raw

    if must_exist is True:
        if not candidate.exists():
            raise ToolError(f"path does not exist: {candidate}")
        resolved = candidate.resolve()
    else:
        parent = candidate.parent
        if parent.exists():
            resolved = parent.resolve() / candidate.name
        else:
            resolved = candidate.resolve()

    roots = workspace_roots()
    if not any(_is_under(resolved, root) for root in roots):
        allowed = ", ".join(str(r) for r in roots)
        raise ToolError(f"path outside allowed workspace roots: {resolved} (allowed: {allowed})")

    if must_exist is True and not resolved.exists():
        raise ToolError(f"path does not exist: {resolved}")
    if must_exist is False and resolved.exists():
        return resolved.resolve()
    return resolved


def ensure_parent_allowed(path: Path) -> None:
    """Ensure a target's nearest existing parent does not escape workspace roots."""
    parent = path.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    resolved_parent = parent.resolve()
    if not any(_is_under(resolved_parent, root) for root in workspace_roots()):
        raise ToolError(f"parent outside allowed workspace roots: {resolved_parent}")


def _is_under(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False

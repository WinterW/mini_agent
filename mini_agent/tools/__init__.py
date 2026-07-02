"""Built-in tools and the @tool registry.

To add a new tool: create a module under this package, decorate a function with
``@tool``, and import the module in this file. The decorator handles JSON Schema
generation and registry insertion automatically.
"""

from . import edit, fs, http_fetch, search, shell  # noqa: F401  (side-effect: register tools)
from .registry import REGISTRY, ToolError, ToolRegistry, ToolSpec, tool


def enabled_tool_names() -> set[str]:
    """Return tool names allowed by current global tool settings."""
    from ..config import get_settings

    settings = get_settings()
    registered = set(REGISTRY.names())
    allowlist = settings.tool_allowlist
    denylist = settings.tool_denylist
    unknown = (allowlist | denylist) - registered
    if unknown:
        names = ", ".join(sorted(unknown))
        raise ValueError(f"Unknown configured tool name(s): {names}")

    if settings.TOOL_MODE == "none":
        names: set[str] = set()
    elif settings.TOOL_MODE == "allowlist":
        names = set(allowlist)
    else:
        names = set(registered)
    return names - denylist


def configured_registry() -> ToolRegistry:
    """Return the registry exposed to agents under current settings."""
    return REGISTRY.subset(enabled_tool_names())


def visible_specs() -> list[ToolSpec]:
    """Return tools that should be exposed under current settings."""
    names = enabled_tool_names()
    return [s for s in REGISTRY.all() if s.name in names]


__all__ = ["REGISTRY", "ToolError", "configured_registry", "enabled_tool_names", "tool", "visible_specs"]

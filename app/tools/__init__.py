"""Built-in tools and the @tool registry.

To add a new tool: create a module under this package, decorate a function with
``@tool``, and import the module in this file. The decorator handles JSON Schema
generation and registry insertion automatically.
"""

from . import edit, fs, http_fetch, search, shell  # noqa: F401  (side-effect: register tools)
from .registry import REGISTRY, ToolError, ToolSpec, tool


def visible_specs() -> list[ToolSpec]:
    """Return tools that should be exposed under current settings."""
    from ..config import get_settings

    settings = get_settings()
    specs = REGISTRY.all()
    if not settings.ENABLE_SHELL_TOOL:
        specs = [s for s in specs if s.name != "shell"]
    return specs


__all__ = ["REGISTRY", "ToolError", "tool", "visible_specs"]

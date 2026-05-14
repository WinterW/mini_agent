"""Built-in tools and the @tool registry.

To add a new tool: create a module under this package, decorate a function with
``@tool``, and import the module in this file. The decorator handles JSON Schema
generation and registry insertion automatically.
"""

from . import edit, fs, http_fetch, search, shell  # noqa: F401  (side-effect: register tools)
from .registry import REGISTRY, ToolError, tool

__all__ = ["REGISTRY", "ToolError", "tool"]

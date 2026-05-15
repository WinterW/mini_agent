"""Tool registry.

A tool is a Python function decorated with ``@tool``. The decorator inspects the
signature and docstring to build an OpenAI-style JSON Schema, and stores both
the schema and the callable in the global registry.

Supported parameter types: str, int, float, bool, list, dict (and Optional[X]).
The first line of the docstring becomes the tool description; subsequent lines
are appended verbatim.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import types
import typing
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Union, get_args, get_origin

logger = logging.getLogger(__name__)


class ToolError(Exception):
    """Raised when a tool invocation fails in a recoverable way.

    The error message is sent back to the model so it can self-correct.
    """


_TYPE_MAP: dict[type, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


def _python_type_to_json_schema(annotation: Any) -> dict[str, Any]:
    """Map a Python type annotation to a JSON Schema fragment."""
    origin = get_origin(annotation)
    args = get_args(annotation)

    if origin is Union or (hasattr(types, "UnionType") and origin is types.UnionType):
        non_none = [a for a in args if a is not type(None)]
        if len(non_none) == 1:
            return _python_type_to_json_schema(non_none[0])
        if not non_none:
            return {"type": "string"}
        return _python_type_to_json_schema(non_none[0])

    if origin in (list, tuple):
        item_schema = _python_type_to_json_schema(args[0]) if args else {"type": "string"}
        return {"type": "array", "items": item_schema}

    if origin in (dict,):
        return {"type": "object"}

    if annotation in _TYPE_MAP:
        return {"type": _TYPE_MAP[annotation]}

    return {"type": "string"}


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    func: Callable[..., Any]
    is_coroutine: bool

    def to_openai_schema(self) -> dict[str, Any]:
        """OpenAI / OpenAI-compatible function tool schema."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """In-process registry of all known tools."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            logger.warning("Tool %s already registered, overwriting", spec.name)
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def all(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def subset(self, names: set[str]) -> ToolRegistry:
        """Return a new registry containing only the named tools."""
        sub = ToolRegistry()
        for name in names:
            spec = self._tools.get(name)
            if spec is not None:
                sub._tools[name] = spec
        return sub

    def to_openai_schemas(self, allow: set[str] | None = None) -> list[dict[str, Any]]:
        return [
            t.to_openai_schema()
            for t in self._tools.values()
            if allow is None or t.name in allow
        ]

    async def invoke(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        spec = self._tools.get(name)
        if spec is None:
            raise ToolError(f"Unknown tool: {name}")
        args = arguments or {}
        try:
            if spec.is_coroutine:
                coro: Awaitable[Any] = spec.func(**args)
                if timeout is not None:
                    return await asyncio.wait_for(coro, timeout=timeout)
                return await coro

            def _call() -> Any:
                return spec.func(**args)

            if timeout is not None:
                return await asyncio.wait_for(asyncio.to_thread(_call), timeout=timeout)
            return await asyncio.to_thread(_call)
        except ToolError:
            raise
        except TimeoutError as exc:
            raise ToolError(f"Tool {name} timed out") from exc
        except TypeError as exc:
            raise ToolError(f"Bad arguments for {name}: {exc}") from exc
        except Exception as exc:  # noqa: BLE001  -- surface to the model
            raise ToolError(f"Tool {name} failed: {type(exc).__name__}: {exc}") from exc


REGISTRY = ToolRegistry()


def tool(
    func: Callable[..., Any] | None = None,
    *,
    name: str | None = None,
) -> Callable[..., Any]:
    """Decorator that registers a function as a tool.

    Usage::

        @tool
        def my_tool(arg1: str, arg2: int = 0) -> str:
            \"\"\"One-line description (becomes tool description).\"\"\"
            ...
    """

    def _decorate(f: Callable[..., Any]) -> Callable[..., Any]:
        sig = inspect.signature(f)
        try:
            hints = typing.get_type_hints(f)
        except Exception:  # noqa: BLE001
            hints = {}

        properties: dict[str, dict[str, Any]] = {}
        required: list[str] = []

        for param_name, param in sig.parameters.items():
            if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue
            ann = hints.get(param_name, str)
            schema = _python_type_to_json_schema(ann)
            properties[param_name] = schema
            if param.default is inspect.Parameter.empty:
                required.append(param_name)

        doc = inspect.getdoc(f) or ""
        description = doc.strip().split("\n", 1)[0] if doc else f.__name__

        spec = ToolSpec(
            name=name or f.__name__,
            description=description,
            parameters={
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
            func=f,
            is_coroutine=inspect.iscoroutinefunction(f),
        )
        REGISTRY.register(spec)
        return f

    if func is not None:
        return _decorate(func)
    return _decorate

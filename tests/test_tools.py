"""Unit tests for the tool registry and built-in tools."""

from __future__ import annotations

import pytest

from app.tools import REGISTRY
from app.tools.registry import ToolError, tool


def test_builtin_tools_registered():
    names = REGISTRY.names()
    for required in (
        "shell", "fs_read", "fs_write", "fs_list", "http_fetch",
        "str_replace", "insert_lines", "create_file",
        "grep", "find_files",
    ):
        assert required in names, f"missing built-in tool {required}"


def test_schema_generation():
    spec = REGISTRY.get("fs_read")
    assert spec is not None
    schema = spec.to_openai_schema()
    fn = schema["function"]
    assert fn["name"] == "fs_read"
    params = fn["parameters"]
    assert params["type"] == "object"
    assert params["properties"]["path"]["type"] == "string"
    assert params["properties"]["start_line"]["type"] == "integer"
    assert "path" in params["required"]
    assert "start_line" not in params["required"]


def test_decorator_with_complex_types():
    @tool
    def make_thing(name: str, count: int = 1, tags: list[str] | None = None) -> dict:
        """Create a thing for testing."""
        return {"name": name, "count": count, "tags": tags or []}

    spec = REGISTRY.get("make_thing")
    assert spec is not None
    p = spec.parameters["properties"]
    assert p["name"]["type"] == "string"
    assert p["count"]["type"] == "integer"
    assert p["tags"]["type"] == "array"
    assert p["tags"]["items"]["type"] == "string"
    assert spec.parameters["required"] == ["name"]


@pytest.mark.asyncio
async def test_invoke_async_tool():
    out = await REGISTRY.invoke("shell", {"cmd": "echo hello", "timeout": 5})
    assert "hello" in out
    assert "exit_code=0" in out


@pytest.mark.asyncio
async def test_invoke_unknown_tool():
    with pytest.raises(ToolError):
        await REGISTRY.invoke("does_not_exist", {})


@pytest.mark.asyncio
async def test_fs_read_write(tmp_path):
    p = tmp_path / "hello.txt"
    await REGISTRY.invoke("fs_write", {"path": str(p), "content": "hi"})
    out = await REGISTRY.invoke("fs_read", {"path": str(p)})
    assert "1|hi" in out

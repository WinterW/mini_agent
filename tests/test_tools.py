"""Unit tests for the tool registry and built-in tools."""

from __future__ import annotations

import pytest

from mini_agent.config import Settings, get_settings
from mini_agent.tools import REGISTRY, configured_registry, visible_specs
from mini_agent.tools.http_fetch import _validate_url
from mini_agent.tools.registry import ToolError, tool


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


@pytest.mark.asyncio
async def test_fs_rejects_path_outside_workspace(monkeypatch, tmp_path):
    monkeypatch.setenv("TOOL_WORKSPACE_ROOTS", str(tmp_path / "allowed"))
    get_settings.cache_clear()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    with pytest.raises(ToolError, match="outside allowed workspace"):
        await REGISTRY.invoke("fs_read", {"path": str(outside)})


@pytest.mark.asyncio
async def test_fs_rejects_symlink_escape(monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setenv("TOOL_WORKSPACE_ROOTS", str(allowed))
    get_settings.cache_clear()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    link = allowed / "link.txt"
    link.symlink_to(outside)

    from mini_agent.tools.policy import resolve_workspace_path

    with pytest.raises(ToolError, match="outside allowed workspace"):
        resolve_workspace_path(str(link), must_exist=True)


def test_tool_mode_none_hides_all_tools(monkeypatch):
    monkeypatch.setenv("TOOL_MODE", "none")
    get_settings.cache_clear()

    assert visible_specs() == []
    assert configured_registry().names() == []


@pytest.mark.asyncio
async def test_tool_mode_none_blocks_agent_registry_invocation(monkeypatch):
    monkeypatch.setenv("TOOL_MODE", "none")
    get_settings.cache_clear()

    with pytest.raises(ToolError, match="Unknown tool"):
        await configured_registry().invoke("shell", {"cmd": "echo no"})


def test_tool_allowlist_and_denylist(monkeypatch):
    monkeypatch.setenv("TOOL_MODE", "allowlist")
    monkeypatch.setenv("TOOL_ALLOWLIST", "fs_read,fs_list,shell")
    monkeypatch.setenv("TOOL_DENYLIST", "shell")
    get_settings.cache_clear()

    names = {spec.name for spec in visible_specs()}
    assert names == {"fs_read", "fs_list"}


def test_tool_config_rejects_unknown_tool(monkeypatch):
    monkeypatch.setenv("TOOL_DENYLIST", "does_not_exist")
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="Unknown configured tool"):
        visible_specs()


def test_tool_mode_rejects_invalid_value():
    with pytest.raises(ValueError):
        Settings(TOOL_MODE="everything")


@pytest.mark.asyncio
async def test_shell_uses_configured_working_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("SHELL_WORKING_DIR", str(tmp_path))
    get_settings.cache_clear()

    out = await REGISTRY.invoke("shell", {"cmd": "pwd", "timeout": 5})
    assert str(tmp_path) in out


@pytest.mark.asyncio
async def test_http_fetch_rejects_private_hosts():
    with pytest.raises(ToolError, match="private/local"):
        await _validate_url("http://127.0.0.1:8000")


@pytest.mark.asyncio
async def test_http_fetch_host_allowlist(monkeypatch):
    monkeypatch.setenv("HTTP_FETCH_ALLOWED_HOSTS", "example.com")
    get_settings.cache_clear()

    with pytest.raises(ToolError, match="host not allowed"):
        await _validate_url("https://openai.com")

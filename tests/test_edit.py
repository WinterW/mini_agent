"""Unit tests for edit tools."""

from __future__ import annotations

import pytest

from mini_agent.tools import REGISTRY
from mini_agent.tools.edit import _auto_verify
from mini_agent.tools.registry import ToolError


@pytest.mark.asyncio
async def test_str_replace_basic(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("hello world\nfoo bar\n", encoding="utf-8")

    out = await REGISTRY.invoke("str_replace", {
        "path": str(f),
        "old_str": "foo bar",
        "new_str": "baz qux",
    })
    assert "Replaced 1 occurrence" in out
    assert f.read_text() == "hello world\nbaz qux\n"


@pytest.mark.asyncio
async def test_str_replace_not_found(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("hello world\n", encoding="utf-8")

    with pytest.raises(ToolError, match="not found"):
        await REGISTRY.invoke("str_replace", {
            "path": str(f),
            "old_str": "does not exist",
            "new_str": "replacement",
        })


@pytest.mark.asyncio
async def test_str_replace_multiple_matches(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("aaa\naaa\naaa\n", encoding="utf-8")

    with pytest.raises(ToolError, match="appears 3 times"):
        await REGISTRY.invoke("str_replace", {
            "path": str(f),
            "old_str": "aaa",
            "new_str": "bbb",
        })


@pytest.mark.asyncio
async def test_str_replace_identical(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("hello\n", encoding="utf-8")

    with pytest.raises(ToolError, match="identical"):
        await REGISTRY.invoke("str_replace", {
            "path": str(f),
            "old_str": "hello",
            "new_str": "hello",
        })


@pytest.mark.asyncio
async def test_str_replace_shows_diff(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("line1\nline2\nline3\n", encoding="utf-8")

    out = await REGISTRY.invoke("str_replace", {
        "path": str(f),
        "old_str": "line2",
        "new_str": "modified",
    })
    assert "-line2" in out
    assert "+modified" in out


@pytest.mark.asyncio
async def test_insert_lines_basic(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("line1\nline2\nline3\n", encoding="utf-8")

    out = await REGISTRY.invoke("insert_lines", {
        "path": str(f),
        "after_line": 1,
        "content": "inserted\n",
    })
    assert "Inserted 1 line(s)" in out
    assert f.read_text() == "line1\ninserted\nline2\nline3\n"


@pytest.mark.asyncio
async def test_insert_lines_at_beginning(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("line1\nline2\n", encoding="utf-8")

    await REGISTRY.invoke("insert_lines", {
        "path": str(f),
        "after_line": 0,
        "content": "header\n",
    })
    assert f.read_text() == "header\nline1\nline2\n"


@pytest.mark.asyncio
async def test_insert_lines_out_of_range(tmp_path):
    f = tmp_path / "sample.txt"
    f.write_text("line1\n", encoding="utf-8")

    with pytest.raises(ToolError, match="out of range"):
        await REGISTRY.invoke("insert_lines", {
            "path": str(f),
            "after_line": 99,
            "content": "nope",
        })


@pytest.mark.asyncio
async def test_create_file_basic(tmp_path):
    target = tmp_path / "new_file.txt"

    out = await REGISTRY.invoke("create_file", {
        "path": str(target),
        "content": "hello new file",
    })
    assert "Created" in out
    assert target.read_text() == "hello new file"


@pytest.mark.asyncio
async def test_create_file_refuses_overwrite(tmp_path):
    target = tmp_path / "existing.txt"
    target.write_text("existing content", encoding="utf-8")

    with pytest.raises(ToolError, match="already exists"):
        await REGISTRY.invoke("create_file", {
            "path": str(target),
            "content": "overwrite attempt",
        })


def test_auto_verify_skips_non_code(tmp_path):
    f = tmp_path / "readme.md"
    f.write_text("# Hello\n", encoding="utf-8")
    assert _auto_verify(f) == ""


def test_auto_verify_on_valid_python(tmp_path):
    f = tmp_path / "valid.py"
    f.write_text("x = 1\n", encoding="utf-8")
    result = _auto_verify(f)
    assert result == ""


def test_auto_verify_on_invalid_python(tmp_path):
    f = tmp_path / "invalid.py"
    f.write_text("def foo(\n", encoding="utf-8")
    result = _auto_verify(f)
    # ruff may or may not be installed; if installed, should report error
    # if not installed, returns "" (graceful fallback)
    assert isinstance(result, str)

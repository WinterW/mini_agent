"""Unit tests for search tools."""

from __future__ import annotations

import pytest

from mini_agent.tools import REGISTRY
from mini_agent.tools.registry import ToolError


@pytest.fixture
def sample_tree(tmp_path):
    """Create a small directory tree for search tests."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("import os\ndef main():\n    print('hello')\n")
    (tmp_path / "src" / "utils.py").write_text("def helper():\n    return 42\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "readme.md").write_text("# Project\nSome docs\n")
    (tmp_path / "src" / "__pycache__").mkdir()
    (tmp_path / "src" / "__pycache__" / "main.cpython-312.pyc").write_text("bytecode")
    return tmp_path


@pytest.mark.asyncio
async def test_grep_basic(sample_tree):
    out = await REGISTRY.invoke("grep", {
        "pattern": "def main",
        "path": str(sample_tree),
    })
    assert "main.py" in out
    assert "def main" in out


@pytest.mark.asyncio
async def test_grep_no_match(sample_tree):
    out = await REGISTRY.invoke("grep", {
        "pattern": "nonexistent_xyz_pattern",
        "path": str(sample_tree),
    })
    assert "No matches" in out


@pytest.mark.asyncio
async def test_grep_with_include(sample_tree):
    out = await REGISTRY.invoke("grep", {
        "pattern": "def",
        "path": str(sample_tree),
        "include": "*.py",
    })
    assert "main.py" in out or "utils.py" in out
    assert "readme.md" not in out


@pytest.mark.asyncio
async def test_grep_empty_pattern():
    with pytest.raises(ToolError, match="non-empty"):
        await REGISTRY.invoke("grep", {"pattern": "", "path": "."})


@pytest.mark.asyncio
async def test_find_files_basic(sample_tree):
    out = await REGISTRY.invoke("find_files", {
        "pattern": "*.py",
        "path": str(sample_tree),
    })
    assert "main.py" in out
    assert "utils.py" in out


@pytest.mark.asyncio
async def test_find_files_excludes_pycache(sample_tree):
    out = await REGISTRY.invoke("find_files", {
        "pattern": "*.pyc",
        "path": str(sample_tree),
    })
    assert "No files found" in out


@pytest.mark.asyncio
async def test_find_files_md(sample_tree):
    out = await REGISTRY.invoke("find_files", {
        "pattern": "*.md",
        "path": str(sample_tree),
    })
    assert "readme.md" in out


@pytest.mark.asyncio
async def test_find_files_not_a_directory(tmp_path):
    f = tmp_path / "file.txt"
    f.write_text("hello")
    with pytest.raises(ToolError, match="not a directory"):
        await REGISTRY.invoke("find_files", {"pattern": "*", "path": str(f)})

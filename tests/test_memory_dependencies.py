"""Enforce the memory package's dependency boundary."""

from __future__ import annotations

import ast
from pathlib import Path


def test_memory_package_does_not_import_agent_tools_or_providers():
    memory_root = Path(__file__).parents[1] / "app" / "memory"
    forbidden = {"agent", "tools", "providers"}
    violations: list[str] = []

    for path in memory_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = alias.name.split(".")
                    if len(parts) >= 2 and parts[0] == "app" and parts[1] in forbidden:
                        violations.append(f"{path.name}:{node.lineno} imports {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                parts = node.module.split(".")
                if node.level >= 2 and parts[0] in forbidden:
                    violations.append(f"{path.name}:{node.lineno} imports ..{node.module}")
                elif len(parts) >= 2 and parts[0] == "app" and parts[1] in forbidden:
                    violations.append(f"{path.name}:{node.lineno} imports {node.module}")

    assert violations == []

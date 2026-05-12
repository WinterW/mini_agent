"""SkillRegistry: in-memory index keyed by skill name.

The registry also tracks the **active** skill loaded during the current run
so the agent can intersect tool schemas with ``allowed_tools``.

A ``ContextVar`` binds the active registry per agent run, so the global
``@tool``-decorated skill tools (``list_skills`` / ``load_skill`` /
``run_skill_script``) can find their state without explicit plumbing.
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class SkillRecord:
    name: str
    description: str
    full_path: Path
    root: Path
    source: str
    frontmatter: dict[str, Any] = field(default_factory=dict)
    allowed_tools: list[str] | None = None
    trusted: bool = False
    body: str | None = None

    def load_body(self) -> str:
        if self.body is None:
            self.body = self.full_path.read_text(encoding="utf-8")
        return self.body

    def to_summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "source": self.source,
            "trusted": self.trusted,
            "allowed_tools": self.allowed_tools,
        }


class SkillRegistry:
    def __init__(self, records: list[SkillRecord] | None = None) -> None:
        self._records: dict[str, SkillRecord] = {}
        for r in records or []:
            self._records[r.name] = r
        self._active: SkillRecord | None = None
        self._last_loaded: SkillRecord | None = None

    def add(self, record: SkillRecord) -> None:
        self._records[record.name] = record

    def replace(self, records: list[SkillRecord]) -> None:
        self._records = {r.name: r for r in records}
        self._active = None
        self._last_loaded = None

    def get(self, name: str) -> SkillRecord | None:
        return self._records.get(name)

    def all(self) -> list[SkillRecord]:
        return list(self._records.values())

    def summarise(self) -> list[dict[str, Any]]:
        return [r.to_summary() for r in self._records.values()]

    def search(self, query: str, limit: int = 20) -> list[SkillRecord]:
        if not query:
            return list(self._records.values())[:limit]
        q = query.lower()
        scored: list[tuple[int, SkillRecord]] = []
        for r in self._records.values():
            score = 0
            if q in r.name.lower():
                score += 5
            if q in r.description.lower():
                score += 1
            if score > 0:
                scored.append((score, r))
        scored.sort(key=lambda x: -x[0])
        return [r for _, r in scored[:limit]]

    def mark_loaded(self, record: SkillRecord) -> None:
        self._active = record
        self._last_loaded = record

    def active(self) -> SkillRecord | None:
        return self._active

    def last_loaded_summary(self) -> dict[str, Any] | None:
        if self._last_loaded is None:
            return None
        return self._last_loaded.to_summary()

    def active_allowed_tools(self) -> list[str] | None:
        return self._active.allowed_tools if self._active else None


_CTX: ContextVar[SkillRegistry | None] = ContextVar("mini_agent_skill_registry", default=None)


def bind_skill_registry(registry: SkillRegistry | None):
    """Bind a registry to the current async context. Returns the token to reset."""
    return _CTX.set(registry)


def reset_skill_registry(token) -> None:
    _CTX.reset(token)


def current_skill_registry() -> SkillRegistry | None:
    return _CTX.get()

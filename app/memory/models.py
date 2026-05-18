"""Data models for the memory system."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


def _now() -> float:
    return time.time()


def _uuid() -> str:
    return uuid.uuid4().hex[:16]


@dataclass
class Session:
    """A conversation session with message history."""

    id: str = field(default_factory=_uuid)
    tenant_id: str = "default"
    user_id: str = "default"
    app: str = "assistant"
    namespace: str = "default"
    title: str = ""
    status: str = "active"
    messages: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    last_message_at: float = field(default_factory=_now)
    message_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Session:
        values = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if "last_message_at" not in values:
            values["last_message_at"] = values.get("updated_at", _now())
        return cls(**values)


@dataclass
class MemoryEntry:
    """A long-term memory entry (fact, preference, episode, etc.)."""

    id: str = field(default_factory=_uuid)
    tenant_id: str = "default"
    user_id: str = "default"
    app: str = "assistant"
    namespace: str = "default"
    kind: str = "fact"
    content: str = ""
    tags: list[str] = field(default_factory=list)
    source_session_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    confidence: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoryEntry:
        values = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if "updated_at" not in values:
            values["updated_at"] = values.get("created_at", _now())
        return cls(**values)

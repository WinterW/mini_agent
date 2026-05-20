"""Protocol definitions for the memory system.

Five independent protocols that can be composed as needed:
- SessionStore: conversation session persistence
- MemoryStore: long-term memory persistence
- Retriever: memory search/retrieval (keyword, vector, hybrid)
- ContextCompactor: session context window compaction
- MemoryProvider: external memory system adapter (mem0, Letta, etc.)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from .models import MemoryEntry, Session


@runtime_checkable
class SessionStore(Protocol):
    """Persist and retrieve conversation sessions."""

    async def get(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
        include_messages: bool = True,
    ) -> Session | None: ...
    async def get_messages(
        self,
        session_id: str,
        start: int = 0,
        end: int = -1,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> list[dict[str, Any]]: ...
    async def get_recent_messages(
        self,
        session_id: str,
        limit: int,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> list[dict[str, Any]]: ...
    async def get_message_count(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> int: ...
    async def save(self, session: Session) -> None: ...
    async def append_messages(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
        title: str = "",
    ) -> Session: ...
    async def update_summary(
        self,
        session_id: str,
        summary: str,
        summary_until: int,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> Session | None: ...
    async def list_sessions(
        self,
        namespace: str = "default",
        limit: int = 50,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        status: str | None = "active",
    ) -> list[Session]: ...
    async def delete(
        self,
        session_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool: ...


@runtime_checkable
class MemoryStore(Protocol):
    """Persist and retrieve long-term memory entries."""

    async def add(self, entry: MemoryEntry) -> str: ...
    async def get(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> MemoryEntry | None: ...
    async def delete(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool: ...
    async def list_memories(
        self,
        namespace: str = "default",
        kind: str | None = None,
        tags: list[str] | None = None,
        limit: int = 50,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]: ...


@runtime_checkable
class Retriever(Protocol):
    """Search memories by relevance. Pluggable: keyword, vector, or hybrid."""

    async def search(
        self,
        query: str,
        namespace: str = "default",
        limit: int = 5,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]: ...


@dataclass
class CompactedContext:
    history: list[dict[str, Any]]
    summary_block: str
    session: Session


class ContextCompactor(Protocol):
    """Choose the session context sent to the model and update summary state if needed."""

    async def compact(
        self,
        session: Session,
        store: SessionStore,
    ) -> CompactedContext: ...


@runtime_checkable
class MemoryProvider(Protocol):
    """Adapter for external memory systems (mem0, Letta, Hermes, etc.).

    Implementing this protocol replaces the built-in MemoryStore + Retriever.
    """

    async def add(
        self,
        content: str,
        namespace: str = "default",
        metadata: dict[str, Any] | None = None,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> str: ...

    async def search(
        self,
        query: str,
        namespace: str = "default",
        limit: int = 5,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
    ) -> list[MemoryEntry]: ...

    async def delete(
        self,
        memory_id: str,
        *,
        tenant_id: str = "default",
        user_id: str = "default",
        app: str = "assistant",
        namespace: str = "default",
    ) -> bool: ...

"""Protocol definitions for the memory system.

Five independent protocols that can be composed as needed:
- SessionStore: conversation session persistence
- MemoryStore: long-term memory persistence
- Retriever: memory search/retrieval (keyword, vector, hybrid)
- Compressor: context window compression (truncate, LLM summary)
- MemoryProvider: external memory system adapter (mem0, Letta, etc.)
"""

from __future__ import annotations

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
    ) -> Session | None: ...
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


class Compressor(Protocol):
    """Compress conversation context when it exceeds limits.

    Returns (kept_messages, summary_of_evicted). summary="" if nothing evicted.
    """

    async def compress(
        self, messages: list[dict[str, Any]], max_tokens: int,
    ) -> tuple[list[dict[str, Any]], str]: ...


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
